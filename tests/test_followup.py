"""Follow-ups: the first-purchase discount when a free trial ends, and the reminder of an unfinished order."""

import asyncio
import json
import time

import pytest

from salesbot import texts as T
from salesbot.config import ConfigError, load_config
from salesbot.logic import ServiceStatus, trial_followup_reason
from salesbot.utils import DAY_MS, GB

from test_flows import ADMIN, FRIEND, USER, Harness, last_order

HOUR_MS = 3_600_000


def run(coro):
    return asyncio.run(coro)


def texts(h, chat):
    return [p["text"] for p in h.tg.sent("sendMessage", chat)]


def labels(params):
    markup = params.get("reply_markup")
    markup = json.loads(markup) if isinstance(markup, str) else (markup or {})
    return [b.get("text") for row in markup.get("inline_keyboard", []) for b in row]


def welcome_codes(h):
    return h.db.conn.execute("SELECT * FROM discount_codes WHERE code LIKE 'W%'").fetchall()


def status(used=0, total=GB, expiry_in=24 * HOUR_MS, now=10**12, enabled=True):
    expiry = now + expiry_in
    over = expiry <= now or used >= total
    return ServiceStatus(
        total=total, used=used, remaining=max(total - used, 0), expiry=expiry, enabled=enabled,
        active=enabled and not over, days_left=1, delayed_days=None,
    )  # fmt: skip


