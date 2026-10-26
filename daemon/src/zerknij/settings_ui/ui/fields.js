// The controls of a form, one per node kind of `describeSection` (`lib/form_model.js`).
//
// Every field gets `node` (its description), `value` (its value in the draft, undefined when the
// file does not set it), `at` (its path in the draft below the form's root, list indexes
// included) and `ctx`:
//
// - `t`: the text helper (`ui/html.js`);
// - `errors`: the form's errors by field key (`mapErrors(...).byField`);
// - `idPrefix`: makes element ids unique on the page;
// - `set(at, value)`, `unset(at)`: draft edits below the form's root;
// - `readonly`: the field paths shown but not editable (`api.listen`, `api.allow_lan`).
//
// An emptied input drops the key, so the model's default applies again; defaults show as
// placeholders. Lists of scalars are text areas with one item per line.
import { useEffect, useState } from "preact/hooks";
import { getAt, listInsert, listMove, listRemove } from "../lib/draft.js";
import { errorText, joinPath } from "../lib/errors.js";
import { linesToList, withoutKey } from "../lib/field_values.js";
import { html } from "./html.js";

const isPlain = (value) => typeof value === "object" && value !== null && !Array.isArray(value);

export const fieldId = (ctx, at) => `f-${ctx.idPrefix}-${at.map(String).join("-")}`;

const display = (value) => (value === undefined || value === null ? "" : String(value));
const placeholder = (node) =>
  node.hasDefault && node.default !== null && typeof node.default !== "object"
    ? String(node.default)
    : undefined;
// The field key without `.label`, the base of its optional value texts.
const fieldKey = (node) => node.labelKey.slice(0, -".label".length);
const valueLabel = (ctx, node, value) =>
  ctx.t.or(`${fieldKey(node)}.value.${value}`, String(value));

// A field's errors: the form's, then `local` ones (`{code, params}`, found in the browser).
function Errors({ ctx, at, id, local = [] }) {
  const errors = [...(ctx.errors[joinPath(at)] ?? []), ...local];
  if (errors.length === 0) return null;
  return html`<ul class="errors" id=${id}>
    ${errors.map((error) => html`<li>${errorText(ctx.t.texts, error)}</li>`)}
  </ul>`;
}

function invalid(ctx, at, local = []) {
  return local.length > 0 || (ctx.errors[joinPath(at)] ?? []).length > 0;
}

const isReadonly = (ctx, node) => ctx.readonly.has(node.path);

// The classes of a fieldset: `group`, the extra ones, `invalid` when it has errors.
function groupClass(ctx, at, ...extra) {
  return ["group", ...extra, invalid(ctx, at) ? "invalid" : null].filter(Boolean).join(" ");
}

// Ids of the help, read-only note and error elements a control points to.
function described(ctx, at, id, node = null, local = []) {
  return [
    `${id}-help`,
    node !== null && isReadonly(ctx, node) ? `${id}-note` : null,
    invalid(ctx, at, local) ? `${id}-errors` : null,
  ]
    .filter(Boolean)
    .join(" ");
}

function Help({ ctx, node, id, extra }) {
  return html`<p class="help" id=${`${id}-help`}>
    ${ctx.t(node.helpKey)}${extra ? html` <span class="hint">${extra}</span>` : null}
  </p>`;
}

function Readonly({ ctx, node, id }) {
  return isReadonly(ctx, node)
    ? html`<p class="note" id=${`${id}-note`}>${ctx.t("panel.readonly_listen")}</p>`
    : null;
}

// A labelled control: `control(id, describedBy)` renders the input itself. `bare`: the other
// shape of a constant-or field, under its choice: its own id and a hidden label naming the field
// and "other value", only the `hint` as help; the field's errors are shown by the choice.
function Row({ node, at, ctx, control, hint, bare = false, local = [] }) {
  if (bare) {
    const id = `${fieldId(ctx, at)}-other`;
    return html`<div class="field">
      <label for=${id} class="visually-hidden">
        ${ctx.t(node.labelKey)}: ${ctx.t("panel.value_other")}
      </label>
      ${control(id, hint ? `${id}-help` : null)}
      ${hint ? html`<p class="help" id=${`${id}-help`}>${hint}</p>` : null}
    </div>`;
  }
  const id = fieldId(ctx, at);
  const by = described(ctx, at, id, node, local);
  return html`<div class=${invalid(ctx, at, local) ? "field invalid" : "field"}>
    <label for=${id}>${ctx.t(node.labelKey)}</label>
    ${control(id, by)}
    <${Help} ctx=${ctx} node=${node} id=${id} extra=${hint} />
    <${Readonly} ctx=${ctx} node=${node} id=${id} />
    <${Errors} ctx=${ctx} at=${at} id=${`${id}-errors`} local=${local} />
  </div>`;
}

