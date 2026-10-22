// The "Makra" page (the macros module's editor): the macros as rows (icon, colour, label) with
// up, down, edit and delete (confirmed in the row), a new macro, the favourites on the display
// and the built-in standup macro's form (generic).
//
// The page edits the `macros` section of the draft; every edit leaves it in its saved shape
// (`serializeSection`), and the panel's save sends it. Validation errors are found under their
// paths below the section (`mapErrors`): a closed row lists its macro's errors, an open one shows
// them at its fields and steps.
import { useEffect, useMemo, useRef, useState } from "preact/hooks";
import { getAt, setAt, unsetAt } from "../lib/draft.js";
import { errorText, joinPath, mapErrors } from "../lib/errors.js";
import { describeSection } from "../lib/form_model.js";
import {
  addMacro,
  deleteMacroAt,
  MacroError,
  moveMacro,
  serializeSection,
  setFavorites,
} from "../lib/macro_ops.js";
import { Field, fieldId } from "./fields.js";
import { html } from "./html.js";
import { ErrorList, MacroForm, MacroIcon } from "./macro_form.js";
import { SectionErrors } from "./section_form.js";

const NO_PATHS = new Set();
const isPlain = (value) => typeof value === "object" && value !== null && !Array.isArray(value);
const asSection = (value) => (isPlain(value) ? value : {});

// The errors at `key` and below it, with their path below `key`.
function errorsUnder(byField, key) {
  return Object.entries(byField)
    .filter(([path]) => path === key || path.startsWith(`${key}.`))
    .flatMap(([path, errors]) =>
      errors.map((error) => ({ where: path.slice(key.length + 1), error })),
    );
}

function RowErrors({ errors, t }) {
  if (errors.length === 0) return null;
  return html`<ul class="errors">
    ${errors.map(({ where, error }) => {
      const text = errorText(t.texts, error);
      return html`<li>${where ? `${where}: ${text}` : text}</li>`;
    })}
  </ul>`;
}

const labelOf = (macro) => String(isPlain(macro) ? (macro.label ?? macro.id ?? "") : "");

function ConfirmDelete({ macro, t, onDelete, onCancel }) {
  const cancel = useRef(null);
  useEffect(() => cancel.current?.focus(), []);
  return html`<div class="confirm" role="group" aria-label=${t("panel.macros.delete")}>
    <p>${t("panel.macros.delete_confirm", { label: labelOf(macro) })}</p>
    <button type="button" class="danger" onClick=${onDelete}>${t("panel.macros.delete")}</button>
    <button type="button" ref=${cancel} onClick=${onCancel}>${t("panel.macros.cancel")}</button>
  </div>`;
}

function MacroRow(props) {
  const { macro, index, count, look, ctx, open, confirming } = props;
  const { onMove, onToggle, onAskDelete, onDelete, onCancel } = props;
  const { t } = ctx;
  const errors = errorsUnder(ctx.errors, joinPath(["items", index]));
  const plain = isPlain(macro);
  return html`<li class=${errors.length > 0 ? "macro-row invalid" : "macro-row"}>
    <div class="macro-head" data-row=${index}>
      <${MacroIcon} icon=${macro?.icon} color=${macro?.color} icons=${look.icons} />
      <span class="macro-label">${labelOf(macro)}</span>
      <code class="macro-id">${plain ? String(macro.id ?? "") : ""}</code>
      <div class="row-actions">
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
        <button
          type="button"
          data-action="edit"
          disabled=${!plain}
          aria-expanded=${open}
          onClick=${onToggle}
        >
          ${t("panel.macros.edit")}
        </button>
        <button type="button" data-action="delete" disabled=${confirming} onClick=${onAskDelete}>
          ${t("panel.macros.delete")}
        </button>
      </div>
    </div>
    ${confirming
      ? html`<${ConfirmDelete} macro=${macro} t=${t} onDelete=${onDelete} onCancel=${onCancel} />`
      : null}
    ${open ? null : html`<${RowErrors} errors=${errors} t=${t} />`}
    ${open && plain ? props.children : null}
  </li>`;
}

