"""The wallet: topping it up by card or USDT, paying orders from it, refunds, the staff's tools and the reports."""

import asyncio
import json
import sqlite3

import pytest

from salesbot import texts as T
from salesbot.config import ConfigError, load_config
from salesbot.db import DB

from test_flows import ADMIN, FRIEND, USER, Harness, last_order
from test_usdt import WALLET as USDT_ADDRESS
from test_usdt import UsdtHarness

OTHER_ADMIN = 112
REVIEWER = 222
STAFF = {"ADMIN_IDS": f"{ADMIN},{OTHER_ADMIN}", "REVIEWER_IDS": str(REVIEWER)}


def run(coro):
    return asyncio.run(coro)


def texts(h, chat):
    return [p["text"] for p in h.tg.sent("sendMessage", chat)]


def last(h, chat):
    return h.tg.sent("sendMessage", chat)[-1]


def labels(params):
    markup = params.get("reply_markup")
    markup = json.loads(markup) if isinstance(markup, str) else (markup or {})
    rows = markup.get("inline_keyboard") or markup.get("keyboard") or []
    return [b.get("text") for row in rows for b in row]


def log(h, user):
    return [(e["amount"], e["kind"], e["order_id"], e["balance"]) for e in reversed(h.db.balance_entries(user, 50))]


async def top_up(h, user, amount, staff=ADMIN):
    """A top-up by card, approved by the staff. Returns its order id."""
    await h.press(user, f"topup:{amount}")
    order_id = last_order(h)
    await h.press(user, f"pay:{order_id}")
    await h.photo(user)
    await h.press(staff, f"ok:{order_id}")
    return order_id


def test_wallet_settings():
    env = {"BOT_TOKEN": "1:a", "ADMIN_IDS": "1", "PANEL_URL": "https://x/", "PANEL_TOKEN": "t", "SUB_URL_PREFIX": "https://s/", "CARD_NUMBER": "1"}
    cfg = load_config(env)
    assert cfg.wallet_enabled and cfg.wallet_topups == (100_000, 200_000, 500_000, 1_000_000)
    cfg = load_config({**env, "WALLET_ENABLED": "false", "WALLET_TOPUPS": "300000, 1500000"})
    assert not cfg.wallet_enabled and cfg.wallet_topups == (300_000, 1_500_000)
    for bad in ("5", "100000,abc", "1,2,3,4,5,6,7".replace("1", "100000"), "999999999999"):
        with pytest.raises(ConfigError):
            load_config({**env, "WALLET_TOPUPS": bad})


