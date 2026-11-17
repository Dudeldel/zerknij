"""The panel's files as the browser loads them: every import resolves, nothing inline (plan S13)."""

import json
import re
from pathlib import PurePosixPath

import pytest

from zerknij.i18n import load_texts
from zerknij.settings.static import INDEX, PanelFiles, import_map_of, load_panel_files

# `import … from "x"`, `export … from "x"`, `import "x"` and `import("x")`.
IMPORT_RE = re.compile(
    r"""(?:\bimport|\bexport)\s*(?:[\w*{}\s,$]*?\bfrom\s*)?\(?\s*["']([^"']+)["']"""
)
# Markup a CSP without 'unsafe-inline' refuses, and ways around the DOM that would need it.
INLINE_RE = re.compile(
    r"<style|\bstyle\s*=|\.style\b|\bstyle:\s|<script|\bon[a-z]+\s*=\s*[\"']|innerHTML"
    r"|dangerouslySetInnerHTML|\beval\(|new Function\b|javascript:"
)


@pytest.fixture(scope="module")
def panel() -> PanelFiles:
    return load_panel_files(load_texts("pl"))


def _own_scripts(panel: PanelFiles) -> dict[str, str]:
    return {
        path: panel_file.body.decode("utf-8")
        for path, panel_file in panel.files.items()
        if path.endswith(".js") and not path.startswith("vendor/")
    }


def _resolve(base: str, target: str) -> str:
    """`target` relative to the served file `base`, as a path in the manifest."""
    parts: list[str] = []
    for part in (*PurePosixPath(base).parent.parts, *PurePosixPath(target).parts):
        if part == "..":
            assert parts, f"{base}: {target} leaves the panel"
            parts.pop()
        elif part != ".":
            parts.append(part)
    return "/".join(parts)


def test_every_panel_import_is_served(panel: PanelFiles) -> None:
    html = panel.files[INDEX].body.decode("utf-8")
    import_map = json.loads(import_map_of(html))["imports"]
    for name, target in import_map.items():
        assert _resolve(INDEX, target) in panel.files, name
    for src in re.findall(r'<script[^>]*\bsrc="([^"]+)"', html):
        assert _resolve(INDEX, src) in panel.files, src
    for href in re.findall(r'<link[^>]*\bhref="([^"]+)"', html):
        assert _resolve(INDEX, href) in panel.files, href
    scripts = {
        path: panel_file.body.decode("utf-8")
        for path, panel_file in panel.files.items()
        if path.endswith(".js")
    }
    checked = 0
    for path, text in scripts.items():
        for target in IMPORT_RE.findall(text):
            if target.startswith(("./", "../")):
                assert _resolve(path, target) in panel.files, f"{path}: {target}"
            else:
                assert target in import_map, f"{path}: {target}"
            checked += 1
    assert "ui/shell.js" in scripts
    assert checked > 10


def test_gridstack_loads_before_the_panel(panel: PanelFiles) -> None:
    # The UMD bundle is a classic script (it defines `window.GridStack`), run before the module
    # script; its stylesheet comes before the panel's, which may override it.
    html = panel.files[INDEX].body.decode("utf-8")
    script = '<script src="./vendor/gridstack-all.js"></script>'
    stylesheet = '<link rel="stylesheet" href="./vendor/gridstack.min.css">'
    assert script in html and stylesheet in html
    assert html.index(script) < html.index('<script type="module" src="./app.js"></script>')
    assert html.index(stylesheet) < html.index('<link rel="stylesheet" href="./style.css">')
    assert panel.files["vendor/gridstack-all.js"].content_type == "text/javascript"
    assert panel.files["vendor/gridstack.min.css"].content_type == "text/css"
    assert "vendor/gridstack-all.js.LICENSE.txt" not in panel.files


def test_index_declares_its_own_icon(panel: PanelFiles) -> None:
    # Without it the browser asks the daemon for `/favicon.ico`, which the API guard answers 401.
    html = panel.files[INDEX].body.decode("utf-8")
    assert '<link rel="icon" href="./favicon.svg" type="image/svg+xml">' in html
    assert panel.files["favicon.svg"].content_type == "image/svg+xml"


def test_no_inline_script_or_style(panel: PanelFiles) -> None:
    html = panel.files[INDEX].body.decode("utf-8")
    import_map_of(html)  # the import map is the only inline script
    assert re.search(r"<style|\bstyle\s*=|\bon[a-z]+\s*=", html) is None
    for path, text in _own_scripts(panel).items():
        match = INLINE_RE.search(text)
        assert match is None, f"{path}: {match and match[0]}"


def test_layout_editor_modules_are_served(panel: PanelFiles) -> None:
    # The layout editor's modules are served and reached from the panel's entry script.
    scripts = _own_scripts(panel)
    reached: set[str] = set()
    pending = ["app.js"]
    while pending:
        path = pending.pop()
        if path in reached or path not in scripts:
            continue
        reached.add(path)
        for target in IMPORT_RE.findall(scripts[path]):
            if target.startswith(("./", "../")):
                pending.append(_resolve(path, target))
    for path in (
        "ui/layout_page.js",
        "ui/layout_grid.js",
        "ui/layout_dialogs.js",
        "lib/layout_view.js",
        "lib/layout_draft.js",
    ):
        assert path in panel.files, path
        assert panel.files[path].content_type == "text/javascript", path
        assert path in reached, path
