"""Device limit: IP_LIMIT on new, renewed and existing subscriptions, and what customers are told."""

import asyncio

import pytest

from salesbot import texts as T
from salesbot.config import ConfigError, load_config
from salesbot.db import DB
from salesbot.logic import Shop
from salesbot.panel import PanelError
from salesbot.utils import GB

from test_flows import ADMIN, USER, FakePanel, Harness, last_order
from test_webapp import WEBAPP, auth, client_for

BASE = {
    "BOT_TOKEN": "1:a",
    "ADMIN_IDS": "1",
    "PANEL_URL": "https://p/",
    "PANEL_TOKEN": "t",
    "INBOUND_IDS": "1",
    "SUB_URL_PREFIX": "https://s/",
    "CARD_NUMBER": "1",
}


def run(coro):
    return asyncio.run(coro)


class StrictPanel(FakePanel):
    """Like the real panel: an unknown client is a PanelError."""

    async def get_client(self, email):
        if email not in self.clients:
            raise PanelError(f"panel error: client {email} not found")
        return await super().get_client(email)


def test_ip_limit_setting():
    assert load_config(BASE).ip_limit == 0
    assert load_config({**BASE, "IP_LIMIT": "2"}).ip_limit == 2
    for bad in ("-1", "101", "two"):
        with pytest.raises(ConfigError):
            load_config({**BASE, "IP_LIMIT": bad})


def test_new_renewed_and_existing_subscriptions_get_the_limit():
    async def scenario():
        db = DB(":memory:")
        panel = StrictPanel()
        old_shop = Shop(load_config(BASE), db, panel)  # before IP_LIMIT was set
        db.upsert_user(10, "u", "U")
        plan = db.get_plan(db.add_plan("p", 10, 30, 1000))
        old = await old_shop.create_service(10, 10, 30, plan["id"], label="1")
        custom = await old_shop.create_service(10, 10, 30, plan["id"], label="2")
        panel.clients[custom["email"]]["limitIp"] = 3  # set by hand in the panel
        lost = db.add_service(10, "tg10_gone", "sub", plan["id"], is_trial=False)
        assert panel.clients[old["email"]]["limitIp"] == 0

        shop = Shop(load_config({**BASE, "IP_LIMIT": "2"}), db, panel)
        new = await shop.create_service(10, 10, 30, plan["id"], label="3")
        assert panel.clients[new["email"]]["limitIp"] == 2

        assert await shop.apply_ip_limit() == (1, 2, 1)  # changed old; kept custom and new; lost failed
        assert panel.clients[old["email"]]["limitIp"] == 2
        assert panel.clients[custom["email"]]["limitIp"] == 3
        assert db.get_service(lost) is not None

        panel.clients[old["email"]]["limitIp"] = 0
        await shop.renew_service(old, plan)
        assert panel.clients[old["email"]]["limitIp"] == 2
        await shop.renew_service(custom, plan)
        assert panel.clients[custom["email"]]["limitIp"] == 3

    run(scenario())


def test_customers_are_told_and_admins_can_apply_it():
    async def scenario():
        async with Harness(env={"IP_LIMIT": "2", **WEBAPP}) as h:
            plan = h.db.add_plan("p", 20, 30, 100000)
            await h.text(USER, "/start")
            await h.text(ADMIN, "/start")
            await h.press(USER, f"buy:{plan}")
            assert "تعداد دستگاه همزمان: ۲" in h.tg.sent("sendMessage", USER)[-1]["text"]
            order_id = last_order(h)
            await h.press(USER, f"pay:{order_id}")
            await h.photo(USER)
            await h.press(ADMIN, f"ok:{order_id}", caption="r")
            client = h.panel.clients[f"tg{USER}_{order_id}"]
            assert client["limitIp"] == 2 and client["totalGB"] == 20 * GB
            assert "تعداد دستگاه همزمان: ۲" in h.tg.sent("sendMessage", USER)[-1]["text"]

            await h.text(USER, T.BTN_GUIDE)
            assert "حداکثر ۲ دستگاه" in h.tg.sent("sendMessage", USER)[-1]["text"]

            client["limitIp"] = 0
            await h.text(ADMIN, "/applylimit")
            await asyncio.sleep(0.2)
            assert "محدودیت ۲ دستگاه اعمال شد" in h.tg.sent("sendMessage", ADMIN)[-1]["text"]
            assert h.panel.clients[f"tg{USER}_{order_id}"]["limitIp"] == 2

            await h.text(USER, "/applylimit")  # not an admin
            assert "محدودیت" not in h.tg.sent("sendMessage", USER)[-1]["text"]

            api = await client_for(h)
            try:
                me = await (await api.get("/api/me", headers=auth(USER))).json()
                assert me["devices"] == 2 and me["devices_text"] == "۲"
            finally:
                await api.close()

        async with Harness() as h:  # no IP_LIMIT: /applylimit takes the limit off the subscriptions that have one
            await h.text(ADMIN, "/start")
            for label, limit in (("1", 2), ("2", 0), ("3", 5)):
                service = await h.bot.shop.create_service(USER, 20, 30, None, label=label)
                h.panel.clients[service["email"]]["limitIp"] = limit
            await h.text(ADMIN, "/applylimit")
            await asyncio.sleep(0.2)
            report = h.tg.sent("sendMessage", ADMIN)[-1]["text"]
            assert "محدودیتشون برداشته شد: ۲" in report and "از قبل محدودیت نداشتن: ۱" in report and "IP_LIMIT" in report
            assert [c["limitIp"] for c in h.panel.clients.values()] == [0, 0, 0]
            await h.text(ADMIN, T.BTN_GUIDE)
            assert "دستگاه" not in h.tg.sent("sendMessage", ADMIN)[-1]["text"]
            before = len(h.tg.calls)
            await h.bot._warn_limit_behind_relay(h.app.bot)  # no limit, no relay: nothing to warn of
            assert len(h.tg.calls) == before

        relay = {**WEBAPP, "RELAY_SECRET": "0123456789abcdef0123456789abcdef"}
        async with Harness(env={"IP_LIMIT": "2", **relay}) as h:  # a limit behind a relay bans the relay itself
            await h.bot._warn_limit_behind_relay(h.app.bot)
            assert "IP_LIMIT=0" in h.tg.sent("sendMessage", ADMIN)[-1]["text"]
        async with Harness(env={"IP_LIMIT": "0", **relay}) as h:
            await h.bot._warn_limit_behind_relay(h.app.bot)
            assert not h.tg.sent("sendMessage", ADMIN)

    run(scenario())