// A new macro: its id (fixed once it is added) and label.
function NewMacro({ section, look, t, onAdd, onCancel }) {
  const [id, setId] = useState("");
  const [label, setLabel] = useState("");
  const [error, setError] = useState(null);
  const first = useRef(null);
  useEffect(() => first.current?.focus(), []);
  const submit = (event) => {
    event.preventDefault();
    try {
      addMacro(section, { id, label }, look);
    } catch (exc) {
      if (!(exc instanceof MacroError)) throw exc;
      setError(exc);
      return;
    }
    onAdd({ id, label });
  };
  const errors = error ? [{ code: error.code, params: error.params }] : [];
  return html`<form class="group new-macro" novalidate onSubmit=${submit}>
    <div class="field">
      <label for="new-macro-id">${t("macros.field.items.id.label")}</label>
      <input
        type="text"
        id="new-macro-id"
        ref=${first}
        value=${id}
        spellcheck="false"
        aria-describedby="new-macro-id-help new-macro-errors"
        onInput=${(event) => setId(event.currentTarget.value)}
      />
      <p class="help" id="new-macro-id-help">
        ${t("macros.field.items.id.help")} ${t("panel.macros.id_fixed")}
      </p>
    </div>
    <div class="field">
      <label for="new-macro-label">${t("macros.field.items.label.label")}</label>
      <input
        type="text"
        id="new-macro-label"
        value=${label}
        onInput=${(event) => setLabel(event.currentTarget.value)}
      />
    </div>
    <${ErrorList} errors=${errors} t=${t} id="new-macro-errors" />
    <div class="row-actions">
      <button type="submit" class="primary">${t("panel.macros.add")}</button>
      <button type="button" onClick=${onCancel}>${t("panel.macros.cancel")}</button>
    </div>
  </form>`;
}

// The favourites (`board.favorites`): the chosen macros in order, and one more from the rest.
function Favorites({ section, look, ctx, edit }) {
  const { t } = ctx;
  const board = asSection(section.board);
  const favorites = Array.isArray(board.favorites) ? board.favorites : [];
  const items = (Array.isArray(section.items) ? section.items : []).filter(isPlain);
  // A repeated id is named by its first macro.
  const names = new Map(items.map((macro) => [macro.id, labelOf(macro)]).reverse());
  const nameOf = (id) => (names.has(id) && names.get(id) !== id ? `${names.get(id)} (${id})` : id);
  const candidates = [...items.map((macro) => macro.id), ...look.builtin_ids].filter(
    (id, at, all) => typeof id === "string" && !favorites.includes(id) && all.indexOf(id) === at,
  );
  const [choice, setChoice] = useState("");
  const picked = candidates.includes(choice) ? choice : candidates[0];
  const set = (ids) => edit((current) => setFavorites(current, ids, look));
  const move = (index, delta) => {
    const next = [...favorites];
    next.splice(index + delta, 0, ...next.splice(index, 1));
    set(next);
  };
  const at = ["board", "favorites"];
  const id = fieldId(ctx, at);
  const errors = [...(ctx.errors.board ?? []), ...(ctx.errors[joinPath(at)] ?? [])];
  return html`<fieldset class=${errors.length > 0 ? "group invalid" : "group"}>
    <legend>${t("panel.macros.favorites", { max: look.favorites_max })}</legend>
    <p class="help">${t("macros.field.board.favorites.help")}</p>
    <${ErrorList} errors=${errors} t=${t} id=${`${id}-errors`} />
    ${favorites.length > 0
      ? html`<ol class="favorites">
          ${favorites.map(
            (favorite, index) => html`<li key=${favorite}>
              <span>${nameOf(favorite)}</span>
              <div class="row-actions">
                <button type="button" disabled=${index === 0} onClick=${() => move(index, -1)}>
                  ${t("panel.macros.up")}
                </button>
                <button
                  type="button"
                  disabled=${index === favorites.length - 1}
                  onClick=${() => move(index, 1)}
                >
                  ${t("panel.macros.down")}
                </button>
                <button
                  type="button"
                  onClick=${() => set(favorites.filter((_, i) => i !== index))}
                >
                  ${t("panel.list_remove")}
                </button>
              </div>
            </li>`,
          )}
        </ol>`
      : null}
    ${favorites.length < look.favorites_max && candidates.length > 0
      ? html`<div class="add-step">
          <label for=${`${id}-add`} class="visually-hidden">
            ${t("panel.macros.favorites", { max: look.favorites_max })}
          </label>
          <select id=${`${id}-add`} onChange=${(event) => setChoice(event.currentTarget.value)}>
            ${candidates.map(
              (candidate) => html`<option value=${candidate} selected=${candidate === picked}>
                ${nameOf(candidate)}
              </option>`,
            )}
          </select>
          <button type="button" onClick=${() => set([...favorites, picked])}>
            ${t("panel.list_add")}
          </button>
        </div>`
      : null}
  </fieldset>`;
}

// The first enabled button of `actions` (`data-action`) in the row head at `index`.
function rowButton(list, index, actions) {
  const head = list?.querySelector(`.macro-head[data-row="${index}"]`);
  const buttons = actions.map((action) => head?.querySelector(`[data-action="${action}"]`));
  return buttons.find((button) => button && !button.disabled) ?? null;
}

