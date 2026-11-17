// The "Układ" page (the layout editor): the bar's counters as chips, one tab per screen, the
// selected screen's widgets on a gridstack grid, and the widget palette under it.
//
// The page edits the `layout` key of the shared draft, only through `lib/layout_draft.js` and the
// shell's `edit`; the panel's save bar saves it. Without the key it shows the composed default
// layout of the editor payload (`GET /api/v1/settings/layout`, `catalog`), and the first edit
// writes that default into the draft before changing it; "Przywróć domyślny" removes the key
// again. A key the editor cannot show (a hand edit) leaves only that button.
//
// A change the draft refuses (`{refused}`) changes nothing: the grid is rebuilt from the draft and
// the refusal's text is the status line under the grid. Validation errors under `layout` mark the
// tiles, tabs and the bar (`errorTargets`); the rest is listed above the grid.
import { useEffect, useMemo, useRef, useState } from "preact/hooks";
import { getAt, setAt, unsetAt } from "../lib/draft.js";
import { errorText } from "../lib/errors.js";
import {
  addBarEntry,
  addScreen,
  barChoices,
  errorTargets,
  LIMITS,
  materialize,
  moveBarEntry,
  moveScreen,
  moveWidget,
  parseLayout,
  placeWidget,
  removeBarEntry,
  removeScreen,
  removeWidget,
  resizeWidget,
  setOption,
  setScreen,
} from "../lib/layout_draft.js";
import {
  afterRemove,
  barEntryView,
  clampIndex,
  editorView,
  errorWhere,
  firstInvalidScreen,
  followMove,
  paletteEntries,
  screenInvalid,
  unchanged,
} from "../lib/layout_view.js";
import { html } from "./html.js";
import { ErrorLines, LayoutIcon, ScreenDialog, TileDialog } from "./layout_dialogs.js";
import { gridStack, LayoutGrid, labelText, PALETTE_TILE } from "./layout_grid.js";

const REFUSALS = new Set(["outside", "overlap", "size", "screens", "bar"]);

// An error's text, prefixed with its path below its `place` (`errorWhere`).
const lineOf = (t, place) => (error) => {
  const where = errorWhere(error, place);
  const text = errorText(t.texts, error);
  return where ? `${where}: ${text}` : text;
};

// Native drag and drop that reorders a list (`kind` keeps the tabs' and the chips' apart); nothing
// moves while `busy` (a save in flight).
function useReorder(kind, onMove, busy) {
  const from = useRef(null);
  return (index) => ({
    draggable: !busy,
    onDragStart: (event) => {
      if (busy) {
        event.preventDefault();
        return;
      }
      from.current = index;
      event.dataTransfer.effectAllowed = "move";
      event.dataTransfer.setData("text/plain", `${kind}:${index}`);
    },
    onDragOver: (event) => {
      if (from.current === null) return;
      event.preventDefault();
      event.dataTransfer.dropEffect = "move";
    },
    onDrop: (event) => {
      if (from.current === null) return;
      event.preventDefault();
      const start = from.current;
      from.current = null;
      if (start !== index && !busy) onMove(start, index);
    },
    onDragEnd: () => {
      from.current = null;
    },
  });
}

