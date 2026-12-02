"""Release documentation stays in step with the version (see RELEASING.md)."""
from __future__ import annotations

import json
import re
import subprocess
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
HEADING = re.compile(r"^## (v(\d+)\.(\d+)\.(\d+)) – (\d{4}-\d{2}-\d{2})$")


def _manifest_version() -> str:
    manifest = ROOT / "custom_components" / "bosch" / "manifest.json"
    return json.loads(manifest.read_text(encoding="utf-8"))["version"]


def _sections() -> list[tuple[str, str, str]]:
    """(version, date, body) for every '## ' section of the changelog."""
    text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    sections = []
    current = None
    for line in text.splitlines():
        if line.startswith("## "):
            match = HEADING.match(line)
            assert match, f"malformed changelog heading: {line!r}"
            current = [match.group(1), match.group(5), []]
            sections.append(current)
        elif current is not None:
            current[2].append(line)
    return [(version, day, "\n".join(body).strip()) for version, day, body in sections]


def test_changelog_starts_with_the_manifest_version():
    sections = _sections()
    assert sections, "CHANGELOG.md has no '## vX.Y.Z – YYYY-MM-DD' sections"
    assert sections[0][0] == _manifest_version()


def test_changelog_sections_are_complete_and_ordered():
    sections = _sections()
    keys = [tuple(int(part) for part in version[1:].split(".")) for version, _, _ in sections]
    assert len(set(keys)) == len(keys), "duplicate versions"
    assert keys == sorted(keys, reverse=True), "versions not in descending order"
    days = [date.fromisoformat(day) for _, day, _ in sections]
    assert days == sorted(days, reverse=True), "dates not in descending order"
    for version, _, body in sections:
        text_lines = [line for line in body.splitlines() if line.strip() and not line.startswith("#")]
        assert text_lines, f"{version} has no content besides headings"


def test_every_release_tag_has_a_changelog_section():
    """Runs where git tags are available (CI checks out with tags)."""
    try:
        tags = subprocess.run(
            ["git", "tag", "--list", "v*"], cwd=ROOT, capture_output=True, text=True, check=True
        ).stdout.split()
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("git not available")
    if not tags:
        pytest.skip("no tags in this checkout")
    versions = {version for version, _, _ in _sections()}
    stable = {tag for tag in tags if re.fullmatch(r"v\d+\.\d+\.\d+", tag)}
    assert stable <= versions, f"tags without changelog section: {sorted(stable - versions)}"


def test_release_tag_matches_manifest_and_changelog():
    """On a tagged commit (release CI), tag = manifest version = top changelog section."""
    try:
        tag = subprocess.run(
            ["git", "describe", "--exact-match", "--tags", "HEAD"],
            cwd=ROOT, capture_output=True, text=True, check=True,
        ).stdout.strip()
        dirty = subprocess.run(
            ["git", "status", "--porcelain"], cwd=ROOT, capture_output=True, text=True, check=True
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("HEAD is not a release tag")
    if dirty:
        pytest.skip("working tree differs from the tagged commit")
    assert tag == _manifest_version() == _sections()[0][0]


def test_readme_links_the_changelog_and_release_process():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "](CHANGELOG.md)" in readme
    assert "](RELEASING.md)" in readme
