"""Merge ignore patterns into a `.gitignore` a folder already has.

Used when a project is set up inside an existing folder (a fresh clone of
a repo created on GitHub with one of its `.gitignore` templates): the
folder's own lines stay as they are, in order, and the patterns ALPACKA
(or the project template) wanted but the file lacks go in one block at the
end. Stands alone — stdlib + fsutil.
"""
from __future__ import annotations

from pathlib import Path

from . import fsutil

MERGE_HEADER = "# Added by ALPACKA"


def missing_patterns(existing: str, wanted: str) -> list[str]:
    """Pattern lines of `wanted` that `existing` doesn't have, in order.

    Comments and blank lines are not patterns. Lines compare stripped, so
    trailing spaces or CRLF endings don't make a duplicate.
    """
    have = {line.strip() for line in existing.splitlines()}
    missing: list[str] = []
    for raw in wanted.splitlines():
        line = raw.strip()
        if line and not line.startswith("#") and line not in have:
            missing.append(line)
            have.add(line)
    return missing


def merge_into(target: Path, wanted: str) -> bool:
    """Append `wanted`'s missing patterns to the `.gitignore` at `target`.

    Matches the file's line endings. A symlink, a missing file, or a file
    that isn't UTF-8 is left alone. Returns True if it wrote.
    """
    target = Path(target)
    if target.is_symlink() or not target.is_file():
        return False
    try:
        existing = target.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    missing = missing_patterns(existing, wanted)
    if not missing:
        return False
    nl = "\r\n" if "\r\n" in existing else "\n"
    text = existing
    if text and not text.endswith("\n"):
        text += nl
    if _ends_with_merge_block(existing):
        # A second merge in the same create (baseline, then the template's
        # own .gitignore) extends the block rather than starting another.
        text += nl.join(missing) + nl
    else:
        if text.strip() and not text.endswith(nl + nl):
            text += nl
        text += nl.join([MERGE_HEADER, *missing]) + nl
    fsutil.write_text_atomic(target, text)
    return True


def _ends_with_merge_block(text: str) -> bool:
    """True if the file's last block (no blank line after it) is ours."""
    lines = text.splitlines()
    for i in range(len(lines) - 1, -1, -1):
        line = lines[i].strip()
        if not line:
            return False
        if line == MERGE_HEADER:
            return True
    return False
