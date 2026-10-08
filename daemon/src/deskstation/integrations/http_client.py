"""Fabryka klienta HTTP dla integracji (spec §11): User-Agent i limity czasu."""

import httpx

from deskstation import __version__

# Spec §11: 5 s na połączenie i 10 s łącznie. httpx.Timeout liczy każdą fazę osobno, więc
# łącznego limitu pilnuje asyncio.timeout.
TIMEOUT = httpx.Timeout(10.0, connect=5.0)
TOTAL_TIMEOUT_S = 10.0


def make_http_client() -> httpx.AsyncClient:
    """Nowy klient na jedną integrację; zamyka go ten, kto go utworzył (`Daemon._release`)."""
    return httpx.AsyncClient(headers={"User-Agent": f"deskstation/{__version__}"}, timeout=TIMEOUT)
