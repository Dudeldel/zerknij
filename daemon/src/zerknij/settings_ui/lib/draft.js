// Editing a draft config without mutating it: every function returns a new value and shares what
// it does not change with its input. A path is an array of field names and list indexes. No DOM
// and no framework.

const own = (object, key) => Object.prototype.hasOwnProperty.call(object, key);
const isContainer = (value) => typeof value === "object" && value !== null;
const isIndex = (key) => typeof key === "number";

function child(container, key) {
  if (!isContainer(container) || !own(container, key)) return undefined;
  return container[key];
}

export function getAt(value, path) {
  let current = value;
  for (const key of path) {
    current = child(current, key);
    if (current === undefined) return undefined;
  }
  return current;
}

// The index a key stands for in a list: a number, or an integer-like string (as `getAt` accepts),
// else null.
function listIndex(key) {
  if (isIndex(key)) return key;
  return typeof key === "string" && /^\d+$/.test(key) ? Number(key) : null;
}

// A copy of `container` with `key` set; an array stays an array, anything else becomes an object.
// An index past the end of a list (more than its length) leaves `container` itself, so no holes;
// the end appends. (`Object.defineProperty` keeps a key named `__proto__` plain data.)
function withKey(container, key, value) {
  const index = Array.isArray(container) ? listIndex(key) : null;
  if (index !== null) {
    if (index > container.length) return container;
    const copy = [...container];
    copy[index] = value;
    return copy;
  }
  const copy = { ...(isContainer(container) && !Array.isArray(container) ? container : {}) };
  Object.defineProperty(copy, key, { value, enumerable: true, writable: true, configurable: true });
  return copy;
}

// The container to write into below `container[key]`: the existing one, or a new list when the
// next key is an index and a new object otherwise.
const present = (existing, nextKey) =>
  isContainer(existing) ? existing : isIndex(nextKey) ? [] : {};

export function setAt(value, path, next) {
  if (path.length === 0) return next;
  const [key, ...rest] = path;
  if (rest.length === 0) return withKey(value, key, next);
  const existing = child(value, key);
  const inner = setAt(present(existing, rest[0]), rest, next);
  return inner === existing ? value : withKey(value, key, inner);
}

// Removes a field or a list element; a missing path leaves `value` itself. Emptied parents stay
// (`weather: {}` is a section).
export function unsetAt(value, path) {
  if (path.length === 0) return undefined;
  const [key, ...rest] = path;
  if (!isContainer(value) || !own(value, key)) return value;
  if (rest.length > 0) {
    const inner = unsetAt(value[key], rest);
    return inner === value[key] ? value : withKey(value, key, inner);
  }
  if (Array.isArray(value)) {
    return isIndex(key) ? value.filter((_, index) => index !== key) : value;
  }
  const { [key]: removed, ...others } = value;
  return others;
}

function listAt(value, path) {
  const list = getAt(value, path);
  return Array.isArray(list) ? list : null;
}

const inRange = (list, index) => Number.isInteger(index) && index >= 0 && index < list.length;

// Moves the row at `from` to `to`; an index outside the list leaves `value` itself.
export function listMove(value, path, from, to) {
  const list = listAt(value, path);
  if (list === null || !inRange(list, from) || !inRange(list, to)) return value;
  const copy = [...list];
  copy.splice(to, 0, ...copy.splice(from, 1));
  return setAt(value, path, copy);
}

// Inserts `row` at `index` (past the end appends); a missing list is created.
export function listInsert(value, path, index, row) {
  const list = listAt(value, path) ?? [];
  const copy = [...list];
  copy.splice(Math.max(0, Math.min(index, copy.length)), 0, row);
  return setAt(value, path, copy);
}

// Removes the row at `index`; an index outside the list leaves `value` itself.
export function listRemove(value, path, index) {
  const list = listAt(value, path);
  if (list === null || !inRange(list, index)) return value;
  return setAt(value, path, list.filter((_, at) => at !== index));
}

const isSection = (value) => isContainer(value) && !Array.isArray(value);

