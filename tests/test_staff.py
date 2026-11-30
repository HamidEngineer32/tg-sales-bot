"""Reviewers (REVIEWER_IDS) and subscriptions made or renewed by hand."""

import asyncio
import time

from salesbot import texts as T
from salesbot.utils import DAY_MS, GB

from test_flows import ADMIN, FRIEND, USER, Harness, last_order

REVIEWER = 222


def run(coro):
    return asyncio.run(coro)


def staff_harness():
    return Harness(env={"REVIEWER_IDS": str(REVIEWER)})


def texts_to(h, chat_id):
    return [p.get("text", "") for p in h.tg.sent("sendMessage", chat_id)]


def test_reviewer_checks_receipts_but_has_no_admin_powers():
    async def scenario():
        async with staff_harness() as h:
            plan = h.db.add_plan("p", 20, 30, 100000)
            for uid in (USER, ADMIN, REVIEWER):
                await h.text(uid, "/start")
            menu = h.tg.sent("sendMessage", REVIEWER)[-1]["reply_markup"]
            assert T.BTN_ADMIN in str(menu)

            await h.text(REVIEWER, "/admin")
            assert "بررسی رسیدها" in texts_to(h, REVIEWER)[-1]
            before = len(h.tg.calls)
            for command in ("/broadcast", "/addplan x | 1 | 1 | 1", "/plans", "/inbounds", "/trialoffer 50"):
                await h.text(REVIEWER, command)
            assert len(h.tg.calls) == before  # all ignored
            await h.text(REVIEWER, "/stats")  # the counts, without the money
            counts = texts_to(h, REVIEWER)[-1]
            assert "مشتری‌ها (کسایی که اشتراک دارن): ۰" in counts and "رسیدهای در انتظار" in counts
            assert "دریافتی" not in counts and "تومان" not in counts
            await h.text(ADMIN, "/admin")
            assert "/broadcast" in texts_to(h, ADMIN)[-1]

            await h.press(USER, f"buy:{plan}")
            order_id = last_order(h)
            await h.press(USER, f"pay:{order_id}")
            await h.photo(USER)
            assert h.tg.sent("sendPhoto", ADMIN) and h.tg.sent("sendPhoto", REVIEWER)
            assert len(h.db.receipt_messages(order_id)) == 2

            await h.press(REVIEWER, f"ok:{order_id}", caption="receipt")
            assert h.db.get_order(order_id)["status"] == "approved" and len(h.panel.clients) == 1
            # the admin's copy of the receipt is marked too, without buttons
            marked = h.tg.sent("editMessageCaption", ADMIN)[-1]
            assert "تأیید شد" in marked["caption"] and "reply_markup" not in marked
            await h.press(ADMIN, f"ok:{order_id}", caption="receipt")
            assert h.tg.calls[-1][0] == "answerCallbackQuery" and len(h.panel.clients) == 1

            await h.bot._send_backup(h.app)  # backups go to admins only
            assert h.tg.sent("sendDocument", ADMIN) and not h.tg.sent("sendDocument", REVIEWER)

            # /pending resends waiting receipts only to whoever asked
            await h.press(USER, f"buy:{plan}")
            second = last_order(h)
            await h.press(USER, f"pay:{second}")
            await h.photo(USER, "R2")
            admin_copies = len(h.tg.sent("sendPhoto", ADMIN))
            await h.text(REVIEWER, "/pending")
            assert len(h.tg.sent("sendPhoto", ADMIN)) == admin_copies
            assert h.tg.sent("sendPhoto", REVIEWER)[-1]["photo"] == "R2"

    run(scenario())


