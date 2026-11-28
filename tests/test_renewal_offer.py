"""Renewal discount: offered in expiry reminders, applied by itself to renewals, used once."""

import asyncio
import json
import time

from salesbot.utils import DAY_MS

from test_flows import ADMIN, USER, Harness, last_order
from test_webapp import WEBAPP, auth, client_for


def run(coro):
    return asyncio.run(coro)


def renewal_codes(h):
    return h.db.conn.execute("SELECT * FROM discount_codes WHERE code LIKE 'T%'").fetchall()


def labels(params):
    markup = params.get("reply_markup")
    markup = json.loads(markup) if isinstance(markup, str) else (markup or {})
    return [b.get("text") for row in markup.get("inline_keyboard", []) for b in row]


async def subscriber(h, plan):
    """A user with one subscription that runs out in two days."""
    await h.text(USER, "/start")
    await h.text(ADMIN, "/start")
    service = await h.bot.shop.create_service(USER, 20, 30, plan, label="1")
    h.panel.clients[service["email"]]["expiryTime"] = int(time.time() * 1000) + 2 * DAY_MS
    return service


def test_reminder_offers_a_discount_that_renewals_use_once():
    async def scenario():
        async with Harness(env={"RENEW_DISCOUNT": "10", "RENEW_DISCOUNT_DAYS": "5", **WEBAPP}) as h:
            plan = h.db.add_plan("p", 20, 30, 100000)
            service = await subscriber(h, plan)

            await h.bot._send_reminders(h.app)
            reminder = h.tg.sent("sendMessage", USER)[-1]
            assert "۱۰٪ تخفیف" in reminder["text"]
            assert labels(reminder) == ["🔄 تمدید با ۱۰٪ تخفیف"]
            codes = renewal_codes(h)
            assert len(codes) == 1 and codes[0]["owner_id"] == USER and codes[0]["percent"] == 10
            assert 4 * 86400 < codes[0]["expires_at"] - time.time() <= 5 * 86400

            h.db.conn.execute("UPDATE services SET reminded_at = 0")
            await h.bot._send_reminders(h.app)  # a later reminder reuses the same offer
            assert len(renewal_codes(h)) == 1

            api = await client_for(h)
            try:
                me = await (await api.get("/api/me", headers=auth(USER))).json()
                assert me["renew_offer"] == "۱۰"
            finally:
                await api.close()

            await h.press(USER, f"buy:{plan}")  # new purchases don't get the renewal discount
            assert h.db.get_order(last_order(h))["final_price"] == 100000

            await h.press(USER, f"svc:{service['id']}:renew")
            await h.press(USER, f"renew:{service['id']}:{plan}")
            order = h.db.get_order(last_order(h))
            assert order["kind"] == "renew" and order["final_price"] == 90000
            assert order["discount_code"] == codes[0]["code"]
            assert "۹۰٬۰۰۰" in h.tg.sent("sendMessage", USER)[-1]["text"]

            await h.press(USER, f"pay:{order['id']}")
            await h.photo(USER)
            await h.press(ADMIN, f"ok:{order['id']}", caption="r")
            assert h.db.get_order(order["id"])["status"] == "approved"
            assert h.db.renewal_code(USER) is None  # used up

            await h.press(USER, f"renew:{service['id']}:{plan}")
            assert h.db.get_order(last_order(h))["final_price"] == 100000

    run(scenario())


def test_no_offer_when_turned_off():
    async def scenario():
        async with Harness() as h:
            plan = h.db.add_plan("p", 20, 30, 100000)
            service = await subscriber(h, plan)
            await h.bot._send_reminders(h.app)
            reminder = h.tg.sent("sendMessage", USER)[-1]
            assert "تخفیف" not in reminder["text"] and labels(reminder) == ["🔄 تمدید"]
            assert renewal_codes(h) == []
            await h.press(USER, f"renew:{service['id']}:{plan}")
            assert h.db.get_order(last_order(h))["final_price"] == 100000

    run(scenario())


def test_an_expired_offer_is_replaced():
    async def scenario():
        async with Harness(env={"RENEW_DISCOUNT": "15"}) as h:
            plan = h.db.add_plan("p", 20, 30, 100000)
            service = await subscriber(h, plan)
            await h.bot._send_reminders(h.app)
            old = renewal_codes(h)[0]["code"]
            h.db.conn.execute("UPDATE discount_codes SET expires_at = ? WHERE code = ?", (int(time.time()) - 1, old))
            await h.press(USER, f"renew:{service['id']}:{plan}")
            assert h.db.get_order(last_order(h))["final_price"] == 100000  # expired: no discount

            h.db.conn.execute("UPDATE services SET reminded_at = 0")
            await h.bot._send_reminders(h.app)
            fresh = h.db.renewal_code(USER)
            assert fresh is not None and fresh["code"] != old and fresh["percent"] == 15

    run(scenario())
