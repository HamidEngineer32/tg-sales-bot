"""Ad tracking: /start ad_<name> links, /adlink and the /ads report."""

import asyncio
import sqlite3
import time

from salesbot.db import DB

from test_flows import ADMIN, FRIEND, USER, Harness, last_order

OTHER = 30


def run(coro):
    return asyncio.run(coro)


async def buy(h, uid, plan):
    await h.press(uid, f"buy:{plan}")
    order_id = last_order(h)
    await h.press(uid, f"pay:{order_id}")
    await h.photo(uid, f"R{order_id}")
    await h.press(ADMIN, f"ok:{order_id}", caption="r")


def test_ad_links_are_counted_with_buyers_and_sales():
    async def scenario():
        async with Harness() as h:
            plan = h.db.add_plan("p", 20, 30, 100000)
            await h.text(ADMIN, "/start")
            await h.text(ADMIN, "/adlink TechChannel")
            reply = h.tg.sent("sendMessage", ADMIN)[-1]["text"]
            assert "https://t.me/test_bot?start=ad_techchannel" in reply
            await h.text(ADMIN, "/adlink bad-name!")
            assert "فرمت درست" in h.tg.sent("sendMessage", ADMIN)[-1]["text"]

            await h.text(USER, "/start ad_techchannel")
            await h.text(FRIEND, f"/start ref_{USER}")
            await h.text(OTHER, "/start ad_techchannel")
            await h.text(OTHER, "/start ad_another")  # only the first link counts
            assert h.db.get_user(USER)["source"] == "techchannel"
            assert h.db.get_user(OTHER)["source"] == "techchannel"
            assert h.db.get_user(FRIEND)["source"] is None

            await buy(h, USER, plan)
            await buy(h, FRIEND, plan)

            report = {r["src"]: r for r in h.db.source_report()}
            assert (report["techchannel"]["users"], report["techchannel"]["buyers"], report["techchannel"]["sales"]) == (2, 1, 100000)
            assert (report["~ref"]["users"], report["~ref"]["buyers"]) == (1, 1)
            assert report["~direct"]["users"] == 1  # the admin

            await h.text(ADMIN, "/ads")
            text = h.tg.sent("sendMessage", ADMIN)[-1]["text"]
            assert "تبلیغ «techchannel»: ۲ نفر، ۱ خریدار (۵۰٪)، ۱۰۰٬۰۰۰ تومان" in text
            assert "دعوت دوستان" in text and "بدون لینک تبلیغ" in text
            await h.text(ADMIN, "/ads 7")
            assert "۷ روز اخیر" in h.tg.sent("sendMessage", ADMIN)[-1]["text"]
            await h.text(ADMIN, "/ads x")
            assert "فرمت درست" in h.tg.sent("sendMessage", ADMIN)[-1]["text"]

            h.db.conn.execute("UPDATE users SET joined_at = ? WHERE tg_id = ?", (int(time.time()) - 40 * 86400, OTHER))
            recent = {r["src"]: r["users"] for r in h.db.source_report(int(time.time()) - 30 * 86400)}
            assert recent["techchannel"] == 1

            await h.text(ADMIN, f"/user {USER}")
            assert "تبلیغ «techchannel»" in h.tg.sent("sendMessage", ADMIN)[-1]["text"]

            calls = len(h.tg.calls)
            await h.text(USER, "/ads")  # admins only
            assert len(h.tg.calls) == calls

    run(scenario())


def test_old_database_gets_the_source_column(tmp_path):
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE users (tg_id INTEGER PRIMARY KEY, username TEXT, first_name TEXT, referrer_id INTEGER,"
        " joined_at INTEGER NOT NULL, trial_used INTEGER NOT NULL DEFAULT 0, blocked INTEGER NOT NULL DEFAULT 0)"
    )
    conn.execute("INSERT INTO users (tg_id, joined_at) VALUES (1, 0)")
    conn.commit()
    conn.close()
    db = DB(str(path))
    assert db.get_user(1)["source"] is None
    db.set_source(1, "x")
    assert db.get_user(1)["source"] == "x"
