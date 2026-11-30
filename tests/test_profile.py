"""The bot's Telegram profile and the /buy, /my ... commands in its menu."""

import asyncio
import json

from salesbot import texts as T

from test_flows import ADMIN, FRIEND, USER, Harness

REVIEWER = 222


def run(coro):
    return asyncio.run(coro)


def decoded(value):
    return json.loads(value) if isinstance(value, str) else value


def menus(h):
    """scope -> command names, from the setMyCommands calls."""
    result = {}
    for params in h.tg.sent("setMyCommands"):
        scope = decoded(params.get("scope")) or {"type": "default"}
        key = scope.get("chat_id", scope["type"])
        result[int(key) if str(key).isdigit() else key] = [c["command"] for c in decoded(params["commands"])]
    return result


def test_profile_and_menus_per_role():
    async def scenario():
        async with Harness(env={"REVIEWER_IDS": str(REVIEWER), "BRAND": "ZYRON"}) as h:
            await h.bot._set_profile(h.app.bot)
            description = h.tg.sent("setMyDescription")[-1]["description"]
            assert "ZYRON" in description and "اکانت تست" in description and len(description) <= 512
            short = h.tg.sent("setMyShortDescription")[-1]["short_description"]
            assert "ZYRON" in short and len(short) <= 120

            menu = menus(h)
            assert menu["default"] == ["start", "buy", "my", "wallet", "trial", "invite", "help", "support"]
            assert {"stats", "broadcast", "give", "buy"} <= set(menu[ADMIN])
            assert {"pending", "give", "user", "buy", "stats"} <= set(menu[REVIEWER])
            assert not {"plans", "broadcast", "ads", "usdtrate"} & set(menu[REVIEWER])
            assert len(menu[ADMIN]) == len(set(menu[ADMIN]))  # "admin"/"pending"... appear once

        async with Harness(env={"TRIAL_ENABLED": "false", "REFERRAL_PERCENT": "0"}) as h:
            await h.bot._set_profile(h.app.bot)
            assert "trial" not in menus(h)["default"]
            description = h.tg.sent("setMyDescription")[-1]["description"]
            assert "اکانت تست" not in description and "دعوت" not in description

    run(scenario())


def test_menu_commands_work_like_the_buttons():
    async def scenario():
        async with Harness() as h:
            plan = h.db.add_plan("p", 20, 30, 100000)
            await h.text(USER, "/start")
            await h.text(USER, "/buy")
            assert f"buy:{plan}" in h.tg.buttons(h.tg.sent("sendMessage", USER)[-1])
            await h.text(USER, "/my")
            assert h.tg.sent("sendMessage", USER)[-1]["text"] == T.NO_SERVICES
            await h.text(USER, "/help")
            assert "آموزش اتصال" in h.tg.sent("sendMessage", USER)[-1]["text"]
            await h.text(USER, "/support")
            assert "پشتیبانی" in h.tg.sent("sendMessage", USER)[-1]["text"]
            await h.text(USER, "/invite")
            assert f"start=ref_{USER}" in h.tg.sent("sendMessage", USER)[-1]["text"]
            await h.text(USER, "/trial")
            assert any("اکانت تستت" in p["text"] for p in h.tg.sent("sendMessage", USER))

        async with Harness(channel="@chan") as h:
            h.tg.members = {FRIEND: "left"}
            await h.text(FRIEND, "/buy")  # the channel check applies to commands too
            assert "join" in h.tg.buttons(h.tg.sent("sendMessage", FRIEND)[-1])

    run(scenario())
