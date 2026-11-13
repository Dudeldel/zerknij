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
#include "model/ds_layout.h"
#include "model/ds_model.h"

/*
 * Creates the bar at the top of parent (parent's width, height DS_UI_BAR_H) without
 * counters and with the macros button hidden (they come from the layout).
 */
lv_obj_t *ds_bar_create(lv_obj_t *parent);

/*
 * The counters become l->bar's entries in order (kind OTHER skipped): typed kinds count
 * their topic (chats: chat and discord), COUNTER reads the view in its
 * topic (ds_model_count) with the icon and color of its screen (a neutral dashboard icon
 * without one). A tap shows the entry's screen (nothing for -1); the macros button shows
 * l->macros_screen and is hidden for -1. NULL: no counters, no macros button. The screens'
 * look (ds_ui_screen_icon) must already be the layout's. Counters show nothing until the
 * next ds_bar_update.
 */
void ds_bar_set_layout(const ds_layout_t *l);

/*
 * Refreshes the elements whose topics' slots are in changed: clock, weather,
 * the counters (Chat is the sum of chat and discord) and mic.
 */
void ds_bar_update(const ds_model_t *m, ds_slot_mask_t changed);

/* Connection dot: green or red. */
void ds_bar_set_connected(bool connected);

/* Number of counters on the bar. */
int ds_bar_counter_count(void);

/* Counter i in bar order (clickable container, a tap scrolls to its screen); NULL out of range. */
lv_obj_t *ds_bar_counter(int i);

/* Badge (label) of counter i; NULL out of range. */
lv_obj_t *ds_bar_counter_badge(int i);

/* Macros icon (clickable container without a badge, a tap scrolls to the macros screen). */
lv_obj_t *ds_bar_macros_button(void);

/* Microphone button (mic.toggle_mute; LV_STATE_DISABLED while in progress). */
lv_obj_t *ds_bar_mic_button(void);

#endif /* DS_BAR_H */
