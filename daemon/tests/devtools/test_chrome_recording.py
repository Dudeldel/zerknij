import asyncio
import json
import os
import re
import shutil
import stat
import subprocess
from collections.abc import Awaitable, Callable, Iterator
from pathlib import Path
from typing import Any

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient

from tests.helpers.wait import wait_until
from zerknij.devtools import chrome_recording
from zerknij.devtools.chrome_recording import (
    ALLOWED_WORDS,
    RECORD_WATCH,
    Anonymizer,
    anonymize,
    main,
    record,
    recorder_app,
)
from zerknij.platform import private_files

AiohttpClient = Callable[[web.Application], Awaitable[TestClient[Any, Any]]]

ORIGIN = "chrome-extension://abcdefghijklmnopabcdefghijklmnop"
HELLO = {"v": 1, "type": "hello", "ext": "chrome", "version": "0.1.0"}
CONFIG = {
    "v": 1,
    "type": "config",
    "watch": RECORD_WATCH,
    "meet": {"microphone": False, "camera": False},
}
SNIPPET = Path(chrome_recording.__file__).with_name("meet_snippet.js")
REPO = Path(chrome_recording.__file__).resolve().parents[3]

TABS_1 = [
    {
        "id": 5,
        "window_id": 2,
        "url": "https://www.messenger.com/t/123456789",
        "title": "Messenger",
        "active": True,
        "group_id": -1,
    }
]
TABS_2 = [{**TABS_1[0], "title": "(1) Messenger"}]


def counting_clock(step: int = 7) -> Callable[[], int]:
    ticks: Iterator[int] = iter(range(0, 10**9, step))
    return lambda: next(ticks)


def read_entries(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


# --- recorder (WS) ---


async def test_hello_gets_config_and_tabs_frames_are_recorded_unchanged(
    aiohttp_client: AiohttpClient, capsys: pytest.CaptureFixture[str]
) -> None:
    entries: list[dict[str, Any]] = []
    client = await aiohttp_client(recorder_app(entries.append, clock=counting_clock()))
    ws = await client.ws_connect("/ext/chrome?token=SEKRET", headers={"Origin": ORIGIN})
    await ws.send_json(HELLO)
    assert await ws.receive_json(timeout=2) == CONFIG
    await ws.send_json({"v": 1, "type": "ping"})
    await ws.send_json({"v": 1, "type": "tabs", "tabs": TABS_1})
    await ws.send_json({"v": 1, "type": "inne", "x": 1})
    await ws.send_json({"v": 1, "type": "tabs", "tabs": TABS_2})
    await ws.close()
    await wait_until(lambda: any(entry["type"] == "disconnected" for entry in entries))

    assert [entry["type"] for entry in entries] == ["connected", "tabs", "tabs", "disconnected"]
    assert entries[0]["version"] == "0.1.0"
    assert entries[1]["tabs"] == TABS_1
    assert entries[2]["tabs"] == TABS_2
    times = [entry["t_ms"] for entry in entries]
    assert times == sorted(times) and len(set(times)) == len(times)
    out = capsys.readouterr().out
    assert "Połączono z rozszerzeniem Chrome (wersja 0.1.0)" in out
    assert "Rozłączono" in out
    assert "SEKRET" not in out + json.dumps(entries)
    assert "Messenger" not in out and "messenger.com" not in out


@pytest.mark.parametrize("headers", [{}, {"Origin": "https://evil.example"}])
async def test_connection_without_extension_origin_is_refused(
    aiohttp_client: AiohttpClient, headers: dict[str, str]
) -> None:
    entries: list[dict[str, Any]] = []
    client = await aiohttp_client(recorder_app(entries.append))
    response = await client.get("/ext/chrome", headers=headers)
    assert response.status == 403
    assert entries == []


async def test_frames_before_hello_or_from_other_extension_are_not_recorded(
    aiohttp_client: AiohttpClient,
) -> None:
    entries: list[dict[str, Any]] = []
    client = await aiohttp_client(recorder_app(entries.append, clock=counting_clock()))
    ws = await client.ws_connect("/ext/chrome", headers={"Origin": ORIGIN})
    await ws.send_json({"v": 1, "type": "tabs", "tabs": TABS_1})
    await ws.send_json({**HELLO, "ext": "thunderbird"})
    await ws.send_str("nie JSON")
    await ws.send_json(["lista"])
    await ws.close()
    await asyncio.sleep(0.05)
    assert all(entry["type"] != "tabs" for entry in entries)
    assert all(entry["type"] != "connected" for entry in entries)


# --- record ---


@pytest.fixture
def closed_pipe() -> Iterator[Callable[[str], int]]:
    """End to read from a pipe with text and a closed write end (EOF after the text)."""
    opened: list[int] = []

    def make(text: str) -> int:
        read_fd, write_fd = os.pipe()
        os.write(write_fd, text.encode())
        os.close(write_fd)
        opened.append(read_fd)
        return read_fd

    yield make
    for fd in opened:
        os.close(fd)


async def test_record_refuses_out_inside_project(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], closed_pipe: Callable[[str], int]
) -> None:
    target = tmp_path / "nagranie"
    assert await record(target, port=0, project_root=tmp_path, stdin_fd=closed_pipe("")) == 2
    assert not target.exists()
    captured = capsys.readouterr()
    assert "surowe nagranie nie może trafić do repo" in captured.err
    assert "Nasłuch" not in captured.out


