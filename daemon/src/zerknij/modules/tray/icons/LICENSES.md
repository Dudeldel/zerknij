# Tray icon licences

`ok.ico`, `error.ico`, `zerknij-ok.png` and `zerknij-error.png` are renderings made by
`tools/tray_icons.py`: a white "Z" on a filled circle; the `.ico` files hold 16, 20, 24 and 32 px,
the `.png` files (used by the Linux tray) are 44 px.

| Asset | Source | Licence |
|---|---|---|
| The "Z" glyph (Inter 4.1 SemiBold, `extras/ttf/Inter-SemiBold.ttf`) | <https://github.com/rsms/inter>, `Inter-4.1.zip` of release v4.1 | SIL Open Font License 1.1 |

The circle colours are the display's: `#e0662b` (`DS_C_ACCENT`, everything works) and `#d93b3b`
(`DS_C_DANGER`, an error), from `display/src/ui/ds_theme.h`. The font file is not in the
repository (`display/assets-src/LICENSES.md` describes where it comes from); the script
renders the glyph from it into bitmaps, so no font is shipped with the icons.
