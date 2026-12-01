import asyncio
import calendar
import json
import time

import httpx
import pytest

from salesbot import texts as T
from salesbot.config import ConfigError, load_config
from salesbot.db import DB
from salesbot.logic import (
    Shop,
    ShopError,
    apply_discount,
    compute_status,
    reminder_reason,
    renewed_expiry,
)
from salesbot.panel import Panel, PanelError
from salesbot.utils import (
    DAY_MS,
    GB,
    en_digits,
    fa,
    fmt_bytes,
    gregorian_to_jalali,
    jalali_date,
    qr_png,
    toman,
)

ENV = {
    "BOT_TOKEN": "123:abc",
    "ADMIN_IDS": "111, 222",
    "PANEL_URL": "https://127.0.0.1:25618/path",
    "PANEL_TOKEN": "tok",
    "INBOUND_IDS": "1,2,5",
    "SUB_URL_PREFIX": "https://sub.example.com:2096/s",
    "CARD_NUMBER": "6037-0000-0000-0000",
    "CHANNEL": "@mychannel",
}


def run(coro):
    return asyncio.run(coro)


# ---- utils --------------------------------------------------------------------
@pytest.mark.parametrize(
    "g, j",
    [
        ((2026, 11, 28), (1405, 9, 7)),
        ((2026, 3, 21), (1405, 1, 1)),
        ((2025, 3, 21), (1404, 1, 1)),
        ((2024, 3, 20), (1403, 1, 1)),
        ((2025, 3, 20), (1403, 12, 30)),
    ],
)
def test_gregorian_to_jalali(g, j):
    assert gregorian_to_jalali(*g) == j


def test_jalali_date_uses_tehran_time():
    # 2026-11-27 21:00 UTC is already 2026-11-28 in Tehran (UTC+3:30)
    ts = calendar.timegm((2026, 11, 27, 21, 0, 0))
    assert jalali_date(ts * 1000) == fa("1405/09/07")
    assert jalali_date((ts - 3600) * 1000) == fa("1405/09/06")


def test_digits_and_formatting():
    assert fa("1405") == "۱۴۰۵"
    assert en_digits("۱۲۳٤٥") == "12345"
    assert toman(150000) == "۱۵۰٬۰۰۰"
    assert fmt_bytes(int(1.5 * GB)) == "۱.۵ گیگ"
    assert fmt_bytes(512 * 1024**2) == "۵۱۲ مگ"
    assert fmt_bytes(50 * GB) == "۵۰ گیگ"


def test_qr_png():
    assert qr_png("https://example.com/sub/abc").startswith(b"\x89PNG")


# ---- config -------------------------------------------------------------------
def test_config_parsing():
    cfg = load_config(ENV)
    assert cfg.admin_ids == frozenset({111, 222})
    assert cfg.inbound_ids == (1, 2, 5)
    assert cfg.panel_url.endswith("/") and cfg.sub_url_prefix.endswith("/")
    assert cfg.channel_link == "https://t.me/mychannel"
    assert cfg.trial_enabled and cfg.referral_percent == 10


def test_config_missing_required():
    env = dict(ENV)
    del env["BOT_TOKEN"]
    with pytest.raises(ConfigError):
        load_config(env)


# ---- pure rules -----------------------------------------------------------------
def test_apply_discount():
    assert apply_discount(150000, 20) == 120000
    assert apply_discount(150000, 100) == 0
    assert apply_discount(99999, 10) == 90000
    assert apply_discount(1000, 150) == 0


def test_renewed_expiry():
    now = 1_800_000_000_000
    assert renewed_expiry(-30 * DAY_MS, 30, now) == -60 * DAY_MS  # not started yet
    assert renewed_expiry(now - DAY_MS, 30, now) == now + 30 * DAY_MS  # already expired
    assert renewed_expiry(0, 30, now) == now + 30 * DAY_MS  # unlimited -> from now
    assert renewed_expiry(now + 5 * DAY_MS, 30, now) == now + 35 * DAY_MS  # still active


