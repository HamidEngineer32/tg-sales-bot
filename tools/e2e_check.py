#!/usr/bin/env python3
"""Connect through every config of a subscription, as a customer would, and load a page.

Run it on a server outside Iran (as root, where 3x-ui is installed):

    python3 /opt/salesbot/tools/e2e_check.py            # a subscription from the bot's database
    python3 /opt/salesbot/tools/e2e_check.py SUB_LINK   # or one you give

When every config works from here but customers in Iran can't connect, the servers are fine and the
traffic is being blocked inside Iran. When a config fails here too, the problem is on the server.
Only the config names and results are printed: no UUIDs or keys. Standard library only.
"""

from __future__ import annotations

import base64
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request

XRAY = "/usr/local/x-ui/bin/xray-linux-amd64"
BOT_DIR = "/opt/salesbot"
LOCAL_PORT = 10899
PAGE = "https://www.google.com/generate_204"
DOWNLOAD = "https://speed.cloudflare.com/__down?bytes=2000000"


def env_value(key: str) -> str:
    try:
        with open(os.path.join(BOT_DIR, ".env"), encoding="utf-8") as env:
            for line in env:
                if line.startswith(key + "="):
                    return line.split("=", 1)[1].strip().strip('"')
    except OSError:
        pass
    return ""


def subscription_from_bot() -> str:
    """An admin's own subscription if there is one (so no customer's traffic is used), else the newest."""
    path = env_value("DB_PATH") or os.path.join(BOT_DIR, "data/bot.db")
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    rows = db.execute("SELECT tg_id, sub_id FROM services WHERE active = 1 ORDER BY is_trial, id DESC").fetchall()
    if not rows:
        sys.exit("No subscription in the bot's database. Run it with a subscription link instead.")
    admins = {a for a in env_value("ADMIN_IDS").replace(" ", "").split(",") if a}
    rows.sort(key=lambda row: str(row[0]) not in admins)
    prefix = env_value("SUB_URL_PREFIX")
    return (prefix if prefix.endswith("/") else prefix + "/") + rows[0][1]


def fetch_links(url: str) -> list[str]:
    request = urllib.request.Request(url, headers={"User-Agent": "v2rayN/7.0"})
    body = urllib.request.urlopen(request, timeout=20).read().decode("utf-8", "replace").strip()
    if "://" not in body:
        compact = "".join(body.split())
        body = base64.b64decode(compact + "=" * (-len(compact) % 4)).decode("utf-8", "replace")
    return [line.strip() for line in body.splitlines() if line.strip().startswith("vless://")]


def parse_vless(link: str) -> tuple[str, str, dict]:
    """(name, host:port, xray outbound) for a vless:// share link."""
    parts = urllib.parse.urlsplit(link)
    query = {key: values[0] for key, values in urllib.parse.parse_qs(parts.query).items()}
    network = query.get("type", "tcp")
    security = query.get("security", "none")
    stream: dict = {"network": network, "security": security}
    if security == "reality":
        reality = {
            "serverName": query.get("sni", ""),
            "fingerprint": query.get("fp", "chrome"),
            "publicKey": query.get("pbk", ""),
            "shortId": query.get("sid", ""),
            "spiderX": query.get("spx", "/"),
        }
        if query.get("pqv"):
            reality["mldsa65Verify"] = query["pqv"]
        stream["realitySettings"] = reality
    elif security == "tls":
        stream["tlsSettings"] = {
            "serverName": query.get("sni", parts.hostname or ""),
            "fingerprint": query.get("fp", "chrome"),
            "alpn": [a for a in query.get("alpn", "").split(",") if a],
        }
    if network == "xhttp":
        xhttp: dict = {"path": query.get("path", "/"), "host": query.get("host", ""), "mode": query.get("mode", "auto")}
        if query.get("extra"):
            xhttp["extra"] = json.loads(query["extra"])
        stream["xhttpSettings"] = xhttp
    elif network == "ws":
        stream["wsSettings"] = {"path": query.get("path", "/"), "host": query.get("host", "")}
    elif network == "grpc":
        stream["grpcSettings"] = {"serviceName": query.get("serviceName", "")}
    user = {
        "id": urllib.parse.unquote(parts.username or ""),
        "encryption": query.get("encryption", "none"),
        "flow": query.get("flow", ""),
    }
    host = parts.hostname or ""
    target = f"[{host}]:{parts.port}" if ":" in host else f"{host}:{parts.port}"
    outbound = {
        "protocol": "vless",
        "settings": {"vnext": [{"address": host, "port": parts.port, "users": [user]}]},
        "streamSettings": stream,
    }
    return urllib.parse.unquote(parts.fragment) or target, target, outbound


