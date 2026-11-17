// The gridstack view of one screen of the layout editor. The vendored UMD bundle (a classic script
// in index.html) defines `window.GridStack` as the `GridStack` class itself.
//
// Gridstack holds no state of its own: after every change of what it shows (the layout, the
// screen, the errors, `version`) the grid is rebuilt from the draft, and a move, resize or drop is
// only reported to the page (`onMove`, `onResize`, `onDrop`), which edits the draft through
// `layout_draft.js` and bumps `version` either way, so a refused change goes back to where the
// draft has it. Preact renders the grid's element empty; its children are gridstack's, built with
// DOM calls and `textContent` (the CSP allows no inline markup).
import { useEffect, useRef } from "preact/hooks";
import { GRID } from "../lib/layout_draft.js";
import { tileView } from "../lib/layout_view.js";
import { html } from "./html.js";
import { DEFAULT_VIEW_BOX, loadIcon } from "./macro_form.js";

const SVG_NS = "http://www.w3.org/2000/svg";
// One cell's height in pixels (the display's cells are a little wider than high).
const CELL_HEIGHT = 84;
// The palette tiles gridstack takes as new widgets.
export const PALETTE_TILE = ".palette-tile.can-drag";

export const gridStack = () => window.GridStack;

// A label of `lib/layout_view.js`: a text key or a text as it is.
export const labelText = (t, label) => label.text ?? t(label.code, label.params ?? {});

function iconElement(name) {
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("class", "tile-icon");
  svg.setAttribute("viewBox", DEFAULT_VIEW_BOX);
  svg.setAttribute("fill", "currentColor");
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("focusable", "false");
  loadIcon(name).then((shape) => {
    if (shape === null) return;
    const path = document.createElementNS(SVG_NS, "path");
    path.setAttribute("d", shape.d);
    svg.setAttribute("viewBox", shape.viewBox);
    svg.replaceChildren(path);
  });
  return svg;
}

function part(tag, className, text) {
  const element = document.createElement(tag);
  element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
}

// The tile's content: icon, name, size, then its marks and errors.
function fillTile(content, view, t, errorLine) {
  const name = labelText(t, view.name);
  content.classList.add("layout-tile");
  content.classList.toggle("invalid", view.errors.length > 0);
  content.classList.toggle("marked", view.marks.length > 0);
  content.setAttribute("role", "button");
  content.setAttribute("tabindex", "0");
  const head = part("div", "tile-head");
  head.append(iconElement(view.icon), part("span", "tile-name", name));
  content.append(head, part("span", "tile-size", view.size));
  for (const mark of view.marks) {
    const text = mark.choose ? `${t(mark.code)}: ${t("panel.layout.choose")}` : t(mark.code);
    content.append(part("span", "tile-mark", text));
  }
  for (const error of view.errors) content.append(part("span", "tile-error", errorLine(error)));
}

