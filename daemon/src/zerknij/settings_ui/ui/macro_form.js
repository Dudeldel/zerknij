// One macro's form on the "Makra" page: its id (fixed), label, icon, colour and steps.
//
// A step's fields come from its variant of the steps' tagged union (`describeSection`), through
// the generic fields; the two fields of no generic shape get their own controls: `launch.env` as
// name and value rows, and the `action` step's `params` as the form of the chosen action's
// `params_schema` (the schema's `actions`). Every edit goes through `ctx.set`/`ctx.unset` of the
// page (paths below the `macros` section), so the errors of a field are found under its path.
//
// The icons are the generated SVGs in `icons/`, fetched once and drawn as the panel's own `<svg>`
// with the macro's colour as its fill (`lib/macro_look.js`).
import { useEffect, useMemo, useState } from "preact/hooks";
import { errorText, joinPath } from "../lib/errors.js";
import { describeSection } from "../lib/form_model.js";
import {
  addStep,
  deleteStep,
  envProblems,
  envRows,
  envValue,
  moveStep,
  stepKind,
  updateMacroAt,
} from "../lib/macro_ops.js";
import { DEFAULT_ICON, macroHex, parseIconSvg } from "../lib/macro_look.js";
import { Field, fieldId } from "./fields.js";
import { html } from "./html.js";

const own = (object, key) => Object.prototype.hasOwnProperty.call(object ?? {}, key);
const isPlain = (value) => typeof value === "object" && value !== null && !Array.isArray(value);
const SHARED = new Set(["continue_on_error", "timeout_s"]);
export const DEFAULT_VIEW_BOX = "0 -960 960 960";

// --- icons ---------------------------------------------------------------------------------------

// `loadIcon(name)`: a promise of the icon's `{viewBox, d}` (null when it cannot be read), fetched
// once per name; `useIcon(name)` the same for a component. The layout editor uses them too.

const loading = new Map();
const loaded = new Map();

export function loadIcon(name) {
  if (!loading.has(name)) {
    const parsed = fetch(`./icons/${encodeURIComponent(name)}.svg`)
      .then((answer) => (answer.ok ? answer.text() : ""))
      .then(parseIconSvg)
      .catch(() => null)
      .then((shape) => {
        loaded.set(name, shape);
        return shape;
      });
    loading.set(name, parsed);
  }
  return loading.get(name);
}

export function useIcon(name) {
  const [shape, setShape] = useState(() => loaded.get(name) ?? null);
  useEffect(() => {
    if (loaded.has(name)) {
      setShape(loaded.get(name));
      return undefined;
    }
    let live = true;
    loadIcon(name).then((found) => live && setShape(found));
    return () => {
      live = false;
    };
  }, [name]);
  return shape;
}

// A macro's icon in its colour, as on the display (a name outside `icons` is the default icon,
// and only names from that list are fetched).
export function MacroIcon({ icon, color, icons }) {
  const shape = useIcon(icons.includes(icon) ? icon : DEFAULT_ICON);
  return html`<svg
    class="macro-icon"
    viewBox=${shape?.viewBox ?? DEFAULT_VIEW_BOX}
    fill=${macroHex(color)}
    aria-hidden="true"
    focusable="false"
  >
    ${shape ? html`<path d=${shape.d} />` : null}
  </svg>`;
}

// --- shared pieces -------------------------------------------------------------------------------

const errorsAt = (ctx, at) => ctx.errors[joinPath(at)] ?? [];

export function ErrorList({ errors, t, id }) {
  if (errors.length === 0) return null;
  return html`<ul class="errors" id=${id}>
    ${errors.map((error) => html`<li>${errorText(t.texts, error)}</li>`)}
  </ul>`;
}

