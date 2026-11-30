"""Health reports from the Iranian relay: the endpoints it uses, the staff alerts, /tunnels and the check script."""

import asyncio
import importlib.util
import json
import subprocess
import sys
import urllib.error
from pathlib import Path

import pytest

from salesbot import texts as T
from salesbot import webapp
from salesbot.bot import RELAY_MONITOR_EMAIL, RELAY_REPORT_KEY, RELAY_TRAFFIC_KEY
from salesbot.config import ConfigError, load_config
from salesbot.traffic import GB

from test_flows import ADMIN, USER, Harness
from test_webapp import WEBAPP, client_for

REVIEWER = 222
SECRET = "0123456789abcdef0123456789abcdef"
ENV = {**WEBAPP, "RELAY_SECRET": SECRET, "REVIEWER_IDS": str(REVIEWER)}
TOOLS = Path(__file__).resolve().parent.parent / "tools"


def run(coro):
    return asyncio.run(coro)


def relay(headers=None):
    return {"X-Relay-Secret": SECRET, **(headers or {})}


def report(*checks, error=None):
    body = {"checks": [{"name": n, "target": "1.2.3.4:443", "ok": ok, "detail": d} for n, ok, d in checks]}
    if error:
        body = {"error": error}
    return body


def texts(h, chat):
    return [p["text"] for p in h.tg.sent("sendMessage", chat)]


def test_relay_settings():
    env = {"BOT_TOKEN": "1:a", "ADMIN_IDS": "1", "PANEL_URL": "https://x/", "PANEL_TOKEN": "t", "SUB_URL_PREFIX": "https://s/", "CARD_NUMBER": "1"}
    assert load_config(env).relay_secret == ""
    cfg = load_config({**env, **WEBAPP, "RELAY_SECRET": SECRET, "RELAY_STALE_MINUTES": "45"})
    assert (cfg.relay_secret, cfg.relay_stale_minutes, cfg.relay_traffic_both) == (SECRET, 45, False)
    assert load_config({**env, **WEBAPP, "RELAY_SECRET": SECRET, "RELAY_TRAFFIC_COUNT": "Both"}).relay_traffic_both
    for bad in (
        {**WEBAPP, "RELAY_SECRET": "short"},
        {"RELAY_TRAFFIC_COUNT": "all"},
        {"RELAY_SECRET": SECRET},  # nothing to report to
        {**WEBAPP, "RELAY_SECRET": SECRET, "RELAY_STALE_MINUTES": "5"},
    ):
        with pytest.raises(ConfigError):
            load_config({**env, **bad})


def test_endpoints_need_the_secret_and_make_the_monitoring_client(tmp_path, monkeypatch):
    async def scenario():
        async with Harness(env=ENV) as h:
            client = await client_for(h)
            try:
                for headers in ({}, {"X-Relay-Secret": "wrong"}, {"X-Relay-Secret": SECRET[:-1]}):
                    assert (await client.get("/api/relay/config", headers=headers)).status == 404
                    assert (await client.post("/api/relay/report", json={}, headers=headers)).status == 404
                    assert (await client.get("/api/relay/setup", headers=headers)).status == 404
                    assert (await client.get("/api/relay/files/relay_check.py", headers=headers)).status == 404
                assert not h.panel.clients

                config = await (await client.get("/api/relay/config", headers=relay())).json()
                monitor = h.panel.clients[RELAY_MONITOR_EMAIL]
                assert config["subscription"] == "https://sub.example.com:2096/s/" + monitor["subId"]
                assert (monitor["limitIp"], monitor["totalGB"], monitor["expiryTime"], monitor["enable"]) == (0, 0, 0, True)
                assert config["bytes"] == 300_000 and config["min_speed"] == 50_000
                again = await (await client.get("/api/relay/config", headers=relay())).json()
                assert again["subscription"] == config["subscription"]  # the same client, not a second one

                del h.panel.clients[RELAY_MONITOR_EMAIL]  # deleted in the panel: made again
                remade = await (await client.get("/api/relay/config", headers=relay())).json()
                assert remade["subscription"].endswith(h.panel.clients[RELAY_MONITOR_EMAIL]["subId"])
                h.panel.clients.clear()
                h.panel.fail = True
                failed = await client.get("/api/relay/config", headers=relay())
                assert failed.status == 503 and "panel down" in (await failed.json())["error"]

                setup = await client.get("/api/relay/setup", headers=relay())
                script = await setup.text()
                assert setup.status == 200 and setup.headers["Cache-Control"] == "no-store"
                assert "BOT_URL=https://app.example.com\n" in script and f"SECRET={SECRET}\n" in script
                assert "zyron-relay-check.timer" in script and "/api/relay/files/$1" in script and "fetch xray" in script
                assert "| head" not in script  # with pipefail, what writes into head can die of SIGPIPE
                assert subprocess.run(["bash", "-n"], input=script, text=True).returncode == 0

                for name in ("relay_check.py", "e2e_check.py"):
                    response = await client.get(f"/api/relay/files/{name}", headers=relay())
                    assert response.status == 200 and await response.read() == (TOOLS / name).read_bytes()
                assert (await client.get("/api/relay/files/..%2Fsalesbot%2Fbot.py", headers=relay())).status == 404
                missing = await client.get("/api/relay/files/xray", headers=relay())  # no x-ui here
                assert missing.status == 503 and "cannot read it" in (await missing.json())["error"]
                fake_xray = tmp_path / "xray"
                fake_xray.write_bytes(b"\x7fELF fake")
                monkeypatch.setattr(webapp, "XRAY_BINARY", fake_xray)
                response = await client.get("/api/relay/files/xray", headers=relay())
                assert response.status == 200 and await response.read() == b"\x7fELF fake"

                assert (await client.post("/api/relay/report", data="nope", headers=relay())).status == 400
                assert (await client.post("/api/relay/report", json=[1], headers=relay())).status == 400
            finally:
                await client.close()

        async with Harness(env=WEBAPP) as h:  # RELAY_SECRET not set: nothing there
            client = await client_for(h)
            try:
                assert (await client.get("/api/relay/config", headers={"X-Relay-Secret": ""})).status == 404
            finally:
                await client.close()

    run(scenario())


