"""Unit tests for the days_to_full monitoring rule."""

from __future__ import annotations

import datetime as dt

from disksentinel.models import RuleConfig, Snapshot
from disksentinel.rules import evaluate_rule


def _snap(
    day: int,
    used_gb: float,
    *,
    total_gb: float = 100.0,
    host: str = "web-01",
) -> Snapshot:
    return Snapshot(
        date=dt.date(2026, 1, day),
        host=host,
        used_gb=used_gb,
        total_gb=total_gb,
        inode_pct=20.0,
    )


def _rule(
    lookback_days: int = 3,
    max_days_left: float = 4.0,
    host: str = "web-01",
) -> RuleConfig:
    return RuleConfig(
        id="R_DTF",
        type="days_to_full",
        host=host,
        lookback_days=lookback_days,
        max_days_left=max_days_left,
    )


def test_days_to_full_requires_complete_lookback_history_when_not_full() -> None:
    snapshots = [
        _snap(1, 50.0),
        _snap(2, 60.0),
        _snap(3, 70.0),  # only 2 transitions for lookback_days=3 -> silent
    ]

    alerts = evaluate_rule(snapshots, _rule(lookback_days=3, max_days_left=5.0))
    assert alerts == []


def test_days_to_full_first_trigger_suppression_rearm_and_retrigger() -> None:
    """Fires on first breach, suppresses while true, re-arms when false, fires again."""
    snapshots = [
        _snap(1, 30.0),
        _snap(2, 40.0),
        _snap(3, 50.0),
        _snap(4, 60.0),  # avg=(60-30)/3=10 GB/d, rem=40 -> 4.0 days left <= 4.0 -> FIRE
        _snap(5, 70.0),  # avg=10, rem=30 -> 3.0 <= 4.0 -> suppressed (already active)
        _snap(6, 70.0),  # avg=(70-40)/3=10, rem=30 -> 3.0 <= 4.0 -> suppressed
        _snap(7, 40.0),  # cleanup: avg=(40-50)/3 < 0 -> false -> re-arms
        _snap(8, 50.0),  # avg=(50-70)/3 < 0 -> false
        _snap(9, 60.0),  # avg=(60-70)/3 < 0 -> false
        _snap(10, 70.0),  # avg=(70-40)/3=10, rem=30 -> 3.0 <= 4.0 -> FIRE again
    ]

    alerts = evaluate_rule(snapshots, _rule(lookback_days=3, max_days_left=4.0))

    assert [a.date for a in alerts] == [
        dt.date(2026, 1, 4),
        dt.date(2026, 1, 10),
    ]
    assert "4.00d" in alerts[0].reason
    assert "3.00d" in alerts[1].reason


def test_days_to_full_zero_or_negative_growth_does_not_fire() -> None:
    snapshots = [
        _snap(1, 80.0),
        _snap(2, 80.0),
        _snap(3, 80.0),
        _snap(4, 80.0),  # flat (avg=0) -> silent
        _snap(5, 75.0),  # shrinking (avg<0) -> silent
    ]

    alerts = evaluate_rule(snapshots, _rule(lookback_days=3, max_days_left=5.0))
    assert alerts == []


def test_days_to_full_missing_calendar_day_breaks_window_and_rearms() -> None:
    snapshots = [
        _snap(1, 40.0),
        _snap(2, 50.0),
        _snap(3, 60.0),
        _snap(4, 70.0),  # avg=10, rem=30 -> 3.0d <= 4.0 -> FIRE
        # day 5 missing!
        _snap(6, 80.0),  # gap in [day 3, day 6] -> insufficient consecutive window -> re-arm
        _snap(7, 85.0),  # gap in [day 4, day 7] -> no alert
        _snap(8, 90.0),  # gap in [day 5, day 8] -> no alert
        _snap(9, 95.0),  # consecutive [day 6..9]: avg=(95-80)/3=5, rem=5 -> 1.0d <= 4.0 -> FIRE
    ]

    alerts = evaluate_rule(snapshots, _rule(lookback_days=3, max_days_left=4.0))

    assert [a.date for a in alerts] == [
        dt.date(2026, 1, 4),
        dt.date(2026, 1, 9),
    ]


def test_days_to_full_already_full_fires_immediately_without_history() -> None:
    """Already-full disk (used == total) triggers immediately at 0.0d and re-arms only after cleanup."""
    snapshots = [
        _snap(1, 100.0, total_gb=100.0),  # no lookback history, full -> FIRE immediately
        _snap(2, 100.0, total_gb=100.0),  # still full -> suppressed
        _snap(3, 100.0, total_gb=100.0),  # still full -> suppressed
        _snap(4, 100.0, total_gb=100.0),  # avg_growth=0, still full -> suppressed, no ZeroDivisionError
        _snap(5, 20.0, total_gb=100.0),   # cleaned up -> avg_growth < 0 -> re-arms
        _snap(6, 100.0, total_gb=100.0),  # full again -> FIRE
    ]

    alerts = evaluate_rule(snapshots, _rule(lookback_days=3, max_days_left=0.0))

    assert [a.date for a in alerts] == [
        dt.date(2026, 1, 1),
        dt.date(2026, 1, 6),
    ]
    assert "0.00d" in alerts[0].reason


def test_days_to_full_sorts_out_of_order_and_ignores_other_hosts() -> None:
    snapshots = [
        _snap(4, 80.0, host="web-01"),
        _snap(1, 99.0, host="db-01"),  # other host -> ignored
        _snap(2, 60.0, host="web-01"),
        _snap(1, 50.0, host="web-01"),
        _snap(3, 70.0, host="web-01"),
    ]

    alerts = evaluate_rule(snapshots, _rule(lookback_days=3, max_days_left=2.0))

    assert [a.date for a in alerts] == [dt.date(2026, 1, 4)]
