"""The Windows hook forwarder script run by the real `powershell.exe` against a local server
(`real_powershell`; the only real program the Windows suite runs).
"""

import asyncio
import os
import socket
import time
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from aiohttp import web
from pytest_aiohttp import AiohttpServer

from zerknij.platform.windows import hook_script

pytestmark = pytest.mark.windows_only

TOKEN = "t" * 43
TITLE = "Zerknij hook under test."


@dataclass
class Received:
    bodies: list[bytes] = field(default_factory=list)
    headers: list[dict[str, str]] = field(default_factory=list)
    redirected: list[bytes] = field(default_factory=list)


@pytest.fixture
async def daemon(aiohttp_server: AiohttpServer) -> tuple[Received, str]:
    received = Received()

    async def hook(request: web.Request) -> web.Response:
        received.bodies.append(await request.read())
        received.headers.append(dict(request.headers))
        return web.json_response({})

    async def redirect(request: web.Request) -> web.Response:
        raise web.HTTPTemporaryRedirect("/elsewhere")

    async def elsewhere(request: web.Request) -> web.Response:
        received.redirected.append(await request.read())
        return web.json_response({})

    app = web.Application()
    app.router.add_post("/hooks/claude", hook)
    app.router.add_post("/hooks/redirect", redirect)
    app.router.add_post("/elsewhere", elsewhere)
    server = await aiohttp_server(app)
    return received, f"http://127.0.0.1:{server.port}/hooks/claude"


def install(tmp_path: Path, url: str, **braces: str) -> Path:
    """Script and token as `hook_files.install` leaves them (UTF-8), in a folder with Polish
    letters and apostrophes (PowerShell takes the typographic ones for quotes too), as a user
    name may have."""
    folder = tmp_path / "Zażółć O'Brien O’Neil"
    folder.mkdir()
    token_file = folder / "api_token"
    token_file.write_text(TOKEN + "\n", encoding="utf-8")
    script = folder / hook_script.script_name("claude-hook")
    content = hook_script.forwarder_script(token_file, url, title=TITLE, **braces)  # type: ignore[arg-type]
    script.write_bytes(content.encode("utf-8"))
    return script


Run = Callable[..., Awaitable[tuple[int, bytes, float]]]


@pytest.fixture
def run(real_powershell: list[str]) -> Run:
    async def run_script(
        script: Path, body: bytes, *args: str, extra_env: dict[str, str] | None = None
    ) -> tuple[int, bytes, float]:
        # Not the policy of the process that runs the tests (an inherited `Bypass` would hide a
        # missing `-ExecutionPolicy`).
        env = {k: v for k, v in os.environ.items() if k != "PSExecutionPolicyPreference"}
        env.update(extra_env or {})
        start = time.monotonic()
        process = await asyncio.create_subprocess_exec(
            *real_powershell,
            str(script).replace("\\", "/"),
            *args,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )
        stdout, stderr = await asyncio.wait_for(process.communicate(body), 30)
        assert process.returncode is not None
        assert stderr == b""  # the hook says nothing, whatever happens
        return process.returncode, stdout, time.monotonic() - start

    return run_script


BODY = (
    '{"hook_event_name":"UserPromptSubmit","prompt":"zażółć gęślą jaźń ✓ \\"q\\" $x `y` \'z\'"}'
).encode()


async def test_script_posts_body_bytes_unchanged(
    tmp_path: Path, daemon: tuple[Received, str], run: Run
) -> None:
    received, url = daemon
    code, stdout, _ = await run(install(tmp_path, url), BODY)
    assert (code, stdout) == (0, b"")
    assert received.bodies == [BODY]


async def test_script_sends_token_header(
    tmp_path: Path, daemon: tuple[Received, str], run: Run
) -> None:
    received, url = daemon
    await run(install(tmp_path, url), b"{}")
    [headers] = received.headers
    assert headers["Authorization"] == f"Bearer {TOKEN}"
    assert headers["Content-Type"] == "application/json"


