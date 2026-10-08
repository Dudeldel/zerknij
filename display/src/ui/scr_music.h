/*
 * Ekran Muzyka (media, mic): okładka 240×240, tytuł, wykonawca, album,
 * przyciski odtwarzania i przełącznik mikrofonu.
 *
 * Okładka: przy zmianie media.art_url ds_ui_fetch_art, JPG albo PNG
 * dekodowane z pamięci (ds_art). Stara okładka jest zwalniana przy nowej,
 * przy braku adresu, blokadzie, rozłączeniu i usunięciu ekranu.
 */
#ifndef DS_SCR_MUSIC_H
#define DS_SCR_MUSIC_H

#include <stdbool.h>

#include "lvgl.h"
#include "ui/ds_ui.h"

#define DS_SCR_MUSIC_ART_SIZE 240

typedef enum { DS_SCR_MUSIC_PREV, DS_SCR_MUSIC_PLAY, DS_SCR_MUSIC_NEXT } ds_scr_music_button_t;

/* Ekran do ds_ui_register_screen(DS_SCR_MUSIC, …). */
const ds_screen_ops_t *ds_scr_music_ops(void);

/* Dla testów: przyciski, przełącznik mikrofonu i stan okładki. */
lv_obj_t *ds_scr_music_button(ds_scr_music_button_t b);
lv_obj_t *ds_scr_music_mic_switch(void);
bool ds_scr_music_has_art(void);
lv_obj_t *ds_scr_music_art_image(void);

#endif /* DS_SCR_MUSIC_H */
