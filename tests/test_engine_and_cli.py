"""Integration tests for the DiskSentinel evaluation engine and CLI."""

from __future__ import annotations

import datetime as dt
import io
import json
import subprocess
import sys
from pathlib import Path

import pytest

from disksentinel.cli import main, run_cli
from disksentinel.engine import evaluate_rules
from disksentinel.models import Alert, RuleConfig, Snapshot
from disksentinel.validation import load_rules, load_snapshots

REPO_ROOT = Path(__file__).resolve().parent.parent


def _write(tmp_path: Path, name: str, content: str) -> Path:
    path = tmp_path / name
    path.write_text(content, encoding="utf-8")
    return path


def _run_cli_subprocess(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "disksentinel", *args],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


# ---------------------------------------------------------------------------
# Engine tests
# ---------------------------------------------------------------------------


def test_evaluate_rules_multiple_hosts_and_deterministic_sorting() -> None:
    """Alerts from multiple hosts/rules sort strictly by (date, rule_id, host)."""
    snapshots = [
        Snapshot(dt.date(2026, 1, 2), "web-01", 90.0, 100.0, 20.0),
        Snapshot(dt.date(2026, 1, 1), "web-01", 20.0, 100.0, 70.0),
        Snapshot(dt.date(2026, 1, 2), "db-01", 80.0, 100.0, 10.0),
        Snapshot(dt.date(2026, 1, 1), "db-01", 60.0, 100.0, 10.0),
        Snapshot(dt.date(2026, 1, 2), "ignored-host", 99.0, 100.0, 99.0),
    ]
    # Intentionally unsorted rule IDs: R10 before R02 before R01
    rules = [
        RuleConfig(
            id="R10",
            type="utilization_pct",
            host="web-01",
            threshold_pct=85.0,
            hysteresis_pct=5.0,
        ),
        RuleConfig(
            id="R02",
            type="daily_growth_gb",
            host="db-01",
            min_delta_gb=15.0,
            streak_days=1,
        ),
        RuleConfig(
            id="R01",
            type="inode_divergence",
            host="web-01",
            min_gap_pct=40.0,
        ),
        RuleConfig(
            id="R99",
            type="utilization_pct",
            host="missing-host",
            threshold_pct=50.0,
            hysteresis_pct=5.0,
        ),
    ]

    alerts = evaluate_rules(snapshots, rules)

    assert [(a.date, a.rule_id, a.host) for a in alerts] == [
        (dt.date(2026, 1, 1), "R01", "web-01"),
        (dt.date(2026, 1, 2), "R02", "db-01"),
        (dt.date(2026, 1, 2), "R10", "web-01"),
    ]


def test_evaluate_rules_sort_tie_breaks_by_host() -> None:
    """Alert.sort_key orders ties on (date, rule_id) deterministically by host."""
    a_z = Alert(dt.date(2026, 1, 1), "R1", "web-02", "utilization_pct", "r")
    a_a = Alert(dt.date(2026, 1, 1), "R1", "db-01", "utilization_pct", "r")

    assert sorted([a_z, a_a], key=lambda a: a.sort_key()) == [a_a, a_z]


def test_evaluate_rules_empty_inputs_return_empty_list() -> None:
    snap = Snapshot(dt.date(2026, 1, 1), "web-01", 50.0, 100.0, 10.0)
    rule = RuleConfig("R1", "utilization_pct", "web-01", threshold_pct=80.0, hysteresis_pct=5.0)

    assert evaluate_rules([], [rule]) == []
    assert evaluate_rules([snap], []) == []


# ---------------------------------------------------------------------------
# CLI tests (in-process + subprocess)
# ---------------------------------------------------------------------------


