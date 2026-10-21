// The description of a section's form: what the panel renders, from the section's JSON Schema
// (`settings/schema_export.py`). No DOM and no framework.
//
// `describeSection(schema, {secretFields, keyPrefix})` returns a tree of nodes. A node's `kind` is
// one of the `Shape` names of `settings/shapes.py` or `unsupported`, and a schema node gets the
// kind `shape_of` gives it there (`classify` below is its port; the test compares the two over
// the schema fixture). Every node has:
//
// - `name`: the field name (null for the root, a list item, a map entry, an inner node);
// - `path`: the dotted field names down to it, which is also its text key: list items and
//   fixed-key map entries add nothing, a union variant adds its tag (`accounts.email`,
//   `items.steps.launch.argv`);
// - `labelKey`, `helpKey`: `<keyPrefix>.field.<path>.label` and `.help` (null for the root;
//   the prefix is the module id, `core` for the core keys);
// - `default`, `hasDefault`: the schema's default (a factory's value as the export computed it);
// - `required`: the field has no default (true for a root, an item, an inner node);
// - `secret`, `secretState`: write-only field; `secretState` is "set" or "unset" when
//   `secretFields` is the config read's `secret_fields` object, null for a list of paths.
//
// and its kind's fields: `string`/`path` `minLength`, `maxLength`; `integer`/`number` `minimum`,
// `maximum`, `exclusiveMinimum`, `exclusiveMaximum`; `enum` `values` and `options`
// (`{value, labelKey}`, the optional text `<field key>.value.<value>`); `string_list`,
// `number_list`, `object_list` `item`, `minItems`, `maxItems`; `object` `children`; `optional`
// `inner` (the node when set); `fixed_key_map` `keys`, `item`, `minProperties`; `constant_or`
// `constants`, `inner`; `tagged_union_list` `tags`, `variants` (an object node by tag, with `tag`),
// `minItems`, `maxItems`.
//
// A secret's value is never an input here: the form model describes fields, not data.

const SECRET_KEY = "x-zerknij-secret";
const TAG_KEY = "x-zerknij-tag";
const TAGS_KEY = "x-zerknij-tags";
const REF_PREFIX = "#/$defs/";

const own = (object, key) => Object.prototype.hasOwnProperty.call(object, key);
const isPlain = (value) => typeof value === "object" && value !== null && !Array.isArray(value);

// A local `$ref` replaced by its definition, the node's own keys (a default) laid over it.
function resolve(node, root) {
  const ref = node.$ref;
  if (typeof ref !== "string") return node;
  if (!ref.startsWith(REF_PREFIX)) throw new Error(`unsupported $ref ${JSON.stringify(ref)}`);
  const target = root.$defs?.[ref.slice(REF_PREFIX.length)];
  if (!isPlain(target)) throw new Error(`unknown $ref ${JSON.stringify(ref)}`);
  const { $ref, ...rest } = node;
  return { ...resolve(target, root), ...rest };
}

const isNull = (node) => {
  const keys = Object.keys(node);
  return keys.length === 1 && node.type === "null";
};

function constantValues(node) {
  const values = own(node, "enum") ? node.enum : own(node, "const") ? [node.const] : null;
  const scalar = (v) => typeof v === "string" || typeof v === "number";
  return Array.isArray(values) && values.length > 0 && values.every(scalar) ? values : null;
}

function isObject(node) {
  return (
    node.type === "object" &&
    isPlain(node.properties) &&
    (node.additionalProperties ?? false) === false &&
    !own(node, "patternProperties")
  );
}

const isEmpty = (value) => value === undefined || value === null || Object.keys(value).length === 0;

// The kind of one schema node: `shape_of` of `settings/shapes.py`, node for node.
function classify(node, root) {
  node = resolve(node, root);
  const options = node.anyOf;
  if (Array.isArray(options)) {
    if (options.length !== 2) return null;
    const rest = options.filter((option) => !isNull(option)).map((o) => resolve(o, root));
    const wrapped = (inner) => inner !== null && inner !== "optional" && inner !== "constant_or";
    if (rest.length === 1) return wrapped(classify(rest[0], root)) ? "optional" : null;
    const constants = rest.filter((option) => constantValues(option) !== null);
    if (constants.length === 1) {
      const other = rest[0] === constants[0] ? rest[1] : rest[0];
      return wrapped(classify(other, root)) ? "constant_or" : null;
    }
    return null;
  }
  if (node[SECRET_KEY] === true) return node.type === "string" ? "secret" : null;
  if (constantValues(node) !== null) return "enum";
  switch (node.type) {
    case "string":
      if (node.format === undefined) return "string";
      return node.format === "path" ? "path" : null;
    case "integer":
      return "integer";
    case "number":
      return "number";
    case "boolean":
      return "boolean";
    case "array": {
      if (!isPlain(node.items)) return null;
      const items = resolve(node.items, root);
      if (own(items, TAGS_KEY)) return "tagged_union_list";
      const item = classify(items, root);
      const strings = (items.enum ?? []).every((v) => typeof v === "string");
      if (item === "string" || item === "path" || (item === "enum" && strings)) {
        return "string_list";
      }
      if (item === "integer" || item === "number") return "number_list";
      return item === "object" ? "object_list" : null;
    }
    case "object": {
      if (isObject(node)) return "object";
      const values = node.additionalProperties;
      const keys = node.propertyNames;
      if (
        isPlain(values) &&
        isPlain(keys) &&
        constantValues(keys) !== null &&
        isEmpty(node.properties) &&
        classify(values, root) === "object"
      ) {
        return "fixed_key_map";
      }
      return null;
    }
    default:
      return null;
  }
}

