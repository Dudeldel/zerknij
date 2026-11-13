/*
 * Widget runtime (layouts spec §8): the registry of widget types and the grid geometry.
 *
 * A layout screen is a carousel tile with its widgets (scr_layout.c); each widget gets a
 * container (box) placed on the tile from the grid (ds_widget_rect) and draws into it with
 * its type's create. Types are registered once at startup (ds_widget_register_all in
 * ds_widgets_all.c) and survive ds_ui_init and lv_deinit, like the screen registry.
 *
 * Lifetime of a widget: create(box, layout, cfg) when the carousel is built from a layout;
 * update(state, model, changed) after create (a full refresh, DS_SLOT_MASK_ALL) and on every
 * change of its topics; destroy(state) when its box is deleted (a new layout, a new shell,
 * lv_deinit), after the box's children are deleted. The layout and cfg pointers stay valid
 * until destroy, so a widget may keep them in its state.
 */
#ifndef DS_WIDGET_H
#define DS_WIDGET_H

#include <stdbool.h>
#include <stdint.h>

#include "lvgl.h"
#include "model/ds_layout.h"
#include "model/ds_model.h"

/* Grid on the 800×DS_UI_TILE_H tile: outer margin and the gap between cells (today's cards). */
#define DS_WIDGET_MARGIN 16
#define DS_WIDGET_GAP 12

/* Registered types at most (the daemon's catalog has fewer). */
#define DS_WIDGET_MAX_TYPES 48

typedef struct {
    /* The layout's widget type (e.g. "meeting_next"); the registry keeps the pointer. */
    const char *name;
    /*
     * Smallest size in cells the widget can draw, equal to the daemon's catalog
     * (protocol/widget_sizes.json, checked by test_widget_runtime); a smaller place gets
     * "Za mały widget".
     */
    uint8_t min_w, min_h;
    /*
     * Draws the widget into parent (its box, the size of its rect, no padding) and returns
     * its state (NULL is a valid state). l is the whole layout: the widget's topics are
     * ds_layout_widget_topic(l, cfg, i), its options cfg->agent and cfg->app.
     */
    void *(*create)(lv_obj_t *parent, const ds_layout_t *l, const ds_layout_widget_t *cfg);
    /*
     * A change of the widget's topics (cfg's and extra_topics): changed holds only their slot
     * bits, or DS_SLOT_MASK_ALL for a full refresh (after create, a disconnect, a new slot
     * set), so ds_model_changed(m, changed, name) tells which one. Also receives topics
     * cleared on lock and disconnect, and must then remove their content. May be NULL.
     */
    void (*update)(void *state, const ds_model_t *m, ds_slot_mask_t changed);
    /* Frees the state; the box's objects are already deleted. May be NULL. */
    void (*destroy)(void *state);
    /*
     * Fixed topics the widget also reads, besides its layout topics (e.g. "clock" for local
     * time, "session"), NULL-terminated; NULL for none. Only topics with a slot reach it:
     * the fixed six (session, clock, health, layout, weather, mic) or one in layout.topics.
     */
    const char *const *extra_topics;
} ds_widget_type_t;

/*
 * Registers a type (caller's static memory). A type with the same name replaces the
 * previous one; NULL, a type without a name or a full registry is ignored.
 */
void ds_widget_register(const ds_widget_type_t *t);

/* The registered type with that name; NULL for NULL, "" and unknown names. */
const ds_widget_type_t *ds_widget_find(const char *name);

/* Registered types in registration order (tests check them against widget_sizes.json). */
int ds_widget_type_count(void);
/* The i-th registered type; NULL out of range. */
const ds_widget_type_t *ds_widget_type_at(int i);

/* Forgets every registered type (for tests). */
void ds_widget_registry_clear(void);

/*
 * Rectangle of a widget on the tile (tile coordinates, inclusive) for a grid of cols×rows:
 * the outer margin DS_WIDGET_MARGIN, DS_WIDGET_GAP between cells, cells of equal size,
 * the last column and row absorbing the rounding.
 */
lv_area_t ds_widget_rect(int32_t cols, int32_t rows, const uint8_t at[2], const uint8_t size[2]);

/*
 * Text of the unavailable card for a widget that the runtime does not draw, or NULL when it
 * does: "Moduł wyłączony" (available false, reason module_off), "Nieznany widget" (any other
 * unavailable reason, a type not registered), "Za mały widget" (a size below the type's
 * minimum).
 */
const char *ds_widget_unavailable_text(const ds_layout_widget_t *cfg);

/* A box narrower than this (one column) gets the unavailable card's narrow form. */
#define DS_WIDGET_NARROW_W 200

/*
 * The grey unavailable card (ds_unavailable_card_create) filling parent (a box with a fixed
 * width): text as its title, the type below it. In a box narrower than DS_WIDGET_NARROW_W
 * only the text, wrapped, without the icon and the type.
 */
lv_obj_t *ds_widget_unavailable_create(lv_obj_t *parent, const char *text, const char *type);

#endif /* DS_WIDGET_H */
