/*
 * Pasek u góry (44 px, część singletonu ds_ui): godzina i data, liczniki
 * źródeł z odznakami, ikona makr, pogoda, przycisk mikrofonu i kropka
 * połączenia.
 */
#ifndef DS_BAR_H
#define DS_BAR_H

#include <stdbool.h>
#include <stdint.h>

#include "lvgl.h"
#include "model/ds_model.h"

typedef enum {
    DS_BAR_MAIL,
    DS_BAR_CHAT,
    DS_BAR_MESSENGERS,
    DS_BAR_JIRA,
    DS_BAR_PRS,
    DS_BAR__COUNT
} ds_bar_counter_t;

/* Tematy pokazywane na pasku (licznik Chat to suma chat i discord). */
#define DS_BAR_TOPICS                                                                     \
    (DS_TOPIC_BIT(DS_T_CLOCK) | DS_TOPIC_BIT(DS_T_WEATHER) | DS_TOPIC_BIT(DS_T_MAIL) |   \
     DS_TOPIC_BIT(DS_T_CHAT) | DS_TOPIC_BIT(DS_T_MESSENGERS) | DS_TOPIC_BIT(DS_T_JIRA) | \
     DS_TOPIC_BIT(DS_T_BITBUCKET) | DS_TOPIC_BIT(DS_T_MIC) | DS_TOPIC_BIT(DS_T_DISCORD))

/* Tworzy pasek na górze parent (szerokość rodzica, wysokość DS_UI_BAR_H). */
lv_obj_t *ds_bar_create(lv_obj_t *parent);

/* Odświeża elementy pasujące do changed. */
void ds_bar_update(const ds_model_t *m, uint32_t changed);

/* Kropka połączenia: zielona albo czerwona. */
void ds_bar_set_connected(bool connected);

/* Licznik (kontener klikany, dotknięcie przewija na ekran źródła). */
lv_obj_t *ds_bar_counter(ds_bar_counter_t c);

/* Odznaka licznika (etykieta). */
lv_obj_t *ds_bar_counter_badge(ds_bar_counter_t c);

/* Ikona makr (kontener klikany bez odznaki, dotknięcie przewija na ekran Makra). */
lv_obj_t *ds_bar_macros_button(void);

/* Przycisk mikrofonu (mic.toggle_mute; w trakcie stan LV_STATE_DISABLED). */
lv_obj_t *ds_bar_mic_button(void);

#endif /* DS_BAR_H */
