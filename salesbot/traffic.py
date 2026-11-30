"""The relay server's traffic allowance: how much is used, and when it runs out.

Only the provider's panel knows how much of the allowance is used, and the bot cannot read it. So an admin
copies its two numbers to the bot (/traffic USED TOTAL), and from then on the bot adds what the relay's own
network counters say went through it; they come with each health report. The estimate knows nothing about
packages bought or expired since, and drifts a little, so it is synced again by sending the numbers again.

It is made to err on the high side, because running out cuts every customer off: bytes are counted in
decimal GB (a provider counting in GiB shows less), and of the two directions the busier one counts
(a relay sends on what it receives, so they are about equal, and providers bill one of them).
The one thing that makes it too low is traffic that expired unseen (a bought package usually lasts a
month), so the admins are asked for the panel's numbers again when theirs are STALE_DAYS old.

The state is a JSON-able dict kept in the settings table:
    rx, tx                  the relay's counters in its last report (they restart from 0 when it reboots)
    counted_rx, counted_tx  bytes counted since the first report
    samples                 [time, counted_rx, counted_tx] about once an hour, for the recent rate
    sync                    the admin's last numbers: at, used, total (bytes), rx0, tx0 (counted then),
                            levels (alerts already sent), low (the "runs out soon" alert was sent),
                            stale (the "these numbers are old" alert was sent)
"""

from __future__ import annotations

from dataclasses import dataclass

from .utils import en_digits

GB = 10**9
LEVELS = (70, 85, 95, 100)  # percent used: the admins are told once at each
LOW_DAYS = 3  # and once when it would run out within this many days at the recent rate
STALE_DAYS = 25  # and once when the panel's numbers are this old: packages bought then are about to expire
WINDOW = 72 * 3600  # the recent rate is the average over at most this long
MIN_SPAN = 3 * 3600  # with less history than this there is no rate yet
SAMPLE_EVERY = 3600
MAX_GB = 10_000_000


@dataclass(frozen=True)
class Usage:
    used: float  # bytes
    total: float
    synced_at: int
    per_day: float | None  # bytes a day at the recent rate; None until there is enough history
    days_left: float | None

    @property
    def percent(self) -> float:
        return 100 * self.used / self.total

    @property
    def left(self) -> float:
        return max(0.0, self.total - self.used)

    def stale(self, now: int) -> bool:
        return now - self.synced_at >= STALE_DAYS * 86400


def _moved(rx: float, tx: float, both: bool) -> float:
    """Billed bytes for this much received and sent: the busier direction, or both for providers that add them."""
    return rx + tx if both else max(rx, tx)


def add_counters(state: dict, rx: int, tx: int, now: int) -> dict:
    """Count what went through the relay since its last report."""
    state = dict(state)
    for key, value in (("rx", rx), ("tx", tx)):
        last = state.get(key)
        if last is not None:
            # a counter lower than last time means the relay rebooted: it has counted `value` since
            state["counted_" + key] = state.get("counted_" + key, 0) + (value - last if value >= last else value)
        state[key] = value
    samples = [s for s in state.get("samples", []) if s[0] > now - WINDOW]
    if not samples or now - samples[-1][0] >= SAMPLE_EVERY:
        samples.append([now, state.get("counted_rx", 0), state.get("counted_tx", 0)])
    state["samples"] = samples
    return state


def counting(state: dict) -> bool:
    """Whether the relay sends its counters (an older check script does not)."""
    return state.get("rx") is not None


def sync(state: dict, used_gb: float, total_gb: float, now: int) -> dict:
    """Start again from the provider panel's numbers. No alert is sent for a level that is passed already."""
    state = dict(state)
    percent = 100 * used_gb / total_gb
    state["sync"] = {
        "at": now,
        "used": used_gb * GB,
        "total": total_gb * GB,
        "rx0": state.get("counted_rx", 0),
        "tx0": state.get("counted_tx", 0),
        "levels": [level for level in LEVELS if percent >= level],
        "low": False,
        "stale": False,
    }
    return state


def unsync(state: dict) -> dict:
    return {key: value for key, value in state.items() if key != "sync"}


def usage(state: dict, both: bool, now: int) -> Usage | None:
    """What is used now, or None before the first sync."""
    synced = state.get("sync")
    if not synced:
        return None
    counted_rx, counted_tx = state.get("counted_rx", 0), state.get("counted_tx", 0)
    used = synced["used"] + _moved(counted_rx - synced["rx0"], counted_tx - synced["tx0"], both)
    per_day = days_left = None
    samples = [s for s in state.get("samples", []) if s[0] > now - WINDOW]
    if samples and now - samples[0][0] >= MIN_SPAN:
        start, rx0, tx0 = samples[0]
        per_day = _moved(counted_rx - rx0, counted_tx - tx0, both) / (now - start) * 86400
        if per_day > 0:
            days_left = max(0.0, synced["total"] - used) / per_day
    return Usage(used, synced["total"], synced["at"], per_day, days_left)


def due_alerts(state: dict, now_usage: Usage, now: int) -> tuple[dict, int | None, bool, bool]:
    """(the state with the alerts marked as sent, the highest level just reached, whether to warn that it
    runs out soon, whether to ask for the panel's numbers again because they are old)."""
    synced = dict(state["sync"])
    warn_stale = now_usage.stale(now) and not synced.get("stale")
    if warn_stale:
        synced["stale"] = True
    reached = [level for level in LEVELS if now_usage.percent >= level and level not in synced["levels"]]
    soon = now_usage.days_left is not None and now_usage.days_left < LOW_DAYS and now_usage.percent < 100
    warn_soon = soon and not synced["low"] and not reached  # a level alert says when it runs out anyway
    if reached:
        synced["levels"] = sorted(set(synced["levels"]) | set(reached))
    if soon:
        synced["low"] = True
    return {**state, "sync": synced}, (max(reached) if reached else None), warn_soon, warn_stale


def parse_numbers(text: str) -> tuple[float, float] | None:
    """'4.63 / 50 GB' -> (4.63, 50.0): used and total as the provider's panel shows them. None if unclear."""
    numbers: list[float] = []
    token = ""
    for char in en_digits(text).replace("٫", ".") + " ":
        if char in "0123456789" or (char == "." and token and "." not in token):
            token += char
            continue
        if token:
            numbers.append(float(token.rstrip(".")))
            token = ""
    if len(numbers) != 2:
        return None
    used, total = numbers
    if not 0 < total <= MAX_GB or used > total:
        return None
    return used, total
