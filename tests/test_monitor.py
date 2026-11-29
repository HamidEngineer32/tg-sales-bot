"""Server checks from Iran: reading the servers from a subscription, check-host.net, and the staff alerts."""

import asyncio
import base64
import itertools
import json

import httpx
import pytest

from salesbot import texts as T
from salesbot.config import ConfigError, load_config
from salesbot.monitor import (
    CheckHost,
    Endpoint,
    Monitor,
    MonitorError,
    Probe,
    Watcher,
    parse_subscription,
    parse_target,
    tcp_outcome,
)

from test_flows import ADMIN, USER, Harness

REVIEWER = 222
NODES = {
    "ir1.node.check-host.net": ["ir", "Iran", "Tehran"],
    "ir3.node.check-host.net": ["ir", "Iran", "Shiraz"],
    "ir5.node.check-host.net": ["ir", "Iran", "Mashhad"],
    "us1.node.check-host.net": ["us", "USA", "Los Angeles"],
    "nl1.node.check-host.net": ["nl", "Netherlands", "Amsterdam"],
    "de1.node.check-host.net": ["de", "Germany", "Frankfurt"],
}
IRAN = sorted(n for n, loc in NODES.items() if loc[0] == "ir")
LINKS = [
    "vless://u@5.6.7.8:8443?type=tcp&security=reality#%F0%9F%93%8A%2020GB%20left",  # an info line first
    "vless://u@5.6.7.8:8443?type=tcp&security=reality#S1-reality-tg10_1",
    "vless://u@5.6.7.8:8080?type=xhttp&security=reality#S1-xhttp-tg10_1",
    "vless://u@9.10.11.12:443?type=tcp&security=reality#S2-reality-tg10_1",
]


def run(coro):
    return asyncio.run(coro)


def b64(lines):
    return base64.b64encode("\n".join(lines).encode()).decode()


def run_monitor(h):
    return h.bot._run_monitor(h.app.bot)


class FakeCheckHost:
    """check-host.net: every port answers as set in `modes` (up, blocked, down, partial)."""

    def __init__(self):
        self.modes: dict[int, str] = {}
        self.broken = False
        self.started: list[httpx.Request] = []
        self._ids = itertools.count(1)
        self._checks: dict[str, tuple[int, list[str]]] = {}
        self.polls: dict[str, int] = {}

    def handler(self, request: httpx.Request) -> httpx.Response:
        if self.broken:
            return httpx.Response(503, text="busy")
        path = request.url.path
        if path == "/nodes/hosts":
            nodes = {name: {"asn": "AS1", "ip": "1.1.1.1", "location": loc} for name, loc in NODES.items()}
            return httpx.Response(200, json={"nodes": nodes})
        if path == "/check-tcp":
            request_id = f"r{next(self._ids)}"
            port = int(request.url.params["host"].rsplit(":", 1)[1])
            self._checks[request_id] = (port, request.url.params.get_list("node"))
            self.started.append(request)
            return httpx.Response(
                200, json={"ok": 1, "request_id": request_id, "permanent_link": f"https://check-host.net/check-report/{request_id}"}
            )
        if path.startswith("/check-result/"):
            request_id = path.rsplit("/", 1)[1]
            self.polls[request_id] = self.polls.get(request_id, 0) + 1
            port, nodes = self._checks[request_id]
            mode = self.modes.get(port, "up")
            answers = {}
            for node in nodes:
                iran = node.startswith("ir")
                ok = {"up": True, "down": False, "blocked": not iran, "partial": not iran or node == "ir1.node.check-host.net"}[mode]
                answers[node] = [{"time": 0.05, "address": "x"}] if ok else [{"error": "Connection timed out"}]
            if self.polls[request_id] == 1:  # the first look finds one node still working
                answers[nodes[0]] = None
            return httpx.Response(200, json=answers)
        return httpx.Response(404)


