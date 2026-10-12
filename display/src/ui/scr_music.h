/*
 * Music screen (media, mic): 240×240 cover art, title, artist, album,
 * playback buttons and a microphone toggle.
 *
 * Cover art: on a media.art_url change ds_ui_fetch_art, JPG or PNG
 * decoded from memory (ds_art). The old cover art is freed when there is a new one,
 * when the address is missing, on lock, disconnect and screen removal.
 */
#ifndef DS_SCR_MUSIC_H
#define DS_SCR_MUSIC_H

#include <stdbool.h>

#include "lvgl.h"
#include "ui/ds_ui.h"

#define DS_SCR_MUSIC_ART_SIZE 240

typedef enum { DS_SCR_MUSIC_PREV, DS_SCR_MUSIC_PLAY, DS_SCR_MUSIC_NEXT } ds_scr_music_button_t;

/* Screen for ds_ui_register_screen(DS_SCR_MUSIC, …). */
const ds_screen_ops_t *ds_scr_music_ops(void);

/* For tests: buttons, microphone toggle and cover art state. */
lv_obj_t *ds_scr_music_button(ds_scr_music_button_t b);
lv_obj_t *ds_scr_music_mic_switch(void);
bool ds_scr_music_has_art(void);
lv_obj_t *ds_scr_music_art_image(void);

#endif /* DS_SCR_MUSIC_H */
