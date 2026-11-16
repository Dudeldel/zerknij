"""Vendored Preact, htm and gridstack: verbatim files, and every import resolvable in the browser."""

import hashlib
import json
import posixpath
import re
from pathlib import Path

from zerknij.core.i18n import Texts
from zerknij.i18n import core_catalog
from zerknij.settings.static import import_map_of, load_panel_files, settings_ui_dir

UI_DIR = Path(str(settings_ui_dir()))

# SHA-256 of the files as they are in the npm tarballs (LICENSES.md: tarball, integrity, paths).
VENDORED = {
    "vendor/preact.module.js": "c30e721ebfdc6e2ad4c18c14d2dfb82667829c8aec27de1207774e3fc16858a8",
    "vendor/hooks.module.js": "a6ee626f2d01570592dd569a792e3f050154aa02890eead8c223fa3ed5aa3d5a",
    "vendor/LICENSE-preact.txt": "1fe6958409c8c257a70c587a18b6f7f412b179b456630790d30b2ec9a8e4b7d4",
    "vendor/htm.module.js": "ab33dd3f38059b9be4d5f5350128eefb2356639c4e0bbe9d9e8b3ba75847e9e4",
    "vendor/LICENSE-htm.txt": "740725f7252e750af735d0028cc534970772f513331e9f68150fede8fb3ce00f",
    "vendor/gridstack-all.js": "27ae971fd981c0341affc051c793d7e5417f4a785bbfef7dd88ff7f1139d8dcf",
    "vendor/gridstack-all.js.LICENSE.txt": (
        "8cde80b1402a3509cbc74e8cc68d3419b842bcdb9cd68d0163e61cebee9b1e45"
    ),
    "vendor/gridstack.min.css": "74efc82159c5e8d28cb2cebd9f912be9d728bb07fa83896a6b62f4a843207126",
    "vendor/LICENSE-gridstack.txt": (
        "28d28a6e0b5c6ebca8759b162a644c31cea28aab591060c0d95c7737d8456764"
    ),
    # Not from npm: `LICENSE` of google/material-design-icons at the icons' commit (see LICENSES.md).
    "vendor/LICENSE-material-symbols.txt": (
        "58d1e17ffe5109a7ae296caafcadfdbe6a7d176f0bc4ab01e12a689b0499d8bd"
    ),
}
INTEGRITY = {
    "preact-10.29.8.tgz": "sha512-ej2aVZ+vZ8WO7tvlQWRM9N63A0KzF9q4mWJfDUHgYaIofWY9hu74QdnQrjoPMmZi2/nZ5gN0bJCQF49xQqx09Q==",
    "htm-3.1.1.tgz": "sha512-983Vyg8NwUE7JkZ6NmOqpCZ+sh1bKv2iYTlUkzlWmA5JD2acKoxd4KVxbMmxX/85mtfdnDmTFoNKcg5DGAvxNQ==",
    "gridstack-14.0.0.tgz": "sha512-jkoGugExoCUHNbC3IMQEHUtf3+quii8BI+tTsP8h0bpHjf3Jr3KdCUbHpmqGz3VVHEb5tqciL6foBLum8/32FQ==",
}
# Static `import … from "x"`, `export … from "x"`, `import "x"` and `import("x")`, minified too.
SPECIFIER = re.compile(r"""(?:\bimport|\bfrom)\s*\(?\s*["']([^"']+)["']""")


def test_vendored_files_match_recorded_checksums() -> None:
    assert sorted(p.relative_to(UI_DIR).as_posix() for p in (UI_DIR / "vendor").iterdir()) == (
        sorted(VENDORED)
    )
    licenses = (UI_DIR / "LICENSES.md").read_text(encoding="utf-8")
    for name, digest in VENDORED.items():
        assert hashlib.sha256((UI_DIR / name).read_bytes()).hexdigest() == digest, name
        assert digest in licenses and f"`{name}`" in licenses, name
    for tarball, integrity in INTEGRITY.items():
        assert f"https://registry.npmjs.org/{tarball.split('-')[0]}/-/{tarball}" in licenses
        assert integrity in licenses


def test_vendored_imports_resolve_through_the_import_map() -> None:
    files = load_panel_files(Texts("pl", core_catalog("pl"))).files
    imports: dict[str, str] = json.loads(import_map_of(files["index.html"].body.decode("utf-8")))[
        "imports"
    ]
    assert imports == {
        "preact": "./vendor/preact.module.js",
        "preact/hooks": "./vendor/hooks.module.js",
    }
    # Import map targets are relative to the page (`/settings/`).
    targets = {name: posixpath.normpath(target) for name, target in imports.items()}
    assert all(target in files for target in targets.values()), targets
    scripts = [name for name in files if name.endswith(".js")]
    assert {"app.js", "vendor/hooks.module.js"} <= set(scripts)
    seen: set[str] = set()
    for name in scripts:
        for specifier in SPECIFIER.findall(files[name].body.decode("utf-8")):
            seen.add(specifier)
            if specifier.startswith(("./", "../")):
                resolved = posixpath.normpath(posixpath.join(posixpath.dirname(name), specifier))
                assert resolved in files, (name, specifier)
            else:
                assert specifier in imports, (name, specifier)
    # The panel loads all three libraries (htm from `ui/`); hooks import `preact` through the same
    # map entry.
    assert {"preact", "preact/hooks", "../vendor/htm.module.js"} <= seen
