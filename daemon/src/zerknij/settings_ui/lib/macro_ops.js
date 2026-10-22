// The macro editor's edits of the `macros` section, in the shape of the config file: `items` (the
// macros, each step a map `{<kind>: fields}`), `board.favorites` and `standup`. No DOM and no
// framework; every function returns a new value and leaves its input as it is.
//
// `look` is the schema's `macro_look` (`favorites_max`, `id_pattern`, `builtin_ids`,
// `step_kinds`). A new macro's id is checked here, since it cannot change afterwards (the
// favourites refer to it); everything else is left to the daemon's validation.
import { MACRO_ID_MAX } from "./macro_look.js";

// A refused new macro: `code` and `params` of the macros module's catalog text.
export class MacroError extends Error {
  constructor(code, params = {}) {
    super(code);
    this.name = "MacroError";
    this.code = code;
    this.params = params;
  }
}

const own = (object, key) => Object.prototype.hasOwnProperty.call(object, key);
const isPlain = (value) => typeof value === "object" && value !== null && !Array.isArray(value);
const asSection = (section) => (isPlain(section) ? section : {});
const itemsOf = (section) => (Array.isArray(section.items) ? section.items : []);
const indexOf = (section, id) => itemsOf(section).findIndex((m) => isPlain(m) && m.id === id);
const without = (object, key) =>
  Object.fromEntries(Object.entries(object).filter(([k]) => k !== key));
const LABEL_MAX = 64;

function moved(list, index, delta) {
  const to = index + delta;
  if (!Number.isInteger(index) || index < 0 || index >= list.length) return null;
  if (!Number.isInteger(to) || to < 0 || to >= list.length) return null;
  const copy = [...list];
  copy.splice(to, 0, ...copy.splice(index, 1));
  return copy;
}

export function moveMacro(section, index, delta) {
  const items = moved(itemsOf(asSection(section)), index, delta);
  return items === null ? section : { ...section, items };
}

export function addMacro(section, { id, label }, look) {
  const base = asSection(section);
  if (
    typeof id !== "string" ||
    id.length > MACRO_ID_MAX ||
    !new RegExp(look.id_pattern).test(id)
  ) {
    throw new MacroError("macros.error.macro_id");
  }
  if (look.builtin_ids.includes(id)) {
    throw new MacroError("macros.error.macro_id_reserved", { value: id });
  }
  if (indexOf(base, id) >= 0) {
    throw new MacroError("macros.error.macro_duplicate", { macro_id: id });
  }
  const trimmed = typeof label === "string" ? label.trim() : "";
  if (trimmed.length < 1 || trimmed.length > LABEL_MAX) {
    throw new MacroError("macros.error.macro_label");
  }
  return { ...base, items: [...itemsOf(base), { id, label: trimmed, steps: [] }] };
}

// The favourites as the board keeps them: no `favorites` when empty, no `board` when that
// empties it.
function withFavorites(section, favorites) {
  const board = isPlain(section.board) ? section.board : {};
  const next = favorites.length > 0 ? { ...board, favorites } : without(board, "favorites");
  return Object.keys(next).length > 0 ? { ...section, board: next } : without(section, "board");
}

const favoritesOf = (section) =>
  isPlain(section.board) && Array.isArray(section.board.favorites) ? section.board.favorites : [];

// Removes the macro and its place among the favourites (a favourite of no macro fails the save).
export function deleteMacro(section, id) {
  const base = asSection(section);
  const index = indexOf(base, id);
  if (index < 0) return section;
  const next = { ...base, items: itemsOf(base).filter((_, at) => at !== index) };
  const favorites = favoritesOf(base);
  return favorites.includes(id) ? withFavorites(next, favorites.filter((f) => f !== id)) : next;
}

// Sets the macro's fields from `changes` (an undefined value drops the field). The id is fixed:
// a different one throws.
export function updateMacro(section, id, changes) {
  const base = asSection(section);
  const index = indexOf(base, id);
  if (index < 0) throw new RangeError(`no macro ${JSON.stringify(id)}`);
  if (own(changes, "id") && changes.id !== id) throw new TypeError("a macro's id cannot change");
  let macro = { ...base.items[index] };
  for (const [key, value] of Object.entries(changes)) {
    macro = value === undefined ? without(macro, key) : { ...macro, [key]: value };
  }
  return { ...base, items: base.items.map((m, at) => (at === index ? macro : m)) };
}