function TextField({ node, value, at, ctx, bare }) {
  const onInput = (event) => {
    const text = event.currentTarget.value;
    if (text === "") ctx.unset(at);
    else ctx.set(at, text);
  };
  return html`<${Row}
    node=${node}
    at=${at}
    ctx=${ctx}
    bare=${bare}
    control=${(id, by) => html`<input
      type="text"
      id=${id}
      value=${display(value)}
      placeholder=${placeholder(node)}
      readonly=${isReadonly(ctx, node)}
      aria-describedby=${by}
      aria-invalid=${invalid(ctx, at) ? "true" : null}
      spellcheck="false"
      onInput=${onInput}
    />`}
  />`;
}

// A number input. Text the browser cannot read as a number (`validity.badInput`, where `value` is
// "") leaves the draft as it is and shows a parse error here, instead of dropping the key; while it
// does, the input is not controlled, so the typed text stays. The next readable input (or a value
// changed from outside) clears the error.
function NumberField({ node, value, at, ctx, bare }) {
  const [bad, setBad] = useState(false);
  useEffect(() => setBad(false), [value]);
  const local = bad
    ? [{ code: node.kind === "integer" ? "int_parsing" : "float_parsing", params: {} }]
    : [];
  const onInput = (event) => {
    const input = event.currentTarget;
    if (input.validity?.badInput) {
      setBad(true);
      return;
    }
    setBad(false);
    const text = input.value;
    if (text === "") {
      ctx.unset(at);
      return;
    }
    const number = Number(text);
    ctx.set(at, Number.isFinite(number) ? number : text);
  };
  return html`<${Row}
    node=${node}
    at=${at}
    ctx=${ctx}
    bare=${bare}
    local=${local}
    control=${(id, by) => html`<input
      type="number"
      id=${id}
      step=${node.kind === "integer" ? "1" : "any"}
      min=${node.minimum}
      max=${node.maximum}
      value=${bad ? undefined : typeof value === "number" ? String(value) : display(value)}
      placeholder=${placeholder(node)}
      readonly=${isReadonly(ctx, node)}
      aria-describedby=${by}
      aria-invalid=${invalid(ctx, at, local) ? "true" : null}
      onInput=${onInput}
    />`}
  />`;
}

// A checkbox shown as a switch. A read-only one (`api.allow_lan`; a checkbox has no `readonly`) stays focusable and
// says `aria-readonly`, and a click does not change it.
function BooleanField({ node, value, at, ctx }) {
  const id = fieldId(ctx, at);
  const checked = value === undefined ? node.default === true : value === true;
  const readonly = isReadonly(ctx, node);
  return html`<div class=${invalid(ctx, at) ? "field check invalid" : "field check"}>
    <input
      type="checkbox"
      role="switch"
      id=${id}
      checked=${checked}
      aria-readonly=${readonly ? "true" : null}
      aria-describedby=${described(ctx, at, id, node)}
      onClick=${readonly ? (event) => event.preventDefault() : null}
      onChange=${readonly ? null : (event) => ctx.set(at, event.currentTarget.checked)}
    />
    <label for=${id}>${ctx.t(node.labelKey)}</label>
    <${Help} ctx=${ctx} node=${node} id=${id} />
    <${Readonly} ctx=${ctx} node=${node} id=${id} />
    <${Errors} ctx=${ctx} at=${at} id=${`${id}-errors`} />
  </div>`;
}

