// Values of the list and map controls (`ui/fields.js`). No DOM and no framework.

const isPlain = (value) => typeof value === "object" && value !== null && !Array.isArray(value);

// A text area's lines as list items: trimmed, blank ones dropped; with `numbers`, a line that
// reads as a number becomes one (anything else stays text, for validation to name).
export function linesToList(text, { numbers }) {
  return text
    .split("\n")
    .map((line) => line.trim())
    .filter((line) => line !== "")
    .map((line) => {
      if (!numbers) return line;
      const number = Number(line);
      return Number.isFinite(number) ? number : line;
    });
}

// `map` without `key`; undefined when that empties it (the map's key then goes from the draft).
export function withoutKey(map, key) {
  if (!isPlain(map)) return undefined;
  // `fromEntries` defines own keys, so a key named `__proto__` stays plain data.
  const rest = Object.fromEntries(Object.entries(map).filter(([name]) => name !== key));
  return Object.keys(rest).length > 0 ? rest : undefined;
}
