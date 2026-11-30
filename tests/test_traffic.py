"""The relay's traffic allowance: counting from the relay's counters, the recent rate, and when to warn."""

from salesbot import texts as T
from salesbot import traffic
from salesbot.traffic import GB

T0 = 1_800_000_000
HOUR = 3600


def reports(state, *steps, start=T0):
    """Feed (hours since start, rx GB, tx GB) reports."""
    for hours, rx, tx in steps:
        state = traffic.add_counters(state, int(rx * GB), int(tx * GB), int(start + hours * HOUR))
    return state


def test_numbers_from_the_provider_panel():
    assert traffic.parse_numbers("4.63 50") == (4.63, 50.0)
    assert traffic.parse_numbers("4.63 / 50 GB") == (4.63, 50.0)
    assert traffic.parse_numbers("۴٫۶۳ ۵۰") == (4.63, 50.0)
    assert traffic.parse_numbers("0 550") == (0.0, 550.0)
    assert traffic.parse_numbers("38/550") == (38.0, 550.0)
    for unclear in ("", "50", "1 2 3", "abc", "50 4.63", "5 0", "4,63 50", "1 99999999"):
        assert traffic.parse_numbers(unclear) is None, unclear


def test_counting_between_reports():
    state = reports({}, (0, 5.0, 4.6))
    assert traffic.counting(state) and not traffic.counting({})
    assert (state.get("counted_rx", 0), state.get("counted_tx", 0)) == (0, 0)  # the first report is the starting point
    assert traffic.usage(state, False, T0) is None  # no numbers from the admin yet

    state = traffic.sync(state, 4.63, 50, T0)
    state = reports(state, (1, 5.5, 5.0), (2, 6.0, 5.6))
    usage = traffic.usage(state, False, T0 + 2 * HOUR)
    assert round(usage.used / GB, 2) == 5.63  # the busier direction: 1 GB came in, 1 GB went out
    assert (usage.total, usage.synced_at) == (50 * GB, T0)
    assert round(usage.percent, 1) == 11.3 and round(usage.left / GB, 2) == 44.37
    assert usage.per_day is None and usage.days_left is None  # two hours are too short for a rate
    assert round(traffic.usage(state, True, T0 + 2 * HOUR).used / GB, 2) == 6.63  # a provider adding both directions

    # the relay reboots: its counters start from zero, and what it has counted since still counts
    state = reports(state, (3, 0.2, 0.1), (4, 0.5, 0.4))
    assert round(traffic.usage(state, False, T0 + 4 * HOUR).used / GB, 2) == 6.13  # 5.63 + 0.5 since the boot


def test_recent_rate_and_days_left():
    state = traffic.sync(reports({}, (0, 0, 0)), 10, 50, T0)
    state = reports(state, *[(h, h * 0.25, h * 0.2) for h in range(1, 13)])  # 0.25 GB an hour = 6 GB a day
    usage = traffic.usage(state, False, T0 + 12 * HOUR)
    assert round(usage.used / GB, 2) == 13.0 and round(usage.per_day / GB, 2) == 6.0
    assert round(usage.days_left, 2) == round(37 / 6, 2)
    assert len(state["samples"]) == 13  # one an hour

    # only the last three days count: a busy start is forgotten
    state = reports(state, *[(h, 3 + (h - 12) * 0.01, 2.4) for h in range(13, 12 + 100)])
    assert state["samples"][0][0] > T0 + 111 * HOUR - traffic.WINDOW - HOUR
    assert round(traffic.usage(state, False, T0 + 111 * HOUR).per_day / GB, 2) == 0.24

    quiet = reports(traffic.sync(reports({}, (0, 1, 1)), 10, 50, T0), (5, 1, 1))
    assert traffic.usage(quiet, False, T0 + 5 * HOUR).days_left is None  # nothing is used: it never runs out


def test_alerts_come_once_per_level():
    state = traffic.sync(reports({}, (0, 0, 0)), 30, 50, T0)

    def step(state, hours, used_gb):
        state = reports(state, (hours, used_gb - 30, 0))
        now = int(T0 + hours * HOUR)
        state, level, soon, stale = traffic.due_alerts(state, traffic.usage(state, False, now), now)
        assert not stale
        return state, level, soon

    state, level, soon = step(state, 0.5, 34)
    assert (level, soon) == (None, False)
    state, level, soon = step(state, 1, 36)
    assert (level, soon) == (70, False)
    state, level, soon = step(state, 1.5, 37)
    assert (level, soon) == (None, False)  # told already
    state, level, soon = step(state, 2, 48)
    assert (level, soon) == (95, False)  # jumped over 85: only the highest is told
    state, level, soon = step(state, 2.5, 51)
    assert (level, soon) == (100, False)
    state, level, soon = step(state, 3, 60)
    assert (level, soon) == (None, False)

    # new numbers after buying traffic: the levels start again, and a level that is passed already is not told
    state = traffic.sync(state, 400, 550, int(T0 + 3 * HOUR))
    assert state["sync"]["levels"] == [70]
    state, level, soon = step(state, 3.5, 60)
    assert level is None and soon  # 73% of the new total is no news, but at this rate it runs out within a day
    assert traffic.usage(traffic.unsync(state), False, T0) is None and traffic.counting(traffic.unsync(state))


