/*
 * Karuzela ekranów (część singletonu ds_ui): lv_tileview z siedmioma
 * kaflami w poziomie, pasek ekranów z ikonami (dotknięcie przewija na ekran)
 * i automatyczne przejście.
 */
#ifndef DS_CAROUSEL_H
#define DS_CAROUSEL_H

#include <stdbool.h>
#include <stdint.h>

#include "lvgl.h"
#include "ui/ds_ui.h"

/* Tworzy karuzelę pod paskiem (kafle i pasek ekranów); zwraca kontener. */
lv_obj_t *ds_carousel_create(lv_obj_t *parent, uint32_t now_ms);

/* Kafel ekranu s (800×DS_UI_TILE_H). */
lv_obj_t *ds_carousel_tile(ds_screen_t s);

/* Kafel pasa ekranów dla ekranu s (bieżący ma stan LV_STATE_CHECKED); NULL poza zakresem. */
lv_obj_t *ds_carousel_tab(ds_screen_t s);

/* Tileview (dla testów i przesunięcia palcem). */
lv_obj_t *ds_carousel_view(void);

void ds_carousel_show(ds_screen_t s, bool anim);
ds_screen_t ds_carousel_current(void);

/*
 * Automatyczne przejście na następny kafel (z zawinięciem), gdy od
 * ostatniej zmiany kafla minęło DS_UI_AUTO_ADVANCE_MS, a paused jest false.
 */
void ds_carousel_tick(uint32_t now_ms, bool paused);

#endif /* DS_CAROUSEL_H */
