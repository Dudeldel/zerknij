/*
 * Shared parts of the carousel screens (Start, Communication, Work): actions
 * attached to objects, card headers, list rows, panels with an unavailable-topic
 * card and local time of events.
 */
#ifndef DS_SCR_UTIL_H
#define DS_SCR_UTIL_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "lvgl.h"
#include "model/ds_model.h"
#include "model/ds_proto.h"
#include "ui/ds_ui.h"

/* Tile margin and gap between cards. */
#define DS_SCR_PAD 14
#define DS_SCR_GAP 12

/* --- Actions attached to an object ----------------------------------------- */

/* Look of an object during an action. */
typedef enum {
    DS_SCR_BUSY_NONE,    /* no change (e.g. a topic refresh) */
    DS_SCR_BUSY_DISABLE, /* LV_STATE_DISABLED (row, tile) */
    DS_SCR_BUSY_BUTTON   /* ds_action_button_set_busy (loading spinner) */
} ds_scr_busy_t;

/* Action result; owner is alive (a result for a deleted object does not arrive). */
typedef void (*ds_scr_done_fn)(lv_obj_t *owner, const ds_action_result_t *res);

/*
 * Sends an action attached to owner (at most one at a time per object). Until
 * the result owner is busy, and deleting owner cancels the action
 * (ds_ui_cancel in LV_EVENT_DELETE). The result may arrive synchronously, before
 * the return. done NULL: the error goes to ds_toast_error. false when owner already has
 * an action in progress or params_json is NULL (nothing was sent then).
 */
bool ds_scr_action(lv_obj_t *owner, ds_scr_busy_t busy, const char *name, const char *params_json,
                   ds_scr_done_fn done);

/* owner has an action in progress. */
bool ds_scr_action_pending(lv_obj_t *owner);

/* Cancels the action of owner (without a result) and clears the "in progress" state. */
void ds_scr_action_cancel(lv_obj_t *owner);

/* Action error as a red tile; true on success. */
bool ds_scr_check_result(const ds_action_result_t *res);

/*
 * Parameters {"k1":"v1"} or {"k1":"v1","k2":"v2"} from cJSON (freed by the caller
 * with cJSON_free; NULL when out of memory).
 */
char *ds_scr_params1(const char *k1, const char *v1);
char *ds_scr_params2(const char *k1, const char *v1, const char *k2, const char *v2);

/* source.refresh {topic} attached to owner and the "Odświeżanie…" notification. */
void ds_scr_refresh(lv_obj_t *owner, ds_topic_t t);

/* --- Time ---------------------------------------------------------------------- */

/* Now: clock.epoch from the model, and without it ds_platform_epoch. */
int64_t ds_scr_now(const ds_model_t *m);

/* Local time "HH:MM" of epoch, with the zone from clock.iso (ds_fmt_offset_s, no localtime). */
void ds_scr_hhmm(const ds_model_t *m, int64_t epoch, char out[6]);

/* Number of days since 1970-01-01 for the date "YYYY-MM-DD"; false for a bad date. */
bool ds_scr_date_days(const char *date, int32_t *out);

/* Local day (days since 1970-01-01) of epoch, with the zone from clock.iso. */
int32_t ds_scr_local_day(const ds_model_t *m, int64_t epoch);

/* Today's local day: from clock.date, and without it from ds_scr_now. */
int32_t ds_scr_today(const ds_model_t *m);

/*
 * Task due date ("YYYY-MM-DD") relative to today: "Po terminie" (DS_C_DANGER),
 * "Dziś" (DS_C_ACCENT_DARK), "Jutro" or a date such as "9 października"
 * (DS_C_MUTED). A bad or empty date: an empty string.
 */
void ds_scr_due_text(const ds_model_t *m, const char *due, char *out, size_t cap,
                     uint32_t *color);

/* Number rounded to an integer and clamped to [lo, hi] (NaN: 0 within the range). */
int32_t ds_scr_round(double v, int32_t lo, int32_t hi);

/* Temperature rounded to a degree, e.g. "13°" or "-3°" (clamped to ±999). */
void ds_scr_temp(char *out, size_t cap, double c);

/* --- Widgets ------------------------------------------------------------------- */

/* Empty container without a style: not clickable, no scrolling. */
lv_obj_t *ds_scr_box(lv_obj_t *parent);

