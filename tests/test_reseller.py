"""Resellers: added by an admin, they make, renew, pause and delete subscriptions for their own customers,
paid from their wallet at the plans' reseller prices."""

import asyncio
import sqlite3

from salesbot import texts as T
from salesbot.db import DB, SCHEMA
from salesbot.logic import ServiceStatus, refund_share
from salesbot.utils import DAY_MS, GB

from test_flows import ADMIN, FRIEND, USER, Harness, last_order

SELLER = 30


def run(coro):
    return asyncio.run(coro)


def texts(h, chat):
    return [p.get("text", "") for p in h.tg.sent("sendMessage", chat)]


def resales(h):
    return h.db.conn.execute("SELECT * FROM services WHERE reseller_id IS NOT NULL ORDER BY id").fetchall()


async def setup(h, balance=500_000, price=100_000):
    """A plan with a reseller price, a reseller, and their wallet charged by the admin. Returns the plan id."""
    plan = h.db.add_plan("monthly", 10, 30, 150_000)
    for uid in (ADMIN, SELLER, USER):
        await h.text(uid, "/start")
    await h.text(ADMIN, f"/editplan {plan} عمده {price}")
    await h.text(ADMIN, "/addreseller @user30 shop on Valiasr")
    if balance:
        await h.text(ADMIN, f"/wallet {SELLER} +{balance}")
    return plan


async def sell(h, plan, name="Ali Rezaei", message_id=None):
    await h.press(SELLER, "rs:new")
    await h.press(SELLER, f"rs:np:{plan}")
    await h.text(SELLER, name)
    await h.press(SELLER, f"rs:ok:{plan}", message_id=message_id)


def test_admin_adds_a_reseller_and_sets_prices():
    async def scenario():
        async with Harness() as h:
            plan = await setup(h)
            assert h.db.get_plan(plan)["reseller_price"] == 100_000
            assert h.db.is_reseller(SELLER) and not h.db.is_reseller(USER)
            assert T.reseller_welcome("VPN").split("\n")[0] in texts(h, SELLER)[-2]
            assert T.BTN_RESELLER in str(h.tg.sent("sendMessage", SELLER)[-2]["reply_markup"])
            assert h.tg.sent("setMyCommands")  # the reseller's command menu

            await h.text(ADMIN, "/resellers")
            listing = texts(h, ADMIN)[-1]
            assert "shop on Valiasr" in listing and "۵۰۰٬۰۰۰" in listing

            await h.text(ADMIN, "/plans")
            assert "💼 ۱۰۰٬۰۰۰" in texts(h, ADMIN)[-1]
            await h.text(ADMIN, f"/editplan {plan} عمده 0")  # 0: not sold to resellers
            assert h.db.get_plan(plan)["reseller_price"] is None
            assert h.db.reseller_plans() == []

            await h.text(ADMIN, "/addreseller @nobody")
            assert texts(h, ADMIN)[-1] == T.WALLET_NO_USER

    run(scenario())