const BOUNDS = {
  string: ["minLength", "maxLength"],
  path: ["minLength", "maxLength"],
  integer: ["minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum"],
  number: ["minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum"],
  string_list: ["minItems", "maxItems"],
  number_list: ["minItems", "maxItems"],
  object_list: ["minItems", "maxItems"],
  tagged_union_list: ["minItems", "maxItems"],
  fixed_key_map: ["minProperties"],
};

// `where`: the field name (null below a list or a map), `segments`: the text-key path, `required`.
function describe(raw, root, ctx, where) {
  const node = resolve(raw, root);
  const kind = classify(node, root) ?? "unsupported";
  const path = where.segments.join(".");
  const field = path ? `${ctx.prefix}.field.${path}` : null;
  const state = path && ctx.secretFields.has(path) ? ctx.secretFields.get(path) : undefined;
  const result = {
    kind,
    name: where.name,
    path,
    labelKey: field && `${field}.label`,
    helpKey: field && `${field}.help`,
    default: node.default,
    hasDefault: own(node, "default"),
    required: where.required,
    secret: kind === "secret" || state !== undefined,
    secretState: state ?? null,
  };
  for (const key of BOUNDS[kind] ?? []) result[key] = node[key];
  const inner = (schema, extra = {}) =>
    describe(schema, root, ctx, { name: null, segments: where.segments, required: true, ...extra });
  const child = (name, schema, required, segments = where.segments) =>
    describe(schema, root, ctx, { name, segments: [...segments, name], required });
  switch (kind) {
    case "enum": {
      const values = constantValues(node);
      result.values = values;
      result.options = values.map((value) => ({
        value,
        labelKey: `${field}.value.${value}`,
      }));
      break;
    }
    case "string_list":
    case "number_list":
    case "object_list":
      result.item = inner(resolve(node.items, root));
      break;
    case "object": {
      const required = new Set(node.required ?? []);
      result.children = Object.entries(node.properties).map(([name, schema]) =>
        child(name, schema, required.has(name)),
      );
      break;
    }
    case "optional": {
      const [other] = node.anyOf.filter((option) => !isNull(option));
      result.inner = inner(other);
      break;
    }
    case "fixed_key_map":
      result.keys = constantValues(resolve(node.propertyNames, root));
      result.item = inner(node.additionalProperties);
      break;
    case "constant_or": {
      const options = node.anyOf.map((option) => resolve(option, root));
      const constant = options.find((option) => constantValues(option) !== null);
      result.constants = constantValues(constant);
      result.inner = inner(options.find((option) => option !== constant));
      break;
    }
    case "tagged_union_list": {
      const union = resolve(node.items, root);
      result.tags = [...union[TAGS_KEY]];
      result.variants = {};
      for (const variant of union.oneOf) {
        const tag = variant[TAG_KEY] ?? resolve(variant, root)[TAG_KEY];
        const described = inner(variant, { segments: [...where.segments, tag] });
        // A variant must be an object (`shapes.py` reports any other as unsupported).
        const kindOf = described.kind === "object" ? { tag } : { kind: "unsupported" };
        result.variants[tag] = { ...described, ...kindOf };
      }
      break;
    }
    default:
  }
  return result;
}

// `secretFields`: the section's `secret_fields` from the config read (`{path: "set" | "unset"}`)
// or just a list of their dotted paths. `keyPrefix`: the module id, or `core`.
export function describeSection(schema, { secretFields = {}, keyPrefix } = {}) {
  if (typeof keyPrefix !== "string" || keyPrefix === "") {
    throw new TypeError("describeSection needs a keyPrefix");
  }
  const states = Array.isArray(secretFields)
    ? new Map(secretFields.map((path) => [path, null]))
    : new Map(Object.entries(secretFields));
  const ctx = { prefix: keyPrefix, secretFields: states };
  const root = describe(schema, schema, ctx, { name: null, segments: [], required: true });
  // As in `unsupported_paths`: a section's schema must itself be an object.
  return root.kind === "object" ? root : { ...root, kind: "unsupported" };
}
