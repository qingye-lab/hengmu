"""Deterministic evaluation dates derived from the committed knowledge tree.

Tests that validate the real knowledge tree must not depend on the calendar,
and must not pin a date that a routine knowledge review would invalidate. The
latest recorded review date is the newest instant at which every entry was
current when it was committed, so it is a stable, content-bound evaluation
date for the real tree.
"""

from __future__ import annotations

import datetime as dt
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KNOWLEDGE_ROOT = ROOT / "resources" / "knowledge"
_REVIEW_DATE = re.compile(
    r"""(?:last_reviewed|reviewed_on):\s*['"]?(\d{4}-\d{2}-\d{2})['"]?"""
)


def latest_knowledge_review_date(root: Path = KNOWLEDGE_ROOT) -> dt.date:
    dates = [
        dt.date.fromisoformat(match.group(1))
        for path in sorted(root.rglob("*"))
        if path.is_file() and path.suffix in {".md", ".yaml"}
        for match in _REVIEW_DATE.finditer(path.read_text(encoding="utf-8"))
    ]
    if not dates:
        raise AssertionError(f"No knowledge review dates found under {root}")
    return max(dates)
