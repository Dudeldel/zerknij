/*
 * Shared parts of the Start widgets (meeting_next, meetings_today, weather_now,
 * weather_hours; layouts plan E4): topic views by name, the calendar rules of the Start
 * screen (today, countdown, join) and the weather hour strip.
 */
#ifndef W_START_UTIL_H
#define W_START_UTIL_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "lvgl.h"
#include "model/ds_layout.h"
#include "model/ds_model.h"
#include "ui/ds_ui.h"
#include "ui/scr_util.h"

/* View of a topic by name (a NULL or unknown name is DS_VIEW_EMPTY). */
ds_topic_view_t ds_wstart_view(const ds_model_t *m, const char *topic);

/* Grey card for a topic in the error or disabled state (NULL for other states). */
lv_obj_t *ds_wstart_unavailable(lv_obj_t *parent, const ds_model_t *m, const char *topic,
                                const char *title);

/* --- Calendar -------------------------------------------------------------------- */

const ds_calendar_event_t *ds_wstart_find_event(const ds_calendar_t *cal, const char *id);
bool ds_wstart_ongoing(const ds_calendar_event_t *ev, int64_t now);
/* "trwa", "za N min", "za N h", "za N h M min" or "zakończone". */
void ds_wstart_countdown(char *out, size_t cap, const ds_calendar_event_t *ev, int64_t now);
/* Today's: starts today (local date) or has been going on since yesterday. */
bool ds_wstart_is_today(const ds_model_t *m, const ds_calendar_event_t *ev, int64_t now,
                        int32_t today);
int ds_wstart_count_today(const ds_model_t *m, const ds_calendar_t *cal, int64_t now,
                          int32_t today);
/* meet.join for an event id attached to owner (busy look as given); the result toast. */
void ds_wstart_join(lv_obj_t *owner, ds_scr_busy_t busy, const char *event_id);

/* --- Weather hours --------------------------------------------------------------- */

/* Empty horizontally scrollable strip for the hour items. */
lv_obj_t *ds_wstart_hours_create(lv_obj_t *parent);
/* Rebuilds the strip from w (NULL: empty). */
void ds_wstart_hours_fill(lv_obj_t *strip, const ds_model_t *m, const ds_weather_t *w);

/* The widget's first layout topic (NULL: the topic is off). */
const char *ds_wstart_topic(const ds_layout_t *l, const ds_layout_widget_t *cfg);

#endif /* W_START_UTIL_H */
