#!/usr/bin/env python3
"""Run the repository test suite for the deterministic Evidence Provider."""

from __future__ import annotations

import argparse
import subprocess
import sys
import xml.etree.ElementTree as ElementTree
from pathlib import Path


def redact_hostname(report: Path) -> None:
    """Remove local machine identifiers before the provider hashes the report."""
    tree = ElementTree.parse(report)
    for suite in tree.iter("testsuite"):
        suite.attrib.pop("hostname", None)
    tree.write(report, encoding="utf-8", xml_declaration=True)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--junitxml", required=True)
    args = parser.parse_args()
    report = Path(args.junitxml)
    if report.exists() or report.is_symlink():
        parser.error("JUnit output must be a new file")
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", f"--junitxml={report}"],
        check=False,
    )
    if report.is_file() and not report.is_symlink():
        redact_hostname(report)
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
