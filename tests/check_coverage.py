"""Require 100% line and branch coverage for critical modules.

Run after pytest --cov: uv run python tests/check_coverage.py
"""

import io
import sys
from pathlib import Path

import coverage

CRITICAL = (
    "active.py",
    "check.py",
    "cli.py",
    "config.py",
    "engine.py",
    "events.py",
    "kube.py",
    "mailbox.py",
    "proof.py",
    "rehearsal.py",
    "sealed.py",
    "sender.py",
    "state.py",
)


def main() -> int:
    data = coverage.Coverage()
    data.load()
    source = Path(__file__).parent.parent / "src" / "simple_dms"
    failed = False
    for name in CRITICAL:
        path = source / name
        if not path.exists():
            print(f"{name}: not implemented yet")
            continue
        percent = data.report(morfs=[str(path)], file=io.StringIO(), skip_covered=False)
        if percent < 100:
            failed = True
            print(f"{name}: {percent:.2f}%, 100% required", file=sys.stderr)
    if not failed:
        print("Critical modules: 100%")
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
