"""tools/restore_wiped.py: what a subscription /applylimit switched off gets back, and that only --apply
changes the panel."""

import argparse
import asyncio
import os
import sys
import time

import httpx

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))

import restore_wiped as rw  # noqa: E402
from salesbot.db import DB  # noqa: E402
from salesbot.panel import Panel  # noqa: E402
from salesbot.utils import DAY_MS, GB  # noqa: E402

from test_salesbot import STORED, ReplacingPanel  # noqa: E402

NOW = 1_800_000_000_000
OFF = NOW - 2 * DAY_MS + 3_600_000  # switched off a little under two days ago
T0 = (NOW - 10 * DAY_MS) // 1000  # the first order was approved ten days ago (unix seconds)
PAID = {"email": "tg5_12", "tg_id": 5, "is_trial": 0, "created_at": T0}


def order(number, kind, gb, days, decided_at, decided_by=1):
    return {"id": number, "kind": kind, "gb": gb, "days": days, "decided_at": decided_at, "decided_by": decided_by}


def restore(service=PAID, orders=(), used=GB, **options):
    return rw.plan_restore(service, list(orders), used, NOW, OFF, 1.0, 1, **options)


def left_at_switch_off(expiry):
    """The expiry that gives back, from now, the time left when the subscription was switched off."""
    return NOW + (expiry - OFF)


def test_used_subscription_gets_back_the_time_it_had_left():
    plan = restore(orders=[order(12, "new", 50, 30, T0)])
    assert plan.total == 50 * GB
    assert plan.expiry == left_at_switch_off(T0 * 1000 + 30 * DAY_MS)
    assert (plan.enable, plan.tg_id, plan.comment, plan.source) == (True, 5, "order 12", "orders")


def test_never_used_subscription_starts_on_first_connection_again():
    plan = restore(orders=[order(12, "new", 50, 30, T0)], used=0)
    assert (plan.expiry, plan.enable) == (-30 * DAY_MS, True)


def test_renewals_add_time_the_way_the_bot_does():
    running = restore(orders=[order(12, "new", 50, 30, T0), order(20, "renew", 100, 30, T0 + 5 * 86400)])
    assert running.total == 100 * GB
    assert running.expiry == left_at_switch_off(T0 * 1000 + 60 * DAY_MS)
    ended = T0 - 40 * 86400  # the first period was over when it was renewed
    renewed_late = restore(orders=[order(12, "new", 50, 30, ended), order(20, "renew", 50, 30, T0)])
    assert renewed_late.expiry == left_at_switch_off(T0 * 1000 + 30 * DAY_MS)


def test_what_had_ended_before_it_was_switched_off_stays_off():
    old = T0 - 30 * 86400
    ended = restore(orders=[order(12, "new", 50, 30, old)])
    assert (ended.expiry, ended.enable) == (old * 1000 + 30 * DAY_MS, False)
    trial = restore(service={**PAID, "email": "tg5_trial", "is_trial": 1}, used=0)
    assert (trial.total, trial.expiry) == (GB, T0 * 1000 + DAY_MS)
    assert (trial.enable, trial.comment, trial.source) == (False, "trial", "trial")
    assert not restore(orders=[order(12, "new", 50, 30, T0)], used=50 * GB).enable


def test_a_trial_running_when_switched_off_gets_its_hours_back():
    made = (OFF - 6 * 3_600_000) // 1000  # six hours into its day
    trial = restore(service={**PAID, "email": "tg5_trial", "is_trial": 1, "created_at": made}, used=0)
    assert (trial.expiry, trial.enable) == (NOW + 18 * 3_600_000, True)


