"""`deskstation ui` (ekran, spec display §3.2): okno Chrome 800x480 z klientem display.

Token nie trafia do argv Chrome (lista procesów jest widoczna dla innych użytkowników maszyny).
Chrome dostaje adres pliku `ui-start.html` (0600, w katalogu stanu), który przekierowuje na
`/ui/?token=…` daemona. Plik zostaje na dysku: Chrome czyta go po starcie programu.
"""

import json
import os
import secrets
from pathlib import Path
from urllib.parse import quote

from deskstation import paths
from deskstation.api.ui import MISSING_UI_MESSAGE
from deskstation.config import Config
from deskstation.integrations.launcher import Launcher

UI_START_FILE = "ui-start.html"
WINDOW_SIZE = "800,480"

__all__ = ["MISSING_UI_MESSAGE", "UI_START_FILE", "UiLaunchError", "open_ui"]


class UiLaunchError(Exception):
    """Nie można otworzyć ekranu; komunikat tylko ze stałych i nazw plików (bez tokenu)."""


def _start_page(url: str) -> str:
    # `<` zamienione na <, żeby adres nie mógł zamknąć znacznika <script>.
    literal = json.dumps(url).replace("<", "\\u003c")
    return f"<script>location.replace({literal})</script>\n"


def _write_private_atomic(target: Path, text: str) -> None:
    """Zapis przez plik tymczasowy 0600 w tym samym katalogu i `os.replace`."""
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temp = target.with_name(f".{target.name}.{secrets.token_hex(4)}.tmp")
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(temp, target)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise


async def open_ui(config: Config, token: str, *, launcher: Launcher) -> Path:
    """Zapisuje `ui-start.html` i uruchamia Chrome w oknie aplikacji; zwraca ścieżkę pliku."""
    ui_dir = config.ui.dir
    if ui_dir is None or not (ui_dir / "index.html").is_file():
        raise UiLaunchError(MISSING_UI_MESSAGE)
    start = paths.state_dir() / UI_START_FILE
    url = f"{config.api.client_url}/ui/?token={quote(token, safe='')}"
    try:
        _write_private_atomic(start, _start_page(url))
    except OSError as exc:
        raise UiLaunchError(f"Nie można zapisać {start}: {exc.strerror}") from exc
    await launcher.launch(
        [*config.browser.chrome_command, f"--app={start.as_uri()}", f"--window-size={WINDOW_SIZE}"]
    )
    return start
