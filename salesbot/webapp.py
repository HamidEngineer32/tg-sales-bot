"""Telegram Mini App: the customer page behind the bot's "Open" button.

A small aiohttp server runs inside the bot process. It serves the page in salesbot/static and a JSON
API for it. Every API request carries the Mini App's initData, which Telegram signs with the bot
token, so a user can only ever see their own subscriptions. Buying still happens in the bot chat:
the page asks the bot to post the order there.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import html
import json
import logging
import os
import shlex
import sqlite3
import ssl
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qsl

from aiohttp import web

from . import texts as T
from .logic import ServiceStatus, ShopError
from .panel import PanelError
from .utils import DAY_MS, fa, fmt_bytes, fmt_gb, jalali_date, now_ms, qr_svg, toman

if TYPE_CHECKING:
    from telegram import Bot

    from .bot import SalesBot

log = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).with_name("static")
INIT_DATA_MAX_AGE = 24 * 3600  # Telegram creates fresh initData every time the page is opened
ME_CACHE_SECONDS = 10  # /api/me asks the panel about every service, so repeat calls are cached briefly
ACTION_INTERVAL = 2.0  # minimum seconds between order/trial requests of one user

# Files served under /static/. Their URLs carry a content hash, so they can be cached for good.
ASSETS = {
    "app.css": "text/css; charset=utf-8",
    "app.js": "text/javascript; charset=utf-8",
    "go.js": "text/javascript; charset=utf-8",
    "go.css": "text/css; charset=utf-8",
    "vazirmatn-33.0.3.woff2": "font/woff2",
}
# The Iranian relay's health check (tools/relay_check.py) talks to /api/relay/*, with the RELAY_SECRET in
# an X-Relay-Secret header. Its setup script downloads the check and the panel's own xray from here.
TOOLS_DIR = Path(__file__).resolve().parent.parent / "tools"
RELAY_FILES = ("e2e_check.py", "relay_check.py")
XRAY_BINARY = Path("/usr/local/x-ui/bin/xray-linux-amd64")
RELAY_SETUP = r"""#!/usr/bin/env bash
# Installs the relay health check: every 10 minutes it connects through each config like a customer and
# reports to the bot, which tells the staff when a path breaks. Run as root on the Iranian relay server.
set -euo pipefail
BOT_URL=@BOT_URL@
SECRET=@SECRET@
DIR=/opt/zyron-relay
XRAY_RELEASE=https://github.com/XTLS/Xray-core/releases/latest/download/Xray-linux-64.zip

# fetch NAME FILE: download one of the bot's files, trying a few times (Cloudflare can fail now and then)
fetch() {
    local try
    for try in 1 2 3 4 5; do
        if curl -fsS --connect-timeout 20 --max-time 600 -H "X-Relay-Secret: $SECRET" -o "$2" "$BOT_URL/api/relay/files/$1"; then
            return 0
        fi
        echo "could not download $1 from the bot (try $try of 5)" >&2
        if ((try < 5)); then sleep 5; fi
    done
    return 1
}

command -v python3 >/dev/null || { apt-get update -qq && apt-get install -y -qq python3; }
mkdir -p "$DIR"
echo "downloading the check from the bot..."
fetch e2e_check.py "$DIR/e2e_check.py"
fetch relay_check.py "$DIR/relay_check.py"
echo "downloading xray from the bot (about 30 MB)..."
if ! fetch xray "$DIR/xray.new"; then
    echo "downloading xray from its GitHub release instead..."
    curl -fsSL --connect-timeout 20 --max-time 600 -o "$DIR/xray.zip" "$XRAY_RELEASE"
    python3 -m zipfile -e "$DIR/xray.zip" "$DIR/xray-zip"
    mv -f "$DIR/xray-zip/xray" "$DIR/xray.new"
    rm -rf "$DIR/xray.zip" "$DIR/xray-zip"
fi
chmod 755 "$DIR/xray.new"
mv -f "$DIR/xray.new" "$DIR/xray"
version=$("$DIR/xray" version)  # not piped into head: with pipefail, xray could die of SIGPIPE
echo "${version%%$'\n'*}"
(umask 077 && printf 'BOT_URL=%s\nRELAY_SECRET=%s\nXRAY=%s\n' "$BOT_URL" "$SECRET" "$DIR/xray" > /etc/zyron-relay.env)

