"""Rozszerzenie Thunderbirda: manifest i układ archiwum XPI (spec §8.2, plan M5 zadanie 4)."""

import json
import re
import subprocess
import sys
import zipfile
from pathlib import Path, PurePosixPath

from deskstation.hubs.protocol import VERSION_RE

EXTENSION = Path(__file__).parents[1] / "extensions" / "thunderbird"

EXPECTED_MANIFEST = {
    "manifest_version": 2,
    "name": "Deskstation",
    "description": "Stan poczty dla daemona Deskstation",
    "version": "0.1.0",
    "browser_specific_settings": {
        "gecko": {
            "id": "thunderbird@deskstation.invalid",
            "strict_min_version": "128.0",
        }
    },
    "background": {
        "scripts": ["background.js"],
        "type": "module",
        "persistent": True,
    },
    "options_ui": {"page": "options.html"},
    "permissions": ["accountsRead", "messagesRead", "storage"],
}

EXPECTED_FILES = {
    "manifest.json",
    "background.js",
    "options.html",
    "options.js",
    "lib/daemon_link.js",
    "lib/mail_state.js",
    "lib/sync.js",
    "lib/app.js",
    "lib/options_logic.js",
}

IMPORT_RE = re.compile(r"""\bfrom\s+["'](\.{1,2}/[^"']+)["']|\bimport\s+["'](\.{1,2}/[^"']+)["']""")


def build_xpi(target: Path) -> list[str]:
    """Pakuje jak `docs/setup.md`: `python3 -m zipfile -c … *` z wnętrza katalogu rozszerzenia."""
    entries = sorted(p.name for p in EXTENSION.iterdir() if not p.name.startswith("."))
    subprocess.run(
        [sys.executable, "-m", "zipfile", "-c", str(target), *entries],
        cwd=EXTENSION,
        check=True,
    )
    with zipfile.ZipFile(target) as archive:
        return [name for name in archive.namelist() if not name.endswith("/")]


def test_manifest_is_exact() -> None:
    manifest = json.loads((EXTENSION / "manifest.json").read_text(encoding="utf-8"))
    assert manifest == EXPECTED_MANIFEST
    assert VERSION_RE.fullmatch(manifest["version"])


def test_xpi_layout(tmp_path: Path) -> None:
    names = build_xpi(tmp_path / "deskstation-thunderbird.xpi")

    assert EXPECTED_FILES <= set(names)
    for name in names:
        parts = PurePosixPath(name).parts
        assert not any(part.startswith(".") for part in parts), name
        assert parts[-1] != "package.json", name
        assert not name.endswith(".test.js"), name


def test_relative_imports_point_into_archive(tmp_path: Path) -> None:
    names = set(build_xpi(tmp_path / "deskstation-thunderbird.xpi"))

    for name in names:
        if not name.endswith(".js"):
            continue
        source = (EXTENSION / name).read_text(encoding="utf-8")
        for match in IMPORT_RE.finditer(source):
            spec = match.group(1) or match.group(2)
            target = PurePosixPath(name).parent / spec
            resolved = PurePosixPath(*_normalize(target.parts))
            assert str(resolved) in names, f"{name}: {spec}"


def test_options_page_loads_module_script() -> None:
    html = (EXTENSION / "options.html").read_text(encoding="utf-8")
    assert re.search(r'<script\s+[^>]*type="module"[^>]*src="options\.js"', html) or re.search(
        r'<script\s+[^>]*src="options\.js"[^>]*type="module"', html
    )


def _normalize(parts: tuple[str, ...]) -> list[str]:
    out: list[str] = []
    for part in parts:
        if part == ".":
            continue
        if part == "..":
            assert out, f"import poza archiwum: {parts}"
            out.pop()
        else:
            out.append(part)
    return out
