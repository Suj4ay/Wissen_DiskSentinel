"""Strict CSV snapshot and JSON rule loading and validation."""

from __future__ import annotations

import csv
import datetime as dt
import json
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable

from disksentinel.models import RuleConfig, RuleType, Snapshot

EXPECTED_CSV_COLUMNS: tuple[str, ...] = (
    "date",
    "host",
    "used_gb",
    "total_gb",
    "inode_pct",
)
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class InputValidationError(Exception):
    """Raised when input CSV or JSON data violates schema or domain rules."""


@dataclass(frozen=True, slots=True)
class _RuleSpec:
    """Declarative parameter schema and validator for a rule type."""

    params: dict[str, type[int] | type[float]]
    validate_bounds: Callable[[dict[str, Any], str], None]


def _validate_utilization_bounds(params: dict[str, Any], ctx: str) -> None:
    threshold = params["threshold_pct"]
    hysteresis = params["hysteresis_pct"]
    if not (0.0 < threshold <= 100.0):
        raise InputValidationError(
            f"{ctx}: threshold_pct must be in (0, 100], got {threshold}"
        )
    if not (0.0 <= hysteresis < threshold):
        raise InputValidationError(
            f"{ctx}: hysteresis_pct must satisfy 0 <= hysteresis_pct < threshold_pct "
            f"({threshold}), got {hysteresis}"
        )


def _validate_growth_bounds(params: dict[str, Any], ctx: str) -> None:
    if params["min_delta_gb"] <= 0.0:
        raise InputValidationError(
            f"{ctx}: min_delta_gb must be > 0, got {params['min_delta_gb']}"
        )
    if params["streak_days"] < 1:
        raise InputValidationError(
            f"{ctx}: streak_days must be >= 1, got {params['streak_days']}"
        )


def _validate_days_to_full_bounds(params: dict[str, Any], ctx: str) -> None:
    if params["lookback_days"] < 1:
        raise InputValidationError(
            f"{ctx}: lookback_days must be >= 1, got {params['lookback_days']}"
        )
    if params["max_days_left"] < 0.0:
        raise InputValidationError(
            f"{ctx}: max_days_left must be >= 0, got {params['max_days_left']}"
        )


def _validate_inode_bounds(params: dict[str, Any], ctx: str) -> None:
    gap = params["min_gap_pct"]
    if not (0.0 < gap <= 100.0):
        raise InputValidationError(
            f"{ctx}: min_gap_pct must be in (0, 100], got {gap}"
        )


_RULE_SPECS: dict[RuleType, _RuleSpec] = {
    "utilization_pct": _RuleSpec(
        params={"threshold_pct": float, "hysteresis_pct": float},
        validate_bounds=_validate_utilization_bounds,
    ),
    "daily_growth_gb": _RuleSpec(
        params={"min_delta_gb": float, "streak_days": int},
        validate_bounds=_validate_growth_bounds,
    ),
    "days_to_full": _RuleSpec(
        params={"lookback_days": int, "max_days_left": float},
        validate_bounds=_validate_days_to_full_bounds,
    ),
    "inode_divergence": _RuleSpec(
        params={"min_gap_pct": float},
        validate_bounds=_validate_inode_bounds,
    ),
}


def _read_text_file(path: Path | str, label: str) -> str:
    file_path = Path(path)
    try:
        return file_path.read_text(encoding="utf-8-sig")
    except FileNotFoundError as exc:
        raise InputValidationError(f"{label} file not found: {file_path}") from exc
    except IsADirectoryError as exc:
        raise InputValidationError(
            f"{label} path is a directory, expected a file: {file_path}"
        ) from exc
    except (OSError, UnicodeDecodeError) as exc:
        raise InputValidationError(
            f"Unable to read {label} file '{file_path}': {exc}"
        ) from exc


def _parse_iso_date(raw: str, row_num: int) -> dt.date:
    value = raw.strip()
    if not _ISO_DATE_RE.match(value):
        raise InputValidationError(
            f"CSV row {row_num}: invalid date '{raw}', expected YYYY-MM-DD"
        )
    try:
        return dt.date.fromisoformat(value)
    except ValueError as exc:
        raise InputValidationError(
            f"CSV row {row_num}: invalid calendar date '{raw}'"
        ) from exc


