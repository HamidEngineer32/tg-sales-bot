#!/usr/bin/env python3
"""Health check for the Iranian relay server, run every 10 minutes by a systemd timer.

It asks the bot (through Cloudflare) for the monitoring subscription, connects through every config in it
exactly as a customer would, downloads a small file through each, and sends the results back to the bot,
which tells the staff when a path breaks or recovers. A failed config is tried once more before it counts.

The bot's setup script (GET /api/relay/setup) installs it. Settings come from the environment:
    BOT_URL       https address of the bot's Mini App server, e.g. https://app.example.com
    RELAY_SECRET  the bot's RELAY_SECRET
    XRAY          path of the xray binary
Standard library only; needs e2e_check.py next to it.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import e2e_check as e2e  # noqa: E402

RETRY_AFTER = 20  # seconds before a failed config, or a failed call to the bot, is tried again
CALL_TRIES = 3  # Cloudflare in front of the bot can fail now and then (521, 522...)


def call(path: str, payload: dict | None = None) -> dict:
    """GET (or POST `payload` to) the bot's relay API. A network error or a 5xx is tried again."""
    url = os.environ["BOT_URL"].rstrip("/") + path
    data = json.dumps(payload).encode() if payload is not None else None
    headers = {
        "X-Relay-Secret": os.environ["RELAY_SECRET"],
        "Content-Type": "application/json",
        "User-Agent": "zyron-relay-check",
    }
    for attempt in range(1, CALL_TRIES + 1):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=headers), timeout=30) as response:
                return json.loads(response.read().decode())
        except urllib.error.HTTPError as exc:
            if exc.code < 500 or attempt == CALL_TRIES:
                raise  # 404 is a wrong secret: trying again won't help
        except OSError:  # URLError, timeouts, connection resets
            if attempt == CALL_TRIES:
                raise
        time.sleep(RETRY_AFTER)
    raise AssertionError("unreachable")


def default_interface(route_path: str = "/proc/net/route") -> str | None:
    """The interface the default route goes out of (the one with the lowest metric)."""
    best: tuple[int, str] | None = None
    try:
        with open(route_path, encoding="ascii") as routes:
            for line in routes.read().splitlines()[1:]:
                fields = line.split()
                if len(fields) >= 8 and fields[1] == "00000000" and fields[7] == "00000000":
                    if best is None or int(fields[6]) < best[0]:
                        best = (int(fields[6]), fields[0])
    except (OSError, ValueError):
        return None
    return best[1] if best else None


def traffic_counters(dev_path: str = "/proc/net/dev", route_path: str = "/proc/net/route") -> dict | None:
    """Bytes in and out of the server's internet interface since it booted. The bot adds them up to
    estimate how much of the server's traffic allowance is used (/traffic)."""
    counters: dict[str, tuple[int, int]] = {}
    try:
        with open(dev_path, encoding="ascii") as dev:
            for line in dev.read().splitlines()[2:]:
                name, _, numbers = line.partition(":")
                fields = numbers.split()
                if len(fields) >= 9:
                    counters[name.strip()] = (int(fields[0]), int(fields[8]))
    except (OSError, ValueError):
        return None
    counters.pop("lo", None)
    name = default_interface(route_path)
    if name not in counters:  # no default route found: the busiest interface
        name = max(counters, key=lambda n: sum(counters[n]), default=None)
    if name is None:
        return None
    return {"iface": name, "rx": counters[name][0], "tx": counters[name][1]}


def run_checks(config: dict) -> list[dict]:
    size = int(config.get("bytes", 300_000))
    download = config.get("download") or f"https://speed.cloudflare.com/__down?bytes={size}"
    min_speed = float(config.get("min_speed", 50_000))
    label = f"{size // 1000} KB"
    checks = []
    for link in e2e.fetch_links(config["subscription"]):
        try:
            name, target, outbound = e2e.parse_vless(link)
        except (ValueError, KeyError) as exc:
            checks.append({"name": "?", "target": "", "ok": False, "detail": f"could not read a config: {exc}"})
            continue
        ok, detail = e2e.check(outbound, download, label, min_speed)
        if not ok:
            time.sleep(RETRY_AFTER)
            ok, detail = e2e.check(outbound, download, label, min_speed)
        checks.append({"name": name, "target": target, "ok": ok, "detail": detail})
    return checks


def main() -> None:
    e2e.XRAY = os.environ.get("XRAY", "/opt/zyron-relay/xray")
    config = call("/api/relay/config")
    try:
        report = {"checks": run_checks(config)}
    except Exception as exc:  # noqa: BLE001 - whatever went wrong is reported to the bot
        report = {"error": f"{exc.__class__.__name__}: {exc}"}
    net = traffic_counters()
    if net:
        report["net"] = net
    call("/api/relay/report", report)
    for check in report.get("checks", []):
        print(f"{'OK  ' if check['ok'] else 'FAIL'} {check['name']} ({check['target']}): {check['detail']}")
    if "error" in report:
        print("ERROR", report["error"])
    if net:
        print(f"NET  {net['iface']}: out {net['tx'] / 1e9:.2f} GB, in {net['rx'] / 1e9:.2f} GB since boot")


if __name__ == "__main__":
    main()
