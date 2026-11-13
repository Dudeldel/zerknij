#include "ui/w_work_util.h"

#include <stdio.h>
#include <string.h>

#include "assets/ds_fonts.h"
#include "cJSON.h"
#include "ui/ds_theme.h"
#include "ui/ds_toast.h"
#include "ui/ds_widgets.h"

ds_topic_view_t w_view_of(const ds_model_t *m, const char *topic)
{
    if (m == NULL || topic == NULL) {
        return DS_VIEW_EMPTY;
    }
    switch (ds_model_status(m, topic)) {
    case DS_ST_OK:
        return DS_VIEW_DATA;
    case DS_ST_STALE:
        return DS_VIEW_STALE;
    case DS_ST_ERROR:
    case DS_ST_DISABLED:
        return DS_VIEW_UNAVAILABLE;
    default:
        return DS_VIEW_EMPTY;
    }
}

bool w_view_has_data(ds_topic_view_t v)
{
    return v == DS_VIEW_DATA || v == DS_VIEW_STALE;
}

bool w_col_touched(const w_col_t *c, const ds_model_t *m, ds_slot_mask_t changed)
{
    if (c->topic == NULL) {
        return changed == DS_SLOT_MASK_ALL;
    }
    return ds_model_changed(m, changed, c->topic);
}

void w_col_refresh(w_col_t *c)
{
    if (c->topic == NULL || ds_scr_action_pending(c->slot)) {
        return;
    }
    char *params = ds_scr_params1("topic", c->topic);
    /* Information only when the action is waiting for a result (an error shows its own tile). */
    if (ds_scr_action(c->slot, DS_SCR_BUSY_NONE, "source.refresh", params, NULL) &&
        ds_scr_action_pending(c->slot)) {
        ds_toast_info(c->topic, "Odświeżanie…");
    }
    cJSON_free(params);
}

static void on_long_pressed(lv_event_t *e)
{
    w_col_refresh(lv_event_get_user_data(e));
}

/* A long press on the object (card, grey card, a list row through the bubble) refreshes. */
static void hold_to_refresh(w_col_t *c, lv_obj_t *obj)
{
    lv_obj_set_clickable(obj, true);
    lv_obj_add_event_cb(obj, on_long_pressed, LV_EVENT_LONG_PRESSED, c);
}

void w_col_create(w_col_t *c, lv_obj_t *parent, const char *topic, const char *title,
                  const char *icon, uint32_t color, void *list_user)
{
    memset(c, 0, sizeof(*c));
    c->topic = topic;
    c->title = title;
    c->slot = ds_scr_box(parent);
    lv_obj_set_size(c->slot, LV_PCT(100), LV_PCT(100));
    lv_obj_set_overflow_visible(c->slot, true);

    c->card = ds_card_create(c->slot);
    lv_obj_set_size(c->card, LV_PCT(100), LV_PCT(100));
    lv_obj_set_flex_flow(c->card, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_style_pad_all(c->card, 12, 0);
    lv_obj_set_style_pad_hor(c->card, 8, 0);
    lv_obj_set_style_pad_bottom(c->card, 6, 0);
    lv_obj_set_style_pad_row(c->card, 4, 0);
    hold_to_refresh(c, c->card);

    ds_scr_header_create(&c->head, c->card, icon, color, title);
    lv_obj_set_style_pad_hor(c->head.box, 4, 0);
    c->list = ds_scr_list(c->card);
    lv_obj_set_user_data(c->list, list_user);
    /* A long press on a row passes to the card: column refresh. */
    lv_obj_set_event_bubble(c->list, true);
}

ds_topic_view_t w_col_show(w_col_t *c, const ds_model_t *m, int32_t count)
{
    ds_topic_view_t view = w_view_of(m, c->topic);
    if (c->unavailable != NULL) {
        lv_obj_delete(c->unavailable);
        c->unavailable = NULL;
    }
    const char *message = NULL;
    if (c->topic == NULL) {
        message = "Wyłączone w configu";
        view = DS_VIEW_UNAVAILABLE;
    } else if (view == DS_VIEW_UNAVAILABLE) {
        const ds_topic_meta_t *meta = ds_model_meta(m, c->topic);
        if (meta != NULL && meta->status == DS_ST_DISABLED) {
            message = "Wyłączone w configu";
        } else {
            message = meta != NULL && meta->error[0] != '\0' ? meta->error : "Błąd źródła";
        }
    }
    if (message != NULL) {
        c->unavailable = ds_unavailable_card_create(c->slot, c->title, message);
        lv_obj_set_height(c->unavailable, LV_PCT(100));
        if (c->topic != NULL) {
            hold_to_refresh(c, c->unavailable);
        }
    }
    lv_obj_set_hidden(c->card, view == DS_VIEW_UNAVAILABLE);
    ds_scr_header_set(&c->head, view, count);
    if (!w_view_has_data(view)) {
        lv_obj_clean(c->list);
    }
    return view;
}

lv_obj_t *w_label_2lines(lv_obj_t *parent, const char *text)
{
    lv_obj_t *l = ds_scr_label(parent, &ds_font_16, DS_C_TEXT, text);
    lv_obj_set_width(l, LV_PCT(100));
    lv_label_set_long_mode(l, LV_LABEL_LONG_MODE_DOTS);
    lv_obj_set_style_max_height(l, 2 * lv_font_get_line_height(&ds_font_16), 0);
    return l;
}

void w_group_header(lv_obj_t *list, const char *name, int32_t count)
{
    lv_obj_t *h = ds_scr_box(list);
    lv_obj_set_width(h, LV_PCT(100));
    lv_obj_set_flex_flow(h, LV_FLEX_FLOW_ROW);
    lv_obj_set_flex_align(h, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_column(h, 6, 0);
    lv_obj_set_style_pad_top(h, 6, 0);
    lv_obj_set_style_pad_left(h, 8, 0);
    lv_obj_t *l = ds_scr_label(h, &ds_font_16, DS_C_MUTED, name);
    ds_scr_one_line(l);
    lv_obj_set_style_max_width(l, 180, 0);
    if (count >= 0) {
        char n[16];
        snprintf(n, sizeof(n), "%d", (int)count);
        ds_scr_pill(h, n, DS_C_CHIP, DS_C_MUTED);
    }
}