function Bar({ layout, catalog, targets, t, apply, clearErrors, busy }) {
  const reorder = useReorder(
    "bar",
    (from, to) => {
      apply((current) => moveBarEntry(current, from, to));
      clearErrors();
    },
    busy,
  );
  const choices = barChoices(layout, catalog);
  const label = (choice) => labelText(t, barEntryView(choice.entry, catalog).label);
  const offText = t("panel.layout.module_off");
  return html`<section class=${targets.bar.length > 0 ? "layout-bar invalid" : "layout-bar"}>
    <h3>${t("panel.layout.bar_label")}</h3>
    <ul class="bar-chips">
      ${layout.bar.map((entry, index) => {
        const view = barEntryView(entry, catalog);
        const text = labelText(t, view.label);
        return html`<li
          class=${view.available ? "bar-chip" : "bar-chip off"}
          key=${`${index}:${JSON.stringify(entry)}`}
          title=${view.available ? null : offText}
          ...${reorder(index)}
        >
          <span>${text}</span>
          <button
            type="button"
            class="chip-remove"
            aria-label=${`${t("panel.layout.remove")}: ${text}`}
            onClick=${() => {
              apply((current) => removeBarEntry(current, index));
              clearErrors();
            }}
          >
            ✕
          </button>
        </li>`;
      })}
      ${layout.bar.length < LIMITS.bar && choices.length > 0
        ? html`<li class="bar-add">
            <label class="visually-hidden" for="bar-add">${t("panel.layout.add_counter")}</label>
            <select
              id="bar-add"
              onChange=${(event) => {
                const choice = choices[Number(event.currentTarget.value)];
                event.currentTarget.value = "";
                if (choice) apply((current) => addBarEntry(current, choice.entry));
              }}
            >
              <option value="" selected>${t("panel.layout.add_counter")}</option>
              ${choices.map(
                (choice, index) => html`<option value=${String(index)}>
                  ${label(choice)}${choice.available ? "" : ` (${offText})`}
                </option>`,
              )}
            </select>
          </li>`
        : null}
    </ul>
    <${ErrorLines} errors=${targets.bar} line=${lineOf(t, "bar")} />
  </section>`;
}

function Tabs(props) {
  const { layout, selected, targets, t, apply, clearErrors, onSelect, onSettings, busy } = props;
  const reorder = useReorder(
    "screen",
    (from, to) => {
      apply((current) => moveScreen(current, from, to));
      clearErrors();
      onSelect(followMove(selected, from, to));
    },
    busy,
  );
  const nameFor = (n) => t("panel.layout.screen_new", { n });
  return html`<div class="layout-tabs">
    <div class="tab-list" role="tablist" aria-label=${t("panel.layout")}>
      ${layout.screens.map((screen, index) => {
        const current = index === selected;
        const invalid = screenInvalid(targets, index);
        const classes = ["layout-tab", current ? "selected" : null, invalid ? "invalid" : null];
        return html`<div
          class=${classes.filter(Boolean).join(" ")}
          key=${index}
          ...${reorder(index)}
        >
          <button
            type="button"
            role="tab"
            aria-selected=${current ? "true" : "false"}
            onClick=${() => onSelect(index)}
          >
            <${LayoutIcon} icon=${screen.icon} color=${screen.color ?? null} />
            <span>${screen.name}</span>
            ${invalid ? html`<span class="tab-error" aria-hidden="true">!</span>` : null}
          </button>
          ${current
            ? html`<button
                type="button"
                class="tab-settings"
                aria-label=${t("panel.layout.screen_settings")}
                title=${t("panel.layout.screen_settings")}
                onClick=${onSettings}
              >
                ⚙
              </button>`
            : null}
        </div>`;
      })}
    </div>
    ${layout.screens.length < LIMITS.screens
      ? html`<button
          type="button"
          class="add-screen"
          onClick=${() => {
            if (apply((current) => addScreen(current, nameFor))) onSelect(layout.screens.length);
          }}
        >
          ${t("panel.layout.add_screen")}
        </button>`
      : null}
  </div>`;
}

// A palette tile's face: the widget's picture with its name and size over it, or (no picture, or
// one that does not load) its icon, name and size.
function PaletteFace({ entry, t }) {
  // The picture that failed to load (a later, different picture is tried again).
  const [failed, setFailed] = useState(null);
  const name = labelText(t, entry.name);
  const size = `${entry.size[0]}×${entry.size[1]}`;
  const mark = entry.mark ? html`<span class="tile-mark">${t(entry.mark.code)}</span>` : null;
  if (entry.picture !== null && entry.picture !== failed) {
    const picture = entry.picture;
    return html`<div class="grid-stack-item-content layout-tile has-picture">
      <img
        class="tile-picture"
        src=${picture}
        alt=""
        draggable="false"
        onError=${() => setFailed(picture)}
      />
      <div class="tile-caption">
        <span class="tile-name">${name}</span> <span class="tile-size">${size}</span>
      </div>
      ${mark ? html`<div class="tile-overlay">${mark}</div>` : null}
    </div>`;
  }
  return html`<div class="grid-stack-item-content layout-tile">
    <div class="tile-head">
      <${LayoutIcon} icon=${entry.icon} className="tile-icon" />
      <span class="tile-name">${name}</span>
    </div>
    <span class="tile-size">${size}</span>
    ${mark}
  </div>`;
}