def fake_monitor(checkhost: FakeCheckHost, subscription=None):
    """A Monitor talking to the fakes; `subscription` answers the subscription link."""

    def sub(request):
        return subscription(request) if subscription else httpx.Response(200, text=b64(LINKS))

    return Monitor(
        CheckHost(transport=httpx.MockTransport(checkhost.handler)), waits=(0, 0, 0), transport=httpx.MockTransport(sub)
    )


def test_subscription_parsing():
    vmess = base64.b64encode(json.dumps({"add": "13.14.15.16", "port": "2053", "ps": "vm-tg10_1", "net": "ws"}).encode()).decode()
    lines = LINKS + [
        "vless://u@[2a01:4f8::1]:443?type=tcp#v6-tg10_1",
        f"vmess://{vmess}",
        "trojan://p@cdn.example.com:443?security=tls#tr-tg10_1",
        "vless://u@10.0.0.5:443#private",
        "vless://u@127.0.0.1:1#local",
        "vless://u@5.6.7.8:9000?type=kcp#kcp",
        "hysteria2://p@5.6.7.8:443#udp",
        "vless://u@5.6.7.8:notaport#bad",
        "not a link",
    ]
    expected = [
        ("5.6.7.8:8443", "S1-reality"),  # the real config's remark, not the info line's
        ("5.6.7.8:8080", "S1-xhttp"),
        ("9.10.11.12:443", "S2-reality"),
        ("[2a01:4f8::1]:443", "v6"),
        ("13.14.15.16:2053", "vm"),
        ("cdn.example.com:443", "tr"),
    ]
    for text in (b64(lines), "\n".join(lines), base64.urlsafe_b64encode("\n".join(lines).encode()).decode().rstrip("=")):
        assert [(e.target, e.name) for e in parse_subscription(text, drop="tg10_1")] == expected
    assert parse_subscription("") == [] and parse_subscription("%%%") == []
    assert parse_subscription(b64(["vless://u@5.6.7.8:443"]))[0].name == "5.6.7.8:443"

    assert parse_target("5.6.7.8:443") == ("5.6.7.8", 443)
    assert parse_target(" [2a01:4f8::1]:8443 ") == ("2a01:4f8::1", 8443)
    for bad in ("5.6.7.8", "5.6.7.8:0", "5.6.7.8:70000", ":443"):
        with pytest.raises(ValueError):
            parse_target(bad)


def test_node_answers():
    assert tcp_outcome(None) is None and tcp_outcome([]) is None
    assert tcp_outcome([{"time": 0.04, "address": "1.2.3.4"}]) is True
    assert tcp_outcome([{"error": "Connection timed out"}]) is False
    assert tcp_outcome([None]) is False and tcp_outcome("x") is False


def test_checks_tell_blocked_from_down():
    fake = FakeCheckHost()
    fake.modes = {8443: "blocked", 8080: "up", 443: "down", 2053: "partial"}
    endpoints = [Endpoint("5.6.7.8", p, f"p{p}") for p in (8443, 8080, 443, 2053)]

    async def scenario():
        monitor = fake_monitor(fake)
        try:
            return await monitor.check(endpoints)
        finally:
            await monitor.close()

    result = run(scenario())
    assert result.iran_cities == ["Tehran", "Shiraz", "Mashhad"]
    states = {p.endpoint.port: p.state for p in result.probes}
    assert states == {8443: "blocked", 8080: "up", 443: "down", 2053: "partial"}
    blocked = result.probes[0]
    assert (blocked.iran_ok, blocked.iran_total, blocked.abroad_ok, blocked.abroad_total) == (0, 3, 2, 2)
    assert blocked.report.endswith("/check-report/r1")
    assert sorted(result.probes[3].iran_failed) == ["Mashhad", "Shiraz"]
    nodes = fake.started[0].url.params.get_list("node")
    assert nodes == IRAN + ["de1.node.check-host.net", "nl1.node.check-host.net"]  # Iran, and two references abroad
    assert fake.started[0].headers["accept"] == "application/json"


