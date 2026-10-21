// The panel's text renderer: the JS twin of `zerknij.core.i18n` (same grammar, same failures;
// the cases both pass are in daemon/tests/fixtures/i18n_vectors.json).
//
// - `{name}`: the parameter `name`; an integer in decimal, a nested message `{code, params}`
//   rendered in the same catalog, a list joined with ", ";
// - `{name|SEP}`: the same, a list joined with SEP (any characters but `}`; ignored on a
//   non-list);
// - `{{` and `}}`: a literal brace; any other brace stays literal.
//
// A missing parameter throws `TextsError`, as does a value that is not a string, a safe integer,
// a message or a list (booleans, other numbers and null included), and a list item that is not a
// string or a message. A code missing from the catalog renders as the code itself.

export class TextsError extends Error {
  constructor(message) {
    super(message);
    this.name = "TextsError";
  }
}

const DEFAULT_SEPARATOR = ", ";
// One token per match, tried left to right: an escaped brace or a placeholder.
const TOKEN = /\{\{|\}\}|\{([A-Za-z_][A-Za-z0-9_]*)(?:\|([^}]*))?\}/g;

const own = (object, key) => Object.prototype.hasOwnProperty.call(object, key);

function isPlainObject(value) {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isMessage(value) {
  return isPlainObject(value) && typeof value.code === "string" && isPlainObject(value.params);
}

export function render(texts, code, params = {}) {
  if (!own(texts, code) || typeof texts[code] !== "string") {
    return code;
  }
  return texts[code].replace(TOKEN, (token, name, separator) => {
    if (token === "{{") return "{";
    if (token === "}}") return "}";
    if (!own(params, name)) {
      throw new TextsError(`${code}: missing parameter '${name}'`);
    }
    return value(texts, code, name, params[name], separator ?? DEFAULT_SEPARATOR);
  });
}

function value(texts, code, name, param, separator) {
  if (typeof param === "string") return param;
  if (typeof param === "number" && Number.isSafeInteger(param)) return String(param);
  if (Array.isArray(param)) {
    return param.map((item) => listItem(texts, code, name, item)).join(separator);
  }
  if (isMessage(param)) return render(texts, param.code, param.params);
  throw new TextsError(`${code}: unsupported value for parameter '${name}'`);
}

function listItem(texts, code, name, item) {
  if (typeof item === "string") return item;
  if (isMessage(item)) return render(texts, item.code, item.params);
  throw new TextsError(`${code}: unsupported list item in parameter '${name}'`);
}
