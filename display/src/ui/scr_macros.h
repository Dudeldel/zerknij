/*
 * Macros screen (macros): favorite macros in a two-column grid with the result of
 * the last run and a "Wszystkie" (All) tile that opens a full-screen
 * popup with tiles of all macros. Touch: macro.run {id}; a result with a text field
 * in a window with the macro name, a step error as a red notification.
 */
#ifndef DS_SCR_MACROS_H
#define DS_SCR_MACROS_H

#include "lvgl.h"
#include "ui/ds_ui.h"

/* Screen for ds_ui_register_screen(DS_SCR_MACROS, …). */
const ds_screen_ops_t *ds_scr_macros_ops(void);

/* Tile of a favorite macro (for tests); NULL when the macro is not a favorite or does not exist. */
lv_obj_t *ds_scr_macros_button(const char *id);

/* "Wszystkie" tile (for tests); NULL when there are no macros. */
lv_obj_t *ds_scr_macros_all_button(void);

/* Macro tile in the open "Wszystkie" popup (for tests); NULL without the popup or macro. */
lv_obj_t *ds_scr_macros_board_tile(const char *id);

#endif /* DS_SCR_MACROS_H */