def test_check_host_failures():
    async def failing(handler):
        monitor = Monitor(CheckHost(transport=httpx.MockTransport(handler)), waits=(0,))
        try:
            return await monitor.check([Endpoint("5.6.7.8", 443, "x")])
        finally:
            await monitor.close()

    for response in (httpx.Response(429, text="slow"), httpx.Response(200, text="<html>captcha"), httpx.Response(200, json={"nodes": {}})):
        with pytest.raises(MonitorError):
            run(failing(lambda request, response=response: response))

    def no_iran(request):
        return httpx.Response(200, json={"nodes": {"de1.node.check-host.net": {"location": ["de", "Germany", "Frankfurt"]}}})

    with pytest.raises(MonitorError, match="no nodes in Iran"):
        run(failing(no_iran))

    def refuses(request):
        if request.url.path == "/nodes/hosts":
            return httpx.Response(200, json={"nodes": {n: {"location": loc} for n, loc in NODES.items()}})
        return httpx.Response(200, json={"error": "limit_exceeded"})

    probe = run(failing(refuses)).probes[0]
    assert probe.state == "unknown" and "limit_exceeded" in probe.error


def test_watcher_confirms_before_telling():
    endpoint = Endpoint("5.6.7.8", 8443, "S1")
    up = Probe(endpoint, 3, 3, 2, 2)
    blocked = Probe(endpoint, 0, 3, 2, 2)
    down = Probe(endpoint, 0, 3, 0, 2)
    unknown = Probe(endpoint, error="x")

    watcher = Watcher()
    assert watcher.update([up], 0) == ([], [])
    assert watcher.update([blocked], 100) == ([], []) and watcher.needs_recheck()
    assert watcher.update([unknown], 150) == ([], [])  # no news changes nothing
    assert watcher.update([blocked], 200) == ([blocked], []) and not watcher.needs_recheck()
    assert watcher.update([down], 300) == ([], [])  # told once
    assert watcher.update([up], 1300) == ([], [(up, 1200)])
    assert watcher.update([up], 1400) == ([], [])

    quiet = Watcher()  # a port that never answered anywhere stays quiet...
    for now in range(4):
        assert quiet.update([down], now) == ([], [])
    fresh = Watcher()  # ...but one that is up abroad and not from Iran is reported straight away
    fresh.update([blocked], 0)
    assert fresh.update([blocked], 1) == ([blocked], [])
    fresh.keep_only(set())
    assert fresh.targets == {}


def test_staff_hear_about_a_blocked_server_and_its_return():
    async def scenario():
        async with Harness(env={"REVIEWER_IDS": str(REVIEWER)}) as h:
            fake = FakeCheckHost()
            await h.bot.monitor.close()
            h.bot.monitor = fake_monitor(fake)
            assert await run_monitor(h) == 600 and not fake.started  # no subscription to read yet

            h.db.add_service(USER, "tg10_1", "subid", None, False)
            assert await run_monitor(h) == 600
            assert [r.url.params["host"] for r in fake.started] == ["5.6.7.8:8443", "5.6.7.8:8080", "9.10.11.12:443"]
            assert not h.tg.sent("sendMessage", ADMIN)

            fake.modes = {8443: "blocked", 8080: "blocked"}
            assert await run_monitor(h) == 180  # one failed check: confirm in 3 minutes
            assert not h.tg.sent("sendMessage", ADMIN)
            assert await run_monitor(h) == 600
            for chat in (ADMIN, REVIEWER):
                alert = h.tg.sent("sendMessage", chat)[-1]
                assert "مشکل دسترسی به سرور" in alert["text"] and "S1-reality" in alert["text"] and "S1-xhttp" in alert["text"]
                assert "S2-reality" not in alert["text"] and "check-report/" in alert["text"]
                assert h.tg.buttons(alert) == ["srv:check"]
            await run_monitor(h)
            assert len(h.tg.sent("sendMessage", ADMIN)) == 1  # not repeated every round

            fake.modes = {}
            await run_monitor(h)
            back = h.tg.sent("sendMessage", REVIEWER)[-1]["text"]
            assert "دوباره از ایران وصل می‌شه" in back and "S1-reality" in back

            # the subscription can't be read: the last list is used
            await h.bot.monitor.close()
            h.bot.monitor = fake_monitor(fake, subscription=lambda request: httpx.Response(502))
            fake.started.clear()
            await run_monitor(h)
            assert len(fake.started) == 3

    run(scenario())