def _parse_csv_float(raw: str, field_name: str, row_num: int) -> float:
    text = raw.strip()
    if not text:
        raise InputValidationError(
            f"CSV row {row_num}: missing numeric value for '{field_name}'"
        )
    try:
        value = float(text)
    except ValueError as exc:
        raise InputValidationError(
            f"CSV row {row_num}: invalid numeric value for '{field_name}': '{raw}'"
        ) from exc
    if not math.isfinite(value):
        raise InputValidationError(
            f"CSV row {row_num}: non-finite value '{raw}' for '{field_name}'"
        )
    return value


def _validate_csv_header(header: list[str]) -> list[str]:
    cleaned = [col.strip() for col in header]
    if len(set(cleaned)) != len(cleaned):
        raise InputValidationError(f"CSV header contains duplicate columns: {cleaned}")

    expected_set = set(EXPECTED_CSV_COLUMNS)
    actual_set = set(cleaned)
    missing = sorted(expected_set - actual_set)
    extra = sorted(actual_set - expected_set)
    if missing or extra:
        parts: list[str] = []
        if missing:
            parts.append(f"missing columns {missing}")
        if extra:
            parts.append(f"unexpected columns {extra}")
        raise InputValidationError(f"Invalid CSV header: {', '.join(parts)}")
    return cleaned


def parse_snapshots(lines: Iterable[str]) -> list[Snapshot]:
    """Parse and validate daily disk snapshots from CSV text lines."""
    reader = csv.reader(lines, strict=True)
    try:
        raw_header = next(reader)
    except StopIteration as exc:
        raise InputValidationError("CSV input is empty (missing header row)") from exc
    except csv.Error as exc:
        raise InputValidationError(f"CSV row 1: malformed CSV syntax: {exc}") from exc

    header = _validate_csv_header(raw_header)
    snapshots: list[Snapshot] = []
    seen_keys: dict[tuple[dt.date, str], int] = {}

    row_num = 2
    try:
        for row in reader:
            if len(row) != len(header):
                raise InputValidationError(
                    f"CSV row {row_num}: expected {len(header)} columns, got {len(row)}"
                )
            record = dict(zip(header, row))

            date = _parse_iso_date(record["date"], row_num)
            host = record["host"].strip()
            if not host:
                raise InputValidationError(f"CSV row {row_num}: 'host' cannot be empty")

            key = (date, host)
            if key in seen_keys:
                raise InputValidationError(
                    f"CSV row {row_num}: duplicate snapshot for host '{host}' on "
                    f"{date.isoformat()} (first seen at row {seen_keys[key]})"
                )
            seen_keys[key] = row_num

            used_gb = _parse_csv_float(record["used_gb"], "used_gb", row_num)
            total_gb = _parse_csv_float(record["total_gb"], "total_gb", row_num)
            inode_pct = _parse_csv_float(record["inode_pct"], "inode_pct", row_num)

            if total_gb <= 0.0:
                raise InputValidationError(
                    f"CSV row {row_num}: total_gb must be > 0, got {total_gb}"
                )
            if used_gb < 0.0:
                raise InputValidationError(
                    f"CSV row {row_num}: used_gb must be >= 0, got {used_gb}"
                )
            if used_gb > total_gb:
                raise InputValidationError(
                    f"CSV row {row_num}: used_gb ({used_gb}) cannot exceed "
                    f"total_gb ({total_gb})"
                )
            if not (0.0 <= inode_pct <= 100.0):
                raise InputValidationError(
                    f"CSV row {row_num}: inode_pct must be in [0, 100], got {inode_pct}"
                )

            snapshots.append(
                Snapshot(
                    date=date,
                    host=host,
                    used_gb=used_gb,
                    total_gb=total_gb,
                    inode_pct=inode_pct,
                )
            )
            row_num += 1
    except csv.Error as exc:
        raise InputValidationError(
            f"CSV row {row_num}: malformed CSV syntax: {exc}"
        ) from exc

    return snapshots


def load_snapshots(csv_path: Path | str) -> list[Snapshot]:
    """Load and validate daily disk snapshots from a CSV file."""
    content = _read_text_file(csv_path, "CSV")
    return parse_snapshots(content.splitlines())


def _reject_json_constant(constant: str) -> Any:
    raise InputValidationError(
        f"Invalid non-finite JSON numeric constant: '{constant}'"
    )


def _reject_duplicate_json_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj: dict[str, Any] = {}
    for key, value in pairs:
        if key in obj:
            raise InputValidationError(f"Duplicate JSON object key: '{key}'")
        obj[key] = value
    return obj


