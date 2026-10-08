/*
 * Ekran Makra (macros): ulubione makra w siatce dwóch kolumn z wynikiem
 * ostatniego uruchomienia i kafel „Wszystkie”, który otwiera popup na cały
 * ekran z kaflami wszystkich makr. Dotyk: macro.run {id}; wynik z polem text
 * w oknie z nazwą makra, błąd kroku jako czerwone powiadomienie.
 */
#ifndef DS_SCR_MACROS_H
#define DS_SCR_MACROS_H

#include "lvgl.h"
#include "ui/ds_ui.h"

/* Ekran do ds_ui_register_screen(DS_SCR_MACROS, …). */
const ds_screen_ops_t *ds_scr_macros_ops(void);

/* Kafel ulubionego makra (dla testów); NULL, gdy makro nie jest ulubione albo go nie ma. */
lv_obj_t *ds_scr_macros_button(const char *id);

/* Kafel „Wszystkie” (dla testów); NULL, gdy brak makr. */
lv_obj_t *ds_scr_macros_all_button(void);

/* Kafel makra w otwartym popupie „Wszystkie” (dla testów); NULL bez popupu albo makra. */
lv_obj_t *ds_scr_macros_board_tile(const char *id);

#endif /* DS_SCR_MACROS_H */
