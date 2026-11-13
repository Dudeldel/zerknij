/*
 * Helpers shared by the communication widgets (mail, chats, messenger): list rows, the
 * number of rows that fit a box, the panel slot filling its box.
 */
#ifndef DS_W_COMM_UTIL_H
#define DS_W_COMM_UTIL_H

#include <stdbool.h>
#include <stdint.h>

#include "lvgl.h"
#include "model/ds_model.h"
#include "model/ds_layout.h"
#include "ui/scr_util.h"

/* Row index of a list in a window: bit set on the user value of its row callback. */
#define DS_WC_MODAL_ROW 0x10000u

/* Rows to build on a tile of this height (the last one may be clipped; the list scrolls). */
uint32_t ds_wc_tile_rows(int32_t box_h);

/* Height in pixels of the widget's box (its place on the grid). */
int32_t ds_wc_box_height(const ds_layout_t *l, const ds_layout_widget_t *cfg);

/* Makes the panel's slot fill its box. */
void ds_wc_panel_fill(ds_scr_panel_t *p);

/*
 * First line of a row: optional source icon (icon NULL: none), the main text and room for
 * the right part (time, counter).
 */
lv_obj_t *ds_wc_row_top(lv_obj_t *row, const char *icon, uint32_t icon_color, const char *text);

/* Cancels the actions of the list's rows (a window closing). */
void ds_wc_cancel_children(lv_obj_t *list);

/* A row in a window closes the window after opening; a tile row shows only the error. */
void ds_wc_modal_row_done(lv_obj_t *owner, const ds_action_result_t *res);

/*
 * Window with a note slot above a list (a stale message), content parent returned by
 * ds_modal_open; NULL when the window cannot open. note and list are set on success.
 */
lv_obj_t *ds_wc_modal_open(const char *title, lv_obj_t **note, lv_obj_t **list);

/* Stale note of a window: the topic's error message above the list, hidden otherwise. */
void ds_wc_modal_note(lv_obj_t *note, const ds_model_t *m, ds_topic_t t, bool stale);

#endif /* DS_W_COMM_UTIL_H */