/* Label with a font and color (0xRRGGBB). */
lv_obj_t *ds_scr_label(lv_obj_t *parent, const lv_font_t *font, uint32_t color, const char *text);

/*
 * One line with an ellipsis: LV_LABEL_LONG_MODE_DOTS and the height of one
 * line of the label's font (with height by content LVGL wraps the text).
 */
void ds_scr_one_line(lv_obj_t *label);

/* Label on one line across the full width, with an ellipsis. */
lv_obj_t *ds_scr_label_dots(lv_obj_t *parent, const lv_font_t *font, uint32_t color,
                            const char *text);

/* Pill with text (e.g. counter, state). */
lv_obj_t *ds_scr_pill(lv_obj_t *parent, const char *text, uint32_t bg, uint32_t fg);

/* Clickable list row (flex column) with a pressed background and dimming while in progress. */
lv_obj_t *ds_scr_row(lv_obj_t *parent);

/*
 * Row with an action: cb on LV_EVENT_SHORT_CLICKED with user_data = index, events
 * pass through to the parent (long-pressing a row refreshes the tile, does not run
 * the action). active false (e.g. empty id): the row is inactive.
 */
lv_obj_t *ds_scr_action_row(lv_obj_t *parent, bool active, lv_event_cb_t cb, uint32_t index);

/* Vertically scrollable list (flex column), grows to fill the rest of the parent. */
lv_obj_t *ds_scr_list(lv_obj_t *parent);

/*
 * Rebuilding a list while keeping the scroll position: ds_scr_list_begin remembers
 * the position and clears the list, ds_scr_list_end restores the position (within the bounds
 * of the new content).
 */
int32_t ds_scr_list_begin(lv_obj_t *list);
void ds_scr_list_end(lv_obj_t *list, int32_t scroll_y);

/* Note (grey card without a shadow): icon, title and a wrapped message. */
lv_obj_t *ds_scr_note(lv_obj_t *parent, const char *icon, const char *title, const char *message);

/* Text instead of an empty list (icon and text centered). */
lv_obj_t *ds_scr_empty(lv_obj_t *parent, const char *icon, const char *text);

/* Card header: source icon, title, "stale" mark and counter. */
typedef struct {
    lv_obj_t *box;
    lv_obj_t *title;
    lv_obj_t *stale;
    lv_obj_t *count;
} ds_scr_header_t;

void ds_scr_header_create(ds_scr_header_t *h, lv_obj_t *parent, const char *icon, uint32_t color,
                          const char *title);

/* Mark for stale, counter > 0 visible (otherwise hidden). */
void ds_scr_header_set(ds_scr_header_t *h, ds_topic_view_t view, int32_t count);

/*
 * Topic panel: a container (slot) with a data card or a grey card of an
 * unavailable topic across the full height. Long-pressing the card or the grey card
 * refreshes the topic (action attached to the slot).
 */
typedef struct {
    lv_obj_t *slot;
    lv_obj_t *card;
    lv_obj_t *unavailable;
    ds_topic_t topic;
    const char *title;
} ds_scr_panel_t;

/* Slot and card (flex column, card style); long-press on the card: source.refresh. */
void ds_scr_panel_create(ds_scr_panel_t *p, lv_obj_t *parent, ds_topic_t topic, const char *title);

/*
 * Panel topic view: for an unavailable one a grey card instead of the data card.
 * The same as ds_scr_panel_show(p, m, ds_ui_topic_view(m, p->topic), p->topic).
 */
ds_topic_view_t ds_scr_panel_update(ds_scr_panel_t *p, const ds_model_t *m);

/*
 * Like ds_scr_panel_update, but the view and the topic of the grey card (error message)
 * are supplied by the caller, e.g. a tile with two sources. With view UNAVAILABLE the topic
 * card_topic must have an UNAVAILABLE view (otherwise the slot stays empty).
 * Long-press still refreshes p->topic.
 */
void ds_scr_panel_show(ds_scr_panel_t *p, const ds_model_t *m, ds_topic_view_t view,
                       ds_topic_t card_topic);

/* Object (e.g. a header) refreshes the panel topic on long-press. */
void ds_scr_panel_hold_to_refresh(ds_scr_panel_t *p, lv_obj_t *obj);

#endif /* DS_SCR_UTIL_H */