def test_staff_hear_when_a_path_breaks_and_comes_back():
    async def scenario():
        async with Harness(env=ENV) as h:
            client = await client_for(h)
            try:
                async def post(body):
                    response = await client.post("/api/relay/report", json=body, headers=relay())
                    assert response.status == 200 and (await response.json()) == {"ok": True}

                await post(report(("ZYRON-Tunnel", True, "page 204, 300 KB download 5.0 MB/s"), ("S2-reality", True, "ok")))
                assert not h.tg.sent("sendMessage")

                await post(report(("ZYRON-Tunnel", True, "ok"), ("S2-reality", False, "curl: (28) Operation timed out")))
                for chat in (ADMIN, REVIEWER):
                    alert = texts(h, chat)[-1]
                    assert "یه مسیر از سرور ایرانی کار نمی‌کنه" in alert and "S2-reality" in alert and "timed out" in alert
                    assert "مسیرهای سالم: <b>ZYRON-Tunnel</b>" in alert
                await post(report(("ZYRON-Tunnel", True, "ok"), ("S2-reality", False, "still down")))
                assert len(texts(h, ADMIN)) == 1  # told once

                await post(report(("ZYRON-Tunnel", True, "ok"), ("S2-reality", True, "page 204, 300 KB download 4.2 MB/s")))
                back = texts(h, REVIEWER)[-1]
                assert "مسیر دوباره کار می‌کنه" in back and "S2-reality" in back

                await post(report(error="URLError: subscription unreachable"))
                assert "خطا داد" in texts(h, ADMIN)[-1] and "subscription unreachable" in texts(h, ADMIN)[-1]
                assert len(texts(h, REVIEWER)) == 2  # check errors go to admins only
                await post({"checks": []})  # an empty subscription is an error too, already reported
                assert len(texts(h, ADMIN)) == 3
                await post(report(("ZYRON-Tunnel", False, "down"), ("S2-reality", False, "down")))
                assert texts(h, ADMIN)[-2] == T.RELAY_FIXED and "هیچ مسیر سالمی نمونده" in texts(h, ADMIN)[-1]
            finally:
                await client.close()

    run(scenario())


