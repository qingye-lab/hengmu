#!/usr/bin/env python3
"""Select the CI quality matrix for a workflow event."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

FULL_LANES: tuple[tuple[str, str], ...] = (
    ("ubuntu-latest", "3.11"),
    ("ubuntu-latest", "3.12"),
    ("ubuntu-latest", "3.13"),
    ("ubuntu-latest", "3.14"),
    ("macos-latest", "3.11"),
    ("macos-latest", "3.14"),
    ("windows-latest", "3.11"),
    ("windows-latest", "3.14"),
)
# Pull requests keep the lowest and highest Python plus 3.13, which hosts the
# coverage, mypy and history-anchor steps.
PULL_REQUEST_LANES: tuple[tuple[str, str], ...] = (
    ("ubuntu-latest", "3.11"),
    ("ubuntu-latest", "3.13"),
    ("ubuntu-latest", "3.14"),
)


def build_matrix(event: str) -> dict[str, list[dict[str, str]]]:
    lanes = PULL_REQUEST_LANES if event == "pull_request" else FULL_LANES
    return {"include": [{"os": o, "python-version": p} for o, p in lanes]}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--event", required=True)
    args = parser.parse_args(argv)
    outputs = {
        "matrix": json.dumps(build_matrix(args.event), separators=(",", ":")),
    }
    lines = [f"{key}={value}" for key, value in outputs.items()]
    print("\n".join(lines))
    target = os.environ.get("GITHUB_OUTPUT")
    if target:
        with Path(target).open("a", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