def test_reseller_makes_a_subscription_from_the_wallet():
    async def scenario():
        async with Harness(env={"IP_LIMIT": "2"}) as h:
            plan = await setup(h)
            await h.text(SELLER, T.BTN_RESELLER)
            panel = texts(h, SELLER)[-1]
            assert "پنل نمایندگی" in panel and "۵۰۰٬۰۰۰" in panel

            await sell(h, plan, message_id=7777)
            [service] = resales(h)
            assert service["tg_id"] == SELLER and service["reseller_id"] == SELLER
            assert service["customer"] == "Ali Rezaei" and service["plan_id"] == plan
            client = h.panel.clients[service["email"]]
            assert client["comment"] == f"reseller {SELLER}: Ali Rezaei" and client["totalGB"] == 10 * GB
            assert client["expiryTime"] == -30 * DAY_MS and client["limitIp"] == 2
            assert h.db.balance(SELLER) == 400_000
            order = h.db.get_order(last_order(h))
            assert (order["kind"], order["status"], order["pay_method"], order["final_price"]) == ("resell", "approved", "wallet", 100_000)
            ready = texts(h, SELLER)[-1]
            assert "Ali Rezaei" in ready and service["sub_id"] in ready and "۴۰۰٬۰۰۰" in ready
            assert h.tg.sent("sendPhoto", SELLER)  # the QR code

            # a second tap on the same confirmation does not make or charge twice
            await h.press(SELLER, f"rs:ok:{plan}", message_id=7777)
            assert len(resales(h)) == 1 and h.db.balance(SELLER) == 400_000

            # the customer's subscription is not the reseller's own: no /my, no Mini App, no reminders
            await h.text(SELLER, "/my")
            assert texts(h, SELLER)[-1] == T.NO_SERVICES
            assert h.db.user_services(SELLER) == []
            await h.press(SELLER, f"svc:{service['id']}:renew")  # not through the customer's renewal
            assert h.tg.calls[-1][0] == "answerCallbackQuery" and h.tg.calls[-1][1].get("text") == T.NOT_YOURS
            h.panel.clients[service["email"]]["expiryTime"] = 1  # over
            sent = len(h.tg.sent("sendMessage", SELLER))
            await h.bot._send_reminders(h.app)
            assert len(h.tg.sent("sendMessage", SELLER)) == sent

            await h.text(SELLER, "/reseller")
            assert "۱ فروش و تمدید، ۱۰۰٬۰۰۰ تومان" in texts(h, SELLER)[-1]

    run(scenario())


def test_wallet_too_short_and_names_checked():
    async def scenario():
        async with Harness() as h:
            plan = await setup(h, balance=50_000)
            await h.press(SELLER, f"rs:np:{plan}")
            await h.text(SELLER, "x" * 40)
            assert texts(h, SELLER)[-1] == T.RS_BAD_NAME
            await h.text(SELLER, "Sara")
            confirm = h.tg.sent("sendMessage", SELLER)[-1]
            assert "۵۰٬۰۰۰ تومان کمه" in confirm["text"]
            assert f"rs:ok:{plan}" not in h.tg.buttons(confirm) and "rs:topup" in h.tg.buttons(confirm)
            await h.press(SELLER, f"rs:ok:{plan}")  # pressed anyway (an old message)
            assert not resales(h) and h.db.balance(SELLER) == 50_000
            assert "کافی نیست" in texts(h, SELLER)[-1]
            assert h.db.conn.execute("SELECT COUNT(*) FROM orders WHERE kind = 'resell'").fetchone()[0] == 0

            await h.press(SELLER, "rs:x")
            await h.press(SELLER, f"rs:ok:{plan}")  # cancelled: the plan and the name are forgotten
            assert h.tg.calls[-1][1].get("text") == T.RS_EXPIRED

    run(scenario())


def test_panel_failure_gives_the_money_back():
    async def scenario():
        async with Harness() as h:
            plan = await setup(h)
            h.panel.fail = True
            await sell(h, plan)
            assert not resales(h) and h.db.balance(SELLER) == 500_000
            order = h.db.get_order(last_order(h))
            assert order["kind"] == "resell" and order["status"] == "rejected"
            assert "پولی از کیف پولت کم نشد" in texts(h, SELLER)[-1]
            h.panel.fail = False
            await h.press(SELLER, f"rs:ok:{plan}")  # the same confirmation works once the panel is back
            assert len(resales(h)) == 1 and h.db.balance(SELLER) == 400_000

    run(scenario())


