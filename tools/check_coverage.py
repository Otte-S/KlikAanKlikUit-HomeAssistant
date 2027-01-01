"""Check line coverage for each integration module using a coverage.py JSON report."""

from __future__ import annotations

import json
import sys
from pathlib import Path

MINIMUM = 95.0
PREFIX = "custom_components/klikaanklikuit/"


def main() -> int:
    report = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    modules = {
        name: data["summary"]
        for name, data in report["files"].items()
        if name.startswith(PREFIX) and name.endswith(".py")
    }
    if not modules:
        print("No integration modules found in coverage report")
        return 1
    failures = []
    for name, summary in sorted(modules.items()):
        statements = summary["num_statements"]
        covered = summary["covered_lines"]
        if statements and covered / statements * 100 <= MINIMUM:
            failures.append((name, covered / statements * 100))
    if failures:
        for name, percent in failures:
            print(f"{name}: {percent:.2f}% (must be above {MINIMUM}%)")
        return 1
    print(f"All {len(modules)} integration modules have line coverage above {MINIMUM}%")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