def test_compute_status():
    now = 1_800_000_000_000
    st = compute_status({"up": GB, "down": GB, "total": 10 * GB, "expiryTime": now + int(2.5 * DAY_MS), "enable": True}, now)
    assert st.used == 2 * GB and st.remaining == 8 * GB and st.days_left == 3 and st.active
    st = compute_status({"up": 0, "down": 0, "total": 10 * GB, "expiryTime": -30 * DAY_MS, "enable": True}, now)
    assert st.delayed_days == 30 and st.days_left is None and st.active
    st = compute_status({"up": 6 * GB, "down": 5 * GB, "total": 10 * GB, "expiryTime": now + DAY_MS, "enable": True}, now)
    assert not st.active and st.remaining == 0
    st = compute_status({"up": 0, "down": 0, "total": 10 * GB, "expiryTime": now - 1, "enable": True}, now)
    assert not st.active


def test_reminder_reason():
    now = 1_800_000_000_000
    now_s = now // 1000
    near = compute_status({"total": 10 * GB, "expiryTime": now + 2 * DAY_MS, "enable": True}, now)
    assert reminder_reason(near, 0, now_s) == "days"
    assert reminder_reason(near, now_s - 3600, now_s) is None  # reminded an hour ago
    low = compute_status({"up": int(9.5 * GB), "total": 10 * GB, "expiryTime": now + 20 * DAY_MS, "enable": True}, now)
    assert reminder_reason(low, 0, now_s) == "traffic"
    fine = compute_status({"up": GB, "total": 50 * GB, "expiryTime": now + 20 * DAY_MS, "enable": True}, now)
    assert reminder_reason(fine, 0, now_s) is None
    ended = compute_status({"total": 10 * GB, "expiryTime": now - DAY_MS, "enable": True}, now)
    assert reminder_reason(ended, 0, now_s) == "ended"
    assert reminder_reason(ended, now_s - 86400, now_s) is None  # ended reminders at most weekly


# ---- shop with a fake panel ----------------------------------------------------
class FakePanel:
    def __init__(self):
        self.clients = {}
        self.calls = []
        self.fail = False

    async def add_client(self, client, inbound_ids):
        self.calls.append(("add", client, list(inbound_ids)))
        if self.fail:
            raise PanelError("boom")
        self.clients[client["email"]] = dict(client)

    async def get_client(self, email):
        self.calls.append(("get", email))
        return dict(self.clients[email])

    async def reset_traffic(self, email):
        self.calls.append(("reset", email))

    async def update_client(self, email, changes, record=None):
        self.calls.append(("update", email, dict(changes)))
        self.clients[email].update(changes)

    async def traffic(self, email):
        c = self.clients[email]
        return {"up": 0, "down": 0, "total": c["totalGB"], "expiryTime": c["expiryTime"], "enable": c["enable"]}


@pytest.fixture
def shop():
    db = DB(":memory:")
    return Shop(load_config(ENV), db, FakePanel())


def paid_order(shop, tg_id, plan_id, kind="new", service_id=None, code=None, final=None):
    plan = shop.db.get_plan(plan_id)
    oid = shop.db.create_order(tg_id, plan_id, kind, int(plan["price"]), service_id)
    if code:
        shop.db.set_order_discount(oid, code, final)
    assert shop.db.move_order(oid, "awaiting_receipt", ("draft",))
    assert shop.db.set_receipt(oid, "file", "photo")
    assert shop.db.move_order(oid, "processing", ("pending",))
    return oid


