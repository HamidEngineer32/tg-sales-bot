"""Can customers in Iran reach the servers? TCP checks from check-host.net nodes inside Iran and abroad.

A server port that answers abroad but not from Iran is most likely blocked there; one that answers
nowhere is down or closed. The servers are read from a customer's subscription, so the list follows the
panel's settings, new IP addresses included.

A TCP check only sees an address or port that is cut off completely. Filtering that lets the connection
open and then slows or breaks the traffic is not visible to it.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import ipaddress
import json
import logging
import time
from dataclasses import dataclass, field
from urllib.parse import parse_qs, unquote, urlsplit

import httpx

log = logging.getLogger(__name__)

CHECKHOST_URL = "https://check-host.net"
# Reference nodes abroad, to tell "blocked in Iran" from "down": the first two found in this order
ABROAD_COUNTRIES = ("de", "nl", "fi", "fr", "gb", "uk", "se", "at", "ch", "pl", "cz", "it", "es")
NODES_TTL = 6 * 3600  # how long check-host's node list is reused
CONFIRM_RUNS = 2  # bad results in a row before the staff are told
TCP_SCHEMES = ("vless", "vmess", "trojan", "ss")
UDP_TRANSPORTS = ("kcp", "mkcp", "quic")  # TCP checks can't test these


class MonitorError(Exception):
    pass


@dataclass(frozen=True)
class Endpoint:
    host: str
    port: int
    name: str

    @property
    def target(self) -> str:
        host = f"[{self.host}]" if ":" in self.host else self.host
        return f"{host}:{self.port}"


def parse_target(text: str) -> tuple[str, int]:
    """'1.2.3.4:443' or '[2001:db8::1]:443' -> (host, port). Raises ValueError."""
    parts = urlsplit("//" + text.strip())
    if not parts.hostname or parts.port is None or not 0 < parts.port < 65536:
        raise ValueError(f"not host:port: {text}")
    return parts.hostname, parts.port


# ---- subscription -------------------------------------------------------------------------------
def _decode_subscription(text: str) -> str:
    body = text.strip()
    if "://" in body:
        return body
    compact = "".join(body.split())
    compact += "=" * (-len(compact) % 4)
    for decode in (base64.b64decode, base64.urlsafe_b64decode):
        try:
            return decode(compact).decode("utf-8", "replace")
        except (binascii.Error, ValueError):
            continue
    return ""


def _public_host(host: str) -> bool:
    if not host or host == "localhost":
        return False
    try:
        return ipaddress.ip_address(host).is_global
    except ValueError:
        return "." in host  # a domain name


def _parse_link(link: str) -> tuple[str, int, str] | None:
    """(host, port, remark) of a share link that runs over TCP, else None."""
    scheme, separator, rest = link.partition("://")
    scheme = scheme.lower()
    if not separator or scheme not in TCP_SCHEMES:
        return None
    try:
        if scheme == "vmess":
            data = json.loads(base64.b64decode(rest + "=" * (-len(rest) % 4)))
            if str(data.get("net", "")).lower() in UDP_TRANSPORTS:
                return None
            return str(data.get("add") or ""), int(data.get("port") or 0), str(data.get("ps") or "")
        parts = urlsplit(link)
        transport = parse_qs(parts.query).get("type", [""])[0].lower()
        if transport in UDP_TRANSPORTS:
            return None
        return parts.hostname or "", parts.port or 0, unquote(parts.fragment)
    except (ValueError, TypeError, AttributeError, binascii.Error):
        return None


def _clean_name(remark: str, drop: str) -> str:
    if drop:
        remark = remark.replace(drop, "")
    return remark.strip(" -_|:·")[:40]


def parse_subscription(text: str, drop: str = "") -> list[Endpoint]:
    """The servers in a subscription (base64 or plain share links), each host:port once.

    `drop` (the client's own name) is taken out of the remarks, leaving names like 'S1-reality'."""
    found: dict[tuple[str, int], Endpoint] = {}
    has_drop: set[tuple[str, int]] = set()
    for line in _decode_subscription(text).splitlines():
        parsed = _parse_link(line.strip())
        if parsed is None:
            continue
        host, port, remark = parsed
        key = (host, port)
        if not _public_host(host) or not 0 < port < 65536:
            continue
        name = _clean_name(remark, drop) or f"{host}:{port}"
        # A line that only shows usage info may repeat a server: prefer the remark of a real config.
        if key not in found or (drop and drop in remark and key not in has_drop):
            found[key] = Endpoint(host, port, name)
        if drop and drop in remark:
            has_drop.add(key)
    return list(found.values())


# ---- check-host.net -----------------------------------------------------------------------------
def tcp_outcome(value: object) -> bool | None:
    """One node's answer to a TCP check: True connected, False failed, None not finished."""
    if value is None or value == []:
        return None
    first = value[0] if isinstance(value, list) else value
    return isinstance(first, dict) and isinstance(first.get("time"), (int, float)) and "error" not in first


class CheckHost:
    """The free check-host.net API: TCP connection checks from chosen nodes around the world."""

    def __init__(self, base_url: str = CHECKHOST_URL, transport: httpx.AsyncBaseTransport | None = None):
        self._base_url = base_url
        self._transport = transport
        self._client: httpx.AsyncClient | None = None
        self._nodes: dict[str, tuple[str, str]] = {}
        self._nodes_at = 0.0

    @property
    def client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                base_url=self._base_url,
                headers={"Accept": "application/json"},
                timeout=httpx.Timeout(20.0),
                transport=self._transport,
            )
        return self._client

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()

    async def _get(self, path: str, params: list[tuple[str, str]] | None = None) -> dict:
        try:
            response = await self.client.get(path, params=params)
        except httpx.HTTPError as exc:
            raise MonitorError(f"check-host unreachable: {exc.__class__.__name__}") from exc
        if response.status_code != 200:
            raise MonitorError(f"check-host answered HTTP {response.status_code}")
        try:
            body = response.json()
        except ValueError as exc:
            raise MonitorError("check-host did not answer with JSON (too many requests?)") from exc
        if not isinstance(body, dict):
            raise MonitorError("check-host sent an unexpected answer")
        if body.get("error"):
            raise MonitorError(f"check-host: {body['error']}")
        return body

    async def nodes(self) -> dict[str, tuple[str, str]]:
        """node name -> (country code, city), reused for a few hours."""
        if self._nodes and time.time() - self._nodes_at < NODES_TTL:
            return self._nodes
        body = await self._get("/nodes/hosts")
        nodes = {}
        for name, info in (body.get("nodes") or {}).items():
            location = info.get("location") if isinstance(info, dict) else None
            if isinstance(location, list) and location:
                city = str(location[2]) if len(location) > 2 else ""
                nodes[str(name)] = (str(location[0]).lower(), city)
        if not nodes:
            raise MonitorError("check-host listed no nodes")
        self._nodes, self._nodes_at = nodes, time.time()
        return nodes

    async def tcp(self, target: str, nodes: list[str]) -> tuple[str, str]:
        """Start a TCP check of host:port from `nodes`. Returns (request id, report link)."""
        body = await self._get("/check-tcp", [("host", target)] + [("node", node) for node in nodes])
        request_id = str(body.get("request_id") or "")
        if not request_id:
            raise MonitorError("check-host did not start the check")
        return request_id, str(body.get("permanent_link") or f"{CHECKHOST_URL}/check-report/{request_id}")

    async def result(self, request_id: str) -> dict:
        return await self._get(f"/check-result/{request_id}")


