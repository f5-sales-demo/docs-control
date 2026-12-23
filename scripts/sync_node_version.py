#!/usr/bin/env python3
"""Render the approved fleet Node.js release into annotated pins."""

import re
import sys
from pathlib import Path

from sync_python_version import sync

BASELINE = Path(__file__).resolve().parents[1] / ".github/config/node-version"
VERSION = re.compile(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)")
MANAGED_PIN = re.compile(
    r"(?m)^(?P<prefix>[ \t]*[A-Za-z][A-Za-z0-9_-]*:[ \t]*['\"]?)"
    r"(?P<version>v?[0-9.]+)(?P<suffix>['\"]?[ \t]+# fleet-node-version[ \t]*)$"
)

if __name__ == "__main__":
    sys.exit(
        sync(BASELINE, VERSION, MANAGED_PIN, {".node-version", ".nvmrc"}, "Node.js")
    )
