# DiskSentinel

**DiskSentinel** is a zero-dependency Python CLI tool that monitors daily server disk capacity snapshots (CSV) against configurable rules (JSON) and emits sorted, explainable alerts.

## Key Features
- **Strict input validation:** Fails fast on malformed CSV/JSON, missing/extra columns or rule fields, duplicate `(date, host)` rows or JSON keys, `NaN`/`Infinity`, `bool` values used as numbers, and out-of-range metrics.
- **Explainable, edge-triggered alerts:** Prints one line per alert sorted by `(date, rule_id, host)` with measured values vs. configured thresholds; prints nothing on days without alerts.
- **Zero runtime dependencies:** Runs directly from a clean download using Python 3.10+ standard library (`Decimal` arithmetic avoids binary float boundary drift).

## Supported Rule Types
- **`utilization_pct`** (`threshold_pct`, `hysteresis_pct`): Fires once when `(used_gb / total_gb) * 100 >= threshold_pct`; re-arms strictly at `< threshold_pct - hysteresis_pct`.
- **`daily_growth_gb`** (`min_delta_gb`, `streak_days`): Counts consecutive calendar-day transitions with `delta_gb >= min_delta_gb`; fires once when `streak == streak_days` and resets on low growth or calendar gaps.
- **`days_to_full`** (`lookback_days`, `max_days_left`): Edge-triggers when `(total_gb - used_gb) / avg_growth <= max_days_left` over `lookback_days` consecutive days (`avg_growth > 0`); already-full disks (`used_gb == total_gb`) fire immediately at `0.00d`.
- **`inode_divergence`** (`min_gap_pct`): One-sided check firing once when `inode_pct - disk_util_pct >= min_gap_pct`; re-arms when false.

## Requirements & Quick Start
- **Runtime:** Python 3.10+ (zero external runtime packages).
- **Tests:** `pytest >= 7.0` (e.g., `pip install -e .[dev]` or use `.venv`).

Run the bundled demonstration datasets from the repository root:
```bash
# Mixed scenario: triggers all 4 rule types once (4 alerts)
python -m disksentinel examples/snapshots.csv examples/rules.json

# High-pressure scenario: triggers all 4 rules plus hysteresis & inode re-arming (6 alerts)
python -m disksentinel examples/high_usage.csv examples/rules.json

# Healthy baseline: stays within limits and prints nothing (0 alerts)
python -m disksentinel examples/normal_usage.csv examples/rules.json
```

Expected output for `examples/snapshots.csv`:
```text
2026-01-03 | R1_UTIL | web-01 | utilization_pct | utilization=86.00% >= threshold=85.00% (re-arm<80.00%)
2026-01-03 | R4_INODE | db-01 | inode_divergence | inode_gap=40.00% >= min_gap=30.00% (inode=62.00%, disk=22.00%)
2026-01-04 | R2_GROWTH | web-01 | daily_growth_gb | daily_growth=13.00GB >= min_delta=10.00GB (streak=3/3d)
2026-01-04 | R3_DTF | web-01 | days_to_full | days_left=1.29d <= max=3.00d (avg_growth=11.67GB/d over 3d, remaining=15.00GB)
```

Run the complete test suite:
```bash
pytest -v
```
*(In this workspace's virtual environment on Windows: `.\.venv\Scripts\python.exe -m pytest -v`.)*

## Architecture
- `disksentinel/models.py`: Immutable dataclasses (`Snapshot`, `RuleConfig`, `Alert`).
- `disksentinel/validation.py`: Strict CSV/JSON parsing, schema checks, and `InputValidationError`.
- `disksentinel/rules.py`: Pure per-host chronological evaluators for all four rule types.
- `disksentinel/engine.py`: Groups snapshots by host, evaluates all rules, and sorts alerts by `(date, rule_id, host)`.
- `disksentinel/cli.py` & `__main__.py`: `argparse` CLI writing alerts to `stdout` and errors to `stderr`.

## AI Usage, Mistakes & Corrections
*Prompt summaries below are paraphrased from the development session:*
- **Prompts (paraphrased):** Requested upfront requirements analysis, modular architecture, ambiguity/assumption review, test plan, and staged incremental implementation (models, strict validation, rule evaluators, engine/CLI, and examples/docs) with test verification at each stage.
- **Mistake 1 — Missing `host` field in initial `RuleConfig` & validation (Stages 1–2):** The initial `RuleConfig` and JSON schema omitted `"host"` on rules. Corrected before Stage 3 by adding required `host: str` to `RuleConfig`, enforcing non-empty `"host"` in `validation.py`, and adding host validation tests.
- **Mistake 2 — Initial rule semantics assumptions (Design phase):** Initially proposed latched daily alerts for `utilization_pct` and two-sided `abs()` divergence for `inode_divergence`. Corrected during design review to edge-triggered hysteresis and one-sided `inode_pct - disk_util_pct >= min_gap_pct` before implementing `rules.py`.
- **Mistake 3 — CSV quoting test assumption (Stage 2):** Initially tested `web"01` expecting `csv.reader(..., strict=True)` to raise `csv.Error`; test execution showed Python's `csv.reader` accepts quotes inside unquoted fields literally, so the test was updated to unescaped quotes inside a quoted field (`"web"01"`).