def test_cli_subprocess_valid_alerts_sorted_output(tmp_path: Path) -> None:
    csv_path = _write(
        tmp_path,
        "snapshots.csv",
        "\n".join(
            [
                "date,host,used_gb,total_gb,inode_pct",
                "2026-01-03,web-01,90,100,10",
                "2026-01-01,db-01,20,100,80",
                "2026-01-02,web-01,70,100,10",
                "2026-01-01,web-01,50,100,10",
                "2026-01-03,db-01,25,100,82",
            ]
        ),
    )
    json_path = _write(
        tmp_path,
        "rules.json",
        json.dumps(
            {
                "rules": [
                    {
                        "id": "R_UTIL",
                        "type": "utilization_pct",
                        "host": "web-01",
                        "threshold_pct": 85,
                        "hysteresis_pct": 5,
                    },
                    {
                        "id": "R_GROWTH",
                        "type": "daily_growth_gb",
                        "host": "web-01",
                        "min_delta_gb": 15,
                        "streak_days": 2,
                    },
                    {
                        "id": "R_INODE",
                        "type": "inode_divergence",
                        "host": "db-01",
                        "min_gap_pct": 50,
                    },
                ]
            }
        ),
    )

    result = _run_cli_subprocess(str(csv_path), str(json_path))

    assert result.returncode == 0
    assert result.stderr == ""

    lines = result.stdout.splitlines()
    assert len(lines) == 3
    assert lines[0].startswith("2026-01-01 | R_INODE | db-01 | inode_divergence | ")
    assert lines[1].startswith("2026-01-03 | R_GROWTH | web-01 | daily_growth_gb | ")
    assert lines[2].startswith("2026-01-03 | R_UTIL | web-01 | utilization_pct | ")


def test_cli_subprocess_no_alerts_prints_empty_stdout(tmp_path: Path) -> None:
    csv_path = _write(
        tmp_path,
        "snapshots.csv",
        "\n".join(
            [
                "date,host,used_gb,total_gb,inode_pct",
                "2026-01-01,web-01,20,100,10",
                "2026-01-02,web-01,21,100,11",
            ]
        ),
    )
    json_path = _write(
        tmp_path,
        "rules.json",
        json.dumps(
            {
                "rules": [
                    {
                        "id": "R1",
                        "type": "utilization_pct",
                        "host": "web-01",
                        "threshold_pct": 90,
                        "hysteresis_pct": 5,
                    }
                ]
            }
        ),
    )

    result = _run_cli_subprocess(str(csv_path), str(json_path))

    assert result.returncode == 0
    assert result.stdout == ""
    assert result.stderr == ""


def test_cli_subprocess_header_only_csv_exits_zero_silently(tmp_path: Path) -> None:
    csv_path = _write(tmp_path, "empty.csv", "date,host,used_gb,total_gb,inode_pct\n")
    json_path = _write(tmp_path, "rules.json", '{"rules": []}')

    result = _run_cli_subprocess(str(csv_path), str(json_path))

    assert result.returncode == 0
    assert result.stdout == ""
    assert result.stderr == ""


def test_cli_subprocess_missing_files_return_nonzero_and_stderr(tmp_path: Path) -> None:
    json_path = _write(tmp_path, "rules.json", '{"rules": []}')
    missing_csv = tmp_path / "missing.csv"

    res_missing_csv = _run_cli_subprocess(str(missing_csv), str(json_path))
    assert res_missing_csv.returncode == 1
    assert res_missing_csv.stdout == ""
    assert "Error: CSV file not found" in res_missing_csv.stderr

    csv_path = _write(tmp_path, "ok.csv", "date,host,used_gb,total_gb,inode_pct\n")
    missing_json = tmp_path / "missing.json"

    res_missing_json = _run_cli_subprocess(str(csv_path), str(missing_json))
    assert res_missing_json.returncode == 1
    assert res_missing_json.stdout == ""
    assert "Error: JSON file not found" in res_missing_json.stderr


def test_cli_subprocess_invalid_inputs_return_nonzero_and_empty_stdout(
    tmp_path: Path,
) -> None:
    bad_csv = _write(
        tmp_path,
        "bad.csv",
        "date,host,used_gb,total_gb,inode_pct\n2026-01-01,web-01,120,100,10\n",
    )
    good_json = _write(tmp_path, "good.json", '{"rules": []}')

    res_csv = _run_cli_subprocess(str(bad_csv), str(good_json))
    assert res_csv.returncode == 1
    assert res_csv.stdout == ""
    assert "CSV row 2" in res_csv.stderr

    good_csv = _write(
        tmp_path,
        "good.csv",
        "date,host,used_gb,total_gb,inode_pct\n2026-01-01,web-01,10,100,10\n",
    )
    bad_json = _write(
        tmp_path,
        "bad.json",
        '{"rules": [{"id": "R1", "type": "inode_divergence", "min_gap_pct": 10}]}',
    )

    res_json = _run_cli_subprocess(str(good_csv), str(bad_json))
    assert res_json.returncode == 1
    assert res_json.stdout == ""
    assert "missing fields" in res_json.stderr


