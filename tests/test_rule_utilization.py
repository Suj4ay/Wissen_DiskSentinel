"""Unit tests for the utilization_pct monitoring rule."""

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
        inode_pct=10.0,
    )


def _rule(
    threshold_pct: float = 85.0,
    hysteresis_pct: float = 3.0,
    host: str = "web-01",
) -> RuleConfig:
    return RuleConfig(
        id="R_UTIL",
        type="utilization_pct",
        host=host,
        threshold_pct=threshold_pct,
        hysteresis_pct=hysteresis_pct,
    )


def test_utilization_exact_threshold_triggers_once_and_below_does_not() -> None:
    snapshots = [
        _snap(1, 84.99),
        _snap(2, 85.0),
        _snap(3, 90.0),
    ]

    alerts = evaluate_rule(snapshots, _rule(threshold_pct=85.0, hysteresis_pct=3.0))

    assert [a.date for a in alerts] == [dt.date(2026, 1, 2)]
    assert alerts[0].rule_id == "R_UTIL"
    assert alerts[0].host == "web-01"
    assert "85.00%" in alerts[0].reason


def test_utilization_hysteresis_strict_rearm_and_second_trigger() -> None:
    """Verify exact brief sequence: 86 fire, 87/84/82 silent, 81 re-arm, 86 fire."""
    snapshots = [
        _snap(1, 86.0),  # fire
        _snap(2, 87.0),  # still active -> no alert
        _snap(3, 84.0),  # inside hysteresis band -> no alert
        _snap(4, 82.0),  # equal to reset boundary (85 - 3) -> stays disarmed
        _snap(5, 86.0),  # did not re-arm on day 4 -> still no alert
        _snap(6, 81.0),  # strictly < 82 -> re-arms
        _snap(7, 86.0),  # fire again
    ]

    alerts = evaluate_rule(snapshots, _rule(threshold_pct=85.0, hysteresis_pct=3.0))

    assert [a.date for a in alerts] == [
        dt.date(2026, 1, 1),
        dt.date(2026, 1, 7),
    ]


def test_utilization_strict_less_than_not_weakened_by_float_artifacts() -> None:
    """58/100 must equal exactly 58.0% and NOT falsely re-arm when clear boundary is 58%."""
    snapshots = [
        _snap(1, 60.0),  # fire (60 >= 60)
        _snap(2, 58.0),  # exact boundary 60 - 2 = 58 -> must NOT re-arm
        _snap(3, 60.0),  # still disarmed -> no alert
        _snap(4, 57.9999),  # strictly < 58 -> re-arms
        _snap(5, 60.0),  # fires again
    ]

    alerts = evaluate_rule(snapshots, _rule(threshold_pct=60.0, hysteresis_pct=2.0))

    assert [a.date for a in alerts] == [
        dt.date(2026, 1, 1),
        dt.date(2026, 1, 5),
    ]


def test_utilization_zero_hysteresis_rearms_immediately_below_threshold() -> None:
    snapshots = [
        _snap(1, 80.0),  # fire
        _snap(2, 79.9),  # < 80 -> re-arm
        _snap(3, 80.0),  # fire again
    ]

    alerts = evaluate_rule(snapshots, _rule(threshold_pct=80.0, hysteresis_pct=0.0))

    assert [a.date for a in alerts] == [
        dt.date(2026, 1, 1),
        dt.date(2026, 1, 3),
    ]


def test_utilization_sorts_out_of_order_snapshots_and_filters_host() -> None:
    snapshots = [
        _snap(4, 90.0, host="web-01"),
        _snap(1, 95.0, host="db-01"),  # different host -> ignored
        _snap(3, 80.0, host="web-01"),
        _snap(1, 88.0, host="web-01"),  # chronological first breach
        _snap(2, 89.0, host="web-01"),
    ]

    alerts = evaluate_rule(snapshots, _rule(threshold_pct=85.0, hysteresis_pct=4.0))

    assert [a.date for a in alerts] == [
        dt.date(2026, 1, 1),
        dt.date(2026, 1, 4),
    ]