def curl(url: str) -> tuple[bool, str]:
    result = subprocess.run(
        ["curl", "-sS", "-x", f"socks5h://127.0.0.1:{LOCAL_PORT}", "-o", "/dev/null",
         "-w", "%{http_code} %{speed_download} %{time_total}", "--max-time", "20", url],
        capture_output=True, text=True,
    )
    if result.returncode != 0:
        return False, (result.stderr.strip().splitlines() or ["curl failed"])[-1]
    return True, result.stdout.strip()


def check(outbound: dict, download: str = DOWNLOAD, label: str = "2 MB", min_speed: float = 0) -> tuple[bool, str]:
    """Start xray with `outbound` and load a page and a file through it. (ok, what happened)

    min_speed (bytes/s) fails a download that works but is slower than that."""
    config = {
        "log": {"loglevel": "warning"},
        "inbounds": [{"listen": "127.0.0.1", "port": LOCAL_PORT, "protocol": "socks", "settings": {"udp": False}}],
        "outbounds": [outbound],
    }
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as file:
        json.dump(config, file)
        config_path = file.name
    log = tempfile.NamedTemporaryFile("w+", suffix=".log", delete=False)
    xray = subprocess.Popen([XRAY, "run", "-c", config_path], stdout=log, stderr=subprocess.STDOUT)
    try:
        time.sleep(2)
        if xray.poll() is not None:
            log.seek(0)
            return False, "xray did not start: " + " | ".join(log.read().strip().splitlines()[-3:])
        ok, page = curl(PAGE)
        if not ok:
            log.seek(0)
            tail = " | ".join(line for line in log.read().strip().splitlines()[-2:])
            return False, f"{page}" + (f" | xray: {tail}" if tail else "")
        ok, result = curl(download)
        if not ok:
            return False, f"page loaded ({page.split()[0]}) but the {label} download failed: {result}"
        code, speed, _ = result.split()
        detail = f"page {page.split()[0]}, {label} download {float(speed) / 1e6:.1f} MB/s"
        if code != "200":
            return False, f"{detail} (HTTP {code})"
        if float(speed) < min_speed:
            return False, f"{detail}: too slow"
        return True, detail
    finally:
        xray.terminate()
        try:
            xray.wait(timeout=5)
        except subprocess.TimeoutExpired:
            xray.kill()
        os.unlink(config_path)
        log.close()
        os.unlink(log.name)


def main() -> None:
    if not os.access(XRAY, os.X_OK):
        sys.exit(f"{XRAY} not found: run this on a server with 3x-ui installed.")
    url = sys.argv[1] if len(sys.argv) > 1 else subscription_from_bot()
    try:
        links = fetch_links(url)
    except Exception as exc:  # noqa: BLE001 - any failure here is reported the same way
        sys.exit(f"Could not read the subscription: {exc}")
    if not links:
        sys.exit("The subscription has no vless:// configs.")
    print(f"Testing {len(links)} configs from this server (outside Iran)...\n")
    results = []
    for link in links:
        try:
            name, target, outbound = parse_vless(link)
        except (ValueError, KeyError) as exc:
            print(f"?  could not read a config: {exc}")
            continue
        ok, detail = check(outbound)
        results.append(ok)
        print(f"{'OK  ' if ok else 'FAIL'} {name} ({target}): {detail}")
    print()
    if results and all(results):
        print("Every config works from outside Iran: the servers are fine. If customers in Iran can't connect,")
        print("the traffic is being blocked inside Iran.")
    elif results and not any(results):
        print("No config works even from here: the problem is on the servers (Xray, its settings, or their internet).")
    else:
        print("Some configs work and some don't: look at the failing ones above.")


if __name__ == "__main__":
    main()
