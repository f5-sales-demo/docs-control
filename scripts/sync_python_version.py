#!/usr/bin/env python3
"""Render the approved CPython version into annotated runner and workflow pins."""

import argparse
import re
import sys
from pathlib import Path

BASELINE = Path(__file__).resolve().parents[1] / ".github/config/python-version"
EXACT_VERSION = re.compile(r"3\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")
MANAGED_PIN = re.compile(
    r"(?m)^(?P<prefix>[ \t]*[A-Za-z][A-Za-z0-9_-]*:[ \t]*['\"]?)"
    r"(?P<version>[0-9.]+)(?P<suffix>['\"]?[ \t]+# fleet-python-version[ \t]*)$"
)


def sync(
    baseline: Path,
    exact_version: re.Pattern[str],
    managed_pin: re.Pattern[str],
    version_files: set[str],
    runtime: str,
) -> int:
    """Render an approved fleet version or check the supplied paths for drift."""
    parser = argparse.ArgumentParser(
        description=f"Render the approved {runtime} version."
    )
    parser.add_argument("--check", action="store_true")
    parser.add_argument("paths", nargs="+", type=Path)
    args = parser.parse_args()
    version = baseline.read_text(encoding="utf-8").strip()
    if not exact_version.fullmatch(version):
        parser.error(f"{baseline} must contain one final {runtime} patch version")
    errors = False
    for path in args.paths:
        before = path.read_text(encoding="utf-8")
        if path.name in version_files:
            after = version + "\n"
        else:
            after, count = managed_pin.subn(
                lambda match: match["prefix"] + version + match["suffix"], before
            )
            if not count:
                print(f"{path}: no fleet {runtime} version pin", file=sys.stderr)
                errors = True
                continue
        if before == after:
            continue
        if args.check:
            print(f"{path}: expected {runtime} {version}", file=sys.stderr)
            errors = True
        else:
            path.write_text(after, encoding="utf-8")
    return int(errors)


if __name__ == "__main__":
    sys.exit(sync(BASELINE, EXACT_VERSION, MANAGED_PIN, {".python-version"}, "CPython"))