// `layout`, `screen`: what to show; `targets`: `errorTargets` of the panel's errors; `busy`: a save
// in flight (nothing moves). `onOpen(index)` opens a tile's dialog (a click that does not end a
// drag, or Enter and Space).
export function LayoutGrid(props) {
  const element = useRef(null);
  const grid = useRef(null);
  const latest = useRef(props);
  latest.current = props;
  // Whether the pointer moved a tile since it went down (a drag ends with a click too).
  const dragged = useRef(false);
  // Whether gridstack took the palette tile being dragged.
  const dropped = useRef(false);

  useEffect(() => {
    const instance = gridStack().init(
      {
        column: GRID.columns,
        minRow: GRID.rows,
        maxRow: GRID.rows,
        mode: "float",
        animate: false,
        cellHeight: CELL_HEIGHT,
        margin: 4,
        resizable: { handles: "se" },
        acceptWidgets: (el) => el.matches(PALETTE_TILE),
      },
      element.current,
    );
    const indexOf = (el) => Number(el.dataset.index);
    instance.on("dragstart resizestart", () => {
      dragged.current = true;
    });
    instance.on("dragstop", (_event, el) => {
      const node = el.gridstackNode;
      latest.current.onMove(indexOf(el), [node.x, node.y]);
    });
    instance.on("resizestop", (_event, el) => {
      const node = el.gridstackNode;
      latest.current.onResize(indexOf(el), [node.w, node.h]);
    });
    // A palette tile let in: gridstack's copy goes, the draft decides.
    instance.on("dropped", (_event, _previous, node) => {
      dropped.current = true;
      const type = node.el?.dataset.type ?? null;
      const at = [node.x, node.y];
      if (node.el) instance.removeWidget(node.el, true, false);
      latest.current.onDrop(type, at);
    });
    // A palette tile let go over the grid where gridstack found no room for it (no `dropped`)
    // goes to the draft too, at the cell under the dragged copy's corner, so it refuses it there.
    const pointer = { x: 0, y: 0 };
    let grab = null;
    const onPointer = (event) => {
      pointer.x = event.clientX;
      pointer.y = event.clientY;
    };
    const fromPalette = (event) =>
      event instanceof CustomEvent && event.detail?.el?.matches?.(PALETTE_TILE);
    const onPaletteStart = (event) => {
      if (!fromPalette(event)) return;
      const tile = event.detail.el.getBoundingClientRect();
      const type = event.detail.el.dataset.type;
      grab = { type, dx: pointer.x - tile.left, dy: pointer.y - tile.top };
      dropped.current = false;
    };
    const onPaletteStop = (event) => {
      if (!fromPalette(event) || grab === null) return;
      const { type, dx, dy } = grab;
      grab = null;
      const box = element.current.getBoundingClientRect();
      const over =
        pointer.x >= box.left &&
        pointer.x < box.right &&
        pointer.y >= box.top &&
        pointer.y < box.bottom;
      // gridstack's own drop (if any) comes with the same pointer release.
      setTimeout(() => {
        if (dropped.current || !over || grid.current !== instance) return;
        const at = [
          Math.round(((pointer.x - dx - box.left) * GRID.columns) / box.width),
          Math.round(((pointer.y - dy - box.top) * GRID.rows) / box.height),
        ];
        latest.current.onDrop(type, at);
      }, 0);
    };
    document.addEventListener("pointerdown", onPointer, true);
    document.addEventListener("pointermove", onPointer, true);
    document.addEventListener("pointerup", onPointer, true);
    document.addEventListener("dragstart", onPaletteStart);
    document.addEventListener("dragstop", onPaletteStop);
    grid.current = instance;
    return () => {
      document.removeEventListener("pointerdown", onPointer, true);
      document.removeEventListener("pointermove", onPointer, true);
      document.removeEventListener("pointerup", onPointer, true);
      document.removeEventListener("dragstart", onPaletteStart);
      document.removeEventListener("dragstop", onPaletteStop);
      instance.removeAll(true, false);
      instance.destroy(false);
      grid.current = null;
    };
  }, []);

  const { layout, screen, catalog, targets, t, version, busy, errorLine } = props;

  useEffect(() => {
    const instance = grid.current;
    if (instance === null) return;
    const open = (index) => {
      if (!latest.current.busy) latest.current.onOpen(index);
    };
    instance.batchUpdate();
    instance.removeAll(true, false);
    // An element gridstack lost track of (a palette copy after a drag it refused) goes too.
    for (const stray of element.current.querySelectorAll(":scope > .grid-stack-item")) {
      stray.remove();
    }
    layout.screens[screen].widgets.forEach((_, index) => {
      const view = tileView(layout, screen, index, catalog, targets);
      const item = instance.addWidget({ ...view.node });
      if (!item) return;
      item.dataset.index = String(index);
      const content = item.querySelector(".grid-stack-item-content");
      fillTile(content, view, t, errorLine);
      content.addEventListener("pointerdown", () => {
        dragged.current = false;
      });
      content.addEventListener("click", () => {
        if (!dragged.current) open(index);
      });
      content.addEventListener("keydown", (event) => {
        if (event.key !== "Enter" && event.key !== " ") return;
        event.preventDefault();
        open(index);
      });
    });
    instance.batchUpdate(false);
  }, [layout, screen, catalog, targets, t, version]);

  useEffect(() => {
    grid.current?.setStatic(busy);
  }, [busy]);

  return html`<div class="grid-stack layout-grid" ref=${element}></div>`;
}
