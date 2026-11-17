"""The settings panel's static files (`settings_ui/`), served under `/settings/`.

The files are read once, when the daemon starts, into a manifest: only `.html`, `.js`, `.css` and
`.svg` files, the layout editor's widget pictures (`.jpg` directly in `widgets/`) and their
`widgets/index.json` are served, by their exact relative path, so `package.json`, `LICENSES.md`,
the licence texts and anything outside the directory are never reachable. `index.html` gets the
title and language of `ui.language` filled in.

Every panel response carries `security_headers()`. The panel's one inline script is the import
map in `index.html`; its SHA-256 goes into the CSP, computed from the file at start.
"""

import base64
import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from html import escape
from html.parser import HTMLParser
from importlib.resources import files
from importlib.resources.abc import Traversable
from pathlib import PurePosixPath

from aiohttp import web

from zerknij.api.server import error_response
from zerknij.core.i18n import Message, Texts

__all__ = [
    "INDEX",
    "PICTURES_DIR",
    "PICTURE_TYPE",
    "SERVED_FILES",
    "SERVED_TYPES",
    "PanelFile",
    "PanelFiles",
    "import_map_of",
    "load_panel_files",
    "security_headers",
    "settings_ui_dir",
]

INDEX = "index.html"
SERVED_TYPES: Mapping[str, str] = {
    ".html": "text/html",
    ".js": "text/javascript",
    ".css": "text/css",
    ".svg": "image/svg+xml",
}
# The layout editor's widget pictures: `.jpg` files directly in this directory, and their index.
PICTURES_DIR = "widgets/"
PICTURE_TYPE = "image/jpeg"
# Files served by their exact path whatever their suffix: the widget pictures' index.
SERVED_FILES: Mapping[str, str] = {f"{PICTURES_DIR}index.json": "application/json"}
# Text types get `charset=utf-8`; the pictures none.
_BINARY_TYPES = frozenset({PICTURE_TYPE})
# Filled in `index.html` (HTML-escaped) from the catalog of `ui.language`.
LANG_MARK = "%PANEL_LANG%"
TITLE_MARK = "%PANEL_TITLE%"
NOT_FOUND_MESSAGE = "Nie ma takiego zasobu panelu"


def settings_ui_dir() -> Traversable:
    return files("zerknij") / "settings_ui"


@dataclass(frozen=True)
class PanelFile:
    body: bytes
    content_type: str


@dataclass(frozen=True)
class PanelFiles:
    files: Mapping[str, PanelFile]
    import_map_sha256: str  # base64, as in the CSP

    @property
    def headers(self) -> dict[str, str]:
        return security_headers(self.import_map_sha256)

    async def index(self, _request: web.Request) -> web.StreamResponse:
        return self._response(INDEX)

    async def serve(self, request: web.Request) -> web.StreamResponse:
        return self._response(request.match_info["path"])

    def _response(self, path: str) -> web.StreamResponse:
        panel_file = self.files.get(path)
        if panel_file is None:
            return error_response("not_found", NOT_FOUND_MESSAGE, status=404)
        charset = None if panel_file.content_type in _BINARY_TYPES else "utf-8"
        return web.Response(
            body=panel_file.body, content_type=panel_file.content_type, charset=charset
        )


def security_headers(import_map_sha256: str) -> dict[str, str]:
    csp = "; ".join(
        (
            "default-src 'none'",
            f"script-src 'self' 'sha256-{import_map_sha256}'",
            "style-src 'self'",
            "img-src 'self'",
            "connect-src 'self'",
            "base-uri 'none'",
            "form-action 'none'",
            "frame-ancestors 'none'",
        )
    )
    return {
        "Content-Security-Policy": csp,
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
        "Cache-Control": "no-store",
        "Cross-Origin-Opener-Policy": "same-origin",
    }


class _Scripts(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.scripts: list[tuple[dict[str, str | None], str]] = []
        self._current: tuple[dict[str, str | None], list[str]] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "script":
            self._current = (dict(attrs), [])

    def handle_data(self, data: str) -> None:
        if self._current is not None:
            self._current[1].append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "script" and self._current is not None:
            attrs, parts = self._current
            self.scripts.append((attrs, "".join(parts)))
            self._current = None


def import_map_of(html: str) -> str:
    """The text of the page's import map; ValueError unless it is the only inline script."""
    parser = _Scripts()
    parser.feed(html)
    parser.close()
    inline = [(attrs, text) for attrs, text in parser.scripts if "src" not in attrs]
    if len(inline) != 1 or inline[0][0].get("type") != "importmap":
        raise ValueError(f"{INDEX}: the import map must be the only inline script")
    return inline[0][1]


def _walk(root: Traversable, prefix: str = "") -> dict[str, Traversable]:
    found: dict[str, Traversable] = {}
    for entry in root.iterdir():
        if entry.name.startswith("."):
            continue
        path = f"{prefix}{entry.name}"
        if entry.is_dir():
            found.update(_walk(entry, f"{path}/"))
        elif entry.is_file():
            found[path] = entry
    return found


def _served_type(path: str) -> str | None:
    """The content type `path` is served with, or None for a file that is not served."""
    if path in SERVED_FILES:
        return SERVED_FILES[path]
    pure = PurePosixPath(path)
    if pure.suffix == ".jpg":
        return PICTURE_TYPE if str(pure.parent) + "/" == PICTURES_DIR else None
    return SERVED_TYPES.get(pure.suffix)


def load_panel_files(texts: Texts, root: Traversable | None = None) -> PanelFiles:
    """The manifest of served files from `root` (default `settings_ui_dir()`)."""
    served: dict[str, PanelFile] = {}
    for path, entry in sorted(_walk(root if root is not None else settings_ui_dir()).items()):
        content_type = _served_type(path)
        if content_type is not None:
            served[path] = PanelFile(entry.read_bytes(), content_type)
    if INDEX not in served:
        raise ValueError(f"{INDEX} is missing from the settings panel")
    html = served[INDEX].body.decode("utf-8")
    import_map = import_map_of(html)
    html = html.replace(LANG_MARK, escape(texts.language)).replace(
        TITLE_MARK, escape(texts.render(Message("panel.title")))
    )
    if import_map_of(html) != import_map:
        raise ValueError(f"{INDEX}: the import map must not hold a text mark")
    served[INDEX] = PanelFile(html.encode("utf-8"), served[INDEX].content_type)
    digest = hashlib.sha256(import_map.encode("utf-8")).digest()
    return PanelFiles(served, base64.b64encode(digest).decode("ascii"))
