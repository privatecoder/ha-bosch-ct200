"""English and German cover every UI text with the same placeholders (README → Languages)."""
from __future__ import annotations

import json
import re
from pathlib import Path

BASE = Path(__file__).parents[1] / "custom_components" / "bosch"
PLACEHOLDER = re.compile(r"\{(\w+)\}")


def _leaves(data, prefix=""):
    if isinstance(data, dict):
        for key, value in data.items():
            yield from _leaves(value, f"{prefix}/{key}")
    else:
        yield prefix, data


def _load(path: Path) -> dict:
    return dict(_leaves(json.loads(path.read_text(encoding="utf-8"))))


def test_english_and_german_are_complete_with_matching_placeholders():
    source = _load(BASE / "strings.json")
    for language in ("en", "de"):
        translation = _load(BASE / "translations" / f"{language}.json")
        missing = sorted(set(source) - set(translation))
        assert not missing, f"{language}: missing {missing}"
        for key, text in source.items():
            if isinstance(text, str):
                assert set(PLACEHOLDER.findall(text)) == set(
                    PLACEHOLDER.findall(translation[key])
                ), f"{language}: placeholders differ in {key}"
