# Third-party code in the settings panel

The panel has no build step: these files are copied verbatim, without edits, from the npm
tarballs below (the tarball checked against its npm `integrity`, each file against its SHA-256).
The licence texts are in `vendor/`. None of the files in this table, nor this file, is served by
the daemon except the three `.js` modules, `gridstack-all.js` and `gridstack.min.css`.

| Package | Version | Licence | Tarball | npm `integrity` | Files (tarball → panel, SHA-256) |
|---|---|---|---|---|---|
| preact | 10.29.8 | MIT (`vendor/LICENSE-preact.txt`) | https://registry.npmjs.org/preact/-/preact-10.29.8.tgz | `sha512-ej2aVZ+vZ8WO7tvlQWRM9N63A0KzF9q4mWJfDUHgYaIofWY9hu74QdnQrjoPMmZi2/nZ5gN0bJCQF49xQqx09Q==` | `package/dist/preact.module.js` → `vendor/preact.module.js` (`c30e721ebfdc6e2ad4c18c14d2dfb82667829c8aec27de1207774e3fc16858a8`); `package/hooks/dist/hooks.module.js` → `vendor/hooks.module.js` (`a6ee626f2d01570592dd569a792e3f050154aa02890eead8c223fa3ed5aa3d5a`); `package/LICENSE` → `vendor/LICENSE-preact.txt` (`1fe6958409c8c257a70c587a18b6f7f412b179b456630790d30b2ec9a8e4b7d4`) |
| htm | 3.1.1 | Apache-2.0 (`vendor/LICENSE-htm.txt`) | https://registry.npmjs.org/htm/-/htm-3.1.1.tgz | `sha512-983Vyg8NwUE7JkZ6NmOqpCZ+sh1bKv2iYTlUkzlWmA5JD2acKoxd4KVxbMmxX/85mtfdnDmTFoNKcg5DGAvxNQ==` | `package/dist/htm.module.js` → `vendor/htm.module.js` (`ab33dd3f38059b9be4d5f5350128eefb2356639c4e0bbe9d9e8b3ba75847e9e4`); `package/LICENSE` → `vendor/LICENSE-htm.txt` (`740725f7252e750af735d0028cc534970772f513331e9f68150fede8fb3ce00f`) |
| gridstack | 14.0.0 | MIT (`vendor/LICENSE-gridstack.txt`) | https://registry.npmjs.org/gridstack/-/gridstack-14.0.0.tgz | `sha512-jkoGugExoCUHNbC3IMQEHUtf3+quii8BI+tTsP8h0bpHjf3Jr3KdCUbHpmqGz3VVHEb5tqciL6foBLum8/32FQ==` | `package/dist/gridstack-all.js` → `vendor/gridstack-all.js` (`27ae971fd981c0341affc051c793d7e5417f4a785bbfef7dd88ff7f1139d8dcf`); `package/dist/gridstack-all.js.LICENSE.txt` → `vendor/gridstack-all.js.LICENSE.txt` (`8cde80b1402a3509cbc74e8cc68d3419b842bcdb9cd68d0163e61cebee9b1e45`); `package/dist/gridstack.min.css` → `vendor/gridstack.min.css` (`74efc82159c5e8d28cb2cebd9f912be9d728bb07fa83896a6b62f4a843207126`); `package/LICENSE` → `vendor/LICENSE-gridstack.txt` (`28d28a6e0b5c6ebca8759b162a644c31cea28aab591060c0d95c7737d8456764`) |

The panel binds htm to Preact's `h` itself (`htm.bind(h)` in `app.js`); `htm/preact` is not
vendored. `gridstack-all.js` is the package's UMD bundle, loaded as a classic script before the
panel's module (it defines `window.GridStack`); the package's ES files import paths without `.js`
and cannot be served as modules. `tests/settings/test_vendor.py` pins the SHA-256 of every vendored file.

## Macro icons

`icons/<name>.svg` (one per name in `protocol/macro_icons.json`, served by the panel) are drawn from
Material Symbols Rounded, Apache-2.0 (<https://github.com/google/material-design-icons>, commit
`737e3324305806514d7909874fa1818ae1808232`,
`variablefont/MaterialSymbolsRounded[FILL,GRAD,opsz,wght].ttf`, SHA-256
`95b24392bb49efd1bc3e92cff4e2452ad094461bab7c97e7d8723fab97e330ca`): paths generated from the
font by `display/tools/gen_macro_icon_svgs.py`, the same font and instance the display's icon
font is converted from (`display/tools/gen-fonts.sh`). The licence text is a verbatim copy of
`LICENSE` from the repository at that commit
(<https://raw.githubusercontent.com/google/material-design-icons/737e3324305806514d7909874fa1818ae1808232/LICENSE>)
in `vendor/LICENSE-material-symbols.txt`
(SHA-256 `58d1e17ffe5109a7ae296caafcadfdbe6a7d176f0bc4ab01e12a689b0499d8bd`, pinned by
`tests/settings/test_vendor.py`); like the other licence texts it is not served.

`favicon.svg` is `icons/settings.svg` (the `settings` icon, same origin and licence as above) with
`fill="currentColor"` replaced by the fixed accent colour `#1a66d2` (a favicon has no CSS
context). It is the one file here that `tests/settings/test_static.py` pins against that icon.
