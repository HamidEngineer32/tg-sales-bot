#!/usr/bin/env python3
"""Turn back on the subscriptions /applylimit switched off, with their volume and expiry.

Before cfd6809 the bot changed a client by sending the panel only the changed fields, and 3x-ui v3.11
resets every field it is not sent: /applylimit, sending the device limit alone, switched each limited
customer off and set their volume and expiry to 0. This finds the bot's subscriptions in that state (off,
no volume, no expiry) and gives them back what they had. Run it on the main server, from /opt/salesbot:

    venv/bin/python tools/restore_wiped.py                    # show what it would set; changes nothing
    venv/bin/python tools/restore_wiped.py --apply            # set it
    venv/bin/python tools/restore_wiped.py --backup OLD.db    # volume and expiry from a copy of the panel's
                                                              # x-ui.db made before that day (exact)

Without a backup, the volume is the last order's and the expiry is rebuilt from the approved orders as if
the customer first connected when the first one was approved. A subscription never used and never renewed
starts on first connection again. One whose time was running gets back, from now, the time it had left
when it was switched off; one that had ended by then stays off. A subscription made by hand with a custom
size before 7 Azar (28 Nov), when orders did not record sizes, is left to be set by hand.
Only order numbers are printed: no Telegram ids or UUIDs.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sqlite3
import sys
import time
from dataclasses import dataclass

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from salesbot.config import load_config  # noqa: E402
from salesbot.logic import renewed_expiry  # noqa: E402
from salesbot.panel import Panel, PanelError  # noqa: E402
from salesbot.utils import DAY_MS, GB  # noqa: E402

BOT_DIR = "/opt/salesbot"
PLAN_KINDS = ("new", "manual", "renew", "manual_renew")


@dataclass
class Restore:
    total: int
    expiry: int
    enable: bool
    tg_id: int
    comment: str
    source: str  # "backup", "orders" or "trial"


def wiped(record: dict) -> bool:
    """Off with no volume and no expiry: how /applylimit left a client."""
    return not record.get("enable") and not record.get("totalGB") and not record.get("expiryTime")


def plan_restore(
    service: dict,
    orders: list[dict],
    used: int,
    now: int,
    off_since: int,
    trial_gb: float,
    trial_days: int,
    backup: dict | None = None,
) -> Restore | None:
    """What a switched-off subscription gets back, or None when its volume and length are unknown.

    `orders` are its approved plan orders, oldest first, each with id, kind, gb, days, decided_at (unix
    seconds) and decided_by; a size or length of 0 means the order did not record it. Times in ms."""
    if service["is_trial"]:
        comment = "trial"
    elif orders and orders[0]["kind"] == "manual":
        comment = f"manual {orders[0]['id']} by {orders[0]['decided_by']}"
    else:
        comment = f"order {service['email'].rsplit('_', 1)[-1]}"
    if backup is not None:
        total, expiry, source = int(backup["total"]), int(backup["expiry"]), "backup"
    elif service["is_trial"]:
        total = int(trial_gb * GB)
        expiry = int(service["created_at"]) * 1000 + trial_days * DAY_MS
        source = "trial"
    elif not orders or not orders[-1]["gb"] or not all(order["days"] for order in orders):
        return None
    else:
        total = int(float(orders[-1]["gb"]) * GB)
        if used == 0 and len(orders) == 1:
            expiry = -int(orders[0]["days"]) * DAY_MS
        else:
            expiry = int(orders[0]["decided_at"]) * 1000 + int(orders[0]["days"]) * DAY_MS
            for order in orders[1:]:
                expiry = renewed_expiry(expiry, int(order["days"]), int(order["decided_at"]) * 1000)
        source = "orders"
    if expiry > off_since:
        expiry = now + (expiry - off_since)  # the time it had left when switched off, from now on
    enable = (expiry <= 0 or expiry > now) and (total == 0 or used < total)
    return Restore(total, expiry, enable, int(service["tg_id"]), comment, source)


def load_env(path: str) -> dict[str, str]:
    env = {}
    with open(path, encoding="utf-8") as file:
        for line in file:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                env[key.strip()] = value.strip().strip('"').strip("'")
    return env


def bot_data(path: str) -> tuple[list[dict], dict[int, list[dict]]]:
    """The bot's subscriptions, and each one's approved plan orders oldest first (size and length from
    the plan where an old order has none). Read only."""
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    plans = {row["id"]: dict(row) for row in db.execute("SELECT * FROM plans")}
    services = [dict(row) for row in db.execute("SELECT * FROM services ORDER BY id")]
    orders: dict[int, list[dict]] = {}
    marks = ",".join("?" * len(PLAN_KINDS))
    query = (
        f"SELECT * FROM orders WHERE status = 'approved' AND service_id IS NOT NULL AND kind IN ({marks})"
        " ORDER BY decided_at, id"
    )
    for row in db.execute(query, PLAN_KINDS):
        order = dict(row)
        plan = plans.get(order["plan_id"]) or {}
        order["gb"] = order["gb"] if order["gb"] is not None else plan.get("gb", 0)
        order["days"] = order["days"] if order["days"] is not None else plan.get("days", 0)
        orders.setdefault(order["service_id"], []).append(order)
    db.close()
    return services, orders


def backup_values(path: str, email: str) -> dict | None:
    """Volume and expiry a client had in a copy of x-ui.db; None if it is missing or wiped there too."""
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    row = None
    for query in (
        "SELECT total_gb, expiry_time FROM clients WHERE email = ?",
        "SELECT total, expiry_time FROM client_traffics WHERE email = ?",
    ):
        try:
            row = db.execute(query, (email,)).fetchone()
        except sqlite3.OperationalError:
            continue  # an older panel without this table
        if row is not None:
            break
    db.close()
    if row is None or (not row[0] and not row[1]):
        return None
    return {"total": row[0], "expiry": row[1]}


def describe(number: str, plan: Restore, used: int) -> str:
    if plan.expiry < 0:
        until = f"starts on first connection, {-plan.expiry // DAY_MS} days"
    elif plan.expiry == 0:
        until = "no end"
    else:
        until = "until " + time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(plan.expiry / 1000))
    volume = f"{plan.total / GB:g} GB" if plan.total else "unlimited"
    state = "ON" if plan.enable else "stays off (its time or volume is over)"
    return f"{number}: {volume} (used {used / GB:.2f} GB), {until} [{plan.source}] -> {state}"


async def run(args: argparse.Namespace) -> int:
    cfg = load_config(load_env(os.path.join(args.dir, ".env")))
    db_path = cfg.db_path if os.path.isabs(cfg.db_path) else os.path.join(args.dir, cfg.db_path)
    services, orders = bot_data(db_path)
    panel = Panel(cfg.panel_url, cfg.panel_token, cfg.panel_verify_tls)
    now = int(time.time() * 1000)
    found = failed = unknown = 0
    try:
        for service in services:
            email = service["email"]
            try:
                record = await panel.get_client(email)
            except PanelError:
                continue  # deleted from the panel
            if not wiped(record):
                continue
            traffic = await panel.traffic(email)
            used = int(traffic.get("up") or 0) + int(traffic.get("down") or 0)
            its_orders = orders.get(service["id"], [])
            backup = backup_values(args.backup, email) if args.backup else None
            off_since = int(record.get("updatedAt") or now)
            plan = plan_restore(service, its_orders, used, now, off_since, cfg.trial_gb, cfg.trial_days, backup)
            number = f"order #{its_orders[-1]['id']}" if its_orders else f"subscription #{service['id']}"
            if plan is None:
                unknown += 1
                print(f"{number}: its volume and length are not known (made by hand before 7 Azar): "
                      "left alone, set them in the panel and turn it on")
                continue
            found += 1
            print(describe(number, plan, used))
            if args.apply:
                changes = {
                    "enable": plan.enable, "totalGB": plan.total, "expiryTime": plan.expiry,
                    "tgId": plan.tg_id, "comment": plan.comment,
                }
                try:
                    await panel.update_client(email, changes, record)
                    print("   restored")
                except PanelError as exc:
                    failed += 1
                    print(f"   FAILED: {exc}")
    finally:
        await panel.close()
    by_hand = f", {unknown} to set by hand" if unknown else ""
    if not found and not unknown:
        print("No subscription is switched off with its volume and expiry wiped.")
    elif not args.apply:
        print(f"\n{found} to restore{by_hand}. Nothing was changed: run it again with --apply to do it.")
    else:
        print(f"\n{found - failed} restored, {failed} failed{by_hand}.")
    return 1 if failed else 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--apply", action="store_true", help="change the panel (without it, only show)")
    parser.add_argument("--backup", help="a copy of the panel's x-ui.db from before the subscriptions were wiped")
    parser.add_argument("--dir", default=BOT_DIR, help="the bot's folder, with its .env (default: %(default)s)")
    sys.exit(asyncio.run(run(parser.parse_args())))


if __name__ == "__main__":
    main()
