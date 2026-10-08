/* Wspólne widgety ekranów: karty, ikony źródeł, odznaki, przyciski akcji. */
#ifndef DS_WIDGETS_H
#define DS_WIDGETS_H

#include <stdbool.h>
#include <stdint.h>

#include "lvgl.h"

/* Karta ze stylem ds_style_card, rozmiar według zawartości, bez przewijania. */
lv_obj_t *ds_card_create(lv_obj_t *parent);

/*
 * Ikona źródła: zaokrąglony kwadrat size×size z gradientem od color (0xRRGGBB)
 * do color przyciemnionego o 15% i białym glifem icon (DS_ICON_*). Dzieci
 * (np. odznaka) mogą wystawać poza kwadrat.
 */
lv_obj_t *ds_source_icon_create(lv_obj_t *parent, const char *icon, uint32_t color,
                                int32_t size);

/* Odznaka z licznikiem (etykieta); po utworzeniu ukryta, liczbę ustawia ds_badge_set. */
lv_obj_t *ds_badge_create(lv_obj_t *parent);
/* Liczba na odznace: 0 i mniej ukrywa (z pustym tekstem), powyżej 99 pokazuje „99+”. */
void ds_badge_set(lv_obj_t *badge, int32_t count);

/* Przycisk akcji z ikoną (DS_ICON_* albo NULL) i tekstem. */
lv_obj_t *ds_action_button_create(lv_obj_t *parent, const char *icon, const char *text);
/* W trakcie: kółko ładowania zamiast ikony i stan LV_STATE_DISABLED. */
void ds_action_button_set_busy(lv_obj_t *btn, bool busy);

/* Znacznik „nieaktualne” (stan stale): ikona HISTORY w kolorze DS_C_MUTED. */
lv_obj_t *ds_stale_mark_create(lv_obj_t *parent);

/*
 * Szara karta tematu w stanie error albo disabled: tytuł i krótki opis,
 * szerokość 100% rodzica.
 */
lv_obj_t *ds_unavailable_card_create(lv_obj_t *parent, const char *title, const char *message);

#endif /* DS_WIDGETS_H */