def test_alert_when_it_runs_out_soon():
    state = traffic.sync(reports({}, (0, 0, 0)), 5, 50, T0)
    state = reports(state, *[(h, h * 0.5, 0) for h in range(1, 7)])  # 12 GB a day: 42 GB left is over 3 days
    state, level, soon, _ = traffic.due_alerts(state, traffic.usage(state, False, T0 + 6 * HOUR), T0 + 6 * HOUR)
    assert (level, soon) == (None, False)
    state = reports(state, *[(h, 3 + (h - 6) * 1.0, 0) for h in range(7, 13)])  # now 1 GB an hour
    usage = traffic.usage(state, False, T0 + 12 * HOUR)
    assert usage.percent < 70 and usage.days_left < 3
    state, level, soon, _ = traffic.due_alerts(state, usage, T0 + 12 * HOUR)
    assert (level, soon) == (None, True)
    state, level, soon, _ = traffic.due_alerts(state, usage, T0 + 12 * HOUR)
    assert (level, soon) == (None, False)  # once
    assert "دیگه تموم می‌شه" in T.relay_traffic_soon(usage) and "/traffic" in T.relay_traffic_soon(usage)

    # with a level reached in the same report, the level alert says it and no second message follows
    state = traffic.sync(reports({}, (0, 0, 0)), 30, 50, T0)
    state = reports(state, *[(h, h * 1.0, 0) for h in range(1, 7)])
    usage = traffic.usage(state, False, T0 + 6 * HOUR)
    state, level, soon, _ = traffic.due_alerts(state, usage, T0 + 6 * HOUR)
    assert (level, soon) == (70, False) and state["sync"]["low"] is True
    assert "۷۰٪" in T.relay_traffic_level(70, usage) and "کمتر از یه روز" in T.relay_traffic_level(70, usage)


def test_old_numbers_are_asked_for_again():
    # a package bought when the numbers were given lasts about a month: its end would go unseen
    DAY = 24 * HOUR
    state = traffic.sync(reports({}, (0, 0, 0)), 5, 550, T0)
    state = reports(state, (24 * 24, 100, 90))
    now = T0 + 24 * DAY
    state, level, soon, stale = traffic.due_alerts(state, traffic.usage(state, False, now), now)
    assert (level, soon, stale) == (None, False, False)
    state = reports(state, (25 * 24, 104, 94))
    now = T0 + 25 * DAY
    usage = traffic.usage(state, False, now)
    state, level, soon, stale = traffic.due_alerts(state, usage, now)
    assert (level, soon, stale) == (None, False, True)
    assert traffic.due_alerts(state, usage, now)[3] is False  # once
    assert "۲۵ روز پیش" in T.relay_traffic_stale(usage, now) and "۱۰۹ از ۵۵۰ گیگ" in T.relay_traffic_stale(usage, now)
    assert "۲۵ روز پیش داده شدن" in T.relay_traffic(usage, True, now) and "روز پیش داده شدن" not in T.relay_traffic(usage, True, now - DAY)
    state = traffic.sync(state, 20, 550, now)  # new numbers: asked again in another 25 days
    assert traffic.due_alerts(state, traffic.usage(state, False, now + DAY), now + DAY)[3] is False
    assert traffic.due_alerts(state, traffic.usage(state, False, now + 25 * DAY), now + 25 * DAY)[3] is True


def test_status_texts():
    usage = traffic.Usage(12.4 * GB, 550 * GB, T0, 4.8 * GB, 112.0)
    text = T.relay_traffic(usage, True, T0)
    assert "۱۲.۴ از ۵۵۰ گیگ (۲٪)" in text and "مونده: ۵۳۷.۶ گیگ" in text
    assert "روزی حدود ۴.۸ گیگ" in text and "حدود ۱۱۲ روز دیگه تموم می‌شه" in text
    assert T.RELAY_TRAFFIC_NOT_COUNTING not in text and T.RELAY_TRAFFIC_NOT_COUNTING in T.relay_traffic(usage, False, T0)
    assert "حساب خود ربات تا قبل از این عددها: ۳۸.۲ گیگ" in T.relay_traffic(usage, True, T0, traffic.Usage(38.2 * GB, 50 * GB, T0, None, None))
    assert "هنوز زوده" in T.relay_traffic(traffic.Usage(GB, 50 * GB, T0, None, None), True, T0)
    assert "تموم شده" in T.relay_traffic(traffic.Usage(51 * GB, 50 * GB, T0, GB, 0.0), True, T0)
    unsynced = T.relay_traffic(None, False, T0)
    assert "هنوز نمی‌دونه" in unsynced and "/traffic 4.63 50" in unsynced and T.RELAY_TRAFFIC_NOT_COUNTING in unsynced
    assert "تموم شده" in T.relay_traffic_level(100, traffic.Usage(50 * GB, 50 * GB, T0, GB, 0.0))