def test_watchdog_and_tunnels_command():
    async def scenario():
        async with Harness(env=ENV) as h:
            await h.text(ADMIN, "/start")
            await h.text(ADMIN, "/tunnels")
            assert texts(h, ADMIN)[-1] == T.RELAY_NO_REPORT
            await h.bot._check_relay_reports(h.app.bot)  # never set up: quiet
            assert len(texts(h, ADMIN)) == 2

            await h.bot.relay_report(h.app.bot, report(("ZYRON-Tunnel", True, "page 204"), ("S2-reality", False, "timed out")))
            await h.text(REVIEWER, "/tunnels")
            status = texts(h, REVIEWER)[-1]
            assert "مسیرهای سرور ایرانی" in status and "✅ <b>ZYRON-Tunnel</b>: page 204" in status
            assert "❌ <b>S2-reality</b>: timed out" in status and "۰ دقیقه پیش" in status
            calls = len(h.tg.calls)
            await h.text(USER, "/tunnels")  # staff only
            assert len(h.tg.calls) == calls

            saved = json.loads(h.db.get_setting(RELAY_REPORT_KEY)["value"])
            saved["at"] -= 31 * 60
            h.db.set_setting(RELAY_REPORT_KEY, json.dumps(saved))
            await h.bot._check_relay_reports(h.app.bot)
            await h.bot._check_relay_reports(h.app.bot)
            stale = [t for t in texts(h, ADMIN) if "گزارشی نمی‌رسه" in t]
            assert len(stale) == 1 and "۳۱ دقیقه" in stale[0]
            assert not any("گزارشی نمی‌رسه" in t for t in texts(h, REVIEWER))
            await h.bot.relay_report(h.app.bot, report(("ZYRON-Tunnel", True, "ok"), ("S2-reality", False, "timed out")))
            assert texts(h, ADMIN)[-1] == T.RELAY_BACK

        async with Harness() as h:
            await h.text(ADMIN, "/tunnels")
            assert texts(h, ADMIN)[-1] == T.RELAY_OFF

    run(scenario())


def load_relay_check():
    spec = importlib.util.spec_from_file_location("relay_check", TOOLS / "relay_check.py")
    module = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(TOOLS))
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path.remove(str(TOOLS))
    return module


def test_check_script_retries_and_reports(monkeypatch, capsys):
    rc = load_relay_check()
    monkeypatch.setattr(rc, "RETRY_AFTER", 0)
    monkeypatch.setattr(rc, "traffic_counters", lambda: None)
    links = ["vless://u@1.2.3.4:443?type=ws&security=tls&sni=a.example#ZYRON-Tunnel", "vless://u@1.2.3.4:443?security=reality#S2"]
    monkeypatch.setattr(rc.e2e, "fetch_links", lambda url: links if url == "https://sub/x" else [])
    attempts = []

    def check(outbound, download, label, min_speed):
        attempts.append((outbound["settings"]["vnext"][0]["port"], download, label, min_speed))
        if len(attempts) == 2:  # the second config fails once, then works
            return False, "curl: (28) timed out"
        return True, "page 204"

    monkeypatch.setattr(rc.e2e, "check", check)
    checks = rc.run_checks({"subscription": "https://sub/x", "bytes": 200_000, "min_speed": 1000})
    assert [(c["name"], c["ok"]) for c in checks] == [("ZYRON-Tunnel", True), ("S2", True)]
    assert len(attempts) == 3 and attempts[0][1:] == ("https://speed.cloudflare.com/__down?bytes=200000", "200 KB", 1000)

    sent = []
    monkeypatch.setenv("BOT_URL", "https://bot")
    monkeypatch.setenv("RELAY_SECRET", SECRET)
    monkeypatch.setattr(rc, "call", lambda path, payload=None: sent.append((path, payload)) or {"subscription": "https://sub/x"})
    rc.main()
    assert [p for p, _ in sent] == ["/api/relay/config", "/api/relay/report"] and len(sent[1][1]["checks"]) == 2

    def broken(outbound, *args):
        raise FileNotFoundError("xray")

    monkeypatch.setattr(rc.e2e, "check", broken)
    sent.clear()
    rc.main()
    assert sent[-1][1] == {"error": "FileNotFoundError: xray"}

    # the server's traffic counters go along with every report, a failed one too
    monkeypatch.setattr(rc, "traffic_counters", lambda: {"iface": "eth0", "rx": 5, "tx": 4})
    sent.clear()
    rc.main()
    assert sent[-1][1] == {"error": "FileNotFoundError: xray", "net": {"iface": "eth0", "rx": 5, "tx": 4}}
    assert "NET  eth0" in capsys.readouterr().out