export function MacrosPage({ schema, section, draft, errors, t, edit, clearErrors }) {
  const look = schema.macro_look;
  const actions = schema.actions ?? [];
  const node = useMemo(() => describeSection(section.schema, { keyPrefix: "macros" }), [section]);
  const child = (name) => node.children.find((c) => c.name === name);
  const value = serializeSection(getAt(draft, ["macros"]));
  const items = Array.isArray(value.items) ? value.items : [];
  const mapped = mapErrors(errors, { id: "macros", config: node, secrets: null });
  const [open, setOpen] = useState(null);
  const [confirming, setConfirming] = useState(null);
  const [adding, setAdding] = useState(false);
  // Rows are keyed by index (a file may repeat an id or leave one out), so after a move or a
  // delete the focus is put back by hand, once the page shows the new order.
  const list = useRef(null);
  const addButton = useRef(null);
  const pendingFocus = useRef(null);
  useEffect(() => {
    const find = pendingFocus.current;
    pendingFocus.current = null;
    find?.()?.focus();
  });
  const focusAfter = (find) => {
    pendingFocus.current = find;
  };

  // An edit of the section, from and to its saved shape.
  const editSection = (change) =>
    edit((config) => {
      const current = serializeSection(getAt(config, ["macros"]));
      return setAt(config, ["macros"], serializeSection(change(current)));
    });
  const ctx = {
    t,
    errors: mapped.byField,
    idPrefix: "macros",
    readonly: NO_PATHS,
    set: (at, next) => editSection((current) => setAt(current, at, next)),
    unset: (at) => editSection((current) => unsetAt(current, at)),
    clearErrors,
    focusAfter,
  };

  // A moved row keeps its open form and the focus on the button that moved it.
  const move = (from, delta) => {
    const to = from + delta;
    editSection((current) => moveMacro(current, from, delta));
    clearErrors();
    const follow = (at) => (at === from ? to : at === to ? from : at);
    setOpen(follow);
    setConfirming(follow);
    const order = delta < 0 ? ["up", "down"] : ["down", "up"];
    focusAfter(() => rowButton(list.current, to, order));
  };
  // After a delete the focus goes to the row now in its place (or the one before), else to
  // "Dodaj makro".
  const remove = (index) => {
    editSection((current) => deleteMacroAt(current, index));
    clearErrors();
    setConfirming(null);
    setOpen((at) => (at === index ? null : at !== null && at > index ? at - 1 : at));
    const neighbour = Math.min(index, items.length - 2);
    focusAfter(() =>
      neighbour >= 0 ? rowButton(list.current, neighbour, ["edit", "delete"]) : addButton.current,
    );
  };

  return html`<div class="macros-page">
    <${SectionErrors}
      errors=${[...mapped.section, ...(mapped.byField.items ?? [])]}
      t=${t}
      relative=${(path) => path.slice(1)}
    />
    <ul class="macros" ref=${list}>
      ${items.map((macro, index) => {
        const isOpen = open === index;
        return html`<${MacroRow}
          key=${index}
          macro=${macro}
          index=${index}
          count=${items.length}
          look=${look}
          ctx=${ctx}
          open=${isOpen}
          confirming=${confirming === index}
          onMove=${move}
          onToggle=${() => setOpen(isOpen ? null : index)}
          onAskDelete=${() => setConfirming(index)}
          onCancel=${() => {
            setConfirming(null);
            focusAfter(() => rowButton(list.current, index, ["delete"]));
          }}
          onDelete=${() => remove(index)}
        >
          <${MacroForm}
            macro=${macro}
            index=${index}
            item=${child("items").item}
            look=${look}
            actions=${actions}
            ctx=${ctx}
            edit=${editSection}
          />
        <//>`;
      })}
    </ul>
    ${adding
      ? html`<${NewMacro}
          section=${value}
          look=${look}
          t=${t}
          onCancel=${() => setAdding(false)}
          onAdd=${(added) => {
            editSection((current) => {
              try {
                return addMacro(current, added, look);
              } catch (exc) {
                if (exc instanceof MacroError) return current;
                throw exc;
              }
            });
            setAdding(false);
            setOpen(items.length);
          }}
        />`
      : html`<button
          type="button"
          class="add-macro"
          ref=${addButton}
          onClick=${() => setAdding(true)}
        >
          ${t("panel.macros.add")}
        </button>`}
    <${Favorites} section=${value} look=${look} ctx=${ctx} edit=${editSection} />
    <${Field} node=${child("standup")} value=${value.standup} at=${["standup"]} ctx=${ctx} />
  </div>`;
}