function Group({ legend, help, errors, t, id, className = "group", children }) {
  const invalid = errors.length > 0;
  return html`<fieldset
    class=${invalid ? `${className} invalid` : className}
    aria-describedby=${[help ? `${id}-help` : null, invalid ? `${id}-errors` : null]
      .filter(Boolean)
      .join(" ")}
  >
    <legend>${legend}</legend>
    ${help ? html`<p class="help" id=${`${id}-help`}>${help}</p>` : null}
    <${ErrorList} errors=${errors} t=${t} id=${`${id}-errors`} />
    ${children}
  </fieldset>`;
}

// --- launch.env ----------------------------------------------------------------------------------

// Rows with a repeated name or a value without a name are marked here, and the draft keeps every
// row (`envValue`: as pairs, which the daemon refuses), so no row is lost on a save.
function EnvEditor({ node, value, at, ctx }) {
  const { t } = ctx;
  const id = fieldId(ctx, at);
  const [rows, setRows] = useState(() => envRows(value));
  const outside = JSON.stringify(value ?? null);
  // A change from outside (a reload, a step moved) replaces the rows.
  useEffect(() => {
    if (JSON.stringify(envValue(rows) ?? null) !== outside) setRows(envRows(value));
  }, [outside]);
  const update = (next) => {
    setRows(next);
    const kept = envValue(next);
    if (kept === undefined) ctx.unset(at);
    else ctx.set(at, kept);
  };
  const change = (index, key, text) =>
    update(rows.map((row, at2) => (at2 === index ? { ...row, [key]: text } : row)));
  const problems = envProblems(rows);
  // The daemon's "expected a map" says nothing more than the rows' own marks.
  const errors = errorsAt(ctx, at).filter(
    (error) => !(error.code === "dict_type" && problems.some(Boolean)),
  );
  return html`<${Group}
    legend=${t(node.labelKey)}
    help=${t(node.helpKey)}
    errors=${errors}
    t=${t}
    id=${id}
  >
    ${rows.map(
      (row, index) => html`<div
        class=${problems[index] ? "env-row invalid" : "env-row"}
        key=${index}
      >
        <input
          type="text"
          aria-label=${t("panel.macros.env_name")}
          aria-invalid=${problems[index] ? "true" : null}
          aria-describedby=${problems[index] ? `${id}-${index}-problem` : null}
          value=${row.name}
          spellcheck="false"
          onInput=${(event) => change(index, "name", event.currentTarget.value)}
        />
        <input
          type="text"
          aria-label=${t("panel.macros.env_value")}
          value=${row.text}
          spellcheck="false"
          onInput=${(event) => change(index, "text", event.currentTarget.value)}
        />
        <button type="button" onClick=${() => update(rows.filter((_, i) => i !== index))}>
          ${t("panel.list_remove")}
        </button>
        ${problems[index]
          ? html`<p class="errors" id=${`${id}-${index}-problem`}>
              ${t(`panel.macros.env_${problems[index]}`)}
            </p>`
          : null}
      </div>`,
    )}
    <button type="button" onClick=${() => setRows([...rows, { name: "", text: "" }])}>
      ${t("panel.list_add")}
    </button>
  <//>`;
}

// --- the action step -----------------------------------------------------------------------------

// The chosen action; a new name drops the parameters of the old one.
function ActionName({ node, value, fields, at, ctx, actions }) {
  const { t } = ctx;
  const id = fieldId(ctx, at);
  const names = actions.map((action) => action.name);
  const options = typeof value === "string" && value !== "" && !names.includes(value)
    ? [value, ...names]
    : names;
  const errors = errorsAt(ctx, at);
  const onChange = (event) => {
    const chosen = event.currentTarget.value;
    const { params, name, ...rest } = isPlain(fields) ? fields : {};
    ctx.set(at.slice(0, -1), chosen === "" ? rest : { ...rest, name: chosen });
  };
  return html`<div class=${errors.length > 0 ? "field invalid" : "field"}>
    <label for=${id}>${t(node.labelKey)}</label>
    <select
      id=${id}
      aria-describedby=${`${id}-help${errors.length > 0 ? ` ${id}-errors` : ""}`}
      aria-invalid=${errors.length > 0 ? "true" : null}
      onChange=${onChange}
    >
      ${value ? null : html`<option value="" selected=${true}></option>`}
      ${options.map(
        (name) => html`<option value=${name} selected=${name === value}>${name}</option>`,
      )}
    </select>
    <p class="help" id=${`${id}-help`}>${t(node.helpKey)}</p>
    <${ErrorList} errors=${errors} t=${t} id=${`${id}-errors`} />
  </div>`;
}

