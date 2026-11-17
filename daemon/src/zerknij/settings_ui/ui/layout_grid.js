// The gridstack view of one screen of the layout editor. The vendored UMD bundle (a classic script
// in index.html) defines `window.GridStack` as the `GridStack` class itself.
//
// Gridstack holds no state of its own: after every change of what it shows (the layout, the
// screen, the errors, `version`) the grid is rebuilt from the draft, and a move, resize or drop is
// only reported to the page (`onMove`, `onResize`, `onDrop`), which edits the draft through
// `layout_draft.js` and bumps `version` either way, so a refused change goes back to where the
// draft has it. While the user drags or resizes (a tile, or a palette tile over the grid) the grid
// is not rebuilt: a change that comes meanwhile (a validation answer) is rebuilt once the drag
// ends. Preact renders the grid's element empty; its children are gridstack's, built with DOM
// calls and `textContent` (the CSP allows no inline markup).
//
// With the widget pictures (`pictures`) a tile shows its widget's picture with the name and size
// as a caption over it, and the grid's cells keep the board's proportions (`gridMetrics`, from the
// grid's width, again whenever it changes), so a picture fills its tile unstretched; a tile with
// no picture (or one that does not load) stays a plain tile.
import { useEffect, useRef } from "preact/hooks";
import { GRID } from "../lib/layout_draft.js";
import { cellUnder, gridMetrics, PLAIN_GRID, tileView } from "../lib/layout_view.js";
import { html } from "./html.js";
import { DEFAULT_VIEW_BOX, loadIcon } from "./macro_form.js";

const SVG_NS = "http://www.w3.org/2000/svg";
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

// The tile's marks and errors, in `parent`.
function appendNotes(parent, view, t, errorLine) {
  for (const mark of view.marks) {
    const text = mark.choose ? `${t(mark.code)}: ${t("panel.layout.choose")}` : t(mark.code);
    parent.append(part("span", "tile-mark", text));
  }
  for (const error of view.errors) parent.append(part("span", "tile-error", errorLine(error)));
}

// A plain tile: icon, name, size, then its marks and errors.
function fillPlain(content, view, name, t, errorLine) {
  content.classList.remove("has-picture");
  const head = part("div", "tile-head");
  head.append(iconElement(view.icon), part("span", "tile-name", name));
  content.replaceChildren(head, part("span", "tile-size", view.size));
  appendNotes(content, view, t, errorLine);
}

// The tile's content: the widget's picture with a caption (name and size) and its marks and
// errors over it, or a plain tile when there is no picture or it does not load.
function fillTile(content, view, t, errorLine) {
  const name = labelText(t, view.name);
  content.classList.add("layout-tile");
  content.classList.toggle("invalid", view.errors.length > 0);
  content.classList.toggle("marked", view.marks.length > 0);
  content.classList.toggle("off", view.off);
  content.setAttribute("role", "button");
  content.setAttribute("tabindex", "0");
  if (view.picture === null) {
    fillPlain(content, view, name, t, errorLine);
    return;
  }
  content.classList.add("has-picture");
  const picture = part("img", "tile-picture");
  picture.alt = "";
  picture.draggable = false;
  picture.addEventListener("error", () => fillPlain(content, view, name, t, errorLine), {
    once: true,
  });
  picture.src = view.picture;
  const caption = part("div", "tile-caption");
  caption.append(part("span", "tile-name", name), " ", part("span", "tile-size", view.size));
  content.replaceChildren(picture, caption);
  if (view.marks.length > 0 || view.errors.length > 0) {
    const notes = part("div", "tile-overlay");
    appendNotes(notes, view, t, errorLine);
    content.append(notes);
  }
}