def test_backup_values_win_and_a_manual_order_keeps_its_comment():
    plan = restore(
        orders=[order(12, "manual", 50, 30, T0, decided_by=99)], backup={"total": 20 * GB, "expiry": NOW + 3 * DAY_MS}
    )
    assert (plan.total, plan.expiry, plan.source) == (20 * GB, left_at_switch_off(NOW + 3 * DAY_MS), "backup")
    assert plan.comment == "manual 12 by 99"
    waiting = restore(orders=[order(12, "new", 50, 30, T0)], backup={"total": 50 * GB, "expiry": -30 * DAY_MS})
    assert waiting.expiry == -30 * DAY_MS  # its time had not started: nothing to give back


def test_a_size_the_orders_never_recorded_is_left_alone():
    # A custom /give before 7 Azar: the order has no size or length and no plan behind it.
    assert restore(orders=[order(4, "manual", 0, 0, T0)]) is None
    assert restore(orders=[]) is None


class Panels:
    """One ReplacingPanel per client, picked by the email at the end of the URL."""

    def __init__(self, records):
        self.panels = {email: ReplacingPanel(record) for email, record in records.items()}

    def __call__(self, request):
        email = request.url.path.rsplit("/", 1)[-1]
        if "/clients/traffic/" in request.url.path:
            return httpx.Response(200, json={"success": True, "obj": {"up": GB, "down": 0}})
        return self.panels[email](request)


def test_only_apply_changes_the_panel_and_nothing_personal_is_printed(tmp_path, monkeypatch, capsys):
    db = DB(str(tmp_path / "bot.db"))
    db.upsert_user(1, "u", "U")
    plan_id = db.add_plan("p", 50, 30, 1000)
    old_gift = db.create_order(1, 0, "manual", 0)  # from before orders recorded sizes
    db.finish_order(old_gift, "approved", 1, db.add_service(1, f"tg1_{old_gift}", "old", None, is_trial=False))
    paid = db.create_order(1, plan_id, "new", 1000, gb=50, days=30)
    db.finish_order(paid, "approved", 1, db.add_service(1, "tg1_5", "abc", plan_id, is_trial=False))
    (tmp_path / ".env").write_text(
        "BOT_TOKEN=1:a\nADMIN_IDS=1\nPANEL_URL=https://p/\nPANEL_TOKEN=t\nINBOUND_IDS=1\n"
        "SUB_URL_PREFIX=https://s/\nCARD_NUMBER=1\nDB_PATH=bot.db\n"
    )
    now = int(time.time() * 1000)
    wiped = {**STORED, "enable": False, "totalGB": 0, "expiryTime": 0, "limitIp": 0, "tgId": 0, "comment": "",
             "updatedAt": now - DAY_MS // 2}
    panels = Panels({"tg1_5": wiped, f"tg1_{old_gift}": {**wiped, "email": f"tg1_{old_gift}"}})
    monkeypatch.setattr(
        rw, "Panel", lambda url, token, verify: Panel(url, token, verify, transport=httpx.MockTransport(panels))
    )
    args = argparse.Namespace(dir=str(tmp_path), apply=False, backup=None)

    assert asyncio.run(rw.run(args)) == 0
    assert all(p.bodies == [] for p in panels.panels.values())
    assert panels.panels["tg1_5"].record == wiped

    args.apply = True
    assert asyncio.run(rw.run(args)) == 0
    record = panels.panels["tg1_5"].record
    assert (record["enable"], record["totalGB"], record["limitIp"]) == (True, 50 * GB, 0)
    assert (record["tgId"], record["comment"], record["uuid"]) == (1, "order 5", STORED["uuid"])
    assert record["expiryTime"] > now + 30 * DAY_MS  # 30 days from approval, plus the half day it was off
    assert panels.panels[f"tg1_{old_gift}"].bodies == []  # left to be set by hand
    out = capsys.readouterr().out
    assert f"order #{paid}" in out and f"order #{old_gift}: its volume and length are not known" in out
    assert "tg1" not in out and STORED["uuid"] not in out

    assert asyncio.run(rw.run(args)) == 0
    assert "0 restored, 0 failed, 1 to set by hand." in capsys.readouterr().out  # the restored one is not found again