function EnumField({ node, value, at, ctx, bare }) {
  const current = value === undefined ? node.default : value;
  const index = node.values.indexOf(current);
  const blank = node.default === undefined || node.default === null || index < 0;
  const onChange = (event) => {
    const chosen = event.currentTarget.value;
    if (chosen === "") ctx.unset(at);
    else ctx.set(at, node.values[Number(chosen)]);
  };
  return html`<${Row}
    node=${node}
    at=${at}
    ctx=${ctx}
    bare=${bare}
    control=${(id, by) => html`<select
      id=${id}
      aria-describedby=${by}
      aria-invalid=${invalid(ctx, at) ? "true" : null}
      onChange=${onChange}
    >
      ${blank ? html`<option value="" selected=${index < 0}></option>` : null}
      ${node.values.map(
        (option, i) =>
          html`<option value=${String(i)} selected=${i === index}>
            ${valueLabel(ctx, node, option)}
          </option>`,
      )}
    </select>`}
  />`;
}

// A list of strings or numbers as a text area, one item per line; the text is kept as typed
// (empty lines too) and the draft gets the trimmed, non-blank lines.
function ListText({ node, value, at, ctx, bare }) {
  const numbers = node.kind === "number_list";
  const items = Array.isArray(value) ? value : [];
  const joined = items.map(display).join("\n");
  const [text, setText] = useState(joined);
  // A change from outside (a reload, another control) replaces the text.
  useEffect(() => {
    if (JSON.stringify(linesToList(text, { numbers })) !== JSON.stringify(items)) setText(joined);
  }, [joined]);
  const onInput = (event) => {
    const source = event.currentTarget.value;
    setText(source);
    const list = linesToList(source, { numbers });
    if (list.length === 0 && node.hasDefault) ctx.unset(at);
    else ctx.set(at, list);
  };
  const fallback = Array.isArray(node.default) ? node.default.map(display).join("\n") : undefined;
  return html`<${Row}
    node=${node}
    at=${at}
    ctx=${ctx}
    bare=${bare}
    hint=${ctx.t("panel.list_lines")}
    control=${(id, by) => html`<textarea
      id=${id}
      rows=${Math.max(3, Math.min(12, text.split("\n").length + 1))}
      placeholder=${fallback}
      aria-describedby=${by}
      aria-invalid=${invalid(ctx, at) ? "true" : null}
      spellcheck="false"
      onInput=${onInput}
      value=${text}
    ></textarea>`}
  />`;
}

// A list of enum strings as one checkbox per value (in the model's order).
function ChoiceList({ node, value, at, ctx }) {
  const id = fieldId(ctx, at);
  const chosen = Array.isArray(value) ? value : Array.isArray(node.default) ? node.default : [];
  const toggle = (option, on) =>
    ctx.set(
      at,
      node.item.values.filter((v) => (v === option ? on : chosen.includes(v))),
    );
  return html`<fieldset
    class=${groupClass(ctx, at)}
    aria-describedby=${described(ctx, at, id)}
  >
    <legend>${ctx.t(node.labelKey)}</legend>
    <${Help} ctx=${ctx} node=${node} id=${id} />
    <div class="choices">
      ${node.item.values.map(
        (option) => html`<label class="choice">
          <input
            type="checkbox"
            checked=${chosen.includes(option)}
            onChange=${(event) => toggle(option, event.currentTarget.checked)}
          />
          ${valueLabel(ctx, node, option)}
        </label>`,
      )}
    </div>
    <${Errors} ctx=${ctx} at=${at} id=${`${id}-errors`} />
  </fieldset>`;
}

function Children({ node, value, at, ctx }) {
  return node.children.map(
    (child) =>
      html`<${Field}
        key=${child.name}
        node=${child}
        value=${isPlain(value) ? value[child.name] : undefined}
        at=${[...at, child.name]}
        ctx=${ctx}
      />`,
  );
}

function Group({ node, value, at, ctx, legend }) {
  const id = fieldId(ctx, at);
  return html`<fieldset
    class=${groupClass(ctx, at)}
    aria-describedby=${described(ctx, at, id)}
  >
    <legend>${legend ?? ctx.t(node.labelKey)}</legend>
    <${Help} ctx=${ctx} node=${node} id=${id} />
    <${Errors} ctx=${ctx} at=${at} id=${`${id}-errors`} />
    <${Children} node=${node} value=${value} at=${at} ctx=${ctx} />
  </fieldset>`;
}