// The kind of a step `{<kind>: fields}`, or null for anything else.
export function stepKind(step) {
  if (!isPlain(step)) return null;
  const keys = Object.keys(step);
  return keys.length === 1 ? keys[0] : null;
}

const stepsOf = (macro) => (Array.isArray(macro.steps) ? macro.steps : []);

export function addStep(macro, kind) {
  if (!own(STEP_FIELDS, kind)) throw new TypeError(`unknown step kind ${JSON.stringify(kind)}`);
  return { ...macro, steps: [...stepsOf(macro), { [kind]: {} }] };
}

export function moveStep(macro, index, delta) {
  const steps = moved(stepsOf(macro), index, delta);
  return steps === null ? macro : { ...macro, steps };
}

export function deleteStep(macro, index) {
  const steps = stepsOf(macro);
  if (!Number.isInteger(index) || index < 0 || index >= steps.length) return macro;
  return { ...macro, steps: steps.filter((_, at) => at !== index) };
}

// The favourites from `ids`: macros of the section or built-in ones, each once, in order, at
// most `favorites_max`.
export function setFavorites(section, ids, look) {
  const base = asSection(section);
  const known = new Set([...itemsOf(base).map((m) => m?.id), ...look.builtin_ids]);
  const chosen = [];
  for (const id of ids) {
    if (known.has(id) && !chosen.includes(id)) chosen.push(id);
  }
  return withFavorites(base, chosen.slice(0, look.favorites_max));
}

// --- the saved shape ---------------------------------------------------------------------------

const blank = (value) => value === undefined || value === null || value === "";
const emptyMap = (value) => isPlain(value) && Object.keys(value).length === 0;

// The fields left out when empty: a scalar that is unset, a map without entries; and
// `continue_on_error: false`, the default.
function dropEmpty(object, scalars, maps = []) {
  return Object.fromEntries(
    Object.entries(object).filter(
      ([key, value]) =>
        !(scalars.includes(key) && blank(value)) &&
        !(maps.includes(key) && emptyMap(value)) &&
        !(key === "continue_on_error" && value === false),
    ),
  );
}

const mapList = (list, change) => (Array.isArray(list) ? list.map(change) : list);
const objects = (change) => (item) => (isPlain(item) ? change(item) : item);

const STEP_FIELDS = {
  launch: (fields) => dropEmpty(fields, ["timeout_s", "skip_if_running"], ["env"]),
  "browser.tab_group": (fields) => dropEmpty(fields, ["timeout_s"]),
  "browser.tabs": (fields) => {
    const tab = (item) => (typeof item === "string" ? { url: item } : item);
    const tabs = mapList(fields.tabs, (item) => objects((t) => dropEmpty(t, ["title"]))(tab(item)));
    return dropEmpty(own(fields, "tabs") ? { ...fields, tabs } : fields, ["timeout_s"]);
  },
  terminal: (fields) => {
    const tabs = mapList(fields.tabs, objects((t) => dropEmpty(t, ["command"])));
    return dropEmpty(own(fields, "tabs") ? { ...fields, tabs } : fields, ["timeout_s"]);
  },
  action: (fields) => dropEmpty(fields, ["timeout_s"], ["params"]),
  wait: (fields) => dropEmpty(fields, ["timeout_s"]),
};

function serializeStep(step) {
  const kind = stepKind(step);
  if (kind === null || !own(STEP_FIELDS, kind) || !isPlain(step[kind])) return step;
  return { [kind]: STEP_FIELDS[kind](step[kind]) };
}

function serializeMacro(macro) {
  const cleaned = dropEmpty(macro, ["icon", "color"]);
  if (!own(cleaned, "steps")) return cleaned;
  return { ...cleaned, steps: mapList(cleaned.steps, serializeStep) };
}

// The section as it is saved: each step `{<kind>: fields}` (a browser tab given as its address
// becomes `{url}`), empty optional fields left out, anything unknown kept as it is.
export function serializeSection(section) {
  const base = asSection(section);
  let next = own(base, "items")
    ? { ...base, items: mapList(base.items, objects(serializeMacro)) }
    : base;
  if (isPlain(next.board) && Array.isArray(next.board.favorites)) {
    next = withFavorites(next, next.board.favorites);
  }
  return next;
}