// Action parameters have no catalog texts: a field is labelled with its name.
function paramsTranslator(t, prefix) {
  const field = `${prefix}.field.`;
  const pt = (code, params) => {
    if (own(t.texts, code) || !code.startsWith(field)) return t(code, params);
    if (code.endsWith(".label")) return code.slice(field.length, -".label".length);
    return code.endsWith(".help") ? "" : t(code, params);
  };
  pt.or = t.or;
  pt.texts = t.texts;
  return pt;
}

function describeParams(action) {
  if (!action) return null;
  try {
    const prefix = `action.${action.name}`;
    return { prefix, node: describeSection(action.params_schema, { keyPrefix: prefix }) };
  } catch {
    return null;
  }
}

function ActionParams({ node, value, at, ctx, actions, name }) {
  const action = actions.find((a) => a.name === name);
  const described = useMemo(() => describeParams(action), [action]);
  const { t } = ctx;
  const id = fieldId(ctx, at);
  const errors = errorsAt(ctx, at);
  const known = described !== null && described.node.kind === "object";
  if (known && described.node.children.length === 0 && errors.length === 0) return null;
  if (!known && !(isPlain(value) && Object.keys(value).length > 0) && errors.length === 0) {
    return null;
  }
  const pctx = { ...ctx, t: paramsTranslator(t, described?.prefix ?? "action") };
  return html`<${Group}
    legend=${t(node.labelKey)}
    help=${t(node.helpKey)}
    errors=${errors}
    t=${t}
    id=${id}
  >
    ${known
      ? described.node.children.map(
          (child) => html`<${Field}
            key=${child.name}
            node=${child}
            value=${isPlain(value) ? value[child.name] : undefined}
            at=${[...at, child.name]}
            ctx=${pctx}
          />`,
        )
      : html`<pre class="raw">${JSON.stringify(value ?? null, null, 2)}</pre>`}
  <//>`;
}

// --- steps ---------------------------------------------------------------------------------------

function StepFields({ variant, kind, fields, at, ctx, actions }) {
  const children = [
    ...variant.children.filter((child) => !SHARED.has(child.name)),
    ...variant.children.filter((child) => SHARED.has(child.name)),
  ];
  return children.map((child) => {
    const value = isPlain(fields) ? fields[child.name] : undefined;
    const props = { key: child.name, node: child, value, at: [...at, child.name], ctx };
    if (kind === "launch" && child.name === "env") return html`<${EnvEditor} ...${props} />`;
    if (kind === "action" && child.name === "name") {
      return html`<${ActionName} ...${props} fields=${fields} actions=${actions} />`;
    }
    if (kind === "action" && child.name === "params") {
      return html`<${ActionParams} ...${props} actions=${actions} name=${fields?.name} />`;
    }
    return html`<${Field} ...${props} />`;
  });
}

