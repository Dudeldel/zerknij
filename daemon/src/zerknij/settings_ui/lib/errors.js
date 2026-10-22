// Validation errors (`{path, code, params}`, `POST /api/v1/settings/validate` and the save) mapped
// onto the fields of a form. No DOM and no framework.
//
// A field is addressed by its path inside the section, as instance path: field names, list
// indexes, fixed map keys and the tag of a union variant, joined with "." (`joinPath`):
// `accounts.0.email`, `items.2.steps.1.launch.argv`. The panel looks a field's errors up under
// the same key.

import { render, TextsError } from "./i18n.js";

export function joinPath(segments) {
  return segments.map(String).join(".");
}

const isIndex = (segment) =>
  typeof segment === "number" || (typeof segment === "string" && /^\d+$/.test(segment));

// Follows `segments` down a described form from `node` as far as it knows them; returns how many
// segments it consumed. Optional nodes are transparent, so is a constant-or node's inner node.
function consumed(node, segments) {
  let used = 0;
  while (used < segments.length) {
    const segment = segments[used];
    const next = step(node, segment);
    if (next === null) break;
    used += next.skip;
    node = next.node;
  }
  return used;
}

// The node below `node` for `segment`, and how many segments it takes (`skip`), or null.
function step(node, segment) {
  switch (node.kind) {
    case "object": {
      const found = node.children.find((c) => c.name === String(segment));
      return found ? { node: found, skip: 1 } : null;
    }
    case "optional":
    case "constant_or":
      return step(node.inner, segment);
    case "fixed_key_map":
      return node.keys.includes(String(segment)) ? { node: node.item, skip: 1 } : null;
    case "string_list":
    case "number_list":
    case "object_list":
    case "tagged_union_list":
      return isIndex(segment) ? { node: rowNode(node), skip: 1 } : null;
    case "tag_row": {
      const variant = node.variants[String(segment)];
      return variant ? { node: variant, skip: 1 } : null;
    }
    default:
      return null;
  }
}

// What an index of a list leads to: the item, or for a tagged list a row that wants a tag next.
function rowNode(list) {
  return list.kind === "tagged_union_list"
    ? { kind: "tag_row", variants: list.variants }
    : list.item;
}

function empty() {
  return { byField: {}, bySecretField: {}, section: [], other: [] };
}

function place(result, root, segments, error, fields = result.byField) {
  const key = joinPath(segments.slice(0, consumed(root, segments)));
  if (key === "") result.section.push(error);
  else (fields[key] ??= []).push(error);
}

// What an unknown top-level key of the config is reported as: pydantic's code, or the loader's for
// a key that names no section (`config_from_raw`).
const UNKNOWN_KEY = new Set(["extra_forbidden", "core.error.unknown_key"]);

// An error of the core keys page (no section prefix): the path's first segment must be a core key.
// A path with none (the whole config) or a single unknown key (`UNKNOWN_KEY`, a typo in the file)
// belongs to the page itself; anything else is another section's.
function placeCore(result, root, error) {
  const { path } = error;
  if (path.length === 0) result.section.push(error);
  else if (step(root, path[0]) !== null) place(result, root, path, error);
  else if (path.length === 1 && UNKNOWN_KEY.has(error.code)) result.section.push(error);
  else result.other.push(error);
}

// `nodes`: `{id, config, secrets}`: the section's id (null for the core keys, whose paths have no
// section prefix), the root nodes of its config form and of its secrets form (null without one;
// `describeSection` of each). `errors` are the `{path, code, params}` of the whole config.
//
// Returns `{byField, bySecretField, section, other}`: `byField` maps a field key to its errors;
// an index maps to its row and a path the form does not know to its nearest known ancestor;
// `bySecretField` does the same for the secrets form (`["secrets", <id>, ...]`), apart, since both
// forms may have a field with the same path (`atlassian.jira`); `section` holds what has no field
// (the section itself, an unknown key at its top); `other` the errors of another section, kept
// apart so none is dropped.
export function mapErrors(errors, nodes) {
  const { id, config, secrets } = nodes;
  const result = empty();
  for (const error of errors) {
    const [first, second, ...below] = error.path;
    if (first === "secrets" && id !== null) {
      if (second !== id) result.other.push(error);
      else if (secrets === null) result.section.push(error);
      else place(result, secrets, below, error, result.bySecretField);
    } else if (id === null) {
      placeCore(result, config, error);
    } else if (first === id) {
      place(result, config, error.path.slice(1), error);
    } else {
      result.other.push(error);
    }
  }
  return result;
}

// The text of one error: a pydantic type through `error.<type>`, a custom code (it has a dot,
// `weather.error.x`) as it is. A text that cannot be rendered shows its code.
export function errorText(texts, error) {
  const code = error.code.includes(".") ? error.code : `error.${error.code}`;
  try {
    return render(texts, code, error.params ?? {});
  } catch (exc) {
    if (exc instanceof TextsError) return code;
    throw exc;
  }
}