def test_list_renew_pause_and_delete():
    async def scenario():
        async with Harness() as h:
            plan = await setup(h)
            big = h.db.add_plan("big", 50, 60, 400_000)
            h.db.update_plan(big, "reseller_price", 250_000)
            for name in ("Ali", "Sara", "Reza"):
                await sell(h, plan, name)
            assert h.db.balance(SELLER) == 200_000
            ali, sara, reza = resales(h)

            await h.press(SELLER, "rs:list:0")
            buttons = h.tg.buttons(h.tg.sent("sendMessage", SELLER)[-1])
            assert buttons == [f"rs:s:{reza['id']}", f"rs:s:{sara['id']}", f"rs:s:{ali['id']}"]
            await h.press(SELLER, "rs:find")
            await h.text(SELLER, "sar")
            assert h.tg.buttons(h.tg.sent("sendMessage", SELLER)[-1]) == [f"rs:s:{sara['id']}"]

            await h.press(SELLER, f"rs:s:{ali['id']}")
            card = h.tg.sent("sendMessage", SELLER)[-1]
            assert "Ali" in card["text"] and f"rs:del:{ali['id']}" in h.tg.buttons(card)

            # renew with the big plan: too expensive for the wallet, then affordable
            await h.press(SELLER, f"rs:rp:{ali['id']}:{big}")
            assert "کمه" in h.tg.sent("editMessageText", SELLER)[-1]["text"]
            await h.text(ADMIN, f"/wallet {SELLER} +100000")
            await h.press(SELLER, f"rs:rok:{ali['id']}:{big}")
            client = h.panel.clients[ali["email"]]
            assert client["totalGB"] == 50 * GB and client["expiryTime"] == -90 * DAY_MS
            assert h.db.balance(SELLER) == 50_000
            assert h.db.get_order(last_order(h))["kind"] == "resell_renew"

            await h.press(SELLER, f"rs:off:{sara['id']}")
            assert h.panel.clients[sara["email"]]["enable"] is False
            assert "غیرفعال شده" in texts(h, SELLER)[-1] and f"rs:on:{sara['id']}" in h.tg.buttons(h.tg.sent("sendMessage", SELLER)[-1])
            await h.press(SELLER, f"rs:on:{sara['id']}")
            assert h.panel.clients[sara["email"]]["enable"] is True

            # delete Reza: 1 GB of 10 used and not started, so 90% of 100,000 comes back
            await h.press(SELLER, f"rs:del:{reza['id']}")
            assert "۹۰٬۰۰۰" in texts(h, SELLER)[-1]
            await h.press(SELLER, f"rs:dok:{reza['id']}", message_id=8888)
            assert reza["email"] not in h.panel.clients and h.panel.deleted == [reza["email"]]
            assert not h.db.get_service(reza["id"])["active"] and h.db.balance(SELLER) == 140_000
            assert h.db.balance_entries(SELLER, 1)[0]["kind"] == "refund"
            await h.press(SELLER, f"rs:dok:{reza['id']}", message_id=8888)
            await h.press(SELLER, f"rs:dok:{reza['id']}")
            assert h.db.balance(SELLER) == 140_000 and h.tg.calls[-1][1].get("text") == T.RS_NOT_FOUND
            assert h.db.reseller_service_count(SELLER) == 2

    run(scenario())


def test_others_cannot_touch_a_resellers_customers():
    async def scenario():
        async with Harness() as h:
            plan = await setup(h)
            await sell(h, plan)
            [service] = resales(h)
            await h.text(FRIEND, "/start")
            await h.text(ADMIN, f"/addreseller {FRIEND}")
            await h.text(ADMIN, f"/wallet {FRIEND} +500000")

            before = h.db.balance(SELLER)
            for data in (f"rs:dok:{service['id']}", f"rs:off:{service['id']}", f"rs:rok:{service['id']}:{plan}"):
                await h.press(FRIEND, data)  # another reseller
                assert h.tg.calls[-1][1].get("text") == T.RS_NOT_FOUND
                await h.press(USER, data)  # not a reseller at all: ignored
                assert h.tg.calls[-1][0] == "answerCallbackQuery" and not h.tg.calls[-1][1].get("text")
            assert service["email"] in h.panel.clients and h.panel.clients[service["email"]]["enable"]
            assert h.db.balance(SELLER) == before and h.db.balance(FRIEND) == 500_000

            await h.text(USER, "/reseller")  # not a reseller: nothing
            assert "پنل نمایندگی" not in texts(h, USER)[-1]

            await h.text(ADMIN, f"/delreseller {SELLER}")
            assert not h.db.is_reseller(SELLER) and texts(h, SELLER)[-1] == T.RS_STOPPED
            await h.press(SELLER, f"rs:off:{service['id']}")
            assert h.panel.clients[service["email"]]["enable"]  # their panel is gone; the subscription works
            await h.text(ADMIN, "/delreseller @user30")
            assert texts(h, ADMIN)[-1] == "این کاربر نماینده نیست."

    run(scenario())


