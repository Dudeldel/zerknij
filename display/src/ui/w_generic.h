/*
 * Shared parts of the generic widgets (layouts plan E9: list, value, counter): the state of a
 * view topic, the grey card of an unavailable one and the choice of a font that fits.
 */
#ifndef DS_W_GENERIC_H
#define DS_W_GENERIC_H

#include <stdbool.h>
#include <stdint.h>

#include "lvgl.h"
#include "model/ds_model.h"

/* What a widget draws for its view topic. */
typedef enum {
    DS_WG_EMPTY,       /* no topic, no slot, no state (a clear on disconnect) */
    DS_WG_DATA,        /* ok */
    DS_WG_STALE,       /* stale: data and the stale mark */
    DS_WG_UNAVAILABLE, /* error, disabled: the grey card */
    DS_WG_LOCKED       /* redacted: the count only (when there is one) */
} ds_wg_state_t;

ds_wg_state_t ds_wg_state(const ds_model_t *m, const char *topic);

/* The gate count of a locked topic (ds_model_count), -1 without one. */
int32_t ds_wg_locked_count(const ds_model_t *m, const char *topic);

/*
 * Grey unavailable card in box (100%×100%): title (the widget type's Polish name, e.g.
 * "Lista") with the error message below it (or "Wyłączone w configu"); in a box narrower
 * than DS_WIDGET_NARROW_W only the title, wrapped.
 */
lv_obj_t *ds_wg_unavailable_create(lv_obj_t *box, const ds_model_t *m, const char *topic,
                                   const char *title);

/*
 * The first font of fonts (n entries, largest first) in which text fits max_w px on one line;
 * the last one when none does. ds_font_72 only has digits, space, colon, minus, en dash and
 * the degree sign, so it is skipped for any other text.
 */
const lv_font_t *ds_wg_fit_font(const char *text, int32_t max_w, const lv_font_t *const *fonts,
                                int n);

/* Width of text in px in font (one line). */
int32_t ds_wg_text_width(const char *text, const lv_font_t *font);

/* Box size in px (the box has a fixed size from its rect). */
int32_t ds_wg_box_w(lv_obj_t *box);
int32_t ds_wg_box_h(lv_obj_t *box);

#endif /* DS_W_GENERIC_H */
