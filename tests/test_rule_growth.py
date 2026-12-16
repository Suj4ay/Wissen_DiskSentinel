"""Unit tests for the daily_growth_gb monitoring rule."""

from __future__ import annotations

import datetime as dt

from disksentinel.models import RuleConfig, Snapshot
from disksentinel.rules import evaluate_rule


def _snap(day: int, used_gb: float, *, host: str = "web-01") -> Snapshot:
    return Snapshot(
        date=dt.date(2026, 1, day),
        host=host,
        used_gb=used_gb,
        total_gb=500.0,
        inode_pct=15.0,
    )


def _rule(
    min_delta_gb: float = 5.0,
    streak_days: int = 3,
    host: str = "web-01",
) -> RuleConfig:
    return RuleConfig(
        id="R_GROWTH",
        type="daily_growth_gb",
        host=host,
        min_delta_gb=min_delta_gb,
        streak_days=streak_days,
    )


def test_growth_single_snapshot_never_fires() -> None:
    alerts = evaluate_rule([_snap(1, 100.0)], _rule(min_delta_gb=1.0, streak_days=1))
    assert alerts == []


def test_growth_streak_one_triggers_suppresses_resets_and_retriggers() -> None:
    """With streak_days=1, first qualifying delta fires, repeats stay silent, reset re-arms."""
    snapshots = [
        _snap(1, 10.0),  # baseline
        _snap(2, 15.0),  # +5.0 >= 5.0 (streak 1 == 1 -> FIRE)
        _snap(3, 22.0),  # +7.0 >= 5.0 (streak 2 != 1 -> suppressed)
        _snap(4, 24.0),  # +2.0 < 5.0 -> reset streak to 0
        _snap(5, 30.0),  # +6.0 >= 5.0 (streak 1 == 1 -> FIRE again)
    ]

    alerts = evaluate_rule(snapshots, _rule(min_delta_gb=5.0, streak_days=1))

    assert [a.date for a in alerts] == [
        dt.date(2026, 1, 2),
        dt.date(2026, 1, 5),
    ]


def test_growth_fires_when_streak_reached_and_suppresses_fourth_day() -> None:
    """Streak=3 fires on the 3rd consecutive transition; 4th+ consecutive day stays silent."""
    snapshots = [
        _snap(1, 10.0),  # baseline
        _snap(2, 15.0),  # +5.0 (streak 1)
        _snap(3, 21.0),  # +6.0 (streak 2)
        _snap(4, 26.0),  # +5.0 exact boundary (streak 3 -> FIRE)
        _snap(5, 40.0),  # +14.0 (streak 4 -> NO repeat)
        _snap(6, 50.0),  # +10.0 (streak 5 -> NO repeat)
    ]

    alerts = evaluate_rule(snapshots, _rule(min_delta_gb=5.0, streak_days=3))

    assert [a.date for a in alerts] == [dt.date(2026, 1, 4)]
    assert "3/3d" in alerts[0].reason
    assert "5.00GB" in alerts[0].reason


def test_growth_resets_on_low_growth_and_fires_new_streak() -> None:
    snapshots = [
        _snap(1, 10.0),
        _snap(2, 16.0),  # +6 (streak 1)
        _snap(3, 22.0),  # +6 (streak 2)
        _snap(4, 26.9),  # +4.9 < 5.0 -> reset to 0
        _snap(5, 32.0),  # +5.1 (streak 1)
        _snap(6, 38.0),  # +6.0 (streak 2)
        _snap(7, 44.0),  # +6.0 (streak 3 -> FIRE)
        _snap(8, 40.0),  # -4.0 -> reset to 0
        _snap(9, 46.0),  # +6.0 (streak 1)
        _snap(10, 52.0),  # +6.0 (streak 2)
        _snap(11, 58.0),  # +6.0 (streak 3 -> FIRE again)
    ]

    alerts = evaluate_rule(snapshots, _rule(min_delta_gb=5.0, streak_days=3))

    assert [a.date for a in alerts] == [
        dt.date(2026, 1, 7),
        dt.date(2026, 1, 11),
    ]


def test_growth_missing_calendar_day_breaks_streak() -> None:
    """A calendar gap resets the streak even if used_gb increased across the gap."""
    snapshots = [
        _snap(1, 10.0),
        _snap(2, 16.0),  # +6 (streak 1)
        _snap(3, 22.0),  # +6 (streak 2)
        # day 4 missing!
        _snap(5, 40.0),  # +18 across 2-day gap -> resets streak to 0
        _snap(6, 46.0),  # +6 (streak 1)
        _snap(7, 52.0),  # +6 (streak 2)
        _snap(8, 58.0),  # +6 (streak 3 -> FIRE)
    ]

    alerts = evaluate_rule(snapshots, _rule(min_delta_gb=5.0, streak_days=3))

    assert [a.date for a in alerts] == [dt.date(2026, 1, 8)]


def test_growth_handles_decimal_subtraction_precisely() -> None:
    """10.5 - 10.3 must satisfy >= 0.2 without IEEE 754 float artifact failure."""
    snapshots = [
        _snap(1, 10.1),
        _snap(2, 10.3),  # +0.2 (streak 1)
        _snap(3, 10.5),  # +0.2 (streak 2 -> FIRE)
    ]

    alerts = evaluate_rule(snapshots, _rule(min_delta_gb=0.2, streak_days=2))

    assert [a.date for a in alerts] == [dt.date(2026, 1, 3)]


def test_growth_sorts_out_of_order_and_ignores_other_hosts() -> None:
    snapshots = [
        _snap(3, 22.0, host="web-01"),
        _snap(1, 10.0, host="db-01"),
        _snap(2, 50.0, host="db-01"),
        _snap(3, 90.0, host="db-01"),  # other host -> ignored
        _snap(1, 10.0, host="web-01"),
        _snap(2, 16.0, host="web-01"),
    ]

    alerts = evaluate_rule(snapshots, _rule(min_delta_gb=5.0, streak_days=2))

    assert [a.date for a in alerts] == [dt.date(2026, 1, 3)]