def listen_port(out: str) -> int:
    match = re.search(r"Nasłuch: ws://127\.0\.0\.1:(\d+)/ext/chrome", out)
    assert match is not None
    return int(match.group(1))


async def run_session(port: int, tabs_frames: int) -> None:
    async with (
        aiohttp.ClientSession() as session,
        session.ws_connect(
            f"http://127.0.0.1:{port}/ext/chrome?token=SEKRET", headers={"Origin": ORIGIN}
        ) as ws,
    ):
        await ws.send_json(HELLO)
        assert await ws.receive_json(timeout=2) == CONFIG
        for _ in range(tabs_frames):
            await ws.send_json({"v": 1, "type": "tabs", "tabs": TABS_1})


# Notes from stdin use `loop.add_reader`, which the Windows Proactor loop lacks (W16: extensions
# end to end); the file modes are Linux too.
@pytest.mark.linux_only
async def test_record_writes_private_jsonl_and_survives_stdin_eof(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], closed_pipe: Callable[[str], int]
) -> None:
    project = tmp_path / "repo"
    project.mkdir()
    out_dir = tmp_path / "nagrania" / "chrome"
    task = asyncio.create_task(
        record(out_dir, port=0, project_root=project, stdin_fd=closed_pipe("załadowane\nbez końca"))
    )
    first = out_dir / "tabs-1.jsonl"
    await wait_until(lambda: first.exists() and "note" in first.read_text(encoding="utf-8"))
    out = ""
    while "Nasłuch" not in out:
        out += capsys.readouterr().out
        await asyncio.sleep(0.01)
    await run_session(listen_port(out), tabs_frames=2)
    await wait_until(lambda: "disconnected" in first.read_text(encoding="utf-8"))
    await asyncio.sleep(0.1)
    assert not task.done()  # EOF on stdin does not end the recording

    task.cancel()
    assert await task == 0
    assert stat.S_IMODE(out_dir.stat().st_mode) == 0o700
    assert stat.S_IMODE(first.stat().st_mode) == 0o600
    entries = read_entries(first)
    assert [entry["text"] for entry in entries if entry["type"] == "note"] == [
        "załadowane",
        "bez końca",
    ]
    assert sorted(entry["type"] for entry in entries) == [
        "connected",
        "disconnected",
        "note",
        "note",
        "tabs",
        "tabs",
    ]
    out += capsys.readouterr().out
    assert f"Zapisano {first}: 2 ramek tabs, 2 notatek" in out
    assert "SEKRET" not in out + first.read_text(encoding="utf-8")

    second = asyncio.create_task(
        record(out_dir, port=0, project_root=project, stdin_fd=closed_pipe(""))
    )
    await wait_until(lambda: (out_dir / "tabs-2.jsonl").exists())
    second.cancel()
    assert await second == 0
    assert read_entries(first) == entries


# --- anonymize ---

