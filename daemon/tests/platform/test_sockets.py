"""`zerknij.platform.sockets`: Unix socket clients on Linux, none on Windows (W15, LX2)."""

import sys

from zerknij.platform.sockets import unix_socket_clients


def test_unix_socket_clients_follow_the_system() -> None:
    assert unix_socket_clients() is (sys.platform == "linux")