// The module switch (plan S12, spec "Module switch"). `config` is the draft, `on` the new
// position. Returns `{config, open}`: `open` is what the panel shows next on an unsaved draft,
// `"wizard"` or `"form"` when the module cannot just be turned on, `"none"` otherwise.
//
// - off: the section gets `enabled: false` (its other keys stay); a module that is off by
//   default and has no section stays as it is;
// - on: `enabled` is dropped; with no section an empty one is written;
// - on, with no section (or one holding nothing but `enabled: false` and required fields to
//   fill): the config is left as it is and the wizard opens, or the form when there is no
//   wizard but the model has required fields.
export function toggleModule(config, id, on, { defaultEnabled, hasWizard, required }) {
  const section = isSection(config[id]) ? config[id] : null;
  if (!on) {
    if (section === null && !defaultEnabled) return { config, open: "none" };
    return { config: setAt(config, [id, "enabled"], false), open: "none" };
  }
  const { enabled, ...rest } = section ?? {};
  const unconfigured = section === null || (required && Object.keys(rest).length === 0);
  if (unconfigured && hasWizard && section === null) return { config, open: "wizard" };
  if (unconfigured && required) return { config, open: "form" };
  return { config: setAt(config, [id], rest), open: "none" };
}

// Whether module `id` is on in the draft, as the config loader reads the file: a section is on
// unless it says `enabled: false`; no section (or an empty `id:`) is on only by default.
export function moduleIsOn(config, id, defaultEnabled) {
  const value = own(config, id) ? config[id] : undefined;
  if (value === undefined || value === null) return defaultEnabled;
  return isSection(value) ? value.enabled !== false : true;
}

// The pending secrets changes (`{section: {dotted path: change}}`) with one field's change set,
// or dropped when `change` is null; an emptied section goes too.
export function setSecretChange(changes, section, path, change) {
  const fields = own(changes, section) ? changes[section] : {};
  if (change === null) {
    if (!own(fields, path)) return changes;
    const { [path]: dropped, ...rest } = fields;
    if (Object.keys(rest).length > 0) return setAt(changes, [section], rest);
    const { [section]: emptied, ...others } = changes;
    return others;
  }
  return setAt(changes, [section, path], change);
}

// Deep equality of JSON values, key order aside.
function sameJson(a, b) {
  if (Array.isArray(a) || Array.isArray(b)) {
    return (
      Array.isArray(a) &&
      Array.isArray(b) &&
      a.length === b.length &&
      a.every((item, index) => sameJson(item, b[index]))
    );
  }
  if (isContainer(a) && isContainer(b)) {
    const keys = Object.keys(a);
    return (
      keys.length === Object.keys(b).length &&
      keys.every((key) => own(b, key) && sameJson(a[key], b[key]))
    );
  }
  return a === b;
}

// Whether the draft (`config`, against the files' `saved` config) or the pending secret changes
// hold an unsaved edit outside the section `owner` (a wizard's save reloads the panel and drops
// them; the owner's own edits, its switch included, do not count).
export function dirtyOutside(config, saved, secretChanges, owner) {
  const keys = new Set([...Object.keys(config), ...Object.keys(saved)]);
  for (const key of keys) {
    if (key === owner) continue;
    if (own(config, key) !== own(saved, key) || !sameJson(config[key], saved[key])) return true;
  }
  return Object.keys(secretChanges).some((section) => section !== owner);
}

// Whether the draft or the pending secret changes hold any unsaved edit.
export function dirty(config, saved, secretChanges) {
  return dirtyOutside(config, saved, secretChanges, null);
}

// After a wizard's save found its section changed in the files: the draft with that section as
// the files (`fresh`, their config) hold it now, or without it when they do not, and the pending
// secret changes without the owner's; every other section's edits stay.
export function rebaseOwner(config, secretChanges, fresh, owner) {
  const rebased = own(fresh, owner)
    ? setAt(config, [owner], fresh[owner])
    : unsetAt(config, [owner]);
  const { [owner]: dropped, ...others } = secretChanges;
  return { config: rebased, secretChanges: others };
}