cat > /etc/systemd/system/zyron-relay-check.service <<EOF
[Unit]
Description=ZYRON relay health check
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
EnvironmentFile=/etc/zyron-relay.env
ExecStart=/usr/bin/python3 $DIR/relay_check.py
TimeoutStartSec=600
EOF
cat > /etc/systemd/system/zyron-relay-check.timer <<'EOF'
[Unit]
Description=Run the ZYRON relay health check every 10 minutes

[Timer]
OnBootSec=2min
OnUnitActiveSec=10min

[Install]
WantedBy=timers.target
EOF
systemctl daemon-reload
systemctl enable --now zyron-relay-check.timer
echo "first check, about a minute..."
systemctl start zyron-relay-check.service || true
journalctl -u zyron-relay-check.service -n 15 --no-pager -o cat
"""
SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; connect-src 'self'; "
        "font-src 'self'; object-src 'none'; base-uri 'none'; form-action 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


class AuthError(Exception):
    pass


def check_init_data(init_data: str, bot_token: str, now: float | None = None, max_age: int = INIT_DATA_MAX_AGE) -> dict:
    """Validate Mini App initData and return the Telegram user in it.

    See https://core.telegram.org/bots/webapps#validating-data-received-via-the-mini-app
    Raises AuthError if the data is missing, was not signed with this bot's token, or is too old.
    """
    if not init_data or len(init_data) > 8192:
        raise AuthError("missing init data")
    try:
        fields = dict(parse_qsl(init_data, keep_blank_values=True, strict_parsing=True))
    except ValueError as exc:
        raise AuthError("malformed init data") from exc
    received = fields.pop("hash", "")
    check_string = "\n".join(f"{key}={value}" for key, value in sorted(fields.items()))
    secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    expected = hmac.new(secret, check_string.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected.encode(), received.encode()):
        raise AuthError("bad signature")
    try:
        auth_date = int(fields.get("auth_date", ""))
        user = json.loads(fields["user"])
        user["id"] = int(user["id"])
    except (KeyError, TypeError, ValueError) as exc:
        raise AuthError("no user in init data") from exc
    if (time.time() if now is None else now) - auth_date > max_age:
        raise AuthError("init data expired")
    return user


def telegram_link(value: str) -> str:
    """'@name' or a t.me link -> 'https://t.me/...'; anything else -> ''."""
    value = value.strip()
    for prefix in ("https://t.me/", "http://t.me/", "t.me/"):
        if value.startswith(prefix) and len(value) > len(prefix):
            return "https://t.me/" + value[len(prefix) :]
    if value.startswith("@") and len(value) > 1:
        return "https://t.me/" + value[1:]
    return ""


def qr_data_uri(text: str) -> str:
    return "data:image/svg+xml;base64," + base64.b64encode(qr_svg(text).encode()).decode()


def service_view(
    service: sqlite3.Row, plan: sqlite3.Row | None, status: ServiceStatus | None, link: str, trial_days: int
) -> dict[str, Any]:
    """What the page shows for one subscription. Numbers are formatted here, in Persian."""
    view: dict[str, Any] = {
        "id": service["id"],
        "title": T.plan_title(plan, service),
        "trial": bool(service["is_trial"]),
        "link": link,
        "sub_id": service["sub_id"],
        "qr": qr_data_uri(link),
    }
    if status is None:  # the panel did not answer
        view["state"] = "unknown"
        return view
    expired = status.expiry > 0 and status.days_left == 0
    depleted = status.total > 0 and (status.remaining or 0) <= 0
    if expired or depleted:
        view["state"] = "ended"  # 3x-ui also disables such clients, so check this before "off"
    elif not status.enabled:
        view["state"] = "off"
    elif status.expiry < 0:
        view["state"] = "waiting"  # the clock starts on first use
    else:
        view["state"] = "active"
    view["used"] = fmt_bytes(status.used)
    if status.total > 0:
        remaining = status.remaining or 0
        view.update(total=fmt_bytes(status.total), remaining=fmt_bytes(remaining), left=round(remaining / status.total, 4))
    else:
        view.update(total=None, remaining=None, left=1.0)  # unlimited traffic
    if status.expiry > 0:
        view["expiry"] = jalali_date(status.expiry)
        view["days_left"] = fa(status.days_left)
        view["days_left_n"] = status.days_left
        days = trial_days if service["is_trial"] else (int(plan["days"]) if plan is not None else 0)
        if days > 0:
            view["time_left"] = round(min(1.0, max(0.0, (status.expiry - now_ms()) / (days * DAY_MS))), 4)
    elif status.expiry < 0:
        view["waiting_days"] = fa(status.delayed_days)
    return view


def plan_view(plan: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": plan["id"],
        "title": plan["title"],
        "gb": fmt_gb(float(plan["gb"])),
        "days": fa(plan["days"]),
        "price": toman(int(plan["price"])),
        "free": int(plan["price"]) == 0,
    }


def default_logo(brand: str) -> bytes:
    letter = html.escape((brand.strip()[:1] or "V").upper())
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 96 96"><defs>'
        '<linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#22D3EE"/>'
        '<stop offset=".5" stop-color="#3B82F6"/><stop offset="1" stop-color="#A855F7"/></linearGradient></defs>'
        '<rect width="96" height="96" fill="#0B1024"/>'
        '<circle cx="48" cy="48" r="40" fill="none" stroke="url(#g)" stroke-width="5"/>'
        '<text x="48" y="63" font-family="system-ui,sans-serif" font-size="42" font-weight="700" '
        f'text-anchor="middle" fill="url(#g)">{letter}</text></svg>'
    ).encode()


def relay_setup_script(bot_url: str, secret: str) -> str:
    """The shell script that installs the health check on the relay (served at /api/relay/setup)."""
    return RELAY_SETUP.replace("@BOT_URL@", shlex.quote(bot_url)).replace("@SECRET@", shlex.quote(secret))


def _json(data: dict, status: int = 200) -> web.Response:
    return web.json_response(
        data, status=status, headers={"Cache-Control": "no-store"}, dumps=lambda obj: json.dumps(obj, ensure_ascii=False)
    )


def _int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None


async def _add_security_headers(request: web.Request, response: web.StreamResponse) -> None:
    for key, value in SECURITY_HEADERS.items():
        response.headers.setdefault(key, value)


class MiniApp:
    def __init__(self, salesbot: SalesBot):
        self.sb = salesbot
        self.cfg = salesbot.cfg
        self.db = salesbot.db
        self.shop = salesbot.shop
        self.bot: Bot | None = None
        self._runner: web.AppRunner | None = None
        self._logo: tuple[bytes, str] | None = None
        self._logo_task: asyncio.Task | None = None
        self._me_cache: dict[int, tuple[float, dict]] = {}
        self._last_action: dict[int, float] = {}
        self._assets = {name: (STATIC_DIR / name).read_bytes() for name in ASSETS}
        digest = hashlib.sha256(b"".join(self._assets[name] for name in sorted(self._assets)))
        self.version = digest.hexdigest()[:12]
        self._templates = {name: (STATIC_DIR / name).read_text("utf-8") for name in ("index.html", "go.html")}

    # ---- lifecycle ---------------------------------------------------------
    def build(self) -> web.Application:
        app = web.Application(client_max_size=64 * 1024)
        app.on_response_prepare.append(_add_security_headers)
        app.router.add_get("/", self.index)
        app.router.add_get("/go", self.go)
        app.router.add_get("/static/{name}", self.asset)
        app.router.add_get("/logo", self.logo)
        app.router.add_get("/healthz", self.health)
        app.router.add_get("/api/me", self.api_me)
        app.router.add_post("/api/order", self.api_order)
        app.router.add_post("/api/trial", self.api_trial)
        app.router.add_get("/api/relay/config", self.relay_config)
        app.router.add_post("/api/relay/report", self.relay_report)
        app.router.add_get("/api/relay/setup", self.relay_setup)
        app.router.add_get("/api/relay/files/{name}", self.relay_file)
        return app

    async def start(self, bot: Bot) -> None:
        self.bot = bot
        ssl_context = None
        if self.cfg.webapp_cert:
            ssl_context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
            ssl_context.load_cert_chain(self.cfg.webapp_cert, self.cfg.webapp_key)
        self._runner = web.AppRunner(self.build(), access_log=None)
        await self._runner.setup()
        site = web.TCPSite(self._runner, self.cfg.webapp_host, self.cfg.webapp_port, ssl_context=ssl_context)
        try:
            await site.start()
        except BaseException:
            await self._runner.cleanup()
            self._runner = None
            raise
        self._logo_task = asyncio.create_task(self._load_logo())

    async def stop(self) -> None:
        if self._logo_task:
            self._logo_task.cancel()
        if self._runner:
            await self._runner.cleanup()
            self._runner = None

    async def _load_logo(self) -> None:
        """Use the bot's profile photo as the page logo."""
        try:
            photos = await self.bot.get_user_profile_photos(self.bot.id, limit=1)
            if not photos.photos:
                return
            sizes = photos.photos[0]
            size = min((s for s in sizes if s.width >= 160), key=lambda s: s.width, default=sizes[-1])
            file = await self.bot.get_file(size.file_id)
            self._logo = (bytes(await file.download_as_bytearray()), "image/jpeg")
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # the default logo is fine
            log.info("mini app: using the default logo (%s)", exc)

    # ---- pages and files ---------------------------------------------------
    def _page(self, name: str) -> web.Response:
        values = {
            "brand": html.escape(self.cfg.brand),
            "bot": html.escape(self.bot.username if self.bot else ""),
            "sub": html.escape(self.cfg.sub_url_prefix),
            "v": self.version,
        }
        text = self._templates[name]
        for key, value in values.items():
            text = text.replace("{{" + key + "}}", value)
        return web.Response(text=text, content_type="text/html", headers={"Cache-Control": "no-cache"})

    async def index(self, request: web.Request) -> web.Response:
        return self._page("index.html")

    async def go(self, request: web.Request) -> web.Response:
        return self._page("go.html")

    async def asset(self, request: web.Request) -> web.Response:
        name = request.match_info["name"]
        if name not in self._assets:
            raise web.HTTPNotFound()
        return web.Response(
            body=self._assets[name],
            headers={"Content-Type": ASSETS[name], "Cache-Control": "public, max-age=31536000, immutable"},
        )

    async def logo(self, request: web.Request) -> web.Response:
        body, content_type = self._logo or (default_logo(self.cfg.brand), "image/svg+xml")
        return web.Response(body=body, headers={"Content-Type": content_type, "Cache-Control": "public, max-age=3600"})

    async def health(self, request: web.Request) -> web.Response:
        return web.Response(text="ok", headers={"Cache-Control": "no-store"})

    # ---- the Iranian relay's health check ----------------------------------
    def _relay_allowed(self, request: web.Request) -> bool:
        secret = self.cfg.relay_secret
        given = request.headers.get("X-Relay-Secret", "")
        return bool(secret) and hmac.compare_digest(given.encode(), secret.encode())

    async def relay_config(self, request: web.Request) -> web.Response:
        if not self._relay_allowed(request):
            raise web.HTTPNotFound()
        try:
            return _json(await self.sb.relay_config())
        except (PanelError, ShopError) as exc:
            log.warning("relay: no monitoring subscription: %s", exc)
            return _json({"error": str(exc)}, 503)

    async def relay_report(self, request: web.Request) -> web.Response:
        if not self._relay_allowed(request):
            raise web.HTTPNotFound()
        try:
            report = await request.json()
        except ValueError:
            return _json({"error": "not JSON"}, 400)
        if not isinstance(report, dict):
            return _json({"error": "not a report"}, 400)
        await self.sb.relay_report(self.bot, report)
        return _json({"ok": True})

    async def relay_setup(self, request: web.Request) -> web.Response:
        if not self._relay_allowed(request):
            raise web.HTTPNotFound()
        script = relay_setup_script(self.cfg.webapp_url.rstrip("/"), self.cfg.relay_secret)
        return web.Response(text=script, content_type="text/plain", headers={"Cache-Control": "no-store"})

    async def relay_file(self, request: web.Request) -> web.StreamResponse:
        if not self._relay_allowed(request):
            raise web.HTTPNotFound()
        name = request.match_info["name"]
        path = XRAY_BINARY if name == "xray" else TOOLS_DIR / name if name in RELAY_FILES else None
        if path is None:
            raise web.HTTPNotFound()
        if not (os.access(path, os.R_OK) and path.is_file()):  # os.access first: it never raises
            return _json({"error": f"{path} is missing, or the bot cannot read it"}, 503)
        return web.FileResponse(path, headers={"Cache-Control": "no-store", "Content-Type": "application/octet-stream"})

    # ---- API ---------------------------------------------------------------
    def _user(self, request: web.Request) -> dict:
        scheme, _, data = request.headers.get("Authorization", "").partition(" ")
        if scheme.lower() != "tma":
            raise AuthError("missing init data")
        return check_init_data(data.strip(), self.cfg.bot_token)

    def _allow_action(self, user_id: int) -> bool:
        now = time.monotonic()
        if now - self._last_action.get(user_id, -ACTION_INTERVAL) < ACTION_INTERVAL:
            return False
        if len(self._last_action) > 5000:
            self._last_action = {k: v for k, v in self._last_action.items() if now - v < ACTION_INTERVAL}
        self._last_action[user_id] = now
        return True

    async def api_me(self, request: web.Request) -> web.Response:
        try:
            user = self._user(request)
        except AuthError as exc:
            return _json({"error": "auth", "detail": str(exc)}, 401)
        now = time.monotonic()
        cached = self._me_cache.get(user["id"])
        if cached and now - cached[0] < ME_CACHE_SECONDS:
            return _json(cached[1])
        payload = await self.me(user)
        if len(self._me_cache) > 2000:
            self._me_cache = {k: v for k, v in self._me_cache.items() if now - v[0] < ME_CACHE_SECONDS}
        self._me_cache[user["id"]] = (now, payload)
        return _json(payload)

    async def me(self, user: dict) -> dict[str, Any]:
        user_id = user["id"]
        row = self.db.get_user(user_id)
        services = self.db.user_services(user_id)
        statuses = await asyncio.gather(*(self.shop.status(s) for s in services), return_exceptions=True)
        views = []
        for service, status in zip(services, statuses):
            if isinstance(status, BaseException):
                log.info("mini app: status of %s failed: %s", service["email"], status)
                status = None
            plan = self.db.get_plan(service["plan_id"]) if service["plan_id"] else None
            views.append(service_view(service, plan, status, self.shop.sub_link(service), self.cfg.trial_days))
        order = {"active": 0, "waiting": 1, "unknown": 2, "off": 3, "ended": 4}
        views.sort(key=lambda v: (order[v["state"]], -v["id"]))
        bot_name = self.bot.username if self.bot else ""
        joined, bought = self.db.referral_stats(user_id)
        return {
            "brand": self.cfg.brand,
            "bot": bot_name,
            "name": user.get("first_name") or "",
            "started": row is not None,
            "support": telegram_link(self.cfg.support),
            "support_text": self.cfg.support,
            "channel": telegram_link(self.cfg.channel_link),
            "trial": {
                "available": self.cfg.trial_enabled and not (row is not None and row["trial_used"]),
                "gb": fmt_gb(self.cfg.trial_gb),
                "days": fa(self.cfg.trial_days),
            },
            "services": views,
            "plans": [plan_view(p) for p in self.db.list_plans()],
            "devices": self.cfg.ip_limit,
            "usdt": self.shop.usdt_ready(),
            "renew_offer": self._renew_offer(user_id),
            "devices_text": fa(self.cfg.ip_limit),
            "referral": {
                "link": f"https://t.me/{bot_name}?start=ref_{user_id}",
                "joined": fa(joined),
                "bought": fa(bought),
                "percent": self.cfg.referral_percent,
                "percent_text": fa(self.cfg.referral_percent),
                "codes": [{"code": c["code"], "percent": fa(c["percent"])} for c in self.db.user_reward_codes(user_id)],
            },
        }

    def _renew_offer(self, user_id: int) -> str:
        """The renewal discount waiting for this user, as Persian text ("" if none)."""
        code = self.db.renewal_code(user_id)
        return fa(code["percent"]) if code is not None else ""

    async def _action_body(self, request: web.Request) -> tuple[dict | None, dict, web.Response | None]:
        try:
            user = self._user(request)
        except AuthError as exc:
            return None, {}, _json({"error": "auth", "detail": str(exc)}, 401)
        if not self._allow_action(user["id"]):
            return None, {}, _json({"error": "slow"}, 429)
        try:
            body = await request.json()
        except (ValueError, UnicodeDecodeError):
            body = {}
        return user, body if isinstance(body, dict) else {}, None

    async def api_order(self, request: web.Request) -> web.Response:
        user, body, error = await self._action_body(request)
        if error:
            return error
        plan_id = _int(body.get("plan_id"))
        service_id = _int(body.get("service_id")) if body.get("service_id") is not None else None
        if plan_id is None or (body.get("service_id") is not None and service_id is None):
            return _json({"error": "bad"}, 400)
        result = await self.sb.app_order(self.bot, user["id"], plan_id, service_id)
        return _json(result)

    async def api_trial(self, request: web.Request) -> web.Response:
        user, _, error = await self._action_body(request)
        if error:
            return error
        result = await self.sb.app_trial(self.bot, user["id"])
        self._me_cache.pop(user["id"], None)
        return _json(result)