def test_servers_command():
    async def scenario():
        async with Harness(env={"REVIEWER_IDS": str(REVIEWER)}) as h:
            fake = FakeCheckHost()
            fake.modes = {443: "blocked"}
            await h.bot.monitor.close()
            h.bot.monitor = fake_monitor(fake)
            await h.text(REVIEWER, "/servers")
            await asyncio.sleep(0.2)
            assert h.tg.sent("editMessageText")[-1]["text"] == T.MONITOR_NO_TARGETS
            h.db.add_service(USER, "tg10_1", "subid", None, False)

            await h.text(REVIEWER, "/servers")
            assert h.tg.sent("sendMessage", REVIEWER)[-1]["text"] == T.MONITOR_CHECKING
            await asyncio.sleep(0.2)
            report = h.tg.sent("editMessageText")[-1]
            assert "وضعیت سرورها از داخل ایران" in report["text"] and "Tehran، Shiraz، Mashhad" in report["text"]
            assert "🔴 <b>S2-reality</b>" in report["text"] and "🟢 <b>S1-reality</b>" in report["text"]

            await h.press(ADMIN, "srv:check")  # the button under alerts and reports
            await asyncio.sleep(0.2)
            assert "وضعیت سرورها" in h.tg.sent("editMessageText")[-1]["text"]

            calls = len(h.tg.calls)
            await h.text(USER, "/servers")  # staff only
            assert len(h.tg.calls) == calls

        async with Harness(env={"MONITOR_MINUTES": "0"}) as h:
            assert h.bot.monitor is None
            await h.text(ADMIN, "/servers")
            assert h.tg.sent("sendMessage", ADMIN)[-1]["text"] == T.MONITOR_OFF

    run(scenario())


def test_check_host_trouble_and_fixed_targets():
    async def scenario():
        async with Harness(env={"MONITOR_TARGETS": "5.6.7.8:8443, [2a01:4f8::1]:443", "REVIEWER_IDS": str(REVIEWER)}) as h:
            fake = FakeCheckHost()
            await h.bot.monitor.close()
            h.bot.monitor = fake_monitor(fake)
            await run_monitor(h)
            assert [r.url.params["host"] for r in fake.started] == ["5.6.7.8:8443", "[2a01:4f8::1]:443"]

            fake.broken = True
            await run_monitor(h)
            assert not h.tg.sent("sendMessage", ADMIN)  # a short outage of check-host stays quiet
            h.bot._monitor_failing_since -= 3601
            await run_monitor(h)
            await run_monitor(h)
            alerts = [p for p in h.tg.sent("sendMessage", ADMIN) if "الان کار نمی‌کنه" in p["text"]]
            assert len(alerts) == 1 and "503" in alerts[0]["text"]
            assert not h.tg.sent("sendMessage", REVIEWER)  # admins only
            fake.broken = False
            await run_monitor(h)
            assert h.tg.sent("sendMessage", ADMIN)[-1]["text"] == T.MONITOR_BACK

    run(scenario())


def test_monitor_settings():
    env = {"BOT_TOKEN": "1:a", "ADMIN_IDS": "1", "PANEL_URL": "https://x/", "PANEL_TOKEN": "t", "SUB_URL_PREFIX": "https://s/", "CARD_NUMBER": "1"}
    assert (load_config(env).monitor_minutes, load_config(env).monitor_targets) == (10, ())
    assert load_config({**env, "MONITOR_MINUTES": "0"}).monitor_minutes == 0
    for bad in ({"MONITOR_MINUTES": "2"}, {"MONITOR_MINUTES": "x"}, {"MONITOR_TARGETS": "5.6.7.8"}):
        with pytest.raises(ConfigError):
            load_config({**env, **bad})