def test_refund_can_be_turned_off():
    async def scenario():
        async with Harness(env={"RESELLER_REFUND": "false"}) as h:
            plan = await setup(h)
            await sell(h, plan)
            [service] = resales(h)
            await h.press(SELLER, f"rs:dok:{service['id']}")
            assert h.db.balance(SELLER) == 400_000 and not h.db.get_service(service["id"])["active"]

    run(scenario())


def test_delete_a_subscription_already_gone_from_the_panel():
    async def scenario():
        async with Harness() as h:
            plan = await setup(h)
            await sell(h, plan)
            [service] = resales(h)
            del h.panel.clients[service["email"]]  # deleted in the panel by hand
            await h.press(SELLER, f"rs:del:{service['id']}")
            assert "مبلغی به کیف پولت برنمی‌گرده" in texts(h, SELLER)[-1]
            await h.press(SELLER, f"rs:dok:{service['id']}")
            assert not h.db.get_service(service["id"])["active"] and h.db.balance(SELLER) == 400_000

    run(scenario())


def status(total=10 * GB, used=0, expiry=-30 * DAY_MS, now=0, enabled=True):
    remaining = max(total - used, 0) if total else None
    active = enabled and not (0 < expiry <= now) and not (total and used >= total)
    return ServiceStatus(total, used, remaining, expiry, enabled, active, None, None)


def test_refund_share():
    now = 1_000 * DAY_MS
    assert refund_share(status(), 30, 100_000, now) == 100_000  # not used, not started
    assert refund_share(status(used=3 * GB), 30, 100_000, now) == 70_000
    assert refund_share(status(expiry=now + 15 * DAY_MS), 30, 100_000, now) == 50_000  # half the time left
    # by time or by traffic, whichever is less
    assert refund_share(status(used=8 * GB, expiry=now + 15 * DAY_MS), 30, 100_000, now) == 20_000
    assert refund_share(status(expiry=now + 90 * DAY_MS), 30, 100_000, now) == 100_000  # never more than paid
    assert refund_share(status(used=1, expiry=now + 29 * DAY_MS), 30, 99_999, now) == 96_000  # down to a thousand
    assert refund_share(status(used=10 * GB), 30, 100_000, now) == 0  # used up
    assert refund_share(status(expiry=now - 1), 30, 100_000, now) == 0  # over
    assert refund_share(status(total=0, expiry=0), 30, 100_000, now) == 100_000  # unlimited
    assert refund_share(status(), 30, 0, now) == 0
    assert refund_share(status(used=5 * GB, enabled=False), 30, 100_000, now) == 50_000  # paused, not over


def test_old_database_gets_the_reseller_columns(tmp_path):
    path = tmp_path / "old.db"
    old_schema = (
        SCHEMA.replace(",\n    reseller_price INTEGER                -- what resellers pay; NULL = not sold to resellers", "")
        .replace(",\n    reseller_id  INTEGER,                      -- made by this reseller for a customer of theirs (tg_id is theirs too)\n    customer     TEXT                          -- the reseller's name for that customer", "")
    )
    assert "reseller_price" not in old_schema and "reseller_id" not in old_schema
    conn = sqlite3.connect(path)
    conn.executescript(old_schema)
    conn.execute("INSERT INTO plans (title, gb, days, price) VALUES ('p', 1, 1, 1)")
    conn.execute("INSERT INTO services (tg_id, email, sub_id, created_at) VALUES (1, 'e', 's', 0)")
    conn.commit()
    conn.close()

    db = DB(str(path))
    assert db.get_plan(1)["reseller_price"] is None and db.reseller_plans() == []
    assert db.get_service(1)["reseller_id"] is None and len(db.user_services(1)) == 1


OTHER_ADMIN = 112


