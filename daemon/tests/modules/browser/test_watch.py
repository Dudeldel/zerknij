"""`browser.watch` patterns: validation, matching, default `match` and no import cycle."""

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from zerknij.modules.browser.config import BrowserWatch
from zerknij.modules.browser.watch import (
    check_pattern,
    default_match,
    pattern_matches,
    watched_apps,
)

REPO = Path(__file__).parents[3]
VECTORS = json.loads((REPO / "tests/fixtures/chrome/url_vectors.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    "pattern",
    [
        "https://www.messenger.com/*",
        "https://*.whatsapp.com/*",
        "https://example.com/p?q=1",
    ],
)
def test_check_pattern_accepts(pattern: str) -> None:
    assert check_pattern(pattern) == pattern


@pytest.mark.parametrize(
    "pattern",
    [
        "http://www.messenger.com/*",
        "https://*/*",
        "*://www.messenger.com/*",
        "https://www.messenger.com",
        "https://www.messenger.com/#x",
        "https://Www.Messenger.com/*",
        "https://www.messenger.com:443/*",
        "",
        "https://www.mess enger.com/*",
        "https://localhost/*",
    ],
)
def test_check_pattern_rejects(pattern: str) -> None:
    with pytest.raises(ValueError, match="niepoprawny wzorzec"):
        check_pattern(pattern)


@pytest.mark.parametrize("case", VECTORS["watch"], ids=lambda c: f"{c['pattern']}|{c['url']}")
def test_pattern_matches_vectors(case: dict[str, Any]) -> None:
    assert pattern_matches(case["url"], case["pattern"]) is case["matches"]


@pytest.mark.parametrize("case", VECTORS["default_match"], ids=lambda c: c["url"])
def test_default_match_vectors(case: dict[str, Any]) -> None:
    assert default_match(case["url"]) == case["match"]


def test_watched_apps_default_watch() -> None:
    watch = BrowserWatch().model_dump()
    assert watched_apps("https://www.facebook.com/messages/e2ee/t/1", watch) == ["messenger"]
    assert watched_apps("https://www.messenger.com/t/1", watch) == []
    assert watched_apps("https://example.com/", watch) == []


def test_watched_apps_overlapping_patterns_count_for_both() -> None:
    watch = {
        "messenger": ["https://chat.example.com/*"],
        "whatsapp": ["https://chat.example.com/*"],
    }
    assert watched_apps("https://chat.example.com/room/1", watch) == ["messenger", "whatsapp"]


def test_config_import_has_no_cycle() -> None:
    result = subprocess.run(
        [sys.executable, "-c", "import zerknij.config"],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


def test_hubs_init_imports_nothing() -> None:
    # Foundation contract: `hubs/__init__.py` imports nothing, so the config import chain
    # (`config.py` -> the module registry -> `hubs.base`) has no cycle. If this changes, the task
    # needs rethinking.
    init = (REPO / "src/zerknij/hubs/__init__.py").read_text(encoding="utf-8")
    assert "import" not in init
