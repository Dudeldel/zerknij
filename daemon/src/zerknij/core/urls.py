"""Web URL validation shared by the URL openers (spec §12)."""

import re
from urllib.parse import urlsplit

_WEB_SCHEME = re.compile(r"https?://", re.IGNORECASE)

# The URL content does not reach the error message (spec §12); a constant shared by the M4
# openers.
INVALID_URL_MESSAGE = "Można otworzyć tylko adres http lub https z nazwą hosta"


def is_web_url(url: str) -> bool:
    """http(s) with a non-empty host, no control characters and nothing before the scheme."""
    if not url.isprintable() or _WEB_SCHEME.match(url) is None:
        return False
    try:
        return bool(urlsplit(url).hostname)
    except ValueError:  # e.g. an unclosed IPv6 address bracket
        return False
