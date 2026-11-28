"""The Mini App: initData checks, the JSON API, the page, and the /start links it hands over to the chat."""

import asyncio
import hashlib
import hmac
import json
import socket
import time
from urllib.parse import urlencode

import aiohttp
import pytest
from aiohttp.test_utils import TestClient, TestServer

from salesbot import texts as T
from salesbot.config import ConfigError, load_config
from salesbot.logic import compute_status
from salesbot.utils import DAY_MS, GB, now_ms, qr_svg
from salesbot.webapp import AuthError, check_init_data, service_view, telegram_link

from test_flows import ADMIN, FRIEND, USER, Harness, last_order

TOKEN = "123:abc"  # the token Harness uses
WEBAPP = {"WEBAPP_URL": "https://app.example.com", "WEBAPP_PORT": "8443"}


def run(coro):
    return asyncio.run(coro)


def init_data(user_id, token=TOKEN, auth_date=None, **extra):
    fields = {
        "query_id": "AAE",
        "user": json.dumps({"id": user_id, "first_name": f"U{user_id}"}),
        "auth_date": str(auth_date or int(time.time())),
        **extra,
    }
    check = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    fields["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(fields)


def auth(user_id, **kwargs):
    return {"Authorization": "tma " + init_data(user_id, **kwargs)}


# ---- initData -------------------------------------------------------------------
def test_init_data_published_example():
    # Example from the tma.js (@telegram-apps) documentation, signed by Telegram's algorithm.
    token = "5768337691:AAH5YkoiEuPk8-FZa32hStHTqXiLPtAEhx8"
    data = (
        "query_id=AAHdF6IQAAAAAN0XohDhrOrc&user=%7B%22id%22%3A279058397%2C%22first_name%22%3A%22Vladislav%22"
        "%2C%22last_name%22%3A%22Kibenko%22%2C%22username%22%3A%22vdkfrost%22%2C%22language_code%22%3A%22ru"
        "%22%2C%22is_premium%22%3Atrue%7D&auth_date=1662771648"
        "&hash=c501b71e775f74ce10e377dea85a7ea24ecd640b223ea86dfe453e0eaed2e2b2"
    )
    assert check_init_data(data, token, now=1662771648 + 60)["id"] == 279058397
    with pytest.raises(AuthError, match="expired"):
        check_init_data(data, token, now=1662771648 + 2 * 86400)


def test_init_data_rejects_forgeries():
    good = init_data(USER, signature="abc")  # extra fields such as Telegram's "signature" are part of the hash
    assert check_init_data(good, TOKEN)["id"] == USER
    with pytest.raises(AuthError):
        check_init_data(good, "999:other-bot")
    with pytest.raises(AuthError):
        check_init_data(good.replace(f"%22id%22%3A+{USER}", "%22id%22%3A+1"), TOKEN)
    with pytest.raises(AuthError):
        check_init_data(good.split("&hash=")[0], TOKEN)
    with pytest.raises(AuthError):
        check_init_data(good.split("&hash=")[0] + "&hash=%D9%85", TOKEN)  # non-ASCII hash
    for junk in ("", "garbage", "a=1&&b", "x" * 9000):
        with pytest.raises(AuthError):
            check_init_data(junk, TOKEN)


# ---- settings and formatting --------------------------------------------------------
def test_webapp_settings():
    base = {
        "BOT_TOKEN": "1:a",
        "ADMIN_IDS": "1",
        "PANEL_URL": "https://p/",
        "PANEL_TOKEN": "t",
        "SUB_URL_PREFIX": "https://s/",
        "CARD_NUMBER": "1",
    }
    cfg = load_config({**base, "WEBAPP_URL": "https://app.example.com", "WEBAPP_PORT": "2087"})
    assert cfg.webapp_url == "https://app.example.com/" and cfg.webapp_port == 2087
    assert load_config(base).webapp_port == 0
    for bad in (
        {"WEBAPP_URL": "http://app.example.com", "WEBAPP_PORT": "2087"},
        {"WEBAPP_URL": "https://app.example.com"},
        {"WEBAPP_PORT": "2087", "WEBAPP_CERT": "/x.pem"},
        {"WEBAPP_PORT": "70000"},
    ):
        with pytest.raises(ConfigError):
            load_config({**base, **bad})


def test_telegram_link_and_qr():
    assert telegram_link("@zyron_support") == "https://t.me/zyron_support"
    assert telegram_link("https://t.me/+AbC") == "https://t.me/+AbC"
    assert telegram_link("09120000000") == "" and telegram_link("@") == ""
    svg = qr_svg("https://sub.example.com:2096/s/abc")
    assert svg.startswith("<svg") and 'fill="#000"' in svg and len(svg) < 6000


def test_service_view_states():
    now = now_ms()
    row = {"id": 3, "is_trial": 0, "sub_id": "abc", "plan_id": 1}
    plan = {"title": "پلن", "days": 30}

    def state(traffic, plan=plan, service=row):
        status = compute_status({"up": 0, "down": 0, "enable": True, **traffic}, now)
        return service_view(service, plan, status, "https://s/abc", 1)

    active = state({"up": 5 * GB, "total": 10 * GB, "expiryTime": now + 15 * DAY_MS})
    assert active["state"] == "active" and active["left"] == 0.5 and active["days_left_n"] == 15
    assert active["remaining"] == "۵ گیگ" and 0.45 < active["time_left"] < 0.55
    assert active["qr"].startswith("data:image/svg+xml;base64,")
    assert state({"total": 10 * GB, "expiryTime": -30 * DAY_MS})["state"] == "waiting"
    # 3x-ui disables clients when they run out: that is "ended", not "off"
    assert state({"up": 10 * GB, "total": 10 * GB, "expiryTime": now + DAY_MS, "enable": False})["state"] == "ended"
    assert state({"total": 10 * GB, "expiryTime": now - 1, "enable": False})["state"] == "ended"
    assert state({"total": 10 * GB, "expiryTime": now + DAY_MS, "enable": False})["state"] == "off"
    unlimited = state({"total": 0, "expiryTime": 0})
    assert unlimited["total"] is None and unlimited["left"] == 1.0 and "expiry" not in unlimited
    assert service_view(row, plan, None, "https://s/abc", 1)["state"] == "unknown"


# ---- the web server ------------------------------------------------------------
async def client_for(h):
    h.bot.miniapp.bot = h.app.bot
    client = TestClient(TestServer(h.bot.miniapp.build()))
    await client.start_server()
    return client


def test_pages_and_files():
    async def scenario():
        async with Harness(env=WEBAPP) as h:
            client = await client_for(h)
            try:
                page = await client.get("/")
                text = await page.text()
                assert page.status == 200 and "default-src 'self'" in page.headers["Content-Security-Policy"]
                assert f"app.js?v={h.bot.miniapp.version}" in text and 'data-bot="test_bot"' in text
                script = await client.get(f"/static/app.js?v={h.bot.miniapp.version}")
                assert script.status == 200 and "immutable" in script.headers["Cache-Control"]
                assert script.headers["Content-Type"].startswith("text/javascript")
                assert (await client.get("/static/webapp.py")).status == 404
                assert (await client.get("/static/%2e%2e%2fwebapp.py")).status == 404
                go = await (await client.get("/go")).text()
                assert 'data-sub="https://sub.example.com:2096/s/"' in go
                logo = await client.get("/logo")
                assert logo.status == 200 and logo.headers["Content-Type"] == "image/svg+xml"
                assert await (await client.get("/healthz")).text() == "ok"
            finally:
                await client.close()

    run(scenario())


def test_api_me_shows_only_the_users_own_services():
    async def scenario():
        async with Harness(env=WEBAPP) as h:
            plan = h.db.add_plan("یک‌ماهه", 50, 30, 150000)
            await h.text(USER, "/start")
            await h.text(FRIEND, "/start")
            mine = await h.bot.shop.create_service(USER, 50, 30, plan, label="1")
            await h.bot.shop.create_service(FRIEND, 50, 30, plan, label="2")
            client = await client_for(h)
            try:
                assert (await client.get("/api/me")).status == 401
                assert (await client.get("/api/me", headers=auth(USER, token="1:other"))).status == 401
                assert (await client.get("/api/me", headers=auth(USER, auth_date=int(time.time()) - 3 * 86400))).status == 401

                response = await client.get("/api/me", headers=auth(USER))
                assert response.headers["Cache-Control"] == "no-store"
                me = await response.json()
                assert me["started"] and me["bot"] == "test_bot" and me["support"] == "https://t.me/support"
                assert [s["sub_id"] for s in me["services"]] == [mine["sub_id"]]
                service = me["services"][0]
                assert service["state"] == "waiting" and service["link"].endswith(mine["sub_id"])
                assert me["plans"] == [{"id": plan, "title": "یک‌ماهه", "gb": "۵۰ گیگ", "days": "۳۰", "price": "۱۵۰٬۰۰۰", "free": False}]
                assert me["trial"]["available"] and me["referral"]["link"] == f"https://t.me/test_bot?start=ref_{USER}"

                stranger = await (await client.get("/api/me", headers=auth(555))).json()
                assert not stranger["started"] and stranger["services"] == []

                h.panel.fail = True  # a panel outage shows as "unknown" instead of failing the page
                h.bot.miniapp._me_cache.clear()
                h.panel.clients.clear()
                down = await (await client.get("/api/me", headers=auth(USER))).json()
                assert down["services"][0]["state"] == "unknown"
            finally:
                await client.close()

    run(scenario())


def test_api_order_posts_the_summary_in_the_chat():
    async def scenario():
        async with Harness(env=WEBAPP) as h:
            plan = h.db.add_plan("p", 20, 30, 100000)
            await h.text(USER, "/start")
            client = await client_for(h)
            try:
                response = await client.post("/api/order", json={"plan_id": plan}, headers=auth(USER))
                assert await response.json() == {"result": "sent"}
                summary = h.tg.sent("sendMessage", USER)[-1]
                order_id = last_order(h)
                assert "۱۰۰٬۰۰۰" in summary["text"] and f"pay:{order_id}" in h.tg.buttons(summary)
                assert h.db.get_order(order_id)["status"] == "draft"

                too_fast = await client.post("/api/order", json={"plan_id": plan}, headers=auth(USER))
                assert too_fast.status == 429
                h.bot.miniapp._last_action.clear()

                gone = await (await client.post("/api/order", json={"plan_id": 99}, headers=auth(USER))).json()
                assert gone == {"result": "error", "message": T.PLAN_GONE}
                h.bot.miniapp._last_action.clear()

                friend_service = await h.bot.shop.create_service(FRIEND, 20, 30, plan, label="9")
                body = {"plan_id": plan, "service_id": friend_service["id"]}
                theirs = await (await client.post("/api/order", json=body, headers=auth(USER))).json()
                assert theirs == {"result": "error", "message": T.NOT_YOURS}

                # someone who never started the bot is sent to a /start link instead
                new = await (await client.post("/api/order", json={"plan_id": plan}, headers=auth(777))).json()
                assert new == {"result": "start"}
                bad = await client.post("/api/order", json={"plan_id": True}, headers=auth(888))
                assert bad.status == 400
            finally:
                await client.close()

    run(scenario())


def test_api_trial_and_forced_join():
    async def scenario():
        async with Harness(channel="@chan", env=WEBAPP) as h:
            h.tg.members = {USER: "left"}
            await h.text(USER, "/start")
            client = await client_for(h)
            try:
                joined = await (await client.post("/api/trial", headers=auth(USER))).json()
                assert joined == {"result": "join"} and "join" in h.tg.buttons(h.tg.sent("sendMessage", USER)[-1])
                # once the user joins, the bot finishes what the page started
                h.tg.members[USER] = "member"
                await h.press(USER, "join")
                assert any("اکانت تستت" in p["text"] for p in h.tg.sent("sendMessage", USER))
                assert len(h.db.user_services(USER)) == 1

                h.bot.miniapp._last_action.clear()
                again = await (await client.post("/api/trial", headers=auth(USER))).json()
                assert again["result"] == "error" and "قبلاً" in again["message"]
                me = await (await client.get("/api/me", headers=auth(USER))).json()
                assert not me["trial"]["available"] and me["services"][0]["trial"]
            finally:
                await client.close()

    run(scenario())


# ---- /start links from the page ------------------------------------------------------
def test_start_links_continue_in_the_chat():
    async def scenario():
        async with Harness(env=WEBAPP) as h:
            plan = h.db.add_plan("p", 20, 30, 100000)
            await h.text(USER, f"/start buy_{plan}")  # a new user gets the menu and the order
            texts = [p["text"] for p in h.tg.sent("sendMessage", USER)]
            assert "خوش اومدی" in texts[-2] and f"pay:{last_order(h)}" in h.tg.buttons(h.tg.sent("sendMessage", USER)[-1])

            service = await h.bot.shop.create_service(USER, 20, 30, plan, label="7")
            await h.text(USER, f"/start renew_{service['id']}_{plan}")
            renewal = h.db.get_order(last_order(h))
            assert renewal["kind"] == "renew" and renewal["service_id"] == service["id"]
            assert "خوش اومدی" not in h.tg.sent("sendMessage", USER)[-1]["text"]

            await h.text(USER, f"/start renew_{service['id']}")
            assert f"renew:{service['id']}:{plan}" in h.tg.buttons(h.tg.sent("sendMessage", USER)[-1])

            await h.text(FRIEND, "/start")
            await h.text(FRIEND, f"/start renew_{service['id']}_{plan}")  # not their service
            assert h.tg.sent("sendMessage", FRIEND)[-1]["text"] == T.NOT_YOURS

            await h.text(FRIEND, "/start trial")
            assert any("اکانت تستت" in p["text"] for p in h.tg.sent("sendMessage", FRIEND))
            delivered = next(p for p in h.tg.sent("sendMessage", FRIEND) if "اکانت تستت" in p["text"])
            markup = delivered["reply_markup"]
            markup = json.loads(markup) if isinstance(markup, str) else markup
            assert markup["inline_keyboard"][0][0]["web_app"]["url"] == "https://app.example.com/"  # opens the Mini App

            await h.text(FRIEND, "/start unknown_payload")
            assert "خوش اومدی" in h.tg.sent("sendMessage", FRIEND)[-1]["text"]

    run(scenario())


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_server_starts_and_sets_the_menu_button():
    async def scenario():
        port = free_port()
        env = {**WEBAPP, "WEBAPP_PORT": str(port), "WEBAPP_HOST": "127.0.0.1"}
        async with Harness(env=env) as h:
            await h.bot._start_miniapp(h.app.bot)
            try:
                button = h.tg.sent("setChatMenuButton")[-1]["menu_button"]
                button = json.loads(button) if isinstance(button, str) else button
                assert button["type"] == "web_app" and button["web_app"]["url"] == "https://app.example.com/"
                async with aiohttp.ClientSession() as session:
                    async with session.get(f"http://127.0.0.1:{port}/api/me", headers=auth(ADMIN)) as response:
                        assert response.status == 200 and (await response.json())["bot"] == "test_bot"
            finally:
                await h.bot.miniapp.stop()

    run(scenario())


def test_server_failure_does_not_stop_the_bot():
    async def scenario():
        port = free_port()
        with socket.socket() as busy:
            busy.bind(("127.0.0.1", port))
            busy.listen()
            env = {**WEBAPP, "WEBAPP_PORT": str(port), "WEBAPP_HOST": "127.0.0.1"}
            async with Harness(env=env) as h:
                await h.bot._start_miniapp(h.app.bot)  # logs the error instead of raising
                assert not h.tg.sent("setChatMenuButton")
                await h.text(USER, "/start")
                assert "خوش اومدی" in h.tg.sent("sendMessage", USER)[-1]["text"]

    run(scenario())
