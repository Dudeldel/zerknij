import asyncio
import errno
import os
import stat
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, NoReturn

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient

from zerknij.api.auth import (
    TokenFileError,
    auth_middleware,
    ensure_api_token,
    read_api_token,
    token_matches,
)
from zerknij.platform import private_files

TOKEN = "t" * 40

AiohttpClient = Callable[[web.Application], Awaitable[TestClient[Any, Any]]]


@pytest.mark.linux_only  # file mode; Windows: test_new_api_token_is_owner_only
def test_creates_token_file_with_mode_0600(tmp_path: Path) -> None:
    path = tmp_path / "cfg" / "api_token"
    token = ensure_api_token(path)
    assert len(token) >= 32
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert ensure_api_token(path) == token


@pytest.mark.linux_only  # Linux mode in the message; Windows: test_private_files_windows.py
def test_rejects_group_readable_token(tmp_path: Path) -> None:
    path = tmp_path / "api_token"
    path.write_text("x" * 40)
    private_files.apply_mode(path, 0o644)
    with pytest.raises(TokenFileError, match="600"):
        read_api_token(path)


def test_rejects_short_token(tmp_path: Path) -> None:
    path = tmp_path / "api_token"
    path.write_text("krotki")
    private_files.restrict(path)
    with pytest.raises(TokenFileError, match="krótszy"):
        read_api_token(path)


def test_token_matches() -> None:
    assert token_matches("abc", "abc")
    assert not token_matches(None, "abc")
    assert not token_matches("abd", "abc")


def test_missing_token_file_stays_file_not_found(tmp_path: Path) -> None:
    # doctor and the CLI recognize a missing file by FileNotFoundError.
    with pytest.raises(FileNotFoundError):
        read_api_token(tmp_path / "api_token")


def test_unreadable_token_path_is_token_file_error(tmp_path: Path) -> None:
    path = tmp_path / "api_token"
    path.mkdir(mode=0o700)
    private_files.apply_mode(path, 0o700)
    with pytest.raises(TokenFileError, match="nie można odczytać"):
        read_api_token(path)
    with pytest.raises(TokenFileError, match="nie można odczytać"):
        ensure_api_token(path)


def test_non_ascii_token_is_token_file_error(tmp_path: Path) -> None:
    path = tmp_path / "api_token"
    path.write_bytes("ż".encode() * 40)
    private_files.restrict(path)
    with pytest.raises(TokenFileError, match="spoza ASCII"):
        read_api_token(path)


@pytest.mark.linux_only  # creating a symlink needs a privilege on Windows (WinError 1314)
def test_ensure_maps_create_error_to_token_file_error(tmp_path: Path) -> None:
    path = tmp_path / "api_token"
    path.symlink_to(tmp_path / "nie_ma")  # dangling symlink: O_EXCL refuses to create
    with pytest.raises(TokenFileError, match="nie można utworzyć"):
        ensure_api_token(path)


def test_failed_write_leaves_no_token_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def disk_full(fd: int, *_args: object, **_kwargs: object) -> NoReturn:
        os.close(fd)
        raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))

    monkeypatch.setattr(os, "fdopen", disk_full)
    path = tmp_path / "api_token"
    with pytest.raises(TokenFileError, match="nie można zapisać"):
        ensure_api_token(path)
    assert not path.exists()


def test_token_matches_rejects_non_ascii_without_error() -> None:
    assert not token_matches("\udcff" * 40, TOKEN)  # bytes outside UTF-8 from the header
    assert not token_matches("zażółć", TOKEN)


@pytest.fixture
async def client(aiohttp_client: AiohttpClient) -> TestClient[Any, Any]:
    async def ok(_request: web.Request) -> web.Response:
        return web.Response(text="ok")

    app = web.Application(middlewares=[auth_middleware(TOKEN)])
    app.router.add_get("/x", ok)
    return await aiohttp_client(app)


@pytest.mark.parametrize(
    ("headers", "url", "status"),
    [
        ({"Authorization": f"Bearer {TOKEN}"}, "/x", 200),
        ({"Authorization": "Bearer zly"}, "/x", 401),
        ({"Authorization": f"Basic {TOKEN}"}, "/x", 401),
        ({}, f"/x?token={TOKEN}", 200),
        ({}, "/x", 401),
    ],
)
async def test_middleware_checks_header_and_query(
    client: TestClient[Any, Any], headers: dict[str, str], url: str, status: int
) -> None:
    assert (await client.get(url, headers=headers)).status == status


async def test_non_utf8_authorization_header_gives_401(client: TestClient[Any, Any]) -> None:
    reader, writer = await asyncio.open_connection(client.host, client.port)
    writer.write(b"GET /x HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer \xff\r\n\r\n")
    status_line = await reader.readline()
    writer.close()
    await writer.wait_closed()
    assert status_line.startswith(b"HTTP/1.1 401")


def test_token_file_messages_are_unchanged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "api_token"
    path.write_text("krotki")
    private_files.restrict(path)
    with pytest.raises(TokenFileError) as short:
        read_api_token(path)
    assert str(short.value) == f"{path}: token krótszy niż 32 znaków"
    path.write_bytes("ż".encode() * 40)
    with pytest.raises(TokenFileError) as non_ascii:
        read_api_token(path)
    assert str(non_ascii.value) == f"{path}: token zawiera znaki spoza ASCII"

    def refuse(*args: Any, **kwargs: Any) -> NoReturn:
        raise OSError(errno.EACCES, "Permission denied")

    monkeypatch.setattr("zerknij.api.auth.os.open", refuse)
    with pytest.raises(TokenFileError) as uncreatable:
        ensure_api_token(tmp_path / "new" / "api_token")
    assert str(uncreatable.value) == (
        f"{tmp_path / 'new' / 'api_token'}: nie można utworzyć pliku tokenu (Permission denied)"
    )


@pytest.mark.linux_only  # ENOTDIR: Windows reports a path under a file as missing
def test_token_under_a_file_is_unreadable(tmp_path: Path) -> None:
    (tmp_path / "file").write_text("x")
    under_file = tmp_path / "file" / "api_token"
    with pytest.raises(TokenFileError) as unreadable:
        ensure_api_token(under_file)
    assert str(unreadable.value) == f"{under_file}: nie można odczytać tokenu (Not a directory)"
