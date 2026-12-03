/*
 * Screen carousel (part of the ds_ui singleton): an lv_tileview with one horizontal tile
 * per screen (at most DS_UI_MAX_SCREENS), a screen strip with icons (a tap scrolls to the
 * screen) and automatic advance. Screens are indices of the layout's screens.
 */
#ifndef DS_CAROUSEL_H
#define DS_CAROUSEL_H

#include <stdbool.h>
#include <stdint.h>

#include "lvgl.h"
#include "ui/ds_ui.h"

/* Creates the carousel under the bar (no tiles and tabs yet); returns the container. */
lv_obj_t *ds_carousel_create(lv_obj_t *parent, uint32_t now_ms);

/*
 * Rebuilds the carousel with n tiles (clamped to 0..DS_UI_MAX_SCREENS) and their tabs with
 * ds_ui_screen_icon and ds_ui_screen_color: the previous tileview and everything on its
 * tiles is deleted. Shows tile current (or the first when out of range) without animation.
 */
void ds_carousel_set_count(int n, int current);

/* Number of tiles. */
int ds_carousel_count(void);

/* Tile of screen s (800×DS_UI_TILE_H); NULL when out of range. */
lv_obj_t *ds_carousel_tile(int s);

/* Screen strip tile for screen s (the current one has LV_STATE_CHECKED); NULL when out of range. */
lv_obj_t *ds_carousel_tab(int s);

/* Tileview (for tests and finger swiping); a new one after ds_carousel_set_count. */
lv_obj_t *ds_carousel_view(void);

void ds_carousel_show(int s, bool anim);
/* Index of the active tile; -1 without tiles. */
int ds_carousel_current(void);

/*
 * Auto-advance: on, every interval_ms (0 counts as DS_UI_AUTO_ADVANCE_MS). The countdown
 * keeps running from the last tile change. ds_carousel_create starts it on, every
 * DS_UI_AUTO_ADVANCE_MS.
 */
void ds_carousel_set_advance(bool on, uint32_t interval_ms);

/*
 * Automatic advance to the next tile (with wraparound) when auto-advance is on, its
 * interval has passed since the last tile change and paused is false.
 */
void ds_carousel_tick(uint32_t now_ms, bool paused);

#endif /* DS_CAROUSEL_H */