def test_user_asks_to_become_a_reseller_and_an_admin_approves():
    async def scenario():
        async with Harness(env={"ADMIN_IDS": f"{ADMIN},{OTHER_ADMIN}"}) as h:
            for uid in (ADMIN, OTHER_ADMIN, USER):
                await h.text(uid, "/start")
            assert T.BTN_RS_APPLY in str(h.tg.sent("sendMessage", USER)[-1]["reply_markup"])
            assert T.BTN_RS_APPLY not in str(h.tg.sent("sendMessage", ADMIN)[-1]["reply_markup"])  # staff: no

            await h.text(USER, T.BTN_RS_APPLY)
            assert "درخواست نمایندگی" in texts(h, USER)[-1]
            await h.text(USER, "ab")
            assert texts(h, USER)[-1] == T.RS_APPLY_BAD
            await h.text(USER, "Telegram channel @myshop, about 50 customers <b>")
            assert texts(h, USER)[-1] == T.RS_APPLY_SENT
            [request] = h.db.pending_reseller_requests()
            for admin in (ADMIN, OTHER_ADMIN):
                card = h.tg.sent("sendMessage", admin)[-1]
                assert "@myshop" in card["text"] and "&lt;b&gt;" in card["text"]
                assert h.tg.buttons(card) == [f"rsa:ok:{request['id']}", f"rsa:no:{request['id']}"]

            await h.text(USER, T.BTN_RS_APPLY)  # asking again while waiting
            assert texts(h, USER)[-1] == T.RS_APPLY_PENDING
            await h.press(USER, f"rsa:ok:{request['id']}")  # not an admin: ignored
            assert not h.db.is_reseller(USER)

            await h.press(ADMIN, f"rsa:ok:{request['id']}")
            assert h.db.is_reseller(USER)
            assert h.db.get_reseller_request(request["id"])["status"] == "approved"
            assert "تأیید شد" in h.tg.sent("editMessageText", ADMIN)[-1]["text"]
            assert "تأیید شد" in texts(h, OTHER_ADMIN)[-1]
            welcome = h.tg.sent("sendMessage", USER)[-1]
            assert "نماینده‌ی فروش" in welcome["text"] and T.BTN_RESELLER in str(welcome["reply_markup"])
            assert T.BTN_RS_APPLY not in str(welcome["reply_markup"])
            await h.press(OTHER_ADMIN, f"rsa:no:{request['id']}")  # too late: decided already
            assert h.tg.calls[-1][1].get("text") == T.RS_APPLY_DONE and h.db.is_reseller(USER)

            await h.text(USER, T.BTN_RS_APPLY)  # a reseller already: the panel
            assert "پنل نمایندگی" in texts(h, USER)[-1]

    run(scenario())


def test_rejected_request_and_waiting_to_ask_again():
    async def scenario():
        async with Harness() as h:
            for uid in (ADMIN, USER):
                await h.text(uid, "/start")
            await h.text(USER, T.BTN_RS_APPLY)
            await h.text(USER, "I have friends who want it")
            [request] = h.db.pending_reseller_requests()
            await h.text(ADMIN, "/requests")
            assert h.tg.buttons(h.tg.sent("sendMessage", ADMIN)[-1]) == [f"rsa:ok:{request['id']}", f"rsa:no:{request['id']}"]
            await h.press(ADMIN, f"rsa:no:{request['id']}")
            assert not h.db.is_reseller(USER) and texts(h, USER)[-1] == T.RS_APPLY_REJECTED
            await h.text(ADMIN, "/requests")
            assert texts(h, ADMIN)[-1] == "درخواست نمایندگی در انتظاری نیست. ✅"

            await h.text(USER, T.BTN_RS_APPLY)
            assert texts(h, USER)[-1] == T.rs_apply_wait(7)
            h.db.conn.execute("UPDATE reseller_requests SET decided_at = decided_at - 8 * 86400")
            await h.text(USER, T.BTN_RS_APPLY)
            assert texts(h, USER)[-1].startswith("🤝")

    run(scenario())


def test_requests_can_be_turned_off():
    async def scenario():
        async with Harness(env={"RESELLER_SIGNUP": "false"}) as h:
            await h.text(USER, "/start")
            assert T.BTN_RS_APPLY not in str(h.tg.sent("sendMessage", USER)[-1]["reply_markup"])
            await h.text(USER, T.BTN_RS_APPLY)  # an old keyboard
            assert texts(h, USER)[-1] == T.RS_APPLY_OFF

    run(scenario())