def test_wallet_page_and_a_top_up_by_card():
    async def scenario():
        async with Harness(env=STAFF) as h:
            for user in (USER, ADMIN, REVIEWER):
                await h.text(user, "/start")
            assert T.BTN_WALLET in labels(last(h, USER))  # on the keyboard
            await h.text(USER, T.BTN_WALLET)
            page = last(h, USER)
            assert "موجودی: <b>۰ تومان</b>" in page["text"] and "آخرین تراکنش‌ها" not in page["text"]
            assert h.tg.buttons(page) == ["topup:100000", "topup:200000", "topup:500000", "topup:1000000", "topup:custom"]
            assert labels(page)[1] == "۲۰۰٬۰۰۰ تومان"

            await h.press(USER, "topup:200000")
            order_id = last_order(h)
            order = h.db.get_order(order_id)
            assert (order["kind"], order["plan_id"], order["price"], order["final_price"], order["status"]) == ("topup", 0, 200000, 200000, "draft")
            summary = last(h, USER)
            assert "شارژ کیف پول" in summary["text"] and "۲۰۰٬۰۰۰ تومان" in summary["text"]
            assert h.tg.buttons(summary) == [f"pay:{order_id}", f"cancel:{order_id}"]  # no code, no wallet, no USDT here

            await h.press(USER, f"disc:{order_id}")  # a discount code is for subscriptions
            assert h.tg.sent("answerCallbackQuery")[-1].get("text") == T.ORDER_NOT_EDITABLE
            await h.press(USER, f"wpay:{order_id}")  # and a top-up is not paid from the wallet
            assert h.tg.sent("answerCallbackQuery")[-1].get("text") == T.ORDER_NOT_EDITABLE

            await h.press(USER, f"pay:{order_id}")
            assert "6037-1111-2222-3333" in last(h, USER)["text"] and "۲۰۰٬۰۰۰" in last(h, USER)["text"]
            await h.photo(USER)
            assert last(h, USER)["text"] == T.RECEIPT_RECEIVED_TOPUP
            receipt = h.tg.sent("sendPhoto", REVIEWER)[-1]
            assert "شارژ کیف پول" in receipt["caption"] and "به کیف پول مشتری اضافه می‌شه" in receipt["caption"]
            assert h.db.balance(USER) == 0  # nothing until the staff approve

            await h.press(REVIEWER, f"ok:{order_id}")
            assert h.db.balance(USER) == 200000 and h.db.get_order(order_id)["status"] == "approved"
            done = last(h, USER)
            assert "۲۰۰٬۰۰۰ تومان</b> شارژ شد" in done["text"] and "موجودی: <b>۲۰۰٬۰۰۰ تومان</b>" in done["text"]
            assert h.tg.buttons(done) == ["plans"]
            assert log(h, USER) == [(200000, "topup", order_id, 200000)]
            assert not h.panel.clients  # no subscription was made
            await h.press(ADMIN, f"ok:{order_id}")  # a second approval does nothing
            assert h.tg.sent("answerCallbackQuery")[-1].get("text") == T.ALREADY_HANDLED and h.db.balance(USER) == 200000

            h.db.add_plan("p", 20, 30, 90000)
            await h.press(USER, "plans")  # the button under "topped up" opens the plans
            assert last(h, USER)["text"] == T.CHOOSE_PLAN
            await h.text(USER, "/wallet")
            assert "موجودی: <b>۲۰۰٬۰۰۰ تومان</b>" in last(h, USER)["text"] and "➕ ۲۰۰٬۰۰۰ تومان | شارژ" in last(h, USER)["text"]

            # a rejected receipt adds nothing
            await h.press(USER, "topup:500000")
            rejected = last_order(h)
            await h.press(USER, f"pay:{rejected}")
            await h.photo(USER)
            await h.press(ADMIN, f"no:{rejected}")
            assert h.db.balance(USER) == 200000 and "تأیید نشد" in last(h, USER)["text"]

    run(scenario())


def test_another_amount():
    async def scenario():
        async with Harness() as h:
            await h.text(USER, "/start")
            await h.text(USER, "/wallet")
            await h.press(USER, "topup:custom")
            assert last(h, USER)["text"] == T.ASK_TOPUP
            orders = h.db.conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
            for wrong in ("زیاد", "5000", "۹۹۹۹۹۹۹۹۹۹۹۹", "-250000"):
                await h.text(USER, wrong)
                assert last(h, USER)["text"] == T.TOPUP_LIMITS
            assert h.db.conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == orders
            await h.text(USER, "۲۵۰٬۰۰۰ تومان")  # still waiting for the amount
            order = h.db.get_order(last_order(h))
            assert (order["kind"], order["final_price"]) == ("topup", 250000) and "۲۵۰٬۰۰۰" in last(h, USER)["text"]
            await h.text(USER, "300000")  # the amount was taken: this is just a message now
            assert last(h, USER)["text"] == T.UNKNOWN

            await h.press(USER, "topup:5")  # a made-up button
            assert last(h, USER)["text"] == T.TOPUP_LIMITS
            await h.press(USER, "topup:abc")
            assert h.tg.sent("answerCallbackQuery")[-1].get("text") == T.INVALID
            await h.press(USER, "topup:custom")
            await h.text(USER, "/cancel")
            await h.text(USER, "400000")
            assert last(h, USER)["text"] == T.UNKNOWN

    run(scenario())


