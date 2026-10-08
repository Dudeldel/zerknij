"""Wzorce `browser.watch` (spec §12, §13): walidacja, dopasowanie i domyślne `match`.

Ten moduł celowo nie importuje niczego z pakietu `deskstation`, żeby `config.py` mógł go
importować bez cyklu. Ta sama semantyka dopasowania żyje po stronie JS w `extensions/chrome/
lib/urls.js`; wspólne wektory w `tests/fixtures/chrome/url_vectors.json` pilnują zgodności.
"""

import re
from collections.abc import Mapping, Sequence
from urllib.parse import urlsplit

# Wzorzec karty: tylko https, host małymi literami z co najmniej jedną kropką (opcjonalnie
# `*.` na początku), bez portu, ścieżka od `/`, w ścieżce `*` to dowolny ciąg, bez spacji i `#`.
# Host `*` (wszystkie strony) jest niedozwolony: rozszerzenie raportowałoby każdą kartę (§12).
WATCH_PATTERN_RE = re.compile(r"^https://(\*\.)?[a-z0-9-]+(\.[a-z0-9-]+)+/[^\s#]*$", re.ASCII)

_HTTPS_PREFIX = "https://"

# Kolory grup kart Chrome (`chrome.tabGroups`); używa ich `BrowserHub.tab_group` i config makr.
TAB_GROUP_COLORS: tuple[str, ...] = (
    "grey",
    "blue",
    "red",
    "yellow",
    "green",
    "pink",
    "purple",
    "cyan",
    "orange",
)


def check_pattern(pattern: str) -> str:
    """Zwraca wzorzec, gdy pasuje do `WATCH_PATTERN_RE`; inaczej `ValueError`."""
    if WATCH_PATTERN_RE.fullmatch(pattern) is None:
        raise ValueError(
            f"niepoprawny wzorzec {pattern!r}: oczekiwano https://host/ścieżka, "
            "np. https://www.facebook.com/messages/*"
        )
    return pattern


def _split_pattern(pattern: str) -> tuple[str, str] | None:
    """Rozbija poprawny wzorzec na (hostspec z ewentualnym `*.`, ścieżka od `/`)."""
    if WATCH_PATTERN_RE.fullmatch(pattern) is None:
        return None
    rest = pattern[len(_HTTPS_PREFIX) :]
    slash = rest.index("/")
    return rest[:slash], rest[slash:]


def _glob_to_regex(path_pattern: str) -> re.Pattern[str]:
    """Ścieżka wzorca jako regex: `*` to dowolny ciąg, reszta dosłownie (z wielkością liter)."""
    parts = [re.escape(piece) for piece in path_pattern.split("*")]
    return re.compile(".*".join(parts), re.DOTALL)


def pattern_matches(url: str, pattern: str) -> bool:
    """Czy adres (skanonizowany przez Chrome, `tab.url`) pasuje do wzorca `watch`."""
    parsed = _split_pattern(pattern)
    if parsed is None:
        return False
    hostspec, path_pattern = parsed
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    if parts.scheme != "https" or not parts.hostname:
        return False
    host = parts.hostname.lower()
    if hostspec.startswith("*."):
        base = hostspec[2:]
        if host != base and not host.endswith("." + base):
            return False
    elif host != hostspec:
        return False
    target = parts.path or "/"
    if parts.query:
        target += "?" + parts.query
    return _glob_to_regex(path_pattern).fullmatch(target) is not None


def watched_apps(url: str, watch: Mapping[str, Sequence[str]]) -> list[str]:
    """Klucze `watch` (w kolejności słownika), dla których któryś wzorzec pasuje do adresu."""
    return [
        app
        for app, patterns in watch.items()
        if any(pattern_matches(url, pattern) for pattern in patterns)
    ]


def default_match(url: str) -> str:
    """`{schemat}://{host}{:port nie-domyślny}{ścieżka albo "/"}` bez zapytania i fragmentu."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    default_port = {"https": 443, "http": 80}.get(parts.scheme)
    netloc = host if parts.port is None or parts.port == default_port else f"{host}:{parts.port}"
    return f"{parts.scheme}://{netloc}{parts.path or '/'}"