def test_new_order_creates_panel_client(shop):
    shop.db.upsert_user(10, "u", "U")
    plan_id = shop.db.add_plan("یک‌ماهه", 50, 30, 150000)
    oid = paid_order(shop, 10, plan_id)
    result = run(shop.fulfil(oid, admin_id=111))
    kind, client, inbounds = shop.panel.calls[0]
    assert kind == "add" and inbounds == [1, 2, 5]
    assert client["email"] == f"tg10_{oid}" and client["tgId"] == 10
    assert client["totalGB"] == 50 * GB and client["expiryTime"] == -30 * DAY_MS
    assert len(client["subId"]) == 16
    assert result.created and shop.db.get_order(oid)["status"] == "approved"
    assert shop.sub_link(result.service) == "https://sub.example.com:2096/s/" + client["subId"]
    # approving the same order twice is impossible
    assert not shop.db.move_order(oid, "processing", ("pending",))


def test_failed_fulfilment_returns_order_to_pending(shop):
    shop.db.upsert_user(10, "u", "U")
    plan_id = shop.db.add_plan("p", 10, 30, 1000)
    oid = paid_order(shop, 10, plan_id)
    shop.panel.fail = True
    with pytest.raises(PanelError):
        run(shop.fulfil(oid, 111))
    assert shop.db.get_order(oid)["status"] == "pending"
    assert shop.db.user_services(10) == []


def test_renewal_extends_and_refills(shop):
    shop.db.upsert_user(10, "u", "U")
    plan_id = shop.db.add_plan("p", 20, 30, 1000)
    service = run(shop.fulfil(paid_order(shop, 10, plan_id), 111)).service
    big = shop.db.add_plan("big", 100, 60, 5000)
    oid = paid_order(shop, 10, big, kind="renew", service_id=service["id"])
    result = run(shop.fulfil(oid, 111))
    assert not result.created
    ops = [c[0] for c in shop.panel.calls]
    assert ops[-3:] == ["get", "reset", "update"]
    updated = shop.panel.calls[-1][2]
    assert updated["totalGB"] == 100 * GB
    assert updated["expiryTime"] == -90 * DAY_MS  # 30 unused + 60 new, still waiting for first use
    assert updated["enable"] is True
    assert shop.db.get_service(service["id"])["plan_id"] == big


def test_trial_only_once(shop):
    shop.db.upsert_user(10, "u", "U")
    service = run(shop.create_trial(10))
    client = shop.panel.clients[service["email"]]
    assert client["totalGB"] == GB and client["expiryTime"] > 0 and service["is_trial"]
    with pytest.raises(ShopError):
        run(shop.create_trial(10))


def test_trial_released_on_panel_failure(shop):
    shop.db.upsert_user(10, "u", "U")
    shop.panel.fail = True
    with pytest.raises(PanelError):
        run(shop.create_trial(10))
    shop.panel.fail = False
    assert run(shop.create_trial(10))["is_trial"]


def test_discount_rules(shop):
    shop.db.upsert_user(10, "a", "A")
    shop.db.upsert_user(20, "b", "B")
    shop.db.add_code("SALE", 20, max_uses=1)
    assert shop.check_code("sale", 10) == 20
    shop.db.add_code("OLD", 20, expires_at=int(time.time()) - 10)
    with pytest.raises(ShopError):
        shop.check_code("OLD", 10)
    shop.db.add_code("MINE", 30, max_uses=1, owner_id=20)
    with pytest.raises(ShopError):
        shop.check_code("MINE", 10)
    assert shop.check_code("MINE", 20) == 30
    with pytest.raises(ShopError):
        shop.check_code("NOPE", 10)
    # using a code on an approved order consumes it
    plan_id = shop.db.add_plan("p", 10, 30, 100000)
    oid = paid_order(shop, 10, plan_id, code="SALE", final=80000)
    run(shop.fulfil(oid, 111))
    assert shop.db.get_code("SALE")["used"] == 1
    with pytest.raises(ShopError):
        shop.check_code("SALE", 20)  # max uses reached


