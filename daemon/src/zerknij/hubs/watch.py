"""`browser.watch` patterns (spec §12, §13): validation, matching and the default `match`.

This module deliberately imports nothing from the `zerknij` package, so that `config.py` can import
it without a cycle. The same matching semantics live on the JS side in
`extensions/chrome/lib/urls.js`; shared vectors in `tests/fixtures/chrome/url_vectors.json` keep
them consistent.
"""

import re
from collections.abc import Mapping, Sequence
from urllib.parse import urlsplit

# Tab pattern: https only, a lowercase host with at least one dot (optionally `*.` at the start), no
# port, path from `/`, in the path `*` is any string, no spaces and `#`. Host `*` (all sites) is not
# allowed: the extension would report every tab (§12).
WATCH_PATTERN_RE = re.compile(r"^https://(\*\.)?[a-z0-9-]+(\.[a-z0-9-]+)+/[^\s#]*$", re.ASCII)

_HTTPS_PREFIX = "https://"

# Chrome tab group colors (`chrome.tabGroups`); used by `BrowserHub.tab_group` and the macro config.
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
    """Returns the pattern when it matches `WATCH_PATTERN_RE`; otherwise `ValueError`."""
    if WATCH_PATTERN_RE.fullmatch(pattern) is None:
        raise ValueError(
            f"niepoprawny wzorzec {pattern!r}: oczekiwano https://host/ścieżka, "
            "np. https://www.facebook.com/messages/*"
        )
    return pattern


def _split_pattern(pattern: str) -> tuple[str, str] | None:
    """Splits a valid pattern into (hostspec with an optional `*.`, path from `/`)."""
    if WATCH_PATTERN_RE.fullmatch(pattern) is None:
        return None
    rest = pattern[len(_HTTPS_PREFIX) :]
    slash = rest.index("/")
    return rest[:slash], rest[slash:]


def _glob_to_regex(path_pattern: str) -> re.Pattern[str]:
    """Pattern path as a regex: `*` is any string, the rest literal (case-sensitive)."""
    parts = [re.escape(piece) for piece in path_pattern.split("*")]
    return re.compile(".*".join(parts), re.DOTALL)


def pattern_matches(url: str, pattern: str) -> bool:
    """Whether the address (canonicalized by Chrome, `tab.url`) matches the `watch` pattern."""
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
    """`watch` keys (in dictionary order) for which some pattern matches the address."""
    return [
        app
        for app, patterns in watch.items()
        if any(pattern_matches(url, pattern) for pattern in patterns)
    ]


def default_match(url: str) -> str:
    """`{scheme}://{host}{:non-default port}{path or "/"}` without query and fragment."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    default_port = {"https": 443, "http": 80}.get(parts.scheme)
    netloc = host if parts.port is None or parts.port == default_port else f"{host}:{parts.port}"
    return f"{parts.scheme}://{netloc}{parts.path or '/'}"