DEV = """Inter-|   Receive                                                |  Transmit
 face |bytes    packets errs drop fifo frame compressed multicast|bytes    packets errs drop fifo colls carrier compressed
    lo: 9000000      90    0    0    0     0          0         0  9000000      90    0    0    0     0       0          0
  eth0: 5000000000 4000000    0    0    0     0          0         0 4600000000 3900000    0    0    0     0       0          0
  eth1:     1200      10    0    0    0     0          0         0      800       9    0    0    0     0       0          0
"""
ROUTE = """Iface\tDestination\tGateway \tFlags\tRefCnt\tUse\tMetric\tMask\t\tMTU\tWindow\tIRTT
eth1\t00000000\t0101A8C0\t0003\t0\t0\t200\t00000000\t0\t0\t0
eth0\t00000000\t01046B57\t0003\t0\t0\t100\t00000000\t0\t0\t0
eth0\t00046B57\t00000000\t0001\t0\t0\t100\t00FFFFFF\t0\t0\t0
"""


def test_check_script_reads_the_traffic_counters(tmp_path):
    rc = load_relay_check()
    dev, route = tmp_path / "dev", tmp_path / "route"
    dev.write_text(DEV)
    route.write_text(ROUTE)
    assert rc.default_interface(str(route)) == "eth0"  # the default route with the lowest metric
    assert rc.traffic_counters(str(dev), str(route)) == {"iface": "eth0", "rx": 5_000_000_000, "tx": 4_600_000_000}
    route.write_text(ROUTE.splitlines()[0] + "\n")  # no default route: the busiest interface, never lo
    assert rc.default_interface(str(route)) is None
    assert rc.traffic_counters(str(dev), str(route))["iface"] == "eth0"
    assert rc.traffic_counters(str(dev), str(tmp_path / "missing"))["iface"] == "eth0"
    assert rc.traffic_counters(str(tmp_path / "missing"), str(route)) is None
    dev.write_text("\n".join(DEV.splitlines()[:3]) + "\n")  # only lo
    assert rc.traffic_counters(str(dev), str(route)) is None
    dev.write_text(DEV.replace("5000000000", "five"))
    assert rc.traffic_counters(str(dev), str(route)) is None


class FakeResponse:
    def __init__(self, body):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        return self.body


def test_check_script_tries_the_bot_again(monkeypatch):
    rc = load_relay_check()
    monkeypatch.setattr(rc, "RETRY_AFTER", 0)
    monkeypatch.setenv("BOT_URL", "https://bot/")
    monkeypatch.setenv("RELAY_SECRET", SECRET)
    answers = []

    def urlopen(request, timeout):
        assert request.full_url == "https://bot/api/relay/config" and request.get_header("X-relay-secret") == SECRET
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return FakeResponse(answer)

    monkeypatch.setattr(rc.urllib.request, "urlopen", urlopen)
    down = urllib.error.HTTPError("https://bot/api/relay/config", 521, "Web Server Is Down", {}, None)
    answers[:] = [down, urllib.error.URLError("timed out"), b'{"subscription": "x"}']
    assert rc.call("/api/relay/config") == {"subscription": "x"} and not answers  # Cloudflare failed twice
    answers[:] = [down, down, down]
    with pytest.raises(urllib.error.HTTPError):
        rc.call("/api/relay/config")
    wrong = urllib.error.HTTPError("https://bot/api/relay/config", 404, "Not Found", {}, None)
    answers[:] = [wrong, b"{}"]
    with pytest.raises(urllib.error.HTTPError):
        rc.call("/api/relay/config")  # a wrong secret: not tried again
    assert answers == [b"{}"]