def test_referral_reward_only_on_first_paid_order(shop):
    shop.db.upsert_user(1, "ref", "Ref")
    shop.db.upsert_user(2, "new", "New")
    assert shop.db.add_referral(1, 2)
    assert not shop.db.add_referral(2, 2)  # self-referral
    plan_id = shop.db.add_plan("p", 10, 30, 100000)
    first = run(shop.fulfil(paid_order(shop, 2, plan_id), 111))
    assert first.referral is not None
    referrer, code = first.referral
    assert referrer == 1 and shop.check_code(code, 1) == 10
    second = run(shop.fulfil(paid_order(shop, 2, plan_id), 111))
    assert second.referral is None
    assert shop.db.referral_stats(1) == (1, 1)


def test_free_order_does_not_reward_referrer(shop):
    shop.db.upsert_user(1, "ref", "Ref")
    shop.db.upsert_user(2, "new", "New")
    shop.db.add_referral(1, 2)
    shop.db.add_code("FREE", 100)
    plan_id = shop.db.add_plan("p", 10, 30, 100000)
    oid = shop.db.create_order(2, plan_id, "new", 100000)
    shop.db.set_order_discount(oid, "FREE", 0)
    assert shop.db.move_order(oid, "processing", ("draft",))
    assert run(shop.fulfil(oid, None)).referral is None


# ---- panel HTTP client ---------------------------------------------------------
def make_panel(handler):
    return Panel("https://panel.test/base/", "secret", transport=httpx.MockTransport(handler))


def test_panel_add_client_request():
    seen = {}

    def handler(request: httpx.Request):
        seen["url"] = str(request.url)
        seen["auth"] = request.headers["authorization"]
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"success": True, "msg": "", "obj": None})

    panel = make_panel(handler)
    run(panel.add_client({"email": "tg1_5"}, (3, 4)))
    assert seen["url"] == "https://panel.test/base/panel/api/clients/add"
    assert seen["auth"] == "Bearer secret"
    assert seen["body"] == {"client": {"email": "tg1_5"}, "inboundIds": [3, 4]}


def test_panel_get_client_shapes_and_errors():
    responses = iter(
        [
            httpx.Response(200, json={"success": True, "obj": {"client": {"email": "a", "totalGB": 5}, "inboundIds": [1]}}),
            httpx.Response(200, json={"success": True, "obj": {"email": "b", "totalGB": 6}}),
            httpx.Response(200, json={"success": False, "msg": "client not found"}),
            httpx.Response(401, text="unauthorized"),
        ]
    )
    panel = make_panel(lambda request: next(responses))
    assert run(panel.get_client("a")) == {"email": "a", "totalGB": 5}
    assert run(panel.get_client("b")) == {"email": "b", "totalGB": 6}
    with pytest.raises(PanelError, match="not found"):
        run(panel.get_client("c"))
    with pytest.raises(PanelError, match="API token"):
        run(panel.get_client("d"))


class ReplacingPanel:
    """The client endpoints of 3x-ui v3.11 over HTTP. Its update is not a partial one: every settable
    field takes the value sent, so one left out becomes false, 0 or "". Only the UUID ("id") is kept
    when left out, and a field of the wrong JSON type fails, as in the panel's Go binding."""

    REPLACED = {
        "enable": False, "totalGB": 0, "expiryTime": 0, "limitIp": 0, "limitHwid": 0, "tgId": 0, "comment": "",
        "flow": "", "group": "", "adTag": "", "reset": 0, "resetDay": 0, "resetWeekday": 0, "resetMax": 0,
    }
    TYPES = (("id", str), ("reverse", dict), ("allowedIPs", list))

    def __init__(self, record):
        self.record = dict(record)
        self.bodies = []

    def __call__(self, request):
        path = request.url.path
        if "/clients/get/" in path:
            return httpx.Response(200, json={"success": True, "obj": {"client": dict(self.record), "inboundIds": [1, 2]}})
        if "/clients/update/" in path:
            body = json.loads(request.content)
            self.bodies.append(body)
            wrong = [key for key, kind in self.TYPES if key in body and not isinstance(body[key], kind)]
            if wrong:
                return httpx.Response(200, json={"success": False, "msg": f"cannot unmarshal into .{wrong[0]}"})
            for key, empty in self.REPLACED.items():
                self.record[key] = body.get(key, empty)
            self.record["uuid"] = body.get("id") or self.record["uuid"]
        return httpx.Response(200, json={"success": True})


