// The layout editor's dialogs, native `<dialog>` opened with `showModal`: a placed tile's (name,
// size and its range, the option selects, its errors, "Usuń") and a screen's (name, icon, colour,
// "Usuń ekran"). Every change goes to the page at once (the draft is edited live, as on the other
// pages); Escape and "Zamknij" close.
import { useEffect, useRef } from "preact/hooks";
import { LIMITS } from "../lib/layout_draft.js";
import { macroHex } from "../lib/macro_look.js";
import { optionChoices, tileView } from "../lib/layout_view.js";
import { html } from "./html.js";
import { labelText } from "./layout_grid.js";
import { DEFAULT_VIEW_BOX, useIcon } from "./macro_form.js";

const isPlain = (value) => typeof value === "object" && value !== null && !Array.isArray(value);

function Modal({ id, title, t, onClose, children }) {
  const dialog = useRef(null);
  useEffect(() => {
    const element = dialog.current;
    if (!element.open) element.showModal();
    return () => {
      if (element.open) element.close();
    };
  }, []);
  return html`<dialog
    class="layout-dialog"
    ref=${dialog}
    aria-labelledby=${`${id}-title`}
    onClose=${onClose}
  >
    <h3 id=${`${id}-title`}>${title}</h3>
    ${children}
    <div class="dialog-close">
      <button type="button" onClick=${() => dialog.current.close()}>
        ${t("panel.layout.close")}
      </button>
    </div>
  </dialog>`;
}

export function ErrorLines({ errors, line }) {
  if (errors.length === 0) return null;
  return html`<ul class="errors">
    ${errors.map((error) => html`<li>${line(error)}</li>`)}
  </ul>`;
}

// An icon of the macro icons, in `color` (a macro colour name) or the text's colour.
export function LayoutIcon({ icon, color = null, className = "layout-icon" }) {
  const shape = useIcon(icon);
  return html`<svg
    class=${className}
    viewBox=${shape?.viewBox ?? DEFAULT_VIEW_BOX}
    fill=${color ? macroHex(color) : "currentColor"}
    aria-hidden="true"
    focusable="false"
  >
    ${shape ? html`<path d=${shape.d} />` : null}
  </svg>`;
}

function OptionSelect({ choice, t, onChange }) {
  const id = `tile-option-${choice.name}`;
  const offText = t("panel.layout.module_off");
  return html`<div class="field">
    <label for=${id}>${labelText(t, choice.label)}</label>
    <select id=${id} onChange=${(event) => onChange(choice.name, event.currentTarget.value)}>
      ${choice.value === ""
        ? html`<option value="" selected>${t("panel.layout.choose")}</option>`
        : null}
      ${choice.values.map(
        (v) => html`<option value=${v.value} selected=${v.value === choice.value}>
          ${labelText(t, v.label)}${v.available ? "" : ` (${offText})`}
        </option>`,
      )}
    </select>
  </div>`;
}

// The dialog of the tile at `index` of `screen` (an index the layout has).
export function TileDialog(props) {
  const { layout, screen, index, catalog, targets, t, errorLine } = props;
  const { onOption, onRemove, onClose } = props;
  const widget = layout.screens[screen].widgets[index];
  const view = tileView(layout, screen, index, catalog, targets);
  const choices = optionChoices(catalog, widget);
  const marks = view.marks.filter((mark) => !mark.choose);
  return html`<${Modal}
    id="tile-dialog"
    title=${labelText(t, view.name)}
    t=${t}
    onClose=${onClose}
  >
    ${view.range
      ? html`<p>${t("panel.layout.size", { size: view.size, ...view.range })}</p>`
      : html`<p>${view.size}</p>`}
    ${marks.map((mark) => html`<p class="tile-mark">${t(mark.code)}</p>`)}
    ${choices.map(
      (choice) =>
        html`<${OptionSelect} key=${choice.name} choice=${choice} t=${t} onChange=${onOption} />`,
    )}
    <${ErrorLines} errors=${view.errors} line=${errorLine} />
    <div class="row-actions">
      <button type="button" class="danger" onClick=${onRemove}>${t("panel.layout.remove")}</button>
    </div>
  <//>`;
}

// The dialog of the screen at `index`: `look` is the schema's `macro_look` (icon and colour names).
export function ScreenDialog(props) {
  const { layout, index, look, t, errors, errorLine, onChange, onRemove, onClose } = props;
  const screen = layout.screens[index];
  const color = isPlain(screen) && typeof screen.color === "string" ? screen.color : null;
  const colors = [null, ...look.colors];
  return html`<${Modal}
    id="screen-dialog"
    title=${t("panel.layout.screen_settings")}
    t=${t}
    onClose=${onClose}
  >
    <div class="field">
      <label for="screen-name">${t("panel.layout.screen_name")}</label>
      <input
        type="text"
        id="screen-name"
        maxlength=${LIMITS.name}
        value=${screen.name}
        onInput=${(event) => onChange({ name: event.currentTarget.value })}
      />
    </div>
    <fieldset class="group">
      <legend>${t("panel.layout.screen_icon")}</legend>
      <div class="icon-grid">
        ${look.icons.map(
          (name) => html`<label class="icon-choice" key=${name} title=${name}>
            <input
              type="radio"
              class="visually-hidden"
              name="screen-icon"
              value=${name}
              checked=${screen.icon === name}
              onChange=${() => onChange({ icon: name })}
            />
            <${LayoutIcon} icon=${name} color=${color} className="macro-icon" />
            <span class="visually-hidden">${name}</span>
          </label>`,
        )}
      </div>
    </fieldset>
    <fieldset class="group">
      <legend>${t("panel.layout.screen_color")}</legend>
      <div class="swatches">
        ${colors.map((name) => {
          const label =
            name === null
              ? t("panel.layout.color_none")
              : t.or(`macros.field.items.color.value.${name}`, name);
          return html`<label class="swatch" key=${name ?? "none"} title=${label}>
            <input
              type="radio"
              class="visually-hidden"
              name="screen-color"
              value=${name ?? ""}
              checked=${color === name}
              onChange=${() => onChange({ color: name })}
            />
            <svg viewBox="0 0 20 20" aria-hidden="true" focusable="false">
              ${name === null
                ? html`<circle class="no-color" cx="10" cy="10" r="8" />`
                : html`<circle cx="10" cy="10" r="9" fill=${macroHex(name)} />`}
            </svg>
            <span class="visually-hidden">${label}</span>
          </label>`;
        })}
      </div>
    </fieldset>
    <${ErrorLines} errors=${errors} line=${errorLine} />
    <div class="row-actions">
      <button
        type="button"
        class="danger"
        disabled=${layout.screens.length <= 1}
        onClick=${onRemove}
      >
        ${t("panel.layout.remove_screen")}
      </button>
    </div>
  <//>`;
}