def use(h, user, used_gb, hours_left=20.0):
    """Make the fake panel report this much of the user's trial used, with this long to go."""

    async def traffic(email):
        client = h.panel.clients[email]
        if email.endswith(f"{user}_trial"):
            return {
                "up": int(used_gb * GB), "down": 0, "total": client["totalGB"],
                "expiryTime": int(time.time() * 1000 + hours_left * HOUR_MS), "enable": True,
            }  # fmt: skip
        return {"up": GB // 2, "down": 0, "total": client["totalGB"], "expiryTime": client["expiryTime"], "enable": True}

    h.panel.traffic = traffic


def test_when_a_trial_is_followed_up():
    now = 10**12
    assert trial_followup_reason(status(used=GB // 2), now) is None
    assert trial_followup_reason(status(used=int(0.79 * GB)), now) is None
    assert trial_followup_reason(status(used=int(0.81 * GB)), now) == "ending"  # a fifth of the traffic is left
    assert trial_followup_reason(status(used=GB // 2, expiry_in=4 * HOUR_MS), now) is None
    assert trial_followup_reason(status(used=GB // 2, expiry_in=3 * HOUR_MS), now) == "ending"
    assert trial_followup_reason(status(used=GB), now) == "ended"
    assert trial_followup_reason(status(used=GB // 2, expiry_in=-HOUR_MS), now) == "ended"
    assert trial_followup_reason(status(used=0, enabled=False), now) == "ended"


def test_trial_offer_command():
    async def scenario():
        async with Harness() as h:
            await h.text(ADMIN, "/start")
            await h.text(ADMIN, "/trialoffer")
            assert "خاموشه" in texts(h, ADMIN)[-1] and "/trialoffer 20 24" in texts(h, ADMIN)[-1]
            assert h.bot.shop.trial_offer() == (0, 24)
            for wrong in ("/trialoffer abc", "/trialoffer 95", "/trialoffer 20 0", "/trialoffer 20 24 7", "/trialoffer 20 9999"):
                await h.text(ADMIN, wrong)
                assert texts(h, ADMIN)[-1] == T.TRIAL_OFFER_USAGE
            await h.text(ADMIN, "/trialoffer ۲۰")
            assert h.bot.shop.trial_offer() == (20, 24) and "۲۰٪ تخفیف اولین خرید، با ۲۴ ساعت مهلت" in texts(h, ADMIN)[-1]
            await h.text(ADMIN, "/trialoffer 15 48")
            assert h.bot.shop.trial_offer() == (15, 48)
            await h.text(ADMIN, "/trialoffer 30")  # the hours stay
            assert h.bot.shop.trial_offer() == (30, 48)
            calls = len(h.tg.calls)
            await h.text(USER, "/trialoffer 50")  # admins only
            assert len(h.tg.calls) == calls and h.bot.shop.trial_offer() == (30, 48)
            await h.text(ADMIN, "/trialoffer 0")
            assert h.bot.shop.trial_offer()[0] == 0 and "خاموشه" in texts(h, ADMIN)[-1]

    run(scenario())


def test_ending_trial_gets_a_first_purchase_discount():
    async def scenario():
        async with Harness() as h:
            plan = h.db.add_plan("یک‌ماهه ۲۰ گیگ", 20, 30, 90000)
            h.db.add_plan("یک‌ماهه ۵۰ گیگ", 50, 30, 180000)
            for user in (USER, ADMIN):
                await h.text(user, "/start")
            await h.text(USER, "/trial")
            before = len(texts(h, USER))

            use(h, USER, 0.9)
            await h.bot._follow_up_trials(h.app.bot)  # off until an admin sets a discount
            assert len(texts(h, USER)) == before and not welcome_codes(h)

            await h.text(ADMIN, "/trialoffer 20 24")
            use(h, USER, 0.5)
            await h.bot._follow_up_trials(h.app.bot)  # half of it left: not yet
            assert len(texts(h, USER)) == before

            use(h, USER, 0.9)
            await h.bot._follow_up_trials(h.app.bot)
            offer = h.tg.sent("sendMessage", USER)[-1]
            assert "داره تموم می‌شه" in offer["text"] and "۲۰٪ تخفیف" in offer["text"]
            assert labels(offer) == ["🏷 یک‌ماهه ۲۰ گیگ | ۷۲٬۰۰۰ تومان", "🏷 یک‌ماهه ۵۰ گیگ | ۱۴۴٬۰۰۰ تومان"]
            assert h.tg.buttons(offer) == [f"buy:{plan}", f"buy:{plan + 1}"]
            codes = welcome_codes(h)
            assert len(codes) == 1 and (codes[0]["owner_id"], codes[0]["percent"], codes[0]["max_uses"]) == (USER, 20, 1)
            assert 23 * 3600 < codes[0]["expires_at"] - time.time() <= 24 * 3600

            await h.bot._follow_up_trials(h.app.bot)  # once per trial
            assert len(texts(h, USER)) == before + 1

            # a plan chosen before the offer came: the reminder of that order has the discount too
            h.db.conn.execute("DELETE FROM discount_codes")
            await h.press(USER, f"buy:{plan + 1}")
            earlier = last_order(h)
            assert h.db.get_order(earlier)["final_price"] == 180000
            h.db.conn.execute("UPDATE orders SET created_at = created_at - 3900 WHERE id = ?", (earlier,))
            h.db.conn.execute("UPDATE services SET reminded_at = 0")
            await h.bot._follow_up_trials(h.app.bot)
            codes = welcome_codes(h)
            await h.bot._remind_orders(h.app.bot)
            assert "سفارشت نیمه‌کاره مونده" in texts(h, USER)[-1] and "۱۴۴٬۰۰۰" in texts(h, USER)[-1]
            assert h.db.get_order(earlier)["discount_code"] == codes[0]["code"]
            await h.press(USER, f"cancel:{earlier}")
            before = len(texts(h, USER)) - 1

            # the discount is on the first order by itself, and is used up when the order is delivered
            await h.press(USER, f"buy:{plan}")
            order = h.db.get_order(last_order(h))
            assert (order["price"], order["final_price"], order["discount_code"]) == (90000, 72000, codes[0]["code"])
            assert "۷۲٬۰۰۰" in texts(h, USER)[-1]
            await h.press(USER, f"pay:{order['id']}")
            await h.photo(USER)
            await h.press(ADMIN, f"ok:{order['id']}")
            assert welcome_codes(h)[0]["used"] == 1 and h.db.welcome_code(USER) is None
            await h.press(USER, f"buy:{plan}")
            assert h.db.get_order(last_order(h))["final_price"] == 90000  # the next order is at the full price
            await h.text(ADMIN, "/trialoffer")
            assert "برای ۱ نفر فرستاده شده و ۱ نفر باهاش خریدن" in texts(h, ADMIN)[-1]
            await h.text(ADMIN, "/trialoffer ²")
            assert texts(h, ADMIN)[-1] == T.TRIAL_OFFER_USAGE

    run(scenario())


def test_who_gets_no_offer():
    async def scenario():
        async with Harness() as h:
            plan = h.db.add_plan("p", 20, 30, 90000)
            for user in (USER, FRIEND, ADMIN):
                await h.text(user, "/start")
            await h.text(ADMIN, "/trialoffer 20")

            # never connected: help with connecting instead of a discount
            await h.text(USER, "/trial")
            use(h, USER, 0, hours_left=2)
            await h.bot._follow_up_trials(h.app.bot)
            assert "هنوز با اکانت تستت وصل نشدی" in texts(h, USER)[-1] and "/help" in texts(h, USER)[-1]
            assert not welcome_codes(h) and not labels(h.tg.sent("sendMessage", USER)[-1])
            h.db.conn.execute("UPDATE services SET reminded_at = 0")
            use(h, USER, 0, hours_left=-1)
            await h.bot._follow_up_trials(h.app.bot)
            assert "مهلت اکانت تستت تموم شد" in texts(h, USER)[-1]

            # the trial is over and nothing was bought: the offer says so
            h.db.conn.execute("UPDATE services SET reminded_at = 0")
            use(h, USER, 1.0)
            await h.bot._follow_up_trials(h.app.bot)
            assert "اکانت تستت تموم شد" in texts(h, USER)[-1] and len(welcome_codes(h)) == 1

            # paying right now (the card number was shown): no offer until that is settled
            await h.text(FRIEND, "/trial")
            use(h, FRIEND, 0.95)
            await h.press(FRIEND, f"buy:{plan}")
            await h.press(FRIEND, f"pay:{last_order(h)}")
            count = len(texts(h, FRIEND))
            await h.bot._follow_up_trials(h.app.bot)
            assert len(texts(h, FRIEND)) == count and len(welcome_codes(h)) == 1
            await h.photo(FRIEND)  # the receipt is with the staff: a customer now, no offer at all
            count = len(texts(h, FRIEND))
            await h.bot._follow_up_trials(h.app.bot)
            assert len(texts(h, FRIEND)) == count and len(welcome_codes(h)) == 1
            assert h.db.conn.execute("SELECT reminded_at FROM services WHERE tg_id = ?", (FRIEND,)).fetchone()[0] > 0

            # an old trial is left alone
            h.db.conn.execute("UPDATE services SET reminded_at = 0, created_at = created_at - 15 * 86400 WHERE tg_id = ?", (USER,))
            count = len(texts(h, USER))
            await h.bot._follow_up_trials(h.app.bot)
            assert len(texts(h, USER)) == count

    run(scenario())


def test_unfinished_orders_are_reminded_once():
    async def scenario():
        async with Harness() as h:
            plan = h.db.add_plan("یک‌ماهه ۲۰ گیگ", 20, 30, 90000)
            for user in (USER, FRIEND):
                await h.text(user, "/start")

            def age(order_id, minutes):
                h.db.conn.execute("UPDATE orders SET created_at = ? WHERE id = ?", (int(time.time()) - minutes * 60, order_id))

            # a plan chosen and nothing after: the summary again, with its buttons
            await h.press(USER, f"buy:{plan}")
            first = last_order(h)
            await h.press(USER, f"buy:{plan}")
            draft = last_order(h)
            count = len(texts(h, USER))
            await h.bot._remind_orders(h.app.bot)  # too fresh
            assert len(texts(h, USER)) == count
            age(first, 90)
            age(draft, 61)
            await h.bot._remind_orders(h.app.bot)
            reminder = h.tg.sent("sendMessage", USER)[-1]
            assert len(texts(h, USER)) == count + 1  # only of the later of the two
            assert "سفارشت نیمه‌کاره مونده" in reminder["text"] and f"#{T.fa(draft)}" in reminder["text"]
            assert f"pay:{draft}" in h.tg.buttons(reminder) and f"cancel:{draft}" in h.tg.buttons(reminder)
            await h.bot._remind_orders(h.app.bot)
            assert len(texts(h, USER)) == count + 1  # once

            # another order left the same day: no second reminder; a day later there is one again
            await h.press(USER, f"buy:{plan}")
            age(last_order(h), 65)
            count = len(texts(h, USER))
            await h.bot._remind_orders(h.app.bot)
            assert len(texts(h, USER)) == count
            h.db.conn.execute("UPDATE orders SET reminded_at = reminded_at - 25 * 3600 WHERE reminded_at > 0")
            await h.press(USER, f"buy:{plan}")
            age(last_order(h), 65)
            count = len(texts(h, USER))
            await h.bot._remind_orders(h.app.bot)
            assert len(texts(h, USER)) == count + 1

            # the card number shown and no receipt
            await h.press(FRIEND, f"buy:{plan}")
            waiting = last_order(h)
            await h.press(FRIEND, f"pay:{waiting}")
            age(waiting, 75)
            await h.bot._remind_orders(h.app.bot)
            reminder = h.tg.sent("sendMessage", FRIEND)[-1]
            assert "هنوز منتظر رسیده" in reminder["text"] and "۹۰٬۰۰۰" in reminder["text"]
            assert h.tg.buttons(reminder) == [f"pay:{waiting}", f"cancel:{waiting}"]
            await h.press(FRIEND, f"pay:{waiting}")  # the button shows the card number again
            assert "6037-1111-2222-3333" in texts(h, FRIEND)[-1]

            # not reminded: an old order, a cancelled one, one whose receipt came, one paid in USDT
            for minutes, change in ((13 * 60, None), (70, "cancelled"), (70, "pending"), (70, "usdt")):
                await h.press(FRIEND, f"buy:{plan}")
                order_id = last_order(h)
                age(order_id, minutes)
                if change == "usdt":
                    h.db.conn.execute("UPDATE orders SET status = 'awaiting_receipt', pay_method = 'usdt' WHERE id = ?", (order_id,))
                elif change:
                    h.db.conn.execute("UPDATE orders SET status = ? WHERE id = ?", (change, order_id))
                count = len(texts(h, FRIEND))
                await h.bot._remind_orders(h.app.bot)
                assert len(texts(h, FRIEND)) == count, change

        async with Harness(env={"ORDER_REMINDER_MINUTES": "0"}) as h:  # off
            plan = h.db.add_plan("p", 20, 30, 90000)
            await h.text(USER, "/start")
            await h.press(USER, f"buy:{plan}")
            h.db.conn.execute("UPDATE orders SET created_at = created_at - 7200")
            count = len(texts(h, USER))
            await h.bot._remind_orders(h.app.bot)
            assert len(texts(h, USER)) == count

    run(scenario())


def test_order_reminder_setting():
    env = {"BOT_TOKEN": "1:a", "ADMIN_IDS": "1", "PANEL_URL": "https://x/", "PANEL_TOKEN": "t", "SUB_URL_PREFIX": "https://s/", "CARD_NUMBER": "1"}
    assert load_config(env).order_reminder_minutes == 60
    assert load_config({**env, "ORDER_REMINDER_MINUTES": "0"}).order_reminder_minutes == 0
    assert load_config({**env, "ORDER_REMINDER_MINUTES": "30"}).order_reminder_minutes == 30
    for bad in ("5", "1000", "soon"):
        with pytest.raises(ConfigError):
            load_config({**env, "ORDER_REMINDER_MINUTES": bad})


def test_old_databases_get_the_new_column(tmp_path):
    import sqlite3

    from salesbot.db import DB

    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    old.execute(
        "CREATE TABLE orders (id INTEGER PRIMARY KEY AUTOINCREMENT, tg_id INTEGER NOT NULL, plan_id INTEGER NOT NULL,"
        " kind TEXT NOT NULL, service_id INTEGER, price INTEGER NOT NULL, final_price INTEGER NOT NULL, discount_code TEXT,"
        " status TEXT NOT NULL, receipt_file_id TEXT, receipt_kind TEXT, created_at INTEGER NOT NULL, decided_at INTEGER,"
        " decided_by INTEGER)"
    )
    old.execute("INSERT INTO orders (tg_id, plan_id, kind, price, final_price, status, created_at) VALUES (1, 1, 'new', 5, 5, 'draft', ?)", (int(time.time()) - 4000,))
    old.commit()
    old.close()
    db = DB(str(path))
    assert [o["id"] for o in db.orders_to_remind(0, int(time.time()))] == [1]
    db.set_order_reminded(1, sent=True)
    assert db.orders_to_remind(0, int(time.time())) == []