TABS_LINES = [
    {"t_ms": 0, "type": "connected", "version": "0.1.0"},
    {
        "t_ms": 1200,
        "type": "tabs",
        "tabs": [
            {
                "id": 7,
                "window_id": 1,
                "url": "https://www.messenger.com/t/123456789?x=1",
                "title": "(3) Jan Kowalski",
                "active": False,
                "group_id": -1,
            },
            {
                "id": 8,
                "window_id": 1,
                "url": "https://web.whatsapp.com/",
                "title": "(12) WhatsApp",
                "active": True,
                "group_id": 4,
            },
        ],
    },
    {"t_ms": 2000, "type": "note", "text": "przeładowanie"},
    {
        "t_ms": 3000,
        "type": "tabs",
        "tabs": [
            {
                "id": 7,
                "window_id": 1,
                "url": "https://www.messenger.com/t/123456789",
                "title": "Grażyna Zielińska wysłała Ci wiadomość",
                "active": True,
                "group_id": -1,
            },
            {
                "id": 9,
                "window_id": 1,
                "url": "https://tajny.serwer.example:8443/sciezka/poufna#kotwica",
                "title": "(12345) X",
                "active": False,
                "group_id": -1,
            },
        ],
    },
    {"t_ms": 4000, "type": "disconnected"},
]

MEET = {
    "kind": "meet_snapshot",
    "href": "https://meet.google.com/xyz-abcd-efg?authuser=jan.kowalski@firma.example#zerknij-autojoin",
    "title": "Meet – xyz-abcd-efg",
    "elements": [
        {
            "i": 0,
            "tag": "button",
            "role": None,
            "text": "Dołącz teraz",
            "text_content": "Dołącz teraz",
            "child_texts": ["Dołącz teraz"],
            "aria_label": None,
            "muted": None,
            "jsname": "Qx7uuf",
            "disabled": False,
            "attrs": ["class", "jsname"],
        },
        {
            "i": 1,
            "tag": "div",
            "role": "button",
            "text": "Konto Google: Jan Kowalski (jan.kowalski@firma.example)",
            "text_content": "Napisz do Bożeny",
            "child_texts": ["+48 22 123 45 67, PIN 123 456 789#"],
            "aria_label": "Wyłącz mikrofon",
            "muted": "false",
            "jsname": "BOHaEe",
            "disabled": True,
            "attrs": ["role", "aria-label", "data-is-muted"],
        },
    ],
    "elements_end": [],
    "changes": [
        {"t_ms": 500, "i": 1, "attr": "data-is-muted", "old": "false", "new": "true"},
        {"t_ms": 501, "i": 1, "attr": "aria-label", "old": "Wyłącz mikrofon", "new": "Włącz Ewę"},
    ],
    "nieznane": "Przemysław",
}

SECRET_VALUES = [
    "Jan",
    "Kowalski",
    "kowalski",
    "Grażyna",
    "Zielińska",
    "123456789",
    "tajny",
    "serwer",
    "sciezka",
    "poufna",
    "kotwica",
    "8443",
    "xyz-abcd-efg",
    "firma",
    "Bożeny",
    "Ewę",
    "Przemysław",
    "Napisz",
    "123 456 789",
    "123 45 67",
]


@pytest.fixture
def raw_dir(tmp_path: Path) -> Path:
    raw = tmp_path / "surowe"
    raw.mkdir(mode=0o700)
    lines = "".join(json.dumps(line, ensure_ascii=False) + "\n" for line in TABS_LINES)
    (raw / "tabs-1.jsonl").write_text(lines, encoding="utf-8")
    (raw / "meet-prejoin.json").write_text(json.dumps(MEET, ensure_ascii=False), encoding="utf-8")
    (raw / "notatki.txt").write_text("Jan Kowalski", encoding="utf-8")
    return raw


def run_anonymize(raw: Path, tmp_path: Path, *allow: str) -> tuple[Path, int]:
    out = tmp_path / "repo" / "tests" / "fixtures" / "chrome"
    code = anonymize(raw, out, allow=allow, project_root=tmp_path / "repo")
    return out, code


@pytest.mark.windows_only
def test_anonymize_mapping_is_owner_only(raw_dir: Path, tmp_path: Path) -> None:
    out, code = run_anonymize(raw_dir, tmp_path)
    assert code == 0
    assert private_files.is_private(raw_dir / chrome_recording.MAPPING_FILE)
    for path in out.iterdir():
        assert not private_files.is_private(path), path  # 0644: the inherited ACL


