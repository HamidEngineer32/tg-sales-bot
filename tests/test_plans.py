"""Editing plans: /editplan, the buttons under /plans, and orders that keep what the customer saw."""

import asyncio
import sqlite3

from salesbot import texts as T
from salesbot.bot import parse_plan_value
from salesbot.db import DB, SCHEMA
from salesbot.utils import DAY_MS, GB

from test_flows import ADMIN, USER, Harness, last_order

REVIEWER = 222


def run(coro):
    return asyncio.run(coro)


def test_parse_plan_value():
    assert parse_plan_value("gb", "60") == 60 and parse_plan_value("gb", "۶۰") == 60
    assert parse_plan_value("gb", "۱٫۵") == 1.5 and parse_plan_value("gb", "1.5") == 1.5
    assert parse_plan_value("price", "180,000") == 180000 and parse_plan_value("price", "۱۸۰٬۰۰۰") == 180000
    assert parse_plan_value("price", "0") == 0 and parse_plan_value("days", "۳۰") == 30
    assert parse_plan_value("title", "  یک‌ماهه ۶۰ گیگ ") == "یک‌ماهه ۶۰ گیگ"  # titles keep Persian digits
    for field, raw in (("gb", "0"), ("gb", "abc"), ("gb", "nan"), ("days", "0"), ("days", "1.5"), ("price", "-5"),
                       ("title", "   "), ("title", "x" * 65), ("nope", "1")):
        assert parse_plan_value(field, raw) is None, (field, raw)


def test_edit_with_buttons_and_quick_form():
    async def scenario():
        async with Harness(env={"REVIEWER_IDS": str(REVIEWER)}) as h:
            plan = h.db.add_plan("یک‌ماهه", 50, 30, 150000)
            await h.text(ADMIN, "/start")
            await h.text(ADMIN, "/plans")
            assert f"pe:{plan}" in h.tg.buttons(h.tg.sent("sendMessage", ADMIN)[-1])

            await h.press(ADMIN, f"pe:{plan}")
            editor = h.tg.sent("sendMessage", ADMIN)[-1]
            assert {f"pef:{plan}:gb", f"pef:{plan}:price", f"pef:{plan}:days", f"pef:{plan}:title", f"pet:{plan}", "pex"} <= set(
                h.tg.buttons(editor)
            )
            assert "۱۵۰٬۰۰۰" in editor["text"]

            await h.press(ADMIN, f"pef:{plan}:price")
            assert "قیمت جدید" in h.tg.sent("sendMessage", ADMIN)[-1]["text"]
            await h.text(ADMIN, "گرون")
            assert h.tg.sent("sendMessage", ADMIN)[-1]["text"] == T.PLAN_BAD_VALUE
            await h.text(ADMIN, "۱۸۰٬۰۰۰")  # still waiting for the price after a bad value
            assert h.db.get_plan(plan)["price"] == 180000
            assert T.PLAN_SAVED in h.tg.sent("sendMessage", ADMIN)[-1]["text"]
            await h.text(ADMIN, "200000")  # no longer editing: just an unknown message
            assert h.db.get_plan(plan)["price"] == 180000

            await h.text(ADMIN, f"/editplan {plan} حجم 60 مدت ۴۵")
            edited = h.db.get_plan(plan)
            assert (edited["gb"], edited["days"], edited["price"]) == (60, 45, 180000)
            await h.text(ADMIN, f"/editplan {plan} حجم صفر")
            assert h.tg.sent("sendMessage", ADMIN)[-1]["text"] == T.EDITPLAN_USAGE
            await h.text(ADMIN, "/editplan 99")
            assert h.tg.sent("sendMessage", ADMIN)[-1]["text"] == T.PLAN_NOT_FOUND

            await h.press(ADMIN, f"pef:{plan}:title")
            await h.text(ADMIN, "یک‌ماهه ۶۰ گیگ")
            assert h.db.get_plan(plan)["title"] == "یک‌ماهه ۶۰ گیگ"

            await h.press(ADMIN, f"pet:{plan}")
            assert h.db.list_plans() == []
            await h.press(ADMIN, f"pet:{plan}")
            assert [p["id"] for p in h.db.list_plans()] == [plan]
            await h.press(ADMIN, "pex")
            assert h.tg.sent("editMessageText", ADMIN)[-1]["text"] == T.PLAN_EDITOR_CLOSED

            # reviewers cannot edit plans
            await h.text(REVIEWER, "/start")
            calls = len(h.tg.calls)
            await h.text(REVIEWER, f"/editplan {plan} قیمت 1")
            assert len(h.tg.calls) == calls and h.db.get_plan(plan)["price"] == 180000
            await h.press(REVIEWER, f"pet:{plan}")
            assert h.tg.calls[-1][0] == "answerCallbackQuery" and h.db.get_plan(plan)["active"]

    run(scenario())


def test_orders_keep_what_the_customer_saw():
    async def scenario():
        async with Harness() as h:
            plan = h.db.add_plan("p", 50, 30, 100000)
            await h.text(USER, "/start")
            await h.text(ADMIN, "/start")
            await h.press(USER, f"buy:{plan}")
            order_id = last_order(h)
            assert (h.db.get_order(order_id)["gb"], h.db.get_order(order_id)["days"]) == (50, 30)

            await h.text(ADMIN, f"/editplan {plan} حجم 60 مدت 45 قیمت 120000")
            await h.press(USER, f"pay:{order_id}")
            assert "۱۰۰٬۰۰۰" in h.tg.sent("sendMessage", USER)[-1]["text"]  # the price shown when ordering
            await h.photo(USER)
            await h.press(ADMIN, f"ok:{order_id}", caption="r")
            client = h.panel.clients[f"tg{USER}_{order_id}"]
            assert client["totalGB"] == 50 * GB and client["expiryTime"] == -30 * DAY_MS
            delivered = h.tg.sent("sendMessage", USER)[-1]["text"]
            assert "۵۰ گیگ" in delivered and "۶۰ گیگ" not in delivered

            await h.press(USER, f"buy:{plan}")  # new orders get the edited plan
            assert (h.db.get_order(last_order(h))["gb"], h.db.get_order(last_order(h))["final_price"]) == (60, 120000)

    run(scenario())


def test_old_database_gets_the_new_columns(tmp_path):
    path = tmp_path / "old.db"
    old_schema = SCHEMA.replace("    gb              REAL,", "").replace("    days            INTEGER,\n    status", "    status")
    assert "gb              REAL" not in old_schema and "days            INTEGER" not in old_schema
    conn = sqlite3.connect(path)
    conn.executescript(old_schema)
    conn.execute(
        "INSERT INTO orders (tg_id, plan_id, kind, price, final_price, status, created_at)"
        " VALUES (1, 1, 'new', 10, 10, 'pending', 0)"
    )
    conn.commit()
    conn.close()

    db = DB(str(path))
    order = db.get_order(1)
    assert order["gb"] is None and order["days"] is None  # old orders fall back to the plan
    new_id = db.create_order(1, 1, "new", 10, gb=5, days=7)
    assert (db.get_order(new_id)["gb"], db.get_order(new_id)["days"]) == (5, 7)
