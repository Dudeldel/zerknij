// How a macro looks in the panel, as on the display: its colour's value and its icon. No DOM and
// no framework.
//
// The colour names are `macro_look.colors` of the schema (`MACRO_COLORS` of the macros module);
// the values are the display's (`ds_macro_look.c` `COLORS`, through `ds_theme.h`), which
// `tests/settings/test_macro_look.py` checks. A macro without an icon or a colour shows as the
// display draws it: the bolt in the macros colour.

export const MACRO_COLOR_HEX = Object.freeze({
  grey: "#6d645c",
  blue: "#2f6fde",
  red: "#d93b3b",
  yellow: "#d4a017",
  green: "#2f9e6e",
  pink: "#d64a7a",
  purple: "#8e5bd6",
  cyan: "#1aa3b8",
  orange: "#e0662b",
});

export const DEFAULT_ICON = "bolt";
export const DEFAULT_COLOR = "pink";
// The longest macro id (`MACRO_ID_MAX` of the macros config).
export const MACRO_ID_MAX = 64;

const own = (object, key) => Object.prototype.hasOwnProperty.call(object, key);

export function macroHex(color) {
  const known = typeof color === "string" && own(MACRO_COLOR_HEX, color);
  return MACRO_COLOR_HEX[known ? color : DEFAULT_COLOR];
}

// The generated icon files are `<svg … viewBox="…" fill="currentColor"><path d="…"/></svg>`
// (`display/tools/gen_macro_icon_svgs.py`). The panel draws them as its own `<svg>` with that
// view box and path data, so the fill takes the macro's colour (an `<img>` cannot, and the CSP
// allows no inline styles). Anything else gives null.
const SVG = new RegExp(
  '^<svg xmlns="http://www\\.w3\\.org/2000/svg" viewBox="([-0-9. ]+)" fill="currentColor">' +
    '<path d="([MLHVQCZ0-9. -]+)"/></svg>\\s*$',
);

export function parseIconSvg(text) {
  const match = typeof text === "string" ? SVG.exec(text) : null;
  return match ? { viewBox: match[1], d: match[2] } : null;
}