// An optional object (`X | None`): a checkbox in the legend says whether it is in the file.
function OptionalGroup({ node, value, at, ctx }) {
  const id = fieldId(ctx, at);
  const present = isPlain(value);
  const onChange = (event) => {
    if (event.currentTarget.checked) ctx.set(at, {});
    else if (node.hasDefault) ctx.unset(at);
    else ctx.set(at, null);
  };
  return html`<fieldset
    class=${groupClass(ctx, at)}
    aria-describedby=${described(ctx, at, id)}
  >
    <legend>
      <label class="choice">
        <input type="checkbox" id=${id} checked=${present} onChange=${onChange} />
        ${ctx.t(node.labelKey)}
      </label>
    </legend>
    <${Help} ctx=${ctx} node=${node} id=${id} />
    <${Errors} ctx=${ctx} at=${at} id=${`${id}-errors`} />
    ${present ? html`<${Children} node=${node.inner} value=${value} at=${at} ctx=${ctx} />` : null}
  </fieldset>`;
}

// `dict[Literal[...], Model]`: one optional group per fixed key.
function KeyMap({ node, value, at, ctx }) {
  const id = fieldId(ctx, at);
  const entries = isPlain(value) ? value : {};
  return html`<fieldset
    class=${groupClass(ctx, at)}
    aria-describedby=${described(ctx, at, id)}
  >
    <legend>${ctx.t(node.labelKey)}</legend>
    <${Help} ctx=${ctx} node=${node} id=${id} />
    <${Errors} ctx=${ctx} at=${at} id=${`${id}-errors`} />
    ${node.keys.map((key) => {
      const keyAt = [...at, key];
      const keyId = fieldId(ctx, keyAt);
      const present = isPlain(entries[key]);
      const onChange = (event) => {
        if (event.currentTarget.checked) {
          ctx.set(keyAt, {});
          return;
        }
        // The last key off empties the map: as with a list, the key then goes (default) or
        // stays an empty map (no default, for validation to name).
        const rest = withoutKey(entries, key);
        if (rest === undefined && node.hasDefault) ctx.unset(at);
        else ctx.set(at, rest ?? {});
      };
      return html`<fieldset key=${key} class=${groupClass(ctx, keyAt, present ? null : "absent")}>
        <legend>
          <label class="choice">
            <input type="checkbox" id=${keyId} checked=${present} onChange=${onChange} />
            ${valueLabel(ctx, node, key)}
          </label>
        </legend>
        <${Errors} ctx=${ctx} at=${keyAt} id=${`${keyId}-errors`} />
        ${present
          ? html`<${Children} node=${node.item} value=${entries[key]} at=${keyAt} ctx=${ctx} />`
          : null}
      </fieldset>`;
    })}
  </fieldset>`;
}

const OTHER = "other";

// `Literal[...] | X`: a choice of the constants or "other", which shows the other shape. With no
// value and no default (a new list row) nothing is chosen yet: an empty choice.
function ConstantOr({ node, value, at, ctx }) {
  const current = value === undefined ? node.default : value;
  const constant = node.constants.indexOf(current);
  const unset = current === undefined;
  const inner = node.inner;
  const onChange = (event) => {
    const chosen = event.currentTarget.value;
    if (chosen === "") ctx.unset(at);
    else if (chosen !== OTHER) ctx.set(at, node.constants[Number(chosen)]);
    else if (inner.kind === "object") ctx.set(at, {});
    else if (inner.kind.endsWith("_list")) ctx.set(at, []);
    else ctx.unset(at);
  };
  let other = null;
  if (constant < 0 && !unset) {
    other =
      inner.kind === "object"
        ? html`<${Children} node=${inner} value=${current} at=${at} ctx=${ctx} />`
        : html`<${Field} node=${inner} value=${current} at=${at} ctx=${ctx} bare=${true} />`;
  }
  return html`<${Row}
      node=${node}
      at=${at}
      ctx=${ctx}
      control=${(id, by) => html`<select
        id=${id}
        aria-describedby=${by}
        aria-invalid=${invalid(ctx, at) ? "true" : null}
        onChange=${onChange}
      >
        ${unset ? html`<option value="" selected=${true}></option>` : null}
        ${node.constants.map(
          (option, i) =>
            html`<option value=${String(i)} selected=${i === constant}>
              ${valueLabel(ctx, node, option)}
            </option>`,
        )}
        <option value=${OTHER} selected=${constant < 0 && !unset}>
          ${ctx.t("panel.value_other")}
        </option>
      </select>`}
    />
    ${other ? html`<div class="nested">${other}</div>` : null}`;
}