# ---- checks -------------------------------------------------------------------------------------
@dataclass
class Probe:
    endpoint: Endpoint
    iran_ok: int = 0
    iran_total: int = 0
    abroad_ok: int = 0
    abroad_total: int = 0
    iran_failed: list[str] = field(default_factory=list)  # cities whose node could not connect
    report: str = ""
    error: str = ""

    @property
    def state(self) -> str:
        """up, partial (fewer than half of Iran's nodes got through), blocked (none did, abroad did),
        down (nowhere), or unknown (no answers)."""
        if self.error or self.iran_total == 0:
            return "unknown"
        if self.iran_ok * 2 >= self.iran_total:
            return "up"
        if self.iran_ok > 0:
            return "partial"
        if self.abroad_total and not self.abroad_ok:
            return "down"
        return "blocked"


@dataclass
class CheckResult:
    probes: list[Probe]
    iran_cities: list[str]


class Monitor:
    def __init__(self, checkhost: CheckHost | None = None, waits: tuple[float, ...] = (5, 5, 5, 10, 10),
                 transport: httpx.AsyncBaseTransport | None = None):
        self.checkhost = checkhost or CheckHost()
        self.waits = waits  # seconds between looks at the results
        self._transport = transport
        self._client: httpx.AsyncClient | None = None

    async def close(self) -> None:
        await self.checkhost.close()
        if self._client is not None:
            await self._client.aclose()

    async def endpoints(self, sub_url: str, drop: str = "") -> list[Endpoint]:
        """The servers listed in the subscription at `sub_url`."""
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=httpx.Timeout(20.0), transport=self._transport)
        try:
            response = await self._client.get(sub_url)
        except httpx.HTTPError as exc:
            raise MonitorError(f"subscription unreachable: {exc.__class__.__name__}") from exc
        if response.status_code != 200:
            raise MonitorError(f"subscription answered HTTP {response.status_code}")
        return parse_subscription(response.text, drop)

    async def check(self, endpoints: list[Endpoint]) -> CheckResult:
        nodes = await self.checkhost.nodes()
        iran = sorted(name for name, (country, _) in nodes.items() if country == "ir")
        if not iran:
            raise MonitorError("check-host has no nodes in Iran right now")
        abroad = [name for country in ABROAD_COUNTRIES for name in sorted(nodes) if nodes[name][0] == country][:2]
        if not abroad:
            abroad = sorted(name for name, (country, _) in nodes.items() if country != "ir")[:2]
        cities = {name: city or name for name, (_, city) in nodes.items()}
        probes = await asyncio.gather(*(self._probe(e, iran, abroad, cities) for e in endpoints))
        return CheckResult(list(probes), [cities[name] for name in iran])

    async def _probe(self, endpoint: Endpoint, iran: list[str], abroad: list[str], cities: dict[str, str]) -> Probe:
        probe = Probe(endpoint)
        outcomes: dict[str, bool | None] = {}
        try:
            request_id, probe.report = await self.checkhost.tcp(endpoint.target, iran + abroad)
            for wait in self.waits:
                await asyncio.sleep(wait)
                answers = await self.checkhost.result(request_id)
                outcomes = {node: tcp_outcome(answers.get(node)) for node in iran + abroad}
                if all(outcome is not None for outcome in outcomes.values()):
                    break
        except MonitorError as exc:
            probe.error = str(exc)
            return probe
        for node in iran:
            if outcomes.get(node) is not None:
                probe.iran_total += 1
                if outcomes[node]:
                    probe.iran_ok += 1
                else:
                    probe.iran_failed.append(cities.get(node, node))
        for node in abroad:
            if outcomes.get(node) is not None:
                probe.abroad_total += 1
                probe.abroad_ok += bool(outcomes[node])
        return probe