def test_give_a_plan_and_a_custom_subscription():
    async def scenario():
        async with staff_harness() as h:
            plan = h.db.add_plan("یک‌ماهه", 50, 30, 150000)
            for uid in (USER, FRIEND, ADMIN, REVIEWER):
                await h.text(uid, "/start")

            await h.text(REVIEWER, "/give 99999")
            assert texts_to(h, REVIEWER)[-1] == T.GIVE_NO_USER
            await h.text(REVIEWER, f"/give {USER}")
            assert f"givep:{USER}:{plan}" in h.tg.buttons(h.tg.sent("sendMessage", REVIEWER)[-1])
            await h.press(REVIEWER, f"givep:{USER}:{plan}")
            confirm = h.tg.sent("editMessageText", REVIEWER)[-1]
            assert f"giveok:{USER}:{plan}" in h.tg.buttons(confirm) and "۵۰ گیگ" in confirm["text"]
            assert not h.panel.clients  # nothing is made before the confirmation

            await h.text(USER, "/start")  # unrelated users cannot press staff buttons
            await h.press(USER, f"giveok:{USER}:{plan}", message_id=500)
            assert not h.panel.clients

            await h.press(REVIEWER, f"giveok:{USER}:{plan}", message_id=501)
            await h.press(REVIEWER, f"giveok:{USER}:{plan}", message_id=501)  # double tap
            assert len(h.panel.clients) == 1
            client = next(iter(h.panel.clients.values()))
            assert client["totalGB"] == 50 * GB and client["expiryTime"] == -30 * DAY_MS
            assert client["tgId"] == USER and "manual" in client["comment"]
            order = h.db.get_order(last_order(h))
            assert (order["kind"], order["status"], order["final_price"], order["decided_by"]) == ("manual", "approved", 0, REVIEWER)
            assert any("یه اشتراک جدید برات ساخته شد" in t for t in texts_to(h, USER))
            assert any("اشتراک دستی ساخت" in t for t in texts_to(h, ADMIN))
            assert "انجام شد" in h.tg.sent("editMessageText", REVIEWER)[-1]["text"]
            assert h.tg.calls[-1][1].get("show_alert")  # the second tap was refused

            await h.text(REVIEWER, f"/give @user{FRIEND} 0 10")
            assert texts_to(h, REVIEWER)[-1] == T.GIVE_BAD_SIZE
            await h.text(REVIEWER, f"/give @user{FRIEND} ۲۰ ۱۰")  # Persian digits work too
            confirm = h.tg.sent("sendMessage", REVIEWER)[-1]
            assert f"giveok:{FRIEND}:20:10" in h.tg.buttons(confirm)
            await h.press(REVIEWER, f"giveok:{FRIEND}:20:10")
            friend = next(c for c in h.panel.clients.values() if c["tgId"] == FRIEND)
            assert friend["totalGB"] == 20 * GB and friend["expiryTime"] == -10 * DAY_MS
            assert h.db.user_services(FRIEND)[0]["plan_id"] is None

            stats = h.db.stats()
            assert stats["manual_30d"] == 2 and stats["sales_30d"] == 0 and stats["orders_30d"] == 0

            h.panel.fail = True  # a panel error is reported and the button can be pressed again
            await h.text(REVIEWER, f"/give {FRIEND} 5 5")
            await h.press(REVIEWER, f"giveok:{FRIEND}:5:5", message_id=777)
            assert "انجام نشد" in texts_to(h, REVIEWER)[-1]
            h.panel.fail = False
            await h.press(REVIEWER, f"giveok:{FRIEND}:5:5", message_id=777)
            assert len(h.db.user_services(FRIEND)) == 2

    run(scenario())


def test_user_card_link_and_manual_renewal():
    async def scenario():
        async with staff_harness() as h:
            small = h.db.add_plan("small", 10, 30, 50000)
            big = h.db.add_plan("big", 60, 60, 200000)
            for uid in (USER, ADMIN, REVIEWER):
                await h.text(uid, "/start")
            service = await h.bot.shop.create_service(USER, 10, 30, small, label="1")
            email = service["email"]
            h.panel.clients[email]["expiryTime"] = int(time.time() * 1000) + 2 * DAY_MS

            await h.text(REVIEWER, f"/user {USER}")
            card = h.tg.sent("sendMessage", REVIEWER)[-1]
            assert "۹ گیگ" in card["text"] and email in card["text"]
            buttons = h.tg.buttons(card)
            assert {f"slink:{service['id']}", f"mren:{service['id']}", f"give:{USER}"} <= set(buttons)

            await h.press(REVIEWER, f"slink:{service['id']}")
            assert service["sub_id"] in texts_to(h, REVIEWER)[-1]

            await h.press(REVIEWER, f"mren:{service['id']}")
            assert f"mrenp:{service['id']}:{big}" in h.tg.buttons(h.tg.sent("sendMessage", REVIEWER)[-1])
            await h.press(REVIEWER, f"mrenp:{service['id']}:{big}")
            assert f"mrenok:{service['id']}:{big}" in h.tg.buttons(h.tg.sent("editMessageText", REVIEWER)[-1])
            await h.press(REVIEWER, f"mrenok:{service['id']}:{big}", message_id=900)
            await h.press(REVIEWER, f"mrenok:{service['id']}:{big}", message_id=900)  # double tap

            client = h.panel.clients[email]
            assert client["totalGB"] == 60 * GB
            assert client["expiryTime"] > int(time.time() * 1000) + 61 * DAY_MS
            renewals = h.db.conn.execute("SELECT * FROM orders WHERE kind = 'manual_renew'").fetchall()
            assert len(renewals) == 1 and renewals[0]["status"] == "approved" and renewals[0]["decided_by"] == REVIEWER
            assert h.db.get_service(service["id"])["plan_id"] == big
            assert "تمدید شد" in texts_to(h, USER)[-1]
            assert any("دستی تمدید کرد" in t for t in texts_to(h, ADMIN))

            await h.text(REVIEWER, f"/user {USER}")
            assert "تمدید دستی" in texts_to(h, REVIEWER)[-1]  # the order list shows what happened

    run(scenario())
