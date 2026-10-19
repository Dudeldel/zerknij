/*
 * Screen carousel (part of the ds_ui singleton): an lv_tileview with seven
 * horizontal tiles, a screen strip with icons (a tap scrolls to the screen)
 * and automatic advance.
 */
#ifndef DS_CAROUSEL_H
#define DS_CAROUSEL_H

#include <stdbool.h>
#include <stdint.h>

#include "lvgl.h"
#include "ui/ds_ui.h"

/* Creates the carousel under the bar (tiles and screen strip); returns the container. */
lv_obj_t *ds_carousel_create(lv_obj_t *parent, uint32_t now_ms);

/* Tile of screen s (800×DS_UI_TILE_H). */
lv_obj_t *ds_carousel_tile(ds_screen_t s);

/* Screen strip tile for screen s (the current one has LV_STATE_CHECKED); NULL when out of range. */
lv_obj_t *ds_carousel_tab(ds_screen_t s);

/* Redraws the tab of screen s with the current ds_ui_screen_icon and ds_ui_screen_color. */
void ds_carousel_refresh_tab(ds_screen_t s);

/* Tileview (for tests and finger swiping). */
lv_obj_t *ds_carousel_view(void);

void ds_carousel_show(ds_screen_t s, bool anim);
ds_screen_t ds_carousel_current(void);

/*
 * Automatic advance to the next tile (with wraparound) when DS_UI_AUTO_ADVANCE_MS has
 * passed since the last tile change and paused is false.
 */
void ds_carousel_tick(uint32_t now_ms, bool paused);

#endif /* DS_CAROUSEL_H */