function Palette({ catalog, pictures, t }) {
  const entries = useMemo(() => paletteEntries(catalog, pictures), [catalog, pictures]);
  return html`<section class="palette">
    <h3>${t("panel.layout.palette")}</h3>
    <div class="palette-tiles">
      ${entries.map((entry) => {
        const classes = [
          "grid-stack-item",
          "palette-tile",
          entry.draggable ? "can-drag" : "disabled",
          entry.mark ? "marked" : null,
        ];
        return html`<div
          class=${classes.filter(Boolean).join(" ")}
          key=${entry.type}
          gs-w=${String(entry.size[0])}
          gs-h=${String(entry.size[1])}
          data-type=${entry.type}
          aria-disabled=${entry.draggable ? null : "true"}
        >
          <${PaletteFace} entry=${entry} t=${t} />
        </div>`;
      })}
    </div>
  </section>`;
}

// `catalog`: the editor payload, or `{problem}` (a text) when it could not be read, or null while
// it is read. `busy`: a save in flight. `saveRefusals`: bumped by the shell when a save is refused
// by validation; the page then shows the first screen with an error, unless the selected one has
// one (live validation only marks the tabs).
// `pictures`: the widget pictures' index (`parsePictures`), or null (plain tiles).
export function LayoutPage(props) {
  const { schema, draft, errors, t, edit, clearErrors, catalog, busy, saveRefusals = 0 } = props;
  const pictures = props.pictures ?? null;
  const [selected, setSelected] = useState(0);
  const [dialog, setDialog] = useState(null);
  const [status, setStatus] = useState(null);
  // Bumped after every grid report, so the grid is rebuilt from the draft even when it refused.
  const [version, setVersion] = useState(0);
  const targets = useMemo(() => errorTargets(errors), [errors]);

  useEffect(() => {
    if (saveRefusals === 0 || screenInvalid(targets, selected)) return;
    const first = firstInvalidScreen(targets);
    if (first !== null) setSelected(first);
  }, [saveRefusals]);

  // Palette tiles become gridstack drag sources (each once; a later call skips them).
  useEffect(() => {
    if (catalog?.widgets) {
      gridStack().setupDragIn(PALETTE_TILE, { appendTo: "body", helper: "clone" });
    }
  });

  if (catalog === null) {
    return html`<section aria-busy="true"><h2>${t("panel.layout")}</h2></section>`;
  }
  if (catalog.problem) {
    return html`<section>
      <h2>${t("panel.layout")}</h2>
      <div class="notice error" role="alert"><p>${catalog.problem}</p></div>
    </section>`;
  }

  const value = getAt(draft, ["layout"]);
  const view = editorView(value, catalog);
  const restore = html`<div class="layout-actions">
    <button
      type="button"
      disabled=${view.mode === "default"}
      onClick=${() => {
        edit((config) => unsetAt(config, ["layout"]));
        clearErrors();
        setDialog(null);
        setStatus(null);
      }}
    >
      ${t("panel.layout.restore_default")}
    </button>
  </div>`;

  if (view.mode === "malformed") {
    return html`<section class="layout-page">
      <h2>${t("panel.layout")}</h2>
      <div class="notice error" role="alert"><p>${t("panel.layout.malformed")}</p></div>
      ${restore}
    </section>`;
  }

  const { layout } = view;
  const screen = clampIndex(selected, layout.screens.length);
  const hasScreen = layout.screens.length > 0;

  // Applies `op` (a `layout_draft.js` edit) to the layout being edited (the default made the
  // key's first value); a refusal only sets the status line. True when the edit went through.
  // The refusal is decided on the layout shown; the edit itself is made on the draft as it is
  // when the shell applies it (refused there too: no change).
  const apply = (op) => {
    const next = op(materialize(value, catalog));
    if (next.refused !== undefined) {
      const code = `panel.layout.refused.${next.refused}`;
      setStatus(REFUSALS.has(next.refused) ? t(code) : null);
      setVersion((v) => v + 1);
      return false;
    }
    setStatus(null);
    edit((config) => {
      const current = getAt(config, ["layout"]);
      const malformed = current !== undefined && current !== null && parseLayout(current).malformed;
      if (malformed) return config;
      const result = op(materialize(current, catalog));
      return result.refused !== undefined ? config : setAt(config, ["layout"], result);
    });
    return true;
  };
  // A report of the grid: whatever the draft says, the grid is rebuilt from it. A report that
  // changes nothing (a drag back to where it started) leaves the draft alone, so the default
  // layout is not written into it.
  const fromGrid = (op, index, key, reported) => {
    if (!busy && !unchanged(layout, screen, index, key, reported)) apply(op);
    setVersion((v) => v + 1);
  };

  const tileOpen = dialog?.kind === "tile" && dialog.screen === screen;
  const tileIndex = tileOpen ? dialog.index : -1;
  const tileExists = tileOpen && tileIndex < layout.screens[screen].widgets.length;

  return html`<section class="layout-page">
    <h2>${t("panel.layout")}</h2>
    ${view.mode === "default"
      ? html`<p class="note layout-note">${t("panel.layout.default_note")}</p>`
      : null}
    <${Bar}
      layout=${layout}
      catalog=${catalog}
      targets=${targets}
      t=${t}
      apply=${apply}
      clearErrors=${clearErrors}
      busy=${busy}
    />
    <${Tabs}
      layout=${layout}
      selected=${screen}
      targets=${targets}
      t=${t}
      apply=${apply}
      clearErrors=${clearErrors}
      onSelect=${(index) => {
        setSelected(index);
        setStatus(null);
      }}
      onSettings=${() => setDialog({ kind: "screen", screen })}
      busy=${busy}
    />
    <${ErrorLines} errors=${targets.other} line=${lineOf(t, "other")} />
    ${hasScreen
      ? html`<${ErrorLines} errors=${targets.tabs.get(screen) ?? []} line=${lineOf(t, "tab")} />
          <${LayoutGrid}
            layout=${layout}
            screen=${screen}
            catalog=${catalog}
            pictures=${pictures}
            targets=${targets}
            t=${t}
            version=${version}
            busy=${busy}
            errorLine=${lineOf(t, "tile")}
            onOpen=${(index) => setDialog({ kind: "tile", screen, index })}
            onMove=${(index, at) =>
              fromGrid((current) => moveWidget(current, screen, index, at), index, "at", at)}
            onResize=${(index, size) =>
              fromGrid(
                (current) => resizeWidget(current, screen, index, size, catalog),
                index,
                "size",
                size,
              )}
            onDrop=${(type, at) => {
              if (type !== null && !busy) {
                apply((current) => placeWidget(current, screen, type, at, catalog));
              }
              setVersion((v) => v + 1);
            }}
          />`
      : null}
    <p class="layout-status" role="status">${status ?? ""}</p>
    <${Palette} catalog=${catalog} pictures=${pictures} t=${t} />
    ${restore}
    ${tileExists
      ? html`<${TileDialog}
          key=${`tile:${screen}:${tileIndex}`}
          layout=${layout}
          screen=${screen}
          index=${tileIndex}
          catalog=${catalog}
          targets=${targets}
          t=${t}
          errorLine=${lineOf(t, "tile")}
          onOption=${(name, option) =>
            apply((current) => setOption(current, screen, tileIndex, name, option))}
          onRemove=${() => {
            apply((current) => removeWidget(current, screen, tileIndex));
            clearErrors();
            setDialog(null);
          }}
          onClose=${() => setDialog(null)}
        />`
      : null}
    ${dialog?.kind === "screen" && hasScreen
      ? html`<${ScreenDialog}
          key=${`screen:${screen}`}
          layout=${layout}
          index=${screen}
          look=${schema.macro_look}
          t=${t}
          errors=${targets.tabs.get(screen) ?? []}
          errorLine=${lineOf(t, "tab")}
          onChange=${(changes) => apply((current) => setScreen(current, screen, changes))}
          onRemove=${() => {
            if (apply((current) => removeScreen(current, screen))) {
              clearErrors();
              setSelected(afterRemove(screen, screen));
            }
            setDialog(null);
          }}
          onClose=${() => setDialog(null)}
        />`
      : null}
  </section>`;
}
