"""Generic privacy scan of the published files (RELEASING.md step 5).

Reports file names only, never the matched text. Private, user-specific patterns
are checked by the maintainers' local hooks, not here.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
CHECKS = {
    # Built from parts so this file does not match the maintainers' local hooks.
    "absolute user path": re.compile(
        "/" + "Users/[^/<\\s]+|/home/[a-z][^/<\\s]*/|C:\\\\" + "Users\\\\"
    ),
    "private IPv4 address": re.compile(
        r"\b(?:10\.\d{1,3}|192\.168|172\.(?:1[6-9]|2\d|3[01]))\.\d{1,3}\.\d{1,3}\b"
    ),
    "JWT-like token": re.compile(r"\beyJ[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{10,}"),
    "e-mail address": re.compile(
        r"\b[A-Za-z0-9._%+-]+@(?!example\.|users\.noreply\.github\.com|anthropic\.com)"
        r"[A-Za-z0-9-]+\.[A-Za-z0-9.-]+\b"
    ),
}


def _published_files() -> list[Path]:
    try:
        names = subprocess.run(
            ["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True
        ).stdout.split("\n")
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("git not available")
    return [ROOT / name for name in names if name and (ROOT / name).is_file()]


def test_published_files_contain_no_private_data():
    findings = []
    for path in _published_files():
        if path.suffix in {".png", ".jpg", ".ico"}:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for label, pattern in CHECKS.items():
            if pattern.search(text):
                findings.append(f"{path.relative_to(ROOT)}: {label}")
    assert not findings, "possible private data:\n" + "\n".join(findings)