// `layout`, `screen`: what to show; `targets`: `errorTargets` of the panel's errors; `busy`: a save
// in flight (nothing moves); `errorLine(error)`: a tile error's text. `onOpen(index)` opens a
// tile's dialog (a click that does not end a drag, or Enter and Space).
export function LayoutGrid(props) {
  const element = useRef(null);
  const grid = useRef(null);
  const latest = useRef(props);
  latest.current = props;
  // Whether the pointer moved a tile since it went down (a drag ends with a click too).
  const dragged = useRef(false);
  // Whether gridstack took the palette tile being dragged.
  const dropped = useRef(false);
  // A drag or resize in flight, and whether a rebuild waits for its end.
  const interacting = useRef(false);
  const pending = useRef(false);
  // Fits the cells to the grid's width (set by the effect below); a width change during a drag
  // waits for its end, so gridstack's geometry does not change under the pointer.
  const fitRef = useRef(() => {});

  // The grid from the draft: every tile again, the focus back on the tile that had it.
  const rebuild = () => {
    const instance = grid.current;
    if (instance === null) return;
    const { layout, screen, catalog, targets, t, errorLine } = latest.current;
    const pictures = latest.current.pictures ?? null;
    const open = (index) => {
      if (!latest.current.busy) latest.current.onOpen(index);
    };
    const active = document.activeElement;
    const focused = element.current.contains(active)
      ? (active.closest(".grid-stack-item")?.dataset.index ?? null)
      : null;
    instance.batchUpdate();
    instance.removeAll(true, false);
    // An element gridstack lost track of (a palette copy after a drop it refused) goes too.
    const strays = element.current.querySelectorAll(
      ":scope > .grid-stack-item:not(.grid-stack-placeholder)",
    );
    for (const stray of strays) stray.remove();
    layout.screens[screen].widgets.forEach((_, index) => {
      const view = tileView(layout, screen, index, catalog, targets, pictures);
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
    if (focused !== null) {
      const item = element.current.querySelector(`:scope > [data-index="${focused}"]`);
      item?.querySelector(".grid-stack-item-content")?.focus({ preventScroll: true });
    }
  };
  const rebuildRef = useRef(rebuild);
  rebuildRef.current = rebuild;

  useEffect(() => {
    const instance = gridStack().init(
      {
        column: GRID.columns,
        minRow: GRID.rows,
        maxRow: GRID.rows,
        mode: "float",
        animate: false,
        cellHeight: PLAIN_GRID.cellHeight,
        margin: PLAIN_GRID.margin,
        resizable: { handles: "se" },
        acceptWidgets: (el) => el.matches(PALETTE_TILE),
      },
      element.current,
    );
    grid.current = instance;
    // A drag that ended: a rebuild that waited runs now, unless the report that follows brings
    // one (`report` true: the page bumps `version`).
    const settle = (report) => {
      interacting.current = false;
      fitRef.current();
      if (pending.current && !report) rebuildRef.current();
      pending.current = false;
    };
    const indexOf = (el) => Number(el.dataset.index);
    instance.on("dragstart resizestart", () => {
      dragged.current = true;
      interacting.current = true;
    });
    instance.on("dragstop", (_event, el) => {
      settle(true);
      const node = el.gridstackNode;
      latest.current.onMove(indexOf(el), [node.x, node.y]);
    });
    instance.on("resizestop", (_event, el) => {
      settle(true);
      const node = el.gridstackNode;
      latest.current.onResize(indexOf(el), [node.w, node.h]);
    });
    // A palette tile let in: gridstack's copy goes, the draft decides.
    instance.on("dropped", (_event, _previous, node) => {
      dropped.current = true;
      settle(true);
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
      const offset = { x: pointer.x - tile.left, y: pointer.y - tile.top };
      grab = { type: event.detail.el.dataset.type, offset };
      dropped.current = false;
      interacting.current = true;
    };
    const onPaletteStop = (event) => {
      if (!fromPalette(event) || grab === null) return;
      const { type, offset } = grab;
      grab = null;
      const box = element.current.getBoundingClientRect();
      const point = { ...pointer };
      const over =
        point.x >= box.left && point.x < box.right && point.y >= box.top && point.y < box.bottom;
      // gridstack's own drop (if any) comes with the same pointer release.
      setTimeout(() => {
        if (grid.current !== instance || dropped.current) return;
        settle(over);
        if (over) latest.current.onDrop(type, cellUnder(point, offset, box, GRID));
      }, 0);
    };
    // A drag that ends without its stop event (cancelled) still lets the grid be rebuilt.
    const onRelease = (event) => {
      onPointer(event);
      setTimeout(() => {
        if (grid.current === instance && interacting.current && grab === null) settle(false);
      }, 0);
    };
    document.addEventListener("pointerdown", onPointer, true);
    document.addEventListener("pointermove", onPointer, true);
    document.addEventListener("pointerup", onRelease, true);
    document.addEventListener("dragstart", onPaletteStart);
    document.addEventListener("dragstop", onPaletteStop);
    return () => {
      document.removeEventListener("pointerdown", onPointer, true);
      document.removeEventListener("pointermove", onPointer, true);
      document.removeEventListener("pointerup", onRelease, true);
      document.removeEventListener("dragstart", onPaletteStart);
      document.removeEventListener("dragstop", onPaletteStop);
      instance.removeAll(true, false);
      instance.destroy(false);
      grid.current = null;
    };
  }, []);

  const { layout, screen, catalog, targets, t, version, busy } = props;
  const pictures = props.pictures ?? null;

  useEffect(() => {
    if (interacting.current) pending.current = true;
    else rebuild();
  }, [layout, screen, catalog, targets, t, version, pictures]);

  // The cells' height and the margin follow the grid's width (the board's proportions), not while
  // a drag or resize is in flight (`settle` fits them once it ends); the grid lines behind the
  // tiles follow gridstack's `--gs-cell-height` (`style.css`).
  useEffect(() => {
    const target = element.current;
    let last = null;
    const fit = () => {
      const instance = grid.current;
      if (instance === null || interacting.current) return;
      const metrics = gridMetrics(target.clientWidth, pictures);
      if (last !== null && last.cellHeight === metrics.cellHeight && last.margin === metrics.margin) {
        return;
      }
      last = metrics;
      instance.margin(metrics.margin);
      instance.cellHeight(metrics.cellHeight);
    };
    fitRef.current = fit;
    fit();
    const observer = new ResizeObserver(fit);
    observer.observe(target);
    return () => {
      observer.disconnect();
      fitRef.current = () => {};
    };
  }, [pictures]);

  useEffect(() => {
    grid.current?.setStatic(busy);
  }, [busy]);

  return html`<div class="grid-stack layout-grid" ref=${element}></div>`;
}