def _parse_json_number(
    value: Any, expected_type: type[int] | type[float], field: str, ctx: str
) -> int | float:
    if isinstance(value, bool):
        raise InputValidationError(
            f"{ctx}: '{field}' must be a number, not bool"
        )
    if expected_type is int:
        if not isinstance(value, int):
            raise InputValidationError(
                f"{ctx}: '{field}' must be an integer, got {type(value).__name__}"
            )
        return value
    if not isinstance(value, (int, float)):
        raise InputValidationError(
            f"{ctx}: '{field}' must be a number, got {type(value).__name__}"
        )
    numeric = float(value)
    if not math.isfinite(numeric):
        raise InputValidationError(
            f"{ctx}: '{field}' must be finite, got {value}"
        )
    return numeric


def _validate_rule_entry(entry: Any, index: int, seen_ids: set[str]) -> RuleConfig:
    if not isinstance(entry, dict):
        raise InputValidationError(
            f"Rule at index {index}: expected a JSON object, got {type(entry).__name__}"
        )

    raw_id = entry.get("id")
    if not isinstance(raw_id, str) or not raw_id.strip():
        raise InputValidationError(
            f"Rule at index {index}: 'id' must be a non-empty string"
        )
    rule_id = raw_id.strip()
    if rule_id in seen_ids:
        raise InputValidationError(f"Duplicate rule id: '{rule_id}'")
    seen_ids.add(rule_id)

    ctx = f"Rule '{rule_id}' (index {index})"
    raw_type = entry.get("type")
    if not isinstance(raw_type, str) or raw_type not in _RULE_SPECS:
        raise InputValidationError(
            f"{ctx}: unknown or missing rule type '{raw_type}', "
            f"expected one of {sorted(_RULE_SPECS)}"
        )
    rule_type: RuleType = raw_type  # type: ignore[assignment]
    spec = _RULE_SPECS[rule_type]

    expected_keys = {"id", "type", "host", *spec.params.keys()}
    actual_keys = set(entry.keys())
    missing = sorted(expected_keys - actual_keys)
    extra = sorted(actual_keys - expected_keys)
    if missing or extra:
        parts: list[str] = []
        if missing:
            parts.append(f"missing fields {missing}")
        if extra:
            parts.append(f"unexpected fields {extra}")
        raise InputValidationError(f"{ctx}: {', '.join(parts)}")

    raw_host = entry["host"]
    if not isinstance(raw_host, str) or not raw_host.strip():
        raise InputValidationError(f"{ctx}: 'host' must be a non-empty string")
    host = raw_host.strip()

    parsed_params: dict[str, Any] = {}
    for param_name, param_type in spec.params.items():
        parsed_params[param_name] = _parse_json_number(
            entry[param_name], param_type, param_name, ctx
        )

    spec.validate_bounds(parsed_params, ctx)
    return RuleConfig(id=rule_id, type=rule_type, host=host, **parsed_params)


def parse_rules(raw_json: str) -> list[RuleConfig]:
    """Parse and validate monitoring rules from a JSON string."""
    try:
        payload = json.loads(
            raw_json,
            parse_constant=_reject_json_constant,
            object_pairs_hook=_reject_duplicate_json_keys,
        )
    except json.JSONDecodeError as exc:
        raise InputValidationError(f"Invalid JSON syntax: {exc}") from exc

    if not isinstance(payload, dict):
        raise InputValidationError(
            f"Rules JSON top-level must be an object, got {type(payload).__name__}"
        )

    top_keys = set(payload.keys())
    if top_keys != {"rules"}:
        missing = sorted({"rules"} - top_keys)
        extra = sorted(top_keys - {"rules"})
        parts: list[str] = []
        if missing:
            parts.append(f"missing key {missing}")
        if extra:
            parts.append(f"unexpected keys {extra}")
        raise InputValidationError(
            f"Invalid rules JSON top-level schema: {', '.join(parts)}"
        )

    rules_raw = payload["rules"]
    if not isinstance(rules_raw, list):
        raise InputValidationError(
            f"'rules' must be a JSON array, got {type(rules_raw).__name__}"
        )

    seen_ids: set[str] = set()
    return [
        _validate_rule_entry(entry, index, seen_ids)
        for index, entry in enumerate(rules_raw)
    ]


def load_rules(json_path: Path | str) -> list[RuleConfig]:
    """Load and validate monitoring rules from a JSON file."""
    content = _read_text_file(json_path, "JSON")
    return parse_rules(content)
