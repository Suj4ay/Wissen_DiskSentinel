"""Immutable domain data models for DiskSentinel."""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from typing import Literal

RuleType = Literal[
    "utilization_pct",
    "daily_growth_gb",
    "days_to_full",
    "inode_divergence",
]


@dataclass(frozen=True, slots=True)
class Snapshot:
    """Daily disk capacity snapshot for a single host."""

    date: dt.date
    host: str
    used_gb: float
    total_gb: float
    inode_pct: float

    @property
    def disk_util_pct(self) -> float:
        """Return disk space utilization percentage."""
        return (self.used_gb / self.total_gb) * 100.0

    @property
    def remaining_gb(self) -> float:
        """Return remaining free disk space in gigabytes."""
        return self.total_gb - self.used_gb


@dataclass(frozen=True, slots=True)
class RuleConfig:
    """Immutable configuration for a single monitoring rule."""

    id: str
    type: RuleType
    host: str
    threshold_pct: float | None = None
    hysteresis_pct: float | None = None
    min_delta_gb: float | None = None
    streak_days: int | None = None
    lookback_days: int | None = None
    max_days_left: float | None = None
    min_gap_pct: float | None = None


@dataclass(frozen=True, slots=True)
class Alert:
    """Explainable capacity alert emitted for a host on a specific date."""

    date: dt.date
    rule_id: str
    host: str
    rule_type: RuleType
    reason: str

    def sort_key(self) -> tuple[dt.date, str, str]:
        """Return deterministic ordering key: (date, rule_id, host)."""
        return (self.date, self.rule_id, self.host)

    def format_line(self) -> str:
        """Format the alert as a single deterministic output line."""
        return (
            f"{self.date.isoformat()} | {self.rule_id} | "
            f"{self.host} | {self.rule_type} | {self.reason}"
        )
