"""Unit tests for the inode_divergence monitoring rule."""

from __future__ import annotations

import datetime as dt

from disksentinel.models import RuleConfig, Snapshot
from disksentinel.rules import evaluate_rule


def _snap(
    day: int,
    used_gb: float,
    inode_pct: float,
    *,
    total_gb: float = 100.0,
    host: str = "web-01",
) -> Snapshot:
    return Snapshot(
        date=dt.date(2026, 1, day),
        host=host,
        used_gb=used_gb,
        total_gb=total_gb,
        inode_pct=inode_pct,
    )


def _rule(min_gap_pct: float = 30.0, host: str = "web-01") -> RuleConfig:
    return RuleConfig(
        id="R_INODE",
        type="inode_divergence",
        host=host,
        min_gap_pct=min_gap_pct,
    )


def test_inode_divergence_exact_boundary_and_suppression() -> None:
    snapshots = [
        _snap(1, used_gb=20.0, inode_pct=49.9),  # gap = 29.9 < 30 -> silent
        _snap(2, used_gb=20.0, inode_pct=50.0),  # gap = 30.0 == 30 -> FIRE
        _snap(3, used_gb=20.0, inode_pct=75.0),  # gap = 55.0 >= 30 -> suppressed
    ]

    alerts = evaluate_rule(snapshots, _rule(min_gap_pct=30.0))

    assert [a.date for a in alerts] == [dt.date(2026, 1, 2)]
    assert "30.00%" in alerts[0].reason


def test_inode_divergence_rearms_when_false_and_fires_again() -> None:
    snapshots = [
        _snap(1, used_gb=10.0, inode_pct=45.0),  # gap = 35 >= 30 -> FIRE
        _snap(2, used_gb=10.0, inode_pct=50.0),  # gap = 40 >= 30 -> suppressed
        _snap(3, used_gb=30.0, inode_pct=55.0),  # gap = 25 < 30 -> re-arm
        _snap(4, used_gb=30.0, inode_pct=65.0),  # gap = 35 >= 30 -> FIRE again
    ]

    alerts = evaluate_rule(snapshots, _rule(min_gap_pct=30.0))

    assert [a.date for a in alerts] == [
        dt.date(2026, 1, 1),
        dt.date(2026, 1, 4),
    ]


def test_inode_divergence_is_one_sided_only() -> None:
    """High disk utilization with low inode usage (negative gap) must NEVER fire."""
    snapshots = [
        _snap(1, used_gb=90.0, inode_pct=10.0),  # gap = -80%
        _snap(2, used_gb=95.0, inode_pct=5.0),   # gap = -90%
    ]

    alerts = evaluate_rule(snapshots, _rule(min_gap_pct=20.0))
    assert alerts == []


def test_inode_divergence_sorts_out_of_order_and_ignores_other_hosts() -> None:
    snapshots = [
        _snap(3, used_gb=10.0, inode_pct=40.0, host="web-01"),  # gap=30 (active)
        _snap(1, used_gb=10.0, inode_pct=90.0, host="db-01"),   # other host -> ignored
        _snap(2, used_gb=10.0, inode_pct=50.0, host="web-01"),  # gap=40 (chronologically 1st!)
    ]

    alerts = evaluate_rule(snapshots, _rule(min_gap_pct=30.0))

    assert [a.date for a in alerts] == [dt.date(2026, 1, 2)]
