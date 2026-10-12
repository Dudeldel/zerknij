/*
 * Top bar (44 px, part of the ds_ui singleton): time and date, source
 * counters with badges, macros icon, weather, microphone button and
 * connection dot.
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

/* Topics shown on the bar (the Chat counter is the sum of chat and discord). */
#define DS_BAR_TOPICS                                                                     \
    (DS_TOPIC_BIT(DS_T_CLOCK) | DS_TOPIC_BIT(DS_T_WEATHER) | DS_TOPIC_BIT(DS_T_MAIL) |   \
     DS_TOPIC_BIT(DS_T_CHAT) | DS_TOPIC_BIT(DS_T_MESSENGERS) | DS_TOPIC_BIT(DS_T_JIRA) | \
     DS_TOPIC_BIT(DS_T_BITBUCKET) | DS_TOPIC_BIT(DS_T_MIC) | DS_TOPIC_BIT(DS_T_DISCORD))

/* Creates the bar at the top of parent (parent's width, height DS_UI_BAR_H). */
lv_obj_t *ds_bar_create(lv_obj_t *parent);

/* Refreshes the elements matching changed. */
void ds_bar_update(const ds_model_t *m, uint32_t changed);

/* Connection dot: green or red. */
void ds_bar_set_connected(bool connected);

/* Counter (clickable container, a tap scrolls to the source screen). */
lv_obj_t *ds_bar_counter(ds_bar_counter_t c);

/* Counter badge (label). */
lv_obj_t *ds_bar_counter_badge(ds_bar_counter_t c);

/* Macros icon (clickable container without a badge, a tap scrolls to the Macros screen). */
lv_obj_t *ds_bar_macros_button(void);

/* Microphone button (mic.toggle_mute; LV_STATE_DISABLED while in progress). */
lv_obj_t *ds_bar_mic_button(void);

#endif /* DS_BAR_H */