def test_paying_an_order_from_the_wallet():
    async def scenario():
        async with Harness(env=STAFF) as h:
            small = h.db.add_plan("کوچیک", 20, 30, 90000)
            big = h.db.add_plan("بزرگ", 100, 30, 300000)
            for user in (USER, FRIEND, ADMIN, OTHER_ADMIN, REVIEWER):
                await h.text(user, "/start")

            await h.press(USER, f"buy:{small}")  # an empty wallet is not mentioned
            assert "کیف پول" not in last(h, USER)["text"] and f"wpay:{last_order(h)}" not in h.tg.buttons(last(h, USER))
            await top_up(h, USER, 200000)

            await h.press(USER, f"buy:{big}")  # not enough for this one
            short = last_order(h)
            assert "موجودی کیف پولت: ۲۰۰٬۰۰۰ تومان (برای این سفارش کافی نیست)" in last(h, USER)["text"]
            assert f"wpay:{short}" not in h.tg.buttons(last(h, USER))
            await h.press(USER, f"wpay:{short}")  # a made-up button
            assert h.tg.sent("answerCallbackQuery")[-1].get("text") == T.WALLET_SHORT
            assert h.db.balance(USER) == 200000 and h.db.get_order(short)["status"] == "draft"

            await h.press(USER, f"buy:{small}")
            order_id = last_order(h)
            summary = last(h, USER)
            assert "موجودی کیف پولت: ۲۰۰٬۰۰۰ تومان" in summary["text"] and "کافی نیست" not in summary["text"]
            assert f"wpay:{order_id}" in h.tg.buttons(summary) and f"pay:{order_id}" in h.tg.buttons(summary)
            await h.press(FRIEND, f"wpay:{order_id}")  # somebody else's order
            assert h.tg.sent("answerCallbackQuery")[-1].get("text") == T.ORDER_NOT_EDITABLE and h.db.balance(USER) == 200000

            admin_messages = len(texts(h, OTHER_ADMIN))
            await h.press(USER, f"wpay:{order_id}")
            order = h.db.get_order(order_id)
            assert (order["status"], order["pay_method"], order["decided_by"]) == ("approved", "wallet", None)
            assert h.db.balance(USER) == 110000 and f"tg{USER}_{order_id}" in h.panel.clients
            assert "sub.example.com" in last(h, USER)["text"]  # the subscription came at once
            sale = texts(h, OTHER_ADMIN)[admin_messages:]
            assert len(sale) == 1 and "از کیف پول پرداخت شد" in sale[0] and "۹۰٬۰۰۰" in sale[0]
            assert not h.tg.sent("sendPhoto", REVIEWER)[1:]  # nothing for the staff to approve
            await h.press(USER, f"wpay:{order_id}")  # pressed again: paid once
            assert h.tg.sent("answerCallbackQuery")[-1].get("text") == T.ORDER_NOT_EDITABLE and h.db.balance(USER) == 110000

            # a renewal with a discount code: the wallet pays the reduced price
            service = h.db.user_services(USER)[0]
            h.db.add_code("OFF50", 50)
            await h.press(USER, f"renew:{service['id']}:{small}")
            renewal = last_order(h)
            await h.press(USER, f"disc:{renewal}")
            await h.text(USER, "off50")
            assert f"wpay:{renewal}" in h.tg.buttons(last(h, USER))
            await h.press(USER, f"wpay:{renewal}")
            assert h.db.balance(USER) == 65000 and h.db.get_order(renewal)["status"] == "approved"
            assert h.db.get_code("OFF50")["used"] == 1
            assert log(h, USER)[1:] == [(-90000, "payment", order_id, 110000), (-45000, "payment", renewal, 65000)]
            await h.text(USER, T.BTN_WALLET)
            assert f"➖ ۴۵٬۰۰۰ تومان | سفارش #{T.fa(renewal)}" in last(h, USER)["text"]

    run(scenario())


