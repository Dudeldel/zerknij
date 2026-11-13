/*
 * Widget "macros" (layouts spec §8, topic macros): favourite macros (the topic's favorites,
 * otherwise the first three) with the result of their last run and the "Wszystkie" tile,
 * which opens a full-screen popup with tiles of all macros (6 columns, at most 24).
 *
 * Size: two columns from 500 px of width (four grid columns), otherwise one; as many rows
 * as fit with tiles at least 72 px high. The favourites shown are the first ones that fit
 * next to "Wszystkie": at 2×2 and 3×2 one, from 2×3 two, from 2×4 and 4×2 all three.
 *
 * Touch: macro.run {id} (request numbers in user); pending actions are kept by macro id, so
 * they survive a rebuild and closing the popup, and are cancelled only when the widget is
 * destroyed. A result with a text field opens a window titled with the macro name, a step
 * error is a red notification.
 */
#ifndef DS_W_MACROS_H
#define DS_W_MACROS_H

#include "lvgl.h"
#include "ui/ds_widget.h"

const ds_widget_type_t *ds_w_macros_type(void);

/* For tests: a favourite's tile (NULL when not shown), the "Wszystkie" tile (NULL without
 * macros) and a tile of the open popup (NULL without the popup or the macro). */
lv_obj_t *ds_w_macros_button(lv_obj_t *box, const char *id);
lv_obj_t *ds_w_macros_all_button(lv_obj_t *box);
lv_obj_t *ds_w_macros_board_tile(lv_obj_t *box, const char *id);

#endif /* DS_W_MACROS_H */
