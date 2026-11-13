/*
 * Layout screens (layouts spec §8): every screen of a layout is a carousel tile with its
 * widgets in boxes computed from the grid (ds_widget_rect). Part of the ds_ui singleton:
 * ds_ui_apply_layout builds it after the carousel has one tile per screen.
 */
#ifndef SCR_LAYOUT_H
#define SCR_LAYOUT_H

#include "lvgl.h"
#include "model/ds_layout.h"
#include "model/ds_model.h"

/*
 * Builds the widgets of every screen of l into ds_carousel_tile(i): a registered and
 * available type through its create, any other widget as the unavailable card. Widgets
 * already built are destroyed first. l must stay valid until the next build or clear.
 */
void ds_scr_layout_build(const ds_layout_t *l);

/* Destroys every widget (their boxes are deleted, destroy called). */
void ds_scr_layout_clear(void);

/*
 * Calls update of every drawn widget whose topics changed: changed limited to the widget's
 * topics, or DS_SLOT_MASK_ALL (a full refresh) for every widget.
 */
void ds_scr_layout_update(const ds_model_t *m, ds_slot_mask_t changed);

/* Box of widget w of screen s (NULL when out of range or not built). */
lv_obj_t *ds_scr_layout_box(int s, int w);

#endif /* SCR_LAYOUT_H */