# What /clients/get returns for a customer: "id" is the row number and the VLESS id is "uuid".
STORED = {
    "id": 7, "email": "tg1_5", "uuid": "11111111-2222-3333-4444-555555555555", "subId": "abc", "flow": "",
    "reverse": "", "allowedIPs": "", "keepAlive": 0, "limitIp": 2, "limitHwid": 0, "totalGB": 50 * GB,
    "expiryTime": -30 * DAY_MS, "enable": True, "tgId": 1, "comment": "order 5", "group": "", "adTag": "",
    "reset": 0, "resetDay": 0, "resetWeekday": 0, "resetMax": 0, "trafficReset": "never", "trafficResetDay": 1,
    "createdAt": 1, "updatedAt": 2,
}


def shop_on(panel, ip_limit):
    db = DB(":memory:")
    db.upsert_user(1, "u", "U")
    plan = db.get_plan(db.add_plan("p", 20, 30, 1000))
    service = db.get_service(db.add_service(1, "tg1_5", "abc", plan["id"], is_trial=False))
    return Shop(load_config({**ENV, "IP_LIMIT": str(ip_limit)}), db, make_panel(panel)), plan, service


def test_taking_the_device_limit_off_keeps_the_client_on():
    # 1 Dec 2026: /applylimit sent limitIp alone, and the panel switched every limited customer off
    # and wiped their volume and expiry.
    panel = ReplacingPanel(STORED)
    shop, _, _ = shop_on(panel, 0)
    assert run(shop.clear_ip_limit()) == (1, 0, 0)
    assert panel.record == {**STORED, "limitIp": 0}
    assert panel.bodies[-1]["id"] == STORED["uuid"]


def test_setting_a_device_limit_keeps_the_client_on():
    panel = ReplacingPanel({**STORED, "limitIp": 0})
    shop, _, _ = shop_on(panel, 2)
    assert run(shop.apply_ip_limit()) == (1, 0, 0)
    assert panel.record == {**STORED, "limitIp": 2}


def test_renewal_changes_volume_and_time_and_keeps_the_rest():
    panel = ReplacingPanel({**STORED, "enable": False})
    shop, plan, service = shop_on(panel, 0)
    run(shop.renew_service(service, plan))
    assert panel.record == {**STORED, "totalGB": 20 * GB, "expiryTime": -60 * DAY_MS}


# ---- texts and bot wiring -------------------------------------------------------
def test_texts_render(shop):
    shop.db.upsert_user(10, "u", "U")
    plan_id = shop.db.add_plan("پلن <ویژه>", 50, 30, 150000)
    plan = shop.db.get_plan(plan_id)
    oid = shop.db.create_order(10, plan_id, "new", 150000)
    order = shop.db.get_order(oid)
    assert "&lt;ویژه&gt;" in T.order_summary(order, plan)
    assert "۱۵۰٬۰۰۰" in T.payment_info(150000, "6037", "علی")
    now = int(time.time() * 1000)
    st = compute_status({"up": GB, "total": 10 * GB, "expiryTime": now + 5 * DAY_MS, "enable": True}, now)
    assert "۹ گیگ" in T.service_info("x", st)
    assert T.stats_text(shop.db.stats())
    assert T.receipt_caption(order, plan, shop.db.get_user(10))


def test_bot_builds():
    from salesbot.bot import SalesBot

    cfg = load_config(ENV)
    db = DB(":memory:")
    panel = Panel(cfg.panel_url, cfg.panel_token)
    app = SalesBot(cfg, db, Shop(cfg, db, panel), panel).build()
    assert sum(len(handlers) for handlers in app.handlers.values()) >= 17