def test_failed_delivery_keeps_the_money_until_the_staff_decide():
    async def scenario():
        async with Harness(env=STAFF) as h:
            plan = h.db.add_plan("p", 20, 30, 90000)
            for user in (USER, ADMIN, REVIEWER):
                await h.text(user, "/start")
            await top_up(h, USER, 100000)

            # the panel is down: the money is taken, the order waits for the staff, and rejecting it pays back
            h.panel.fail = True
            await h.press(USER, f"buy:{plan}")
            order_id = last_order(h)
            await h.press(USER, f"wpay:{order_id}")
            assert last(h, USER)["text"] == T.DELIVERY_FAILED_USER
            assert h.db.balance(USER) == 10000 and h.db.get_order(order_id)["status"] == "pending"
            notice = last(h, REVIEWER)
            assert "از کیف پول پرداخت شده" in notice["text"] and "panel down" in notice["text"]
            assert h.tg.buttons(notice) == [f"ok:{order_id}", f"no:{order_id}"]
            await h.press(REVIEWER, f"no:{order_id}")
            assert h.db.balance(USER) == 100000 and h.db.get_order(order_id)["status"] == "rejected"
            assert "۹۰٬۰۰۰ تومان</b> به کیف پولت برگشت" in last(h, USER)["text"]
            assert log(h, USER)[1:] == [(-90000, "payment", order_id, 10000), (90000, "refund", order_id, 100000)]
            assert h.db.refund_to_balance(order_id, ADMIN) is None and h.db.balance(USER) == 100000  # once

            # or the staff approve it once the panel works again: delivered, nothing paid back
            await h.press(USER, f"buy:{plan}")
            order_id = last_order(h)
            await h.press(USER, f"wpay:{order_id}")
            assert h.db.balance(USER) == 10000 and h.db.get_order(order_id)["status"] == "pending"
            h.panel.fail = False
            await h.press(ADMIN, f"ok:{order_id}")
            assert h.db.get_order(order_id)["status"] == "approved" and f"tg{USER}_{order_id}" in h.panel.clients
            assert h.db.balance(USER) == 10000 and h.db.refund_to_balance(order_id, ADMIN) is None

            # rejecting a card receipt pays nothing into the wallet
            await h.press(USER, f"buy:{plan}")
            order_id = last_order(h)
            await h.press(USER, f"pay:{order_id}")
            await h.photo(USER)
            await h.press(ADMIN, f"no:{order_id}")
            assert h.db.balance(USER) == 10000 and "تأیید نشد" in last(h, USER)["text"]

    run(scenario())


def test_staff_look_at_and_change_wallets():
    async def scenario():
        async with Harness(env=STAFF) as h:
            for user in (USER, ADMIN, OTHER_ADMIN, REVIEWER):
                await h.text(user, "/start")
            await h.text(ADMIN, f"/wallet {USER}")
            assert "موجودی: <b>۰ تومان</b>" in last(h, ADMIN)["text"] and f"user{USER}" in last(h, ADMIN)["text"]
            await h.text(ADMIN, "/wallet @nobody +5000")
            assert last(h, ADMIN)["text"] == T.WALLET_NO_USER
            for wrong in (f"/wallet {USER} 50000", f"/wallet {USER} +0", f"/wallet {USER} +abc", f"/wallet {USER} +9999999999"):
                await h.text(ADMIN, wrong)
                assert last(h, ADMIN)["text"] == T.WALLET_STAFF_USAGE, wrong
            assert h.db.balance(USER) == 0

            await h.text(ADMIN, f"/wallet @user{USER} +۵۰٬۰۰۰ هدیه‌ی یلدا")
            assert h.db.balance(USER) == 50000 and "۵۰٬۰۰۰ تومان شارژ شد" in last(h, ADMIN)["text"]
            assert "از طرف پشتیبانی ۵۰٬۰۰۰ تومان شارژ شد" in last(h, USER)["text"] and "هدیه‌ی یلدا" in last(h, USER)["text"]
            audit = last(h, OTHER_ADMIN)["text"]
            assert "تغییر دستی کیف پول" in audit and "۵۰٬۰۰۰ تومان شارژ شد" in audit and "هدیه‌ی یلدا" in audit
            entry = h.db.balance_entries(USER)[0]
            assert (entry["amount"], entry["kind"], entry["staff_id"], entry["note"]) == (50000, "staff", ADMIN, "هدیه‌ی یلدا")

            await h.text(ADMIN, f"/wallet {USER} -60000")  # more than there is
            assert last(h, ADMIN)["text"] == T.WALLET_STAFF_SHORT and h.db.balance(USER) == 50000
            await h.text(ADMIN, f"/wallet {USER} -20000 برگشت پول")
            assert h.db.balance(USER) == 30000 and "۲۰٬۰۰۰ تومان کم شد" in last(h, USER)["text"]

            await h.text(REVIEWER, f"/wallet {USER} +999999")  # not an admin: it is just their own wallet
            assert h.db.balance(USER) == 30000 and "موجودی: <b>۰ تومان</b>" in last(h, REVIEWER)["text"]
            await h.text(REVIEWER, f"/user {USER}")
            assert "👛 کیف پول: ۳۰٬۰۰۰ تومان" in last(h, REVIEWER)["text"]

    run(scenario())


