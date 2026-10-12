"""HTTP client factory for integrations (spec §11): User-Agent and timeouts."""

import httpx

from zerknij import __version__

# Spec §11: 5 s to connect and 10 s total. httpx.Timeout counts each phase separately, so the
# total limit is enforced by asyncio.timeout.
TIMEOUT = httpx.Timeout(10.0, connect=5.0)
TOTAL_TIMEOUT_S = 10.0


def make_http_client() -> httpx.AsyncClient:
    """A new client per integration; closed by whoever created it (`Daemon._release`)."""
    return httpx.AsyncClient(headers={"User-Agent": f"zerknij/{__version__}"}, timeout=TIMEOUT)
