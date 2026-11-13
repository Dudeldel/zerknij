/*
 * Shared parts of the Work widgets (jira, bitbucket, tasks; layouts plan E6): a card with a
 * header and a scrollable list that refreshes its topic on a long press, or the grey card of
 * an unavailable topic in its place.
 */
#ifndef DS_W_WORK_UTIL_H
#define DS_W_WORK_UTIL_H

#include <stdbool.h>
#include <stdint.h>

#include "lvgl.h"
#include "model/ds_model.h"
#include "ui/ds_ui.h"
#include "ui/scr_util.h"

typedef struct {
    /* Fills the widget's box; the owner of the refresh action (survives list rebuilds). */
    lv_obj_t *slot;
    lv_obj_t *card;
    lv_obj_t *unavailable;
    ds_scr_header_t head;
    lv_obj_t *list;
    /* The widget's topic (layout memory, valid until the widget is destroyed); NULL: off. */
    const char *topic;
    const char *title;
} w_col_t;

/*
 * Builds the column in parent (the widget's box). list's user data is set to list_user (the
 * widget state), so a row handler finds it from the row's parent. topic NULL: the widget has
 * no topic, w_col_show draws "Wyłączone w configu".
 */
void w_col_create(w_col_t *c, lv_obj_t *parent, const char *topic, const char *title,
                  const char *icon, uint32_t color, void *list_user);

/* View of a topic by name (DS_VIEW_EMPTY for NULL or a topic without state). */
ds_topic_view_t w_view_of(const ds_model_t *m, const char *topic);

/* DS_VIEW_DATA or DS_VIEW_STALE. */
bool w_view_has_data(ds_topic_view_t v);

/*
 * Shows the topic's state: the data card (header with its counter and stale mark), or the
 * unavailable card instead of it. Returns the view; the list is emptied unless the view has
 * data, which the caller then fills.
 */
ds_topic_view_t w_col_show(w_col_t *c, const ds_model_t *m, int32_t count);

/* The change mask touches the widget's topic (a full refresh always does). */
bool w_col_touched(const w_col_t *c, const ds_model_t *m, ds_slot_mask_t changed);

/* source.refresh for the widget's topic, attached to the slot, with the "Odświeżanie…" notice. */
void w_col_refresh(w_col_t *c);

/* Text up to two lines with an ellipsis. */
lv_obj_t *w_label_2lines(lv_obj_t *parent, const char *text);

/* Group header in a list: name and optional counter (count < 0: none). */
void w_group_header(lv_obj_t *list, const char *name, int32_t count);

#endif /* DS_W_WORK_UTIL_H */