@pytest.mark.windows_only
def test_new_recording_file_is_owner_only(tmp_path: Path) -> None:
    with chrome_recording._open_new(tmp_path / "tabs-1.jsonl", 0o600) as handle:
        handle.write("{}")
    assert private_files.is_private(tmp_path / "tabs-1.jsonl")


@pytest.mark.linux_only  # file modes; Windows: test_anonymize_mapping_is_owner_only
def test_anonymize_removes_every_secret_value_and_keeps_structure(
    raw_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out, code = run_anonymize(raw_dir, tmp_path)
    assert code == 0
    assert sorted(path.name for path in out.iterdir()) == ["meet-prejoin.json", "tabs-1.jsonl"]
    text = (out / "tabs-1.jsonl").read_text(encoding="utf-8") + (
        out / "meet-prejoin.json"
    ).read_text(encoding="utf-8")
    for secret in SECRET_VALUES:
        assert secret not in text, secret
    assert re.search(r"\d{6}", text.replace("000000", "")) is None
    for path in out.iterdir():
        assert stat.S_IMODE(path.stat().st_mode) == 0o644

    tabs = read_entries(out / "tabs-1.jsonl")
    assert [entry["type"] for entry in tabs] == [entry["type"] for entry in TABS_LINES]
    assert tabs[0] == TABS_LINES[0]
    assert tabs[2] == TABS_LINES[2]  # the note is written by the user: unchanged
    first, whatsapp = tabs[1]["tabs"]
    assert first["title"] == "(3) słowo1 słowo2"
    assert first["url"] == "https://www.messenger.com/t/ID1?x=x"
    assert {k: v for k, v in first.items() if k not in ("title", "url")} == {
        "id": 7,
        "window_id": 1,
        "active": False,
        "group_id": -1,
    }
    assert whatsapp["title"] == "(12) WhatsApp"
    assert whatsapp["url"] == "https://web.whatsapp.com/"
    again, other = tabs[3]["tabs"]
    assert again["url"] == "https://www.messenger.com/t/ID1"
    assert again["title"].endswith(" wysłała Ci wiadomość")
    assert other["url"] == "https://other.example/ID2/ID3#x"
    assert other["title"].startswith("(12345) słowo")

    meet = json.loads((out / "meet-prejoin.json").read_text(encoding="utf-8"))
    assert (
        meet["href"]
        == "https://meet.google.com/aaa-bbbb-ccc?authuser=osoba1@example.com#zerknij-autojoin"
    )
    assert meet["title"] == "Meet – aaa-bbbb-ccc"
    join, toggle = meet["elements"]
    assert join == MEET["elements"][0]
    assert toggle["text"] == "Konto Google: słowo1 słowo2 (osoba1@example.com)"
    assert toggle["aria_label"] == "Wyłącz mikrofon"
    assert "000000" in toggle["child_texts"][0]
    for key in ("i", "tag", "role", "muted", "jsname", "disabled", "attrs"):
        assert toggle[key] == MEET["elements"][1][key]
    assert meet["changes"][0] == MEET["changes"][0]
    assert meet["changes"][1]["new"].startswith("Włącz słowo")
    assert meet["nieznane"] == "x"

    stdout = capsys.readouterr().out
    assert "notatki.txt" in stdout
    for secret in SECRET_VALUES:
        assert secret not in stdout, secret

    mapping = raw_dir / "mapping.txt"
    assert stat.S_IMODE(mapping.stat().st_mode) == 0o600
    assert "słowo1 = Jan" in mapping.read_text(encoding="utf-8")
    assert not (out / "mapping.txt").exists()


def test_anonymize_allow_keeps_word(raw_dir: Path, tmp_path: Path) -> None:
    out, code = run_anonymize(raw_dir, tmp_path, "napisz")
    assert code == 0
    meet = json.loads((out / "meet-prejoin.json").read_text(encoding="utf-8"))
    assert meet["elements"][1]["text_content"].startswith("Napisz ")


def test_anonymize_refuses_input_inside_project(tmp_path: Path) -> None:
    raw = tmp_path / "repo" / "surowe"
    raw.mkdir(parents=True)
    out = tmp_path / "wynik"
    assert anonymize(raw, out, project_root=tmp_path / "repo") == 2
    assert not out.exists()


def test_anonymize_refuses_output_inside_input(raw_dir: Path, tmp_path: Path) -> None:
    assert anonymize(raw_dir, raw_dir / "wynik", project_root=tmp_path / "repo") == 2


def test_anonymize_fails_on_unreadable_jsonl(raw_dir: Path, tmp_path: Path) -> None:
    (raw_dir / "tabs-2.jsonl").write_text("{zepsute\n", encoding="utf-8")
    out, code = run_anonymize(raw_dir, tmp_path)
    assert code == 1
    assert not out.exists()


def test_anonymizer_is_consistent_and_keeps_interface_words() -> None:
    anonymizer = Anonymizer()
    assert anonymizer.text("(3) Jan Kowalski") == "(3) słowo1 słowo2"
    assert anonymizer.text("JAN") == "słowo1"
    assert anonymizer.text("(12) Messenger") == "(12) Messenger"
    assert anonymizer.text("Dołącz teraz") == "Dołącz teraz"
    assert anonymizer.text("Poproś o dołączenie") == "Poproś o dołączenie"
    assert anonymizer.text("(12345) X") == "(12345) słowo3"
    assert anonymizer.text("+48 22 123 45 67, PIN 123 456 789#") == "+000000, słowo4 000000#"
    assert anonymizer.text("abc-defg-hij i klm-nopq-rst, abc-defg-hij") == (
        "aaa-bbbb-ccc słowo5 aab-bbbb-ccc, aaa-bbbb-ccc"
    )
    assert anonymizer.text("A@B.example a@b.example") == "osoba1@example.com osoba1@example.com"
    assert ("słowo1", "Jan") in anonymizer.mapping()
    assert ("osoba1@example.com", "A@B.example") in anonymizer.mapping()


def test_anonymizer_urls() -> None:
    anonymizer = Anonymizer()
    assert anonymizer.url("https://www.facebook.com/messages/t/987654321/") == (
        "https://www.facebook.com/messages/t/ID1/"
    )
    assert anonymizer.url("https://meet.google.com/abc-defg-hij?authuser=0&hs=1") == (
        "https://meet.google.com/aaa-bbbb-ccc?authuser=x&hs=x"
    )
    assert anonymizer.url("https://user:haslo@evil.example:81/a?b=c") == (
        "https://other.example/ID2?b=x"
    )
    assert anonymizer.url("https://www.messenger.com/e2ee/t/987654321") == (
        "https://www.messenger.com/e2ee/t/ID1"
    )
    assert anonymizer.url("nie adres") == "x"


def test_allowed_words_cover_interface_texts() -> None:
    lowered = {word.casefold() for word in ALLOWED_WORDS}
    for word in ("Dołącz", "teraz", "Chcę", "dołączyć", "Join", "now", "Ask", "Konto", "Wyłącz"):
        assert word.casefold() in lowered


# --- command line ---


def test_main_record_refuses_out_inside_repo(capsys: pytest.CaptureFixture[str]) -> None:
    target = REPO / "nagranie-test-chrome"
    assert main(["record", "--out", str(target)]) == 2
    assert not target.exists()


def test_main_anonymize(raw_dir: Path, tmp_path: Path) -> None:
    out = tmp_path / "wynik"
    assert main(["anonymize", "--in", str(raw_dir), "--out", str(out), "--allow", "Napisz"]) == 0
    assert (out / "tabs-1.jsonl").exists()


def test_main_bad_arguments_exit_2() -> None:
    with pytest.raises(SystemExit) as exc:
        main(["record"])
    assert exc.value.code == 2


# --- snippet Meet ---


def test_meet_snippet_sends_nothing() -> None:
    source = SNIPPET.read_text(encoding="utf-8")
    for forbidden in ("fetch(", "XMLHttpRequest", "WebSocket", "sendBeacon", "copy("):
        assert forbidden not in source, forbidden
    assert "zerknijMeet" in source
    assert "MutationObserver" in source


@pytest.mark.skipif(shutil.which("node") is None, reason="node not available")
def test_meet_snippet_is_valid_javascript() -> None:
    node = shutil.which("node")
    assert node is not None
    subprocess.run([node, "--check", str(SNIPPET)], check=True, capture_output=True)
