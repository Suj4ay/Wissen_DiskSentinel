"""Tests for strict CSV snapshot and JSON rule loading/validation."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import pytest

from disksentinel.models import RuleConfig, Snapshot
from disksentinel.validation import (
    InputValidationError,
    load_rules,
    load_snapshots,
    parse_rules,
    parse_snapshots,
)


def _write(tmp_path: Path, name: str, content: str) -> Path:
    path = tmp_path / name
    path.write_text(content, encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# CSV snapshot validation
# ---------------------------------------------------------------------------


def test_load_snapshots_valid_and_boundary_values(tmp_path: Path) -> None:
    """Valid rows including 0 used, full disk, and 0/100 inode_pct parse cleanly."""
    csv_path = _write(
        tmp_path,
        "snapshots.csv",
        "\n".join(
            [
                "date,host,used_gb,total_gb,inode_pct",
                "2026-01-02,web-01,0,100,0",
                "2026-01-01,db-01,250.5,250.5,100",
            ]
        ),
    )

    snapshots = load_snapshots(csv_path)

    assert snapshots == [
        Snapshot(
            date=dt.date(2026, 1, 2),
            host="web-01",
            used_gb=0.0,
            total_gb=100.0,
            inode_pct=0.0,
        ),
        Snapshot(
            date=dt.date(2026, 1, 1),
            host="db-01",
            used_gb=250.5,
            total_gb=250.5,
            inode_pct=100.0,
        ),
    ]


def test_load_snapshots_header_only_returns_empty_list(tmp_path: Path) -> None:
    """A CSV with a valid header and zero data rows is valid and returns []."""
    csv_path = _write(tmp_path, "empty_rows.csv", "date,host,used_gb,total_gb,inode_pct\n")
    assert load_snapshots(csv_path) == []


def test_load_snapshots_missing_file_raises(tmp_path: Path) -> None:
    with pytest.raises(InputValidationError, match="not found"):
        load_snapshots(tmp_path / "missing.csv")


def test_parse_snapshots_empty_file_raises() -> None:
    with pytest.raises(InputValidationError, match="empty"):
        parse_snapshots([])


@pytest.mark.parametrize(
    ("header", "expected_msg"),
    [
        ("date,host,used_gb,total_gb", "missing columns"),
        ("date,host,used_gb,total_gb,inode_pct,extra", "unexpected columns"),
        ("date,host,used_gb,total_gb,total_gb", "duplicate columns"),
    ],
)
def test_parse_snapshots_rejects_invalid_headers(header: str, expected_msg: str) -> None:
    with pytest.raises(InputValidationError, match=expected_msg):
        parse_snapshots([header, "2026-01-01,web-01,10,100,20"])


@pytest.mark.parametrize(
    "bad_row",
    [
        "2026-01-01,web-01,10,100",  # too few columns
        "2026-01-01,web-01,10,100,20,extra",  # too many columns
        "",  # blank line inside CSV
    ],
)
def test_parse_snapshots_rejects_malformed_row_width(bad_row: str) -> None:
    lines = ["date,host,used_gb,total_gb,inode_pct", bad_row]
    with pytest.raises(InputValidationError, match="CSV row 2"):
        parse_snapshots(lines)


@pytest.mark.parametrize(
    "bad_quoted_row",
    [
        '2026-01-01,"web-01,10,100,20',  # unclosed quote at EOF
        '2026-01-01,"web"01",10,100,20',  # unescaped quote inside quoted field
        '2026-01-01,"web"-01,10,100,20',  # trailing characters after closing quote
    ],
)
def test_parse_snapshots_rejects_malformed_csv_quoting(bad_quoted_row: str) -> None:
    lines = ["date,host,used_gb,total_gb,inode_pct", bad_quoted_row]
    with pytest.raises(InputValidationError, match="CSV row 2.*malformed CSV syntax"):
        parse_snapshots(lines)


def test_parse_snapshots_rejects_malformed_header_quoting() -> None:
    lines = ['"date,host,used_gb,total_gb,inode_pct', "2026-01-01,web-01,10,100,20"]
    with pytest.raises(InputValidationError, match="CSV row 1.*malformed CSV syntax"):
        parse_snapshots(lines)


@pytest.mark.parametrize(
    "bad_date",
    ["2026-02-30", "20260101", "01-01-2026", "2026-1-1", "not-a-date", ""],
)
def test_parse_snapshots_rejects_malformed_dates(bad_date: str) -> None:
    lines = [
        "date,host,used_gb,total_gb,inode_pct",
        f"{bad_date},web-01,10,100,20",
    ]
    with pytest.raises(InputValidationError, match="CSV row 2"):
        parse_snapshots(lines)


def test_parse_snapshots_rejects_empty_host() -> None:
    lines = [
        "date,host,used_gb,total_gb,inode_pct",
        "2026-01-01,   ,10,100,20",
    ]
    with pytest.raises(InputValidationError, match="CSV row 2.*host"):
        parse_snapshots(lines)


def test_parse_snapshots_rejects_duplicate_host_date() -> None:
    lines = [
        "date,host,used_gb,total_gb,inode_pct",
        "2026-01-01,web-01,10,100,20",
        "2026-01-01,web-01,12,100,22",
    ]
    with pytest.raises(InputValidationError, match="CSV row 3.*duplicate.*web-01"):
        parse_snapshots(lines)


@pytest.mark.parametrize(
    "row",
    [
        "2026-01-01,web-01,abc,100,20",
        "2026-01-01,web-01,,100,20",
        "2026-01-01,web-01,nan,100,20",
        "2026-01-01,web-01,NaN,100,20",
        "2026-01-01,web-01,inf,100,20",
        "2026-01-01,web-01,-Infinity,100,20",
        "2026-01-01,web-01,10,inf,20",
        "2026-01-01,web-01,10,100,nan",
    ],
)
def test_parse_snapshots_rejects_non_numeric_and_non_finite(row: str) -> None:
    lines = ["date,host,used_gb,total_gb,inode_pct", row]
    with pytest.raises(InputValidationError, match="CSV row 2"):
        parse_snapshots(lines)


@pytest.mark.parametrize(
    ("row", "pattern"),
    [
        ("2026-01-01,web-01,0,0,10", "total_gb must be > 0"),
        ("2026-01-01,web-01,0,-10,10", "total_gb must be > 0"),
        ("2026-01-01,web-01,-0.1,100,10", "used_gb must be >= 0"),
        ("2026-01-01,web-01,100.1,100,10", "cannot exceed total_gb"),
        ("2026-01-01,web-01,50,100,-0.1", "inode_pct must be in"),
        ("2026-01-01,web-01,50,100,100.1", "inode_pct must be in"),
    ],
)
def test_parse_snapshots_rejects_invalid_capacity_ranges(row: str, pattern: str) -> None:
    lines = ["date,host,used_gb,total_gb,inode_pct", row]
    with pytest.raises(InputValidationError, match=pattern):
        parse_snapshots(lines)


# ---------------------------------------------------------------------------
# JSON rules validation
# ---------------------------------------------------------------------------


def test_load_rules_valid_all_four_types(tmp_path: Path) -> None:
    """All four rule types with valid parameters and boundaries parse into RuleConfig."""
    rules_path = _write(
        tmp_path,
        "rules.json",
        json.dumps(
            {
                "rules": [
                    {
                        "id": "R1",
                        "type": "utilization_pct",
                        "host": "web-01",
                        "threshold_pct": 100,
                        "hysteresis_pct": 0,
                    },
                    {
                        "id": "R2",
                        "type": "daily_growth_gb",
                        "host": "web-01",
                        "min_delta_gb": 5.5,
                        "streak_days": 1,
                    },
                    {
                        "id": "R3",
                        "type": "days_to_full",
                        "host": "db-01",
                        "lookback_days": 1,
                        "max_days_left": 0,
                    },
                    {
                        "id": "R4",
                        "type": "inode_divergence",
                        "host": "  app-01  ",
                        "min_gap_pct": 100,
                    },
                ]
            }
        ),
    )

    rules = load_rules(rules_path)

    assert rules == [
        RuleConfig(
            id="R1",
            type="utilization_pct",
            host="web-01",
            threshold_pct=100.0,
            hysteresis_pct=0.0,
        ),
        RuleConfig(
            id="R2",
            type="daily_growth_gb",
            host="web-01",
            min_delta_gb=5.5,
            streak_days=1,
        ),
        RuleConfig(
            id="R3",
            type="days_to_full",
            host="db-01",
            lookback_days=1,
            max_days_left=0.0,
        ),
        RuleConfig(
            id="R4",
            type="inode_divergence",
            host="app-01",
            min_gap_pct=100.0,
        ),
    ]


def test_parse_rules_empty_rules_array_is_valid() -> None:
    assert parse_rules('{"rules": []}') == []


def test_load_rules_missing_file_raises(tmp_path: Path) -> None:
    with pytest.raises(InputValidationError, match="not found"):
        load_rules(tmp_path / "missing.json")


@pytest.mark.parametrize(
    "raw_json",
    [
        "{not valid json",
        "[]",
        '"string"',
        "{}",
        '{"rules": [], "extra": 1}',
        '{"rules": {}}',
        '{"rules": ["not-an-object"]}',
    ],
)
def test_parse_rules_rejects_invalid_top_level_or_syntax(raw_json: str) -> None:
    with pytest.raises(InputValidationError):
        parse_rules(raw_json)


@pytest.mark.parametrize(
    "raw_json",
    [
        '{"rules": [{"id": "R1", "type": "utilization_pct", "host": "web-01", "threshold_pct": NaN, "hysteresis_pct": 5}]}',
        '{"rules": [{"id": "R1", "type": "utilization_pct", "host": "web-01", "threshold_pct": Infinity, "hysteresis_pct": 5}]}',
        '{"rules": [{"id": "R1", "type": "utilization_pct", "host": "web-01", "threshold_pct": -Infinity, "hysteresis_pct": 5}]}',
    ],
)
def test_parse_rules_rejects_nan_and_infinity(raw_json: str) -> None:
    with pytest.raises(InputValidationError, match="non-finite"):
        parse_rules(raw_json)


@pytest.mark.parametrize(
    ("raw_json", "dup_key"),
    [
        ('{"rules": [], "rules": []}', "rules"),
        (
            '{"rules": [{"id": "R1", "id": "R2", "type": "inode_divergence", "host": "web-01", "min_gap_pct": 10}]}',
            "id",
        ),
        (
            '{"rules": [{"id": "R1", "type": "inode_divergence", "host": "web-01", "min_gap_pct": 10, "min_gap_pct": 20}]}',
            "min_gap_pct",
        ),
    ],
)
def test_parse_rules_rejects_duplicate_json_keys(raw_json: str, dup_key: str) -> None:
    with pytest.raises(InputValidationError, match=f"Duplicate JSON object key: '{dup_key}'"):
        parse_rules(raw_json)


def test_parse_rules_rejects_empty_and_duplicate_rule_ids() -> None:
    with pytest.raises(InputValidationError, match="non-empty"):
        parse_rules(
            '{"rules": [{"id": "  ", "type": "inode_divergence", "host": "web-01", "min_gap_pct": 10}]}'
        )

    dup_payload = json.dumps(
        {
            "rules": [
                {"id": "R1", "type": "inode_divergence", "host": "web-01", "min_gap_pct": 10},
                {"id": "R1", "type": "inode_divergence", "host": "db-01", "min_gap_pct": 20},
            ]
        }
    )
    with pytest.raises(InputValidationError, match="Duplicate rule id: 'R1'"):
        parse_rules(dup_payload)


def test_parse_rules_rejects_missing_empty_whitespace_and_non_string_host() -> None:
    with pytest.raises(InputValidationError, match="missing fields.*host"):
        parse_rules(
            '{"rules": [{"id": "R1", "type": "inode_divergence", "min_gap_pct": 10}]}'
        )

    for bad_host in ("", "   ", "\t\n", None, 123, True):
        payload = json.dumps(
            {
                "rules": [
                    {
                        "id": "R1",
                        "type": "inode_divergence",
                        "host": bad_host,
                        "min_gap_pct": 10,
                    }
                ]
            }
        )
        with pytest.raises(InputValidationError, match="'host' must be a non-empty string"):
            parse_rules(payload)


def test_parse_rules_trims_valid_host() -> None:
    rules = parse_rules(
        '{"rules": [{"id": "R1", "type": "inode_divergence", "host": "  web-01  ", "min_gap_pct": 15}]}'
    )
    assert len(rules) == 1
    assert rules[0].host == "web-01"


def test_parse_rules_rejects_unknown_type_and_missing_or_extra_params() -> None:
    with pytest.raises(InputValidationError, match="unknown or missing rule type"):
        parse_rules('{"rules": [{"id": "R1", "type": "unknown_rule", "host": "web-01"}]}')

    with pytest.raises(InputValidationError, match="missing fields"):
        parse_rules(
            '{"rules": [{"id": "R1", "type": "utilization_pct", "host": "web-01", "threshold_pct": 80}]}'
        )

    with pytest.raises(InputValidationError, match="unexpected fields"):
        parse_rules(
            '{"rules": [{"id": "R1", "type": "inode_divergence", "host": "web-01", "min_gap_pct": 20, "extra": 1}]}'
        )


@pytest.mark.parametrize(
    "rule_obj",
    [
        {"id": "R1", "type": "utilization_pct", "host": "web-01", "threshold_pct": True, "hysteresis_pct": 5},
        {"id": "R1", "type": "utilization_pct", "host": "web-01", "threshold_pct": 80, "hysteresis_pct": False},
        {"id": "R2", "type": "daily_growth_gb", "host": "web-01", "min_delta_gb": 5, "streak_days": True},
        {"id": "R2", "type": "daily_growth_gb", "host": "web-01", "min_delta_gb": 5, "streak_days": 3.0},
        {"id": "R3", "type": "days_to_full", "host": "web-01", "lookback_days": True, "max_days_left": 7},
        {"id": "R3", "type": "days_to_full", "host": "web-01", "lookback_days": 3.5, "max_days_left": 7},
        {"id": "R4", "type": "inode_divergence", "host": "web-01", "min_gap_pct": "20"},
    ],
)
def test_parse_rules_rejects_bool_and_wrong_numeric_types(rule_obj: dict[str, object]) -> None:
    with pytest.raises(InputValidationError):
        parse_rules(json.dumps({"rules": [rule_obj]}))


@pytest.mark.parametrize(
    ("rule_obj", "pattern"),
    [
        (
            {"id": "R1", "type": "utilization_pct", "host": "web-01", "threshold_pct": 0, "hysteresis_pct": 0},
            "threshold_pct",
        ),
        (
            {"id": "R1", "type": "utilization_pct", "host": "web-01", "threshold_pct": 100.1, "hysteresis_pct": 5},
            "threshold_pct",
        ),
        (
            {"id": "R1", "type": "utilization_pct", "host": "web-01", "threshold_pct": 80, "hysteresis_pct": -1},
            "hysteresis_pct",
        ),
        (
            {"id": "R1", "type": "utilization_pct", "host": "web-01", "threshold_pct": 80, "hysteresis_pct": 80},
            "hysteresis_pct",
        ),
        (
            {"id": "R2", "type": "daily_growth_gb", "host": "web-01", "min_delta_gb": 0, "streak_days": 2},
            "min_delta_gb",
        ),
        (
            {"id": "R2", "type": "daily_growth_gb", "host": "web-01", "min_delta_gb": 5, "streak_days": 0},
            "streak_days",
        ),
        (
            {"id": "R3", "type": "days_to_full", "host": "web-01", "lookback_days": 0, "max_days_left": 5},
            "lookback_days",
        ),
        (
            {"id": "R3", "type": "days_to_full", "host": "web-01", "lookback_days": 3, "max_days_left": -0.1},
            "max_days_left",
        ),
        (
            {"id": "R4", "type": "inode_divergence", "host": "web-01", "min_gap_pct": 0},
            "min_gap_pct",
        ),
        (
            {"id": "R4", "type": "inode_divergence", "host": "web-01", "min_gap_pct": 100.5},
            "min_gap_pct",
        ),
    ],
)
def test_parse_rules_rejects_invalid_parameter_ranges(
    rule_obj: dict[str, object], pattern: str
) -> None:
    with pytest.raises(InputValidationError, match=pattern):
        parse_rules(json.dumps({"rules": [rule_obj]}))