def test_top_up_with_usdt():
    async def scenario():
        async with UsdtHarness() as h:
            for user in (USER, ADMIN):
                await h.text(user, "/start")
            await h.text(ADMIN, "/usdtrate 100000")
            await h.press(USER, "topup:500000")
            order_id = last_order(h)
            assert h.tg.buttons(last(h, USER)) == [f"pay:{order_id}", f"usdt:{order_id}", f"cancel:{order_id}"]
            await h.press(USER, f"usdt:{order_id}")
            text = last(h, USER)["text"]
            assert "<code>5.00</code> USDT" in text and USDT_ADDRESS in text and "کیف پولت توی ربات خودکار شارژ می‌شه" in text

            h.pay(5_000_000, "tx1")
            await h.bot._check_usdt(h.app.bot)
            assert h.db.balance(USER) == 500000 and h.db.get_order(order_id)["status"] == "approved"
            assert "۵۰۰٬۰۰۰ تومان</b> شارژ شد" in last(h, USER)["text"]
            assert "خودکار کیف پول شارژ شد" in last(h, ADMIN)["text"]
            await h.bot._check_usdt(h.app.bot)  # the same payment is not counted twice
            assert h.db.balance(USER) == 500000

            await h.press(USER, "topup:200000")
            late = last_order(h)
            await h.press(USER, f"usdt:{late}")
            h.quoted_ago(late, 70)
            await h.bot._check_usdt(h.app.bot)
            assert h.db.get_order(late)["status"] == "expired" and "از «👛 کیف پول» شروع کن" in last(h, USER)["text"]

    run(scenario())


def test_reports_count_money_once_and_rewards_wait_for_a_purchase():
    async def scenario():
        async with Harness(env={**STAFF, "REFERRAL_PERCENT": "10"}) as h:
            plan = h.db.add_plan("p", 20, 30, 90000)
            for user in (USER, ADMIN):
                await h.text(user, "/start")
            await h.text(FRIEND, f"/start ref_{USER}")
            h.db.set_source(FRIEND, "tech1")

            await top_up(h, FRIEND, 200000)
            assert not h.db.user_reward_codes(USER)  # topping up is not a purchase yet
            await h.press(FRIEND, f"buy:{plan}")
            await h.press(FRIEND, f"wpay:{last_order(h)}")
            assert len(h.db.user_reward_codes(USER)) == 1  # the first subscription is

            stats = h.db.stats()
            assert (stats["sales_30d"], stats["orders_30d"], stats["topups_30d"], stats["wallets"]) == (200000, 1, 200000, 110000)
            await h.text(ADMIN, "/stats")
            assert "موجودی همه‌ی کیف پول‌ها: ۱۱۰٬۰۰۰ تومان (شارژ ۳۰ روز اخیر: ۲۰۰٬۰۰۰ تومان)" in last(h, ADMIN)["text"]
            row = next(r for r in h.db.source_report() if r["src"] == "tech1")
            assert (row["users"], row["buyers"], row["sales"]) == (1, 1, 200000)

            # someone who only topped up is not a buyer yet, and their money is counted
            await h.text(REVIEWER, "/start")
            h.db.set_source(REVIEWER, "tech2")
            await top_up(h, REVIEWER, 100000)
            row = next(r for r in h.db.source_report() if r["src"] == "tech2")
            assert (row["buyers"], row["sales"]) == (0, 100000)

    run(scenario())


def test_a_first_purchase_discount_is_not_put_on_a_top_up():
    async def scenario():
        async with Harness() as h:
            plan = h.db.add_plan("p", 20, 30, 90000)
            for user in (USER, ADMIN):
                await h.text(user, "/start")
            await h.text(ADMIN, "/trialoffer 20")
            assert h.bot.shop.welcome_offer(USER) is not None
            await h.press(USER, "topup:100000")
            order = h.db.get_order(last_order(h))
            assert (order["final_price"], order["discount_code"]) == (100000, None)
            await h.press(USER, f"buy:{plan}")
            assert h.db.get_order(last_order(h))["final_price"] == 72000

    run(scenario())