def test_traffic_allowance_from_the_relay_counters():
    async def scenario():
        async with Harness(env=ENV) as h:
            client = await client_for(h)
            try:
                async def post(rx_gb, tx_gb, **extra):
                    body = {**report(("ZYRON-Tunnel", True, "ok")), "net": {"iface": "eth0", "rx": int(rx_gb * GB), "tx": int(tx_gb * GB)}}
                    response = await client.post("/api/relay/report", json={**body, **extra}, headers=relay())
                    assert response.status == 200

                await h.text(ADMIN, "/start")
                await h.text(ADMIN, "/traffic")
                first = texts(h, ADMIN)[-1]
                assert "هنوز نمی‌دونه" in first and T.RELAY_TRAFFIC_NOT_COUNTING in first

                await post(5.0, 4.6)
                await h.text(REVIEWER, "/traffic")  # reviewers can look
                assert "هنوز نمی‌دونه" in texts(h, REVIEWER)[-1] and T.RELAY_TRAFFIC_NOT_COUNTING not in texts(h, REVIEWER)[-1]
                await h.text(REVIEWER, "/traffic 4.63 50")  # but not set
                assert texts(h, REVIEWER)[-1] == T.RELAY_TRAFFIC_ADMIN_ONLY
                calls = len(h.tg.calls)
                await h.text(USER, "/traffic")  # staff only
                assert len(h.tg.calls) == calls
                for unclear in ("/traffic 50", "/traffic 50 4.63", "/traffic abc"):
                    await h.text(ADMIN, unclear)
                    assert texts(h, ADMIN)[-1] == T.RELAY_TRAFFIC_USAGE
                assert "sync" not in json.loads(h.db.get_setting(RELAY_TRAFFIC_KEY)["value"])

                await h.text(ADMIN, "/traffic 40 / 50 GB")
                status = texts(h, ADMIN)[-1]
                assert "۴۰ از ۵۰ گیگ (۸۰٪)" in status and "مونده: ۱۰ گیگ" in status and "هنوز زوده" in status
                assert "حساب خود ربات" not in status  # the first numbers: nothing to compare with

                before = len(texts(h, ADMIN))
                await post(6.0, 5.4)  # 1 GB more: 82%, and 70% was passed before the numbers came
                assert len(texts(h, ADMIN)) == before
                await post(8.0, 7.4)  # 3 GB more came in since the numbers (the busier direction): 86%
                alert = texts(h, ADMIN)[-1]
                assert "به ۸۵٪ رسید" in alert and "۴۳ از ۵۰ گیگ" in alert and "/traffic" in alert
                assert not any("ترافیک" in t and "رسید" in t for t in texts(h, REVIEWER))  # admins only
                await post(8.1, 7.5)
                assert len(texts(h, ADMIN)) == before + 1  # told once

                await h.text(REVIEWER, "/tunnels")
                assert "📊 ترافیک: ۴۳.۱ از ۵۰ گیگ (۸۶٪)" in texts(h, REVIEWER)[-1]
                await h.text(REVIEWER, "/stats")  # the staff's counts say what is left too
                assert "ترافیک سرور ایرانی: ۴۳.۱ از ۵۰ گیگ (۸۶٪)، مونده: ۶.۹ گیگ" in texts(h, REVIEWER)[-1]
                assert "دریافتی" not in texts(h, REVIEWER)[-1]
                await h.text(ADMIN, "/stats")
                assert "مونده: ۶.۹ گیگ" in texts(h, ADMIN)[-1] and "دریافتی" in texts(h, ADMIN)[-1]

                # a report of a failed check still counts the traffic; nonsense counters are ignored
                response = await client.post(
                    "/api/relay/report", json={"error": "boom", "net": {"rx": int(15.1 * GB), "tx": int(14 * GB)}}, headers=relay()
                )
                assert response.status == 200
                messages = texts(h, ADMIN)[before + 1 :]
                assert any("تموم شده" in t for t in messages) and any("خطا داد" in t for t in messages)
                for nonsense in ({"rx": "x", "tx": 1}, {"rx": -5, "tx": 1}, {"tx": 1}, "eth0", None):
                    await post(0, 0, net=nonsense)
                assert json.loads(h.db.get_setting(RELAY_TRAFFIC_KEY)["value"])["rx"] == int(15.1 * GB)

                # new numbers after buying traffic; the bot's own estimate is shown next to them
                await h.text(ADMIN, "/traffic ۵۰٫۲ ۵۵۰")
                status = texts(h, ADMIN)[-1]
                assert "۵۰.۲ از ۵۵۰ گیگ (۹٪)" in status and "حساب خود ربات تا قبل از این عددها: ۵۰.۱ گیگ" in status

                # numbers that are 26 days old: a package bought then is about to expire, so the admins are asked again
                saved = json.loads(h.db.get_setting(RELAY_TRAFFIC_KEY)["value"])
                saved["sync"]["at"] -= 26 * 86400
                h.db.set_setting(RELAY_TRAFFIC_KEY, json.dumps(saved))
                await post(15.2, 14.1)
                await post(15.3, 14.2)
                assert sum("روز پیش داده شدن" in t for t in texts(h, ADMIN)) == 1
                assert "۲۶ روز پیش" in texts(h, ADMIN)[-1] and not any("روز پیش داده شدن" in t for t in texts(h, REVIEWER))

                await h.text(ADMIN, "/traffic off")
                assert "هنوز نمی‌دونه" in texts(h, ADMIN)[-1]
                await h.text(ADMIN, "/tunnels")
                assert "📊" not in texts(h, ADMIN)[-1]
            finally:
                await client.close()

        async with Harness() as h:
            await h.text(ADMIN, "/traffic")
            assert texts(h, ADMIN)[-1] == T.RELAY_OFF

    run(scenario())