// A list of objects: one group per row, with up, down and remove, and an add button.
function ObjectList({ node, value, at, ctx }) {
  const id = fieldId(ctx, at);
  const rows = Array.isArray(value) ? value : Array.isArray(node.default) ? node.default : [];
  const label = ctx.t(node.labelKey);
  const set = (next) => ctx.set(at, next);
  return html`<fieldset
    class=${groupClass(ctx, at)}
    aria-describedby=${described(ctx, at, id)}
  >
    <legend>${label}</legend>
    <${Help} ctx=${ctx} node=${node} id=${id} />
    <${Errors} ctx=${ctx} at=${at} id=${`${id}-errors`} />
    ${rows.map((row, index) => {
      const rowAt = [...at, index];
      return html`<fieldset key=${index} class=${groupClass(ctx, rowAt, "row")}>
        <legend>${index + 1}.</legend>
        <${Errors} ctx=${ctx} at=${rowAt} id=${`${fieldId(ctx, rowAt)}-errors`} />
        <${Children} node=${node.item} value=${row} at=${rowAt} ctx=${ctx} />
        <div class="row-actions">
          <button
            type="button"
            disabled=${index === 0}
            onClick=${() => set(listMove(rows, [], index, index - 1))}
          >
            ${ctx.t("panel.list_up")}
          </button>
          <button
            type="button"
            disabled=${index === rows.length - 1}
            onClick=${() => set(listMove(rows, [], index, index + 1))}
          >
            ${ctx.t("panel.list_down")}
          </button>
          <button type="button" onClick=${() => set(listRemove(rows, [], index))}>
            ${ctx.t("panel.list_remove")}
          </button>
        </div>
      </fieldset>`;
    })}
    <button type="button" onClick=${() => set(listInsert(rows, [], rows.length, {}))}>
      ${ctx.t("panel.list_add")}
    </button>
  </fieldset>`;
}

// A shape this form does not edit (the macro steps, which have their own editor): shown as it is.
function Raw({ node, value, at, ctx }) {
  const id = fieldId(ctx, at);
  const shown = value === undefined ? node.default : value;
  return html`<div class="field">
    <span class="label" id=${id}>${ctx.t(node.labelKey)}</span>
    <pre class="raw" aria-labelledby=${id}>${JSON.stringify(shown ?? null, null, 2)}</pre>
    <${Errors} ctx=${ctx} at=${at} id=${`${id}-errors`} />
  </div>`;
}

export function Field(props) {
  const { node } = props;
  switch (node.kind) {
    case "string":
    case "path":
      return html`<${TextField} ...${props} />`;
    case "integer":
    case "number":
      return html`<${NumberField} ...${props} />`;
    case "boolean":
      return html`<${BooleanField} ...${props} />`;
    case "enum":
      return html`<${EnumField} ...${props} />`;
    case "string_list":
      return node.item.kind === "enum"
        ? html`<${ChoiceList} ...${props} />`
        : html`<${ListText} ...${props} />`;
    case "number_list":
      return html`<${ListText} ...${props} />`;
    case "object":
      return html`<${Group} ...${props} />`;
    case "object_list":
      return html`<${ObjectList} ...${props} />`;
    case "fixed_key_map":
      return html`<${KeyMap} ...${props} />`;
    case "constant_or":
      return html`<${ConstantOr} ...${props} />`;
    case "optional": {
      if (node.inner.kind === "object") return html`<${OptionalGroup} ...${props} />`;
      // `X | None` of a scalar: the inner control, with the outer default (None: empty).
      const inner = { ...node.inner, hasDefault: node.hasDefault, default: node.default };
      return html`<${Field} ...${props} node=${inner} />`;
    }
    default:
      return html`<${Raw} ...${props} />`;
  }
}

// The root of a form: its fields, no group around them.
export function FormFields({ node, value, ctx }) {
  return html`<${Children} node=${node} value=${value} at=${[]} ctx=${ctx} />`;
}

// --- secrets ---------------------------------------------------------------------------------

const REMOVE = { op: "remove" };