def test_wallet_turned_off():
    async def scenario():
        async with Harness(env={"WALLET_ENABLED": "false"}) as h:
            plan = h.db.add_plan("p", 20, 30, 90000)
            await h.text(USER, "/start")
            assert T.BTN_WALLET not in labels(last(h, USER))
            await h.text(USER, "/wallet")
            assert last(h, USER)["text"] == T.WALLET_OFF
            await h.text(USER, T.BTN_WALLET)
            assert last(h, USER)["text"] == T.UNKNOWN
            await h.press(USER, "topup:100000")
            assert h.tg.sent("answerCallbackQuery")[-1].get("text") == T.WALLET_OFF
            h.db.change_balance(USER, 500000, ADMIN)  # money from before it was turned off
            await h.press(USER, f"buy:{plan}")
            order_id = last_order(h)
            assert "کیف پول" not in last(h, USER)["text"] and f"wpay:{order_id}" not in h.tg.buttons(last(h, USER))
            await h.press(USER, f"wpay:{order_id}")
            assert h.tg.sent("answerCallbackQuery")[-1].get("text") == T.ORDER_NOT_EDITABLE and h.db.balance(USER) == 500000

    run(scenario())


def test_money_moves_whole_or_not_at_all(tmp_path):
    db = DB(str(tmp_path / "bot.db"))
    db.upsert_user(1, "a", "A")
    assert db.balance(1) == 0 and db.balance(99) == 0
    assert db.change_balance(99, 5000, 7) is None  # no such user
    assert db.change_balance(1, -1, 7) is None and db.balance(1) == 0  # never below zero
    assert db.change_balance(1, 100000, 7, "gift") == 100000

    order = db.create_order(1, 3, "new", 150000)
    assert db.pay_from_balance(order, 1) is False  # not enough: nothing moves
    assert (db.balance(1), db.get_order(order)["status"], db.get_order(order)["pay_method"]) == (100000, "draft", None)
    order = db.create_order(1, 3, "new", 60000)
    assert db.pay_from_balance(order, 2) is False  # not this user's order
    assert db.pay_from_balance(order, 1) is True
    assert (db.balance(1), db.get_order(order)["status"], db.get_order(order)["pay_method"]) == (40000, "processing", "wallet")
    assert db.pay_from_balance(order, 1) is False and db.balance(1) == 40000  # once
    assert db.refund_to_balance(order, 7) is None and db.balance(1) == 40000  # only a rejected order is paid back
    db.move_order(order, "rejected", ("processing",))
    assert db.refund_to_balance(order, 7) == 100000
    assert db.refund_to_balance(order, 7) is None and db.balance(1) == 100000  # once
    assert db.refund_to_balance(db.create_order(1, 3, "new", 5000), 7) is None  # never paid from the wallet

    topup = db.create_order(1, 0, "topup", 250000)
    assert db.credit_topup(topup, 7) is None and db.balance(1) == 100000  # not approved for delivery yet
    assert db.pay_from_balance(topup, 1) is False  # a top-up is not paid from the wallet
    db.move_order(topup, "processing", ("draft",))
    assert db.credit_topup(topup, 7) == 350000 and db.get_order(topup)["status"] == "approved"
    assert db.credit_topup(topup, 7) is None and db.balance(1) == 350000  # once

    # the log adds up to the wallet, and every entry carries the balance after it
    entries = db.balance_entries(1, 50)
    assert sum(e["amount"] for e in entries) == db.balance(1) == entries[0]["balance"]

    # a fault halfway leaves nothing half done
    order = db.create_order(1, 3, "new", 50000)
    with pytest.raises(sqlite3.OperationalError):
        with db._transaction():
            db._move_balance(1, -50000, "payment", order)
            db._run("UPDATE no_such_table SET x = 1")
    assert db.balance(1) == 350000 and len(db.balance_entries(1, 50)) == len(entries)


def test_old_databases_get_a_wallet(tmp_path):
    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    old.execute(
        "CREATE TABLE users (tg_id INTEGER PRIMARY KEY, username TEXT, first_name TEXT, referrer_id INTEGER,"
        " joined_at INTEGER NOT NULL, trial_used INTEGER NOT NULL DEFAULT 0, blocked INTEGER NOT NULL DEFAULT 0)"
    )
    old.execute("INSERT INTO users (tg_id, username, first_name, joined_at) VALUES (5, 'u', 'U', 1)")
    old.commit()
    old.close()
    db = DB(str(path))
    assert db.balance(5) == 0 and db.change_balance(5, 1000, 1) == 1000
    assert db.get_user(5)["balance"] == 1000