function Step({ step, index, count, at, variants, ctx, actions, onMove, onDelete }) {
  const { t } = ctx;
  const kind = stepKind(step);
  const variant = kind !== null && own(variants, kind) && variants[kind].kind === "object"
    ? variants[kind]
    : null;
  const stepAt = [...at, index];
  const id = fieldId(ctx, stepAt);
  const errors = [...errorsAt(ctx, stepAt), ...(kind ? errorsAt(ctx, [...stepAt, kind]) : [])];
  const below = Object.keys(ctx.errors).some((key) => key.startsWith(`${joinPath(stepAt)}.`));
  const legend = `${index + 1}. ${variant ? t(variant.labelKey) : (kind ?? "?")}`;
  return html`<${Group}
    legend=${legend}
    help=${variant ? t(variant.helpKey) : null}
    errors=${errors}
    t=${t}
    id=${id}
    className=${below ? "group row step invalid" : "group row step"}
  >
    ${variant
      ? html`<${StepFields}
          variant=${variant}
          kind=${kind}
          fields=${step[kind]}
          at=${[...stepAt, kind]}
          ctx=${ctx}
          actions=${actions}
        />`
      : html`<pre class="raw">${JSON.stringify(step ?? null, null, 2)}</pre>`}
    <div class="row-actions" id=${`${id}-actions`}>
      <button
        type="button"
        data-action="up"
        disabled=${index === 0}
        onClick=${() => onMove(index, -1)}
      >
        ${t("panel.macros.up")}
      </button>
      <button
        type="button"
        data-action="down"
        disabled=${index === count - 1}
        onClick=${() => onMove(index, 1)}
      >
        ${t("panel.macros.down")}
      </button>
      <button type="button" data-action="delete" onClick=${() => onDelete(index)}>
        ${t("panel.list_remove")}
      </button>
    </div>
  <//>`;
}

function AddStep({ kinds, t, id, onAdd }) {
  const [kind, setKind] = useState(kinds[0]);
  return html`<div class="add-step">
    <label for=${id} class="visually-hidden">${t("panel.macros.add_step")}</label>
    <select id=${id} onChange=${(event) => setKind(event.currentTarget.value)}>
      ${kinds.map(
        (option) => html`<option value=${option} selected=${option === kind}>
          ${t(`macros.field.items.steps.${option}.label`)}
        </option>`,
      )}
    </select>
    <button type="button" onClick=${() => onAdd(kind)}>${t("panel.macros.add_step")}</button>
  </div>`;
}

// --- look ----------------------------------------------------------------------------------------

function IconChoice({ macro, index, look, t, ctx, onPick }) {
  const at = ["items", index, "icon"];
  return html`<${Group}
    legend=${t("panel.macros.icon")}
    help=${t("macros.field.items.icon.help")}
    errors=${errorsAt(ctx, at)}
    t=${t}
    id=${fieldId(ctx, at)}
  >
    <div class="icon-grid">
      ${look.icons.map(
        (name) => html`<label class="icon-choice" key=${name} title=${name}>
          <input
            type="radio"
            class="visually-hidden"
            name=${`macro-icon-${index}`}
            value=${name}
            checked=${macro.icon === name}
            onChange=${() => onPick(name)}
          />
          <${MacroIcon} icon=${name} color=${macro.color} icons=${look.icons} />
          <span class="visually-hidden">${name}</span>
        </label>`,
      )}
    </div>
  <//>`;
}

function ColorChoice({ macro, index, look, t, ctx, onPick }) {
  const at = ["items", index, "color"];
  return html`<${Group}
    legend=${t("panel.macros.color")}
    help=${t("macros.field.items.color.help")}
    errors=${errorsAt(ctx, at)}
    t=${t}
    id=${fieldId(ctx, at)}
  >
    <div class="swatches">
      ${look.colors.map((color) => {
        const name = t.or(`macros.field.items.color.value.${color}`, color);
        return html`<label class="swatch" key=${color} title=${name}>
          <input
            type="radio"
            class="visually-hidden"
            name=${`macro-color-${index}`}
            value=${color}
            checked=${macro.color === color}
            onChange=${() => onPick(color)}
          />
          <svg viewBox="0 0 20 20" aria-hidden="true" focusable="false">
            <circle cx="10" cy="10" r="9" fill=${macroHex(color)} />
          </svg>
          <span class="visually-hidden">${name}</span>
        </label>`;
      })}
    </div>
  <//>`;
}

// --- the form ------------------------------------------------------------------------------------

