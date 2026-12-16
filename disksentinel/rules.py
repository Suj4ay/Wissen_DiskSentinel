"""Monitoring rule evaluators for DiskSentinel."""

from __future__ import annotations

from decimal import Decimal
from typing import Callable, Sequence

from disksentinel.models import Alert, RuleConfig, RuleType, Snapshot

_HUNDRED = Decimal(100)
_ZERO = Decimal(0)


def _to_decimal(value: float | int) -> Decimal:
    """Convert a validated numeric value to an exact Decimal representation."""
    return Decimal(str(value))


def _decimal_util_pct(snapshot: Snapshot) -> Decimal:
    """Compute exact decimal disk utilization percentage (used / total * 100)."""
    return (_to_decimal(snapshot.used_gb) * _HUNDRED) / _to_decimal(snapshot.total_gb)


def _require_float(value: float | None, name: str, rule: RuleConfig) -> Decimal:
    if value is None:
        raise ValueError(f"Rule '{rule.id}' ({rule.type}) missing required '{name}'")
    return _to_decimal(value)


def _require_int(value: int | None, name: str, rule: RuleConfig) -> int:
    if value is None:
        raise ValueError(f"Rule '{rule.id}' ({rule.type}) missing required '{name}'")
    return value


def _eval_utilization_pct(snapshots: list[Snapshot], rule: RuleConfig) -> list[Alert]:
    threshold = _require_float(rule.threshold_pct, "threshold_pct", rule)
    hysteresis = _require_float(rule.hysteresis_pct, "hysteresis_pct", rule)
    clear_below = threshold - hysteresis

    alerts: list[Alert] = []
    armed = True

    for snap in snapshots:
        util = _decimal_util_pct(snap)
        if armed and util >= threshold:
            alerts.append(
                Alert(
                    date=snap.date,
                    rule_id=rule.id,
                    host=snap.host,
                    rule_type=rule.type,
                    reason=(
                        f"utilization={float(util):.2f}% >= "
                        f"threshold={float(threshold):.2f}% "
                        f"(re-arm<{float(clear_below):.2f}%)"
                    ),
                )
            )
            armed = False
        elif not armed and util < clear_below:
            armed = True

    return alerts


def _eval_daily_growth_gb(snapshots: list[Snapshot], rule: RuleConfig) -> list[Alert]:
    min_delta = _require_float(rule.min_delta_gb, "min_delta_gb", rule)
    streak_days = _require_int(rule.streak_days, "streak_days", rule)

    alerts: list[Alert] = []
    streak = 0

    for idx in range(1, len(snapshots)):
        prev = snapshots[idx - 1]
        curr = snapshots[idx]
        if (curr.date - prev.date).days != 1:
            streak = 0
            continue

        delta = _to_decimal(curr.used_gb) - _to_decimal(prev.used_gb)
        if delta >= min_delta:
            streak += 1
            if streak == streak_days:
                alerts.append(
                    Alert(
                        date=curr.date,
                        rule_id=rule.id,
                        host=curr.host,
                        rule_type=rule.type,
                        reason=(
                            f"daily_growth={float(delta):.2f}GB >= "
                            f"min_delta={float(min_delta):.2f}GB "
                            f"(streak={streak}/{streak_days}d)"
                        ),
                    )
                )
        else:
            streak = 0

    return alerts


def _eval_days_to_full(snapshots: list[Snapshot], rule: RuleConfig) -> list[Alert]:
    lookback_days = _require_int(rule.lookback_days, "lookback_days", rule)
    max_days_left = _require_float(rule.max_days_left, "max_days_left", rule)

    alerts: list[Alert] = []
    active = False

    for idx, curr in enumerate(snapshots):
        remaining = _to_decimal(curr.total_gb) - _to_decimal(curr.used_gb)
        condition = False
        reason = ""

        # Check already-full before lookback history so full disks alert immediately.
        if remaining <= _ZERO:
            days_left = _ZERO
            condition = days_left <= max_days_left
            reason = (
                f"days_left=0.00d <= max={float(max_days_left):.2f}d "
                f"(disk full: {curr.used_gb:.2f}/{curr.total_gb:.2f}GB)"
            )
        elif idx >= lookback_days:
            past = snapshots[idx - lookback_days]
            if (curr.date - past.date).days == lookback_days:
                avg_growth = (
                    _to_decimal(curr.used_gb) - _to_decimal(past.used_gb)
                ) / Decimal(lookback_days)
                if avg_growth > _ZERO:
                    days_left = remaining / avg_growth
                    condition = days_left <= max_days_left
                    reason = (
                        f"days_left={float(days_left):.2f}d <= "
                        f"max={float(max_days_left):.2f}d "
                        f"(avg_growth={float(avg_growth):.2f}GB/d over "
                        f"{lookback_days}d, remaining={float(remaining):.2f}GB)"
                    )

        if condition and not active:
            alerts.append(
                Alert(
                    date=curr.date,
                    rule_id=rule.id,
                    host=curr.host,
                    rule_type=rule.type,
                    reason=reason,
                )
            )
            active = True
        elif not condition and active:
            active = False

    return alerts


def _eval_inode_divergence(snapshots: list[Snapshot], rule: RuleConfig) -> list[Alert]:
    min_gap = _require_float(rule.min_gap_pct, "min_gap_pct", rule)

    alerts: list[Alert] = []
    active = False

    for snap in snapshots:
        disk_util = _decimal_util_pct(snap)
        gap = _to_decimal(snap.inode_pct) - disk_util
        condition = gap >= min_gap

        if condition and not active:
            alerts.append(
                Alert(
                    date=snap.date,
                    rule_id=rule.id,
                    host=snap.host,
                    rule_type=rule.type,
                    reason=(
                        f"inode_gap={float(gap):.2f}% >= "
                        f"min_gap={float(min_gap):.2f}% "
                        f"(inode={snap.inode_pct:.2f}%, disk={float(disk_util):.2f}%)"
                    ),
                )
            )
            active = True
        elif not condition and active:
            active = False

    return alerts


_EVALUATORS: dict[RuleType, Callable[[list[Snapshot], RuleConfig], list[Alert]]] = {
    "utilization_pct": _eval_utilization_pct,
    "daily_growth_gb": _eval_daily_growth_gb,
    "days_to_full": _eval_days_to_full,
    "inode_divergence": _eval_inode_divergence,
}


def evaluate_rule(snapshots: Sequence[Snapshot], rule: RuleConfig) -> list[Alert]:
    """Evaluate a single monitoring rule against host-matched snapshots in chronological order."""
    evaluator = _EVALUATORS.get(rule.type)
    if evaluator is None:
        raise ValueError(f"Unsupported rule type: '{rule.type}'")

    ordered = sorted(
        (snap for snap in snapshots if snap.host == rule.host),
        key=lambda snap: snap.date,
    )
    return evaluator(ordered, rule)