def test_cli_subprocess_missing_arguments_exits_two() -> None:
    result = _run_cli_subprocess()

    assert result.returncode == 2
    assert result.stdout == ""
    assert "usage: disksentinel" in result.stderr


def test_cli_main_in_process_returns_exit_code(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    csv_path = _write(
        tmp_path,
        "snapshots.csv",
        "date,host,used_gb,total_gb,inode_pct\n2026-01-01,web-01,95,100,10\n",
    )
    json_path = _write(
        tmp_path,
        "rules.json",
        json.dumps(
            {
                "rules": [
                    {
                        "id": "R1",
                        "type": "utilization_pct",
                        "host": "web-01",
                        "threshold_pct": 90,
                        "hysteresis_pct": 5,
                    }
                ]
            }
        ),
    )

    exit_code = main([str(csv_path), str(json_path)])
    captured = capsys.readouterr()

    assert exit_code == 0
    assert captured.err == ""
    assert captured.out.strip().startswith("2026-01-01 | R1 | web-01 | utilization_pct |")


def test_cli_handles_stdout_encoding_error_gracefully(tmp_path: Path) -> None:
    """Non-ASCII valid UTF-8 host on an ASCII stdout fails cleanly without traceback."""
    csv_path = _write(
        tmp_path,
        "snapshots.csv",
        "date,host,used_gb,total_gb,inode_pct\n2026-01-01,servér-01,95,100,10\n",
    )
    json_path = _write(
        tmp_path,
        "rules.json",
        json.dumps(
            {
                "rules": [
                    {
                        "id": "R1",
                        "type": "utilization_pct",
                        "host": "servér-01",
                        "threshold_pct": 90,
                        "hysteresis_pct": 5,
                    }
                ]
            }
        ),
    )

    narrow_stdout = io.TextIOWrapper(io.BytesIO(), encoding="ascii")
    stderr_buf = io.StringIO()

    exit_code = run_cli(csv_path, json_path, stdout=narrow_stdout, stderr=stderr_buf)

    assert exit_code == 1
    assert "Output error:" in stderr_buf.getvalue()


def test_bundled_demo_datasets_validate_and_run_via_cli() -> None:
    """All three example CSVs validate strictly and produce expected CLI behavior."""
    rules_path = REPO_ROOT / "examples" / "rules.json"
    rules = load_rules(rules_path)
    assert len(rules) == 4

    for name in ("snapshots.csv", "high_usage.csv", "normal_usage.csv"):
        snapshots = load_snapshots(REPO_ROOT / "examples" / name)
        assert len(snapshots) > 0

    res_std = _run_cli_subprocess("examples/snapshots.csv", "examples/rules.json")
    assert res_std.returncode == 0
    assert res_std.stderr == ""
    std_lines = res_std.stdout.splitlines()
    assert len(std_lines) == 4
    assert std_lines[0].startswith("2026-01-03 | R1_UTIL | web-01 | utilization_pct |")
    assert std_lines[1].startswith("2026-01-03 | R4_INODE | db-01 | inode_divergence |")
    assert std_lines[2].startswith("2026-01-04 | R2_GROWTH | web-01 | daily_growth_gb |")
    assert std_lines[3].startswith("2026-01-04 | R3_DTF | web-01 | days_to_full |")

    res_high = _run_cli_subprocess("examples/high_usage.csv", "examples/rules.json")
    assert res_high.returncode == 0
    assert res_high.stderr == ""
    high_lines = res_high.stdout.splitlines()
    assert len(high_lines) == 6
    assert [(line.split(" | ")[0], line.split(" | ")[1], line.split(" | ")[2]) for line in high_lines] == [
        ("2026-02-01", "R1_UTIL", "web-01"),
        ("2026-02-01", "R4_INODE", "db-01"),
        ("2026-02-05", "R1_UTIL", "web-01"),
        ("2026-02-05", "R4_INODE", "db-01"),
        ("2026-02-06", "R2_GROWTH", "web-01"),
        ("2026-02-06", "R3_DTF", "web-01"),
    ]

    res_normal = _run_cli_subprocess("examples/normal_usage.csv", "examples/rules.json")
    assert res_normal.returncode == 0
    assert res_normal.stdout == ""
    assert res_normal.stderr == ""