// `item`: the described macro (the `items` list's item node); `edit(change)`: changes the section.
export function MacroForm({ macro, index, item, look, actions, ctx, edit }) {
  const { t } = ctx;
  const at = ["items", index];
  const child = (name) => item.children.find((c) => c.name === name);
  const stepsNode = child("steps");
  const steps = Array.isArray(macro.steps) ? macro.steps : [];
  const idAt = [...at, "id"];
  const idField = fieldId(ctx, idAt);
  const idErrors = errorsAt(ctx, idAt);
  // Edits of the macro at `index` (rows work by index: a file may repeat an id or leave it out).
  const atIndex = (section) => (Array.isArray(section.items) ? section.items[index] : undefined);
  const changeMacro = (change) =>
    edit((section) => {
      const current = atIndex(section);
      if (!isPlain(current)) return section;
      return updateMacroAt(section, index, { steps: change(current).steps });
    });
  const setLook = (changes) =>
    edit((section) =>
      isPlain(atIndex(section)) ? updateMacroAt(section, index, changes) : section,
    );
  // The buttons of the step at `stepIndex`, once the page shows the new order.
  const stepButton = (stepIndex, actions) => {
    const row = document.getElementById(`${fieldId(ctx, [...at, "steps", stepIndex])}-actions`);
    const buttons = actions.map((action) => row?.querySelector(`[data-action="${action}"]`));
    return buttons.find((button) => button && !button.disabled) ?? null;
  };
  const addStepId = `${fieldId(ctx, at)}-add-step`;
  const onMoveStep = (from, delta) => {
    changeMacro((m) => moveStep(m, from, delta));
    ctx.clearErrors();
    ctx.focusAfter(() => stepButton(from + delta, delta < 0 ? ["up", "down"] : ["down", "up"]));
  };
  const onDeleteStep = (from) => {
    changeMacro((m) => deleteStep(m, from));
    ctx.clearErrors();
    const neighbour = Math.min(from, steps.length - 2);
    ctx.focusAfter(() =>
      neighbour >= 0 ? stepButton(neighbour, ["delete"]) : document.getElementById(addStepId),
    );
  };
  return html`<div class="macro-form">
    <div class=${idErrors.length > 0 ? "field invalid" : "field"}>
      <label for=${idField}>${t("macros.field.items.id.label")}</label>
      <input
        type="text"
        id=${idField}
        value=${macro.id ?? ""}
        readonly=${true}
        aria-describedby=${`${idField}-help`}
      />
      <p class="help" id=${`${idField}-help`}>${t("panel.macros.id_fixed")}</p>
      <${ErrorList} errors=${idErrors} t=${t} id=${`${idField}-errors`} />
    </div>
    <${Field} node=${child("label")} value=${macro.label} at=${[...at, "label"]} ctx=${ctx} />
    <${IconChoice}
      macro=${macro}
      index=${index}
      look=${look}
      t=${t}
      ctx=${ctx}
      onPick=${(icon) => setLook({ icon })}
    />
    <${ColorChoice}
      macro=${macro}
      index=${index}
      look=${look}
      t=${t}
      ctx=${ctx}
      onPick=${(color) => setLook({ color })}
    />
    <${Group}
      legend=${t(stepsNode.labelKey)}
      help=${t(stepsNode.helpKey)}
      errors=${errorsAt(ctx, [...at, "steps"])}
      t=${t}
      id=${fieldId(ctx, [...at, "steps"])}
    >
      ${steps.map(
        (step, stepIndex) => html`<${Step}
          key=${stepIndex}
          step=${step}
          index=${stepIndex}
          count=${steps.length}
          at=${[...at, "steps"]}
          variants=${stepsNode.variants}
          ctx=${ctx}
          actions=${actions}
          onMove=${onMoveStep}
          onDelete=${onDeleteStep}
        />`,
      )}
      <${AddStep}
        kinds=${look.step_kinds}
        t=${t}
        id=${addStepId}
        onAdd=${(kind) => changeMacro((m) => addStep(m, kind))}
      />
    <//>
  </div>`;
}
