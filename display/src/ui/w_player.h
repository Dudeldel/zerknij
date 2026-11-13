/*
 * Widget "player" (layouts spec §8, topic media): cover art on the left, title, artist,
 * album and the playback buttons on the right, as on the former Music screen. Below five
 * columns a compact arrangement (a 180 px cover, no side margins). An unavailable topic
 * shows the grey "Muzyka" card in the buttons' place.
 *
 * Cover art: on an art_url change ds_ui_fetch_art with a request number in user; the result
 * of an older request is ignored. The cover is freed on a new one, without a URL, on lock,
 * on disconnect and when the widget is destroyed (per instance).
 */
#ifndef DS_W_PLAYER_H
#define DS_W_PLAYER_H

#include <stdbool.h>

#include "lvgl.h"
#include "ui/ds_widget.h"

typedef enum { DS_W_PLAYER_PREV, DS_W_PLAYER_PLAY, DS_W_PLAYER_NEXT } ds_w_player_button_t;

const ds_widget_type_t *ds_w_player_type(void);

/* For tests: the widget drawn in box (its button, its cover and the cover image). */
lv_obj_t *ds_w_player_button(lv_obj_t *box, ds_w_player_button_t b);
bool ds_w_player_has_art(lv_obj_t *box);
lv_obj_t *ds_w_player_art_image(lv_obj_t *box);

#endif /* DS_W_PLAYER_H */
