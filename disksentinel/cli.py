"""Command-line interface for DiskSentinel."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Sequence, TextIO

from disksentinel.engine import evaluate_rules
from disksentinel.validation import InputValidationError, load_rules, load_snapshots


def build_parser() -> argparse.ArgumentParser:
    """Create the CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="disksentinel",
        description="Monitor daily server disk capacity snapshots against JSON rules.",
    )
    parser.add_argument(
        "snapshots_csv",
        type=Path,
        help="Path to the daily disk snapshots CSV file.",
    )
    parser.add_argument(
        "rules_json",
        type=Path,
        help="Path to the monitoring rules JSON file.",
    )
    return parser


def run_cli(
    snapshots_csv: Path,
    rules_json: Path,
    *,
    stdout: TextIO,
    stderr: TextIO,
) -> int:
    """Load inputs, run rule evaluation, and emit formatted alerts or errors."""
    try:
        snapshots = load_snapshots(snapshots_csv)
        rules = load_rules(rules_json)
    except InputValidationError as exc:
        stderr.write(f"Error: {exc}\n")
        return 1
    except OSError as exc:
        stderr.write(f"I/O error: {exc}\n")
        return 1

    alerts = evaluate_rules(snapshots, rules)
    try:
        for alert in alerts:
            stdout.write(f"{alert.format_line()}\n")
    except BrokenPipeError:
        return 0
    except (OSError, UnicodeEncodeError) as exc:
        stderr.write(f"Output error: {exc}\n")
        return 1
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point returning process exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)
    return run_cli(
        args.snapshots_csv,
        args.rules_json,
        stdout=sys.stdout,
        stderr=sys.stderr,
    )
