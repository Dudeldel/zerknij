"""Local sockets the daemon connects to as a client."""

import sys


def unix_socket_clients() -> bool:
    """Whether the daemon can connect to a Unix domain socket: yes on Linux; no on Windows, where
    Python has no `socket.AF_UNIX` and asyncio's Proactor loop no Unix connections (W15, LX2).
    """
    return sys.platform != "win32"
