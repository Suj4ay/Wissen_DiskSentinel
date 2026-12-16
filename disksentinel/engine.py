"""Monitoring evaluation engine for DiskSentinel."""

from __future__ import annotations

from collections import defaultdict
from typing import Sequence

from disksentinel.models import Alert, RuleConfig, Snapshot
from disksentinel.rules import evaluate_rule


def evaluate_rules(
    snapshots: Sequence[Snapshot],
    rules: Sequence[RuleConfig],
) -> list[Alert]:
    """Evaluate all configured rules against host snapshots and return sorted alerts."""
    snapshots_by_host: dict[str, list[Snapshot]] = defaultdict(list)
    for snap in snapshots:
        snapshots_by_host[snap.host].append(snap)

    alerts: list[Alert] = []
    for rule in rules:
        host_snapshots = snapshots_by_host.get(rule.host, ())
        alerts.extend(evaluate_rule(host_snapshots, rule))

    alerts.sort(key=lambda alert: alert.sort_key())
    return alerts