// The secrets form edits through pending changes (`{dotted path: {op, value}}`), never through
// values: a secret is shown only as set or not set, an empty input leaves it unchanged and
// "Usuń" removes it. The model's other fields (an account's e-mail) are ordinary inputs over the
// file's values. `sctx` is `ctx` plus `values` (the section's non-secret values), `changes`,
// `change(path, change | null)` and optionally `removable`.
export function SecretFields({ node, at = [], sctx }) {
  if (node.kind === "object") {
    return node.children.map((child) => {
      const childAt = [...at, child.name];
      const inner = child.kind === "optional" ? child.inner : child;
      if (inner.kind === "object") {
        const id = fieldId(sctx, childAt);
        return html`<fieldset key=${child.name} class="group">
          <legend>${sctx.t(child.labelKey)}</legend>
          <${Help} ctx=${sctx} node=${child} id=${id} />
          <${Errors} ctx=${sctx} at=${childAt} id=${`${id}-errors`} />
          <${SecretFields} node=${inner} at=${childAt} sctx=${sctx} />
        </fieldset>`;
      }
      return inner.secret
        ? html`<${SecretField} key=${child.name} node=${inner} at=${childAt} sctx=${sctx} />`
        : html`<${SecretValueField} key=${child.name} node=${inner} at=${childAt} sctx=${sctx} />`;
    });
  }
  return null;
}

// One field of a secrets form on its own (a wizard's form step): a secret, or another field of the
// secrets model. `sctx.removable: false` leaves out "Usuń"; `extra` goes next to a secret's input
// (a wizard's link), or below another field.
export function SecretFieldAt({ node, at, sctx, extra = null }) {
  return node.secret
    ? html`<${SecretField} node=${node} at=${at} sctx=${sctx} extra=${extra} />`
    : html`<${SecretValueField} node=${node} at=${at} sctx=${sctx} />${extra}`;
}

// A secret: set or not set, a new value typed over it, "Usuń" to remove it on the save. A pending
// remove shows as "not set" with an undo; typing a value replaces the remove.
function SecretField({ node, at, sctx, extra = null }) {
  const path = joinPath(at);
  const change = sctx.changes[path];
  const removing = change?.op === "remove";
  let state = node.secretState;
  if (removing) state = "unset";
  else if (change?.op === "set") state = "set";
  const onInput = (event) => {
    const text = event.currentTarget.value;
    sctx.change(path, text === "" ? null : { op: "set", value: text });
  };
  const id = fieldId(sctx, at);
  const stateClass = ["secret-state", state === "set" ? "set" : null, removing ? "pending" : null];
  let action = null;
  if (removing) {
    action = html`<button type="button" onClick=${() => sctx.change(path, null)}>
      ${sctx.t("panel.secret_remove_undo")}
    </button>`;
  } else if (state === "set" && change?.op !== "set" && sctx.removable !== false) {
    action = html`<button type="button" onClick=${() => sctx.change(path, REMOVE)}>
      ${sctx.t("panel.secret_remove")}
    </button>`;
  }
  return html`<div class=${invalid(sctx, at) ? "field invalid" : "field"}>
    <label for=${id}>
      ${sctx.t(node.labelKey)}
      <span class=${stateClass.filter(Boolean).join(" ")}>
        ${sctx.t(state === "set" ? "panel.secret_set" : "panel.secret_unset")}
      </span>
    </label>
    <div class="secret-input">
      <input
        type="password"
        id=${id}
        autocomplete="new-password"
        value=${change?.op === "set" ? change.value : ""}
        placeholder=${removing ? undefined : sctx.t("panel.secret_keep")}
        aria-describedby=${described(sctx, at, id)}
        aria-invalid=${invalid(sctx, at) ? "true" : null}
        onInput=${onInput}
      />
      ${action} ${extra}
    </div>
    <${Help} ctx=${sctx} node=${node} id=${id} />
    <${Errors} ctx=${sctx} at=${at} id=${`${id}-errors`} />
  </div>`;
}

function SecretValueField({ node, at, sctx }) {
  const path = joinPath(at);
  const change = sctx.changes[path];
  const stored = getAt(sctx.values, at);
  let value = stored;
  if (change) value = change.op === "set" ? change.value : undefined;
  const ctx = {
    ...sctx,
    set: (_, text) => sctx.change(path, { op: "set", value: String(text) }),
    unset: () => sctx.change(path, stored === undefined || stored === null ? null : REMOVE),
  };
  return html`<${TextField} node=${node} value=${value} at=${at} ctx=${ctx} />`;
}