# ---- when to tell the staff ---------------------------------------------------------------------
@dataclass
class TargetState:
    state: str = "unknown"
    bad_runs: int = 0
    alerted: bool = False
    bad_since: float = 0.0


class Watcher:
    """Turns check results into messages: a server bad in CONFIRM_RUNS checks in a row, and its return.

    A port that never answered anywhere (it may be a line that only shows usage info) stays quiet until it
    has worked once; `seen_up` remembers the ones that have."""

    def __init__(self, seen_up: set[str] | None = None):
        self.targets: dict[str, TargetState] = {}
        self.seen_up: set[str] = set(seen_up or ())

    def update(self, probes: list[Probe], now: float) -> tuple[list[Probe], list[tuple[Probe, float]]]:
        """Returns (newly bad probes, [(recovered probe, seconds it was bad)])."""
        went_bad: list[Probe] = []
        recovered: list[tuple[Probe, float]] = []
        for probe in probes:
            key = probe.endpoint.target
            target = self.targets.setdefault(key, TargetState())
            state = probe.state
            if state == "unknown":
                continue  # no news: keep what we knew
            if state == "up":
                self.seen_up.add(key)
                if target.alerted:
                    recovered.append((probe, now - target.bad_since))
                self.targets[key] = TargetState(state="up")
                continue
            if target.bad_runs == 0:
                target.bad_since = now
            target.bad_runs += 1
            target.state = state
            trusted = key in self.seen_up or state in ("blocked", "partial")
            if target.bad_runs >= CONFIRM_RUNS and trusted and not target.alerted:
                target.alerted = True
                went_bad.append(probe)
        return went_bad, recovered

    def needs_recheck(self) -> bool:
        """A server just failed once: check again soon instead of waiting a full round."""
        return any(t.bad_runs and t.bad_runs < CONFIRM_RUNS for t in self.targets.values())

    def keep_only(self, keys: set[str]) -> None:
        """Forget servers that left the subscription (e.g. an old IP address after a change)."""
        for key in list(self.targets):
            if key not in keys:
                del self.targets[key]