def closed_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port: int = sock.getsockname()[1]
    return port


async def test_script_exits_zero_when_daemon_down(tmp_path: Path, run: Run) -> None:
    script = install(tmp_path, f"http://127.0.0.1:{closed_port()}/hooks/claude")
    code, stdout, elapsed = await run(script, BODY)
    assert (code, stdout) == (0, b"")
    # PowerShell's start plus at most the 1 s timeout (measured: 1.3 s; a refused loopback
    # connection alone would take about 2 s without the timeout).
    assert elapsed < 5


async def test_script_exits_zero_without_token_file(
    tmp_path: Path, daemon: tuple[Received, str], run: Run
) -> None:
    received, url = daemon
    script = install(tmp_path, url)
    (script.parent / "api_token").unlink()
    code, _, _ = await run(script, BODY)
    assert code == 0
    assert received.bodies == []


async def test_script_prints_braces_only_for_named_event(
    tmp_path: Path, daemon: tuple[Received, str], run: Run
) -> None:
    received, url = daemon
    script = install(tmp_path, url, braces_for="Stop", braces_note="JSON from Stop only.")
    assert (await run(script, b"{}", "Stop"))[:2] == (0, b"{}\n")
    assert (await run(script, b"{}", "PostToolUse"))[:2] == (0, b"")
    assert (await run(script, b"{}"))[:2] == (0, b"")
    assert len(received.bodies) == 3


@pytest.fixture
def silent_port() -> Iterator[int]:
    """A port that accepts connections and never answers."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen(8)
        yield sock.getsockname()[1]


async def test_script_with_silent_daemon_gives_up_in_time(
    tmp_path: Path, silent_port: int, run: Run
) -> None:
    script = install(tmp_path, f"http://127.0.0.1:{silent_port}/hooks/claude")
    code, stdout, elapsed = await run(script, BODY)
    assert (code, stdout) == (0, b"")
    assert elapsed < 5  # the 1 s timeout plus PowerShell's start (measured: 1.4 s)


async def test_script_with_large_stdin_posts_it_whole(
    tmp_path: Path, daemon: tuple[Received, str], run: Run
) -> None:
    received, url = daemon
    body = b'{"tool_response":"' + b"x" * (512 * 1024) + b'"}'  # under aiohttp's 1 MiB
    code, _, _ = await run(install(tmp_path, url), body)
    assert code == 0
    assert received.bodies == [body]


async def test_script_ignores_proxy_variables(
    tmp_path: Path, daemon: tuple[Received, str], silent_port: int, run: Run
) -> None:
    """A smoke test: the body and the token reach the daemon, not a proxy from the environment.

    .NET Framework ignores these variables and never proxies loopback anyway, so the script's
    `$request.Proxy = $null` is guarded by `test_windows_script_text_shape`.
    """
    received, url = daemon
    proxy = f"http://127.0.0.1:{silent_port}"
    proxies = {name: proxy for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy")}
    code, _, _ = await run(install(tmp_path, url), BODY, extra_env=proxies)
    assert code == 0
    assert received.bodies == [BODY]


async def test_script_does_not_follow_redirects(
    tmp_path: Path, daemon: tuple[Received, str], run: Run
) -> None:
    """Like curl without `-L`: a redirect would carry the body to another host."""
    received, url = daemon
    code, _, _ = await run(install(tmp_path, url.replace("/hooks/claude", "/hooks/redirect")), BODY)
    assert code == 0
    assert received.redirected == []


async def test_script_with_silent_daemon_and_large_body_gives_up_in_time(
    tmp_path: Path, silent_port: int, run: Run
) -> None:
    """A body larger than the socket buffers: the write itself times out (`ReadWriteTimeout`)."""
    script = install(tmp_path, f"http://127.0.0.1:{silent_port}/hooks/claude")
    code, _, elapsed = await run(script, b"x" * (4 * 1024 * 1024))
    assert code == 0
    assert elapsed < 5
