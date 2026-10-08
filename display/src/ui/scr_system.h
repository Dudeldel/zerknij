/*
 * Ekran Komputer (temat system): wykresy obciążenia CPU, zużycia RAM,
 * temperatury CPU i ruchu sieciowego z ostatnich 2 minut, zajętość dysku
 * i dwie listy top 3 procesów. Aktualizacja co 2 s w miejscu, bez tworzenia
 * i usuwania obiektów LVGL.
 */
#ifndef DS_SCR_SYSTEM_H
#define DS_SCR_SYSTEM_H

#include "lvgl.h"
#include "ui/ds_ui.h"

typedef enum {
    DS_SCR_SYSTEM_CPU,
    DS_SCR_SYSTEM_RAM,
    DS_SCR_SYSTEM_TEMP,
    DS_SCR_SYSTEM_NET
} ds_scr_system_chart_t;

/* Ekran do ds_ui_register_screen(DS_SCR_SYSTEM, …); tematy system i session. */
const ds_screen_ops_t *ds_scr_system_ops(void);

/* Wykres karty (dla testów); NULL, gdy kart nie ma (widok UNAVAILABLE albo EMPTY). */
lv_obj_t *ds_scr_system_chart(ds_scr_system_chart_t which);

#endif /* DS_SCR_SYSTEM_H */
