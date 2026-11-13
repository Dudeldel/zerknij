#include "ui/w_start_util.h"

#include <stdio.h>
#include <string.h>

#include "assets/ds_fonts.h"
#include "assets/ds_weather_icons.h"
#include "cJSON.h"
#include "ui/ds_theme.h"
#include "ui/ds_toast.h"
#include "ui/ds_widgets.h"
#include "ui/scr_util.h"

#define HOUR_W 54
#define HOUR_ICON 40
/* Scale of the 64 px icon to HOUR_ICON (256 = 1:1). */
#define HOUR_ICON_SCALE (256 * HOUR_ICON / 64)

ds_topic_view_t ds_wstart_view(const ds_model_t *m, const char *topic)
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

lv_obj_t *ds_wstart_unavailable(lv_obj_t *parent, const ds_model_t *m, const char *topic,
                                const char *title)
{
    if (ds_wstart_view(m, topic) != DS_VIEW_UNAVAILABLE) {
        return NULL;
    }
    const ds_topic_meta_t *meta = ds_model_meta(m, topic);
    const char *message;
    if (meta->status == DS_ST_DISABLED) {
        message = "Wyłączone w configu";
    } else {
        message = meta->error[0] != '\0' ? meta->error : "Błąd źródła";
    }
    return ds_unavailable_card_create(parent, title, message);
}

const char *ds_wstart_topic(const ds_layout_t *l, const ds_layout_widget_t *cfg)
{
    return ds_layout_widget_topic(l, cfg, 0);
}

/* --- Calendar -------------------------------------------------------------------- */

const ds_calendar_event_t *ds_wstart_find_event(const ds_calendar_t *cal, const char *id)
{
    if (cal == NULL || id[0] == '\0') {
        return NULL;
    }
    for (uint8_t i = 0; i < cal->n_events; i++) {
        if (strcmp(cal->events[i].id, id) == 0) {
            return &cal->events[i];
        }
    }
    return NULL;
}

bool ds_wstart_ongoing(const ds_calendar_event_t *ev, int64_t now)
{
    return now >= ev->start && now < ev->end;
}

void ds_wstart_countdown(char *out, size_t cap, const ds_calendar_event_t *ev, int64_t now)
{
    if (ds_wstart_ongoing(ev, now)) {
        snprintf(out, cap, "trwa");
        return;
    }
    if (now >= ev->end && ev->end > 0) {
        snprintf(out, cap, "zakończone");
        return;
    }
    int64_t mins = (ev->start - now + 59) / 60;
    if (mins < 1) {
        mins = 1;
    }
    if (mins < 60) {
        snprintf(out, cap, "za %d min", (int)mins);
    } else if (mins % 60 == 0) {
        snprintf(out, cap, "za %d h", (int)(mins / 60));
    } else {
        snprintf(out, cap, "za %d h %d min", (int)(mins / 60), (int)(mins % 60));
    }
}

bool ds_wstart_is_today(const ds_model_t *m, const ds_calendar_event_t *ev, int64_t now,
                        int32_t today)
{
    return ds_scr_local_day(m, ev->start) == today || ds_wstart_ongoing(ev, now);
}

int ds_wstart_count_today(const ds_model_t *m, const ds_calendar_t *cal, int64_t now,
                          int32_t today)
{
    int n = 0;
    for (uint8_t i = 0; cal != NULL && i < cal->n_events; i++) {
        if (ds_wstart_is_today(m, &cal->events[i], now, today)) {
            n++;
        }
    }
    return n;
}

static void on_join_done(lv_obj_t *owner, const ds_action_result_t *res)
{
    (void)owner;
    if (!ds_scr_check_result(res)) {
        return;
    }
    /* autojoin false: meeting opened without automatic joining. */
    bool autojoin = true;
    cJSON *root = res->result_json != NULL ? cJSON_Parse(res->result_json) : NULL;
    cJSON *aj = cJSON_GetObjectItemCaseSensitive(root, "autojoin");
    if (cJSON_IsBool(aj)) {
        autojoin = cJSON_IsTrue(aj);
    }
    cJSON_Delete(root);
    if (!autojoin) {
        ds_toast_info("calendar", "Otwarto spotkanie");
    }
}

void ds_wstart_join(lv_obj_t *owner, ds_scr_busy_t busy, const char *event_id)
{
    char *params = ds_scr_params1("event_id", event_id);
    ds_scr_action(owner, busy, "meet.join", params, on_join_done);
    cJSON_free(params);
}

/* --- Weather hours --------------------------------------------------------------- */

lv_obj_t *ds_wstart_hours_create(lv_obj_t *parent)
{
    lv_obj_t *hours = lv_obj_create(parent);
    lv_obj_remove_style_all(hours);
    lv_obj_set_size(hours, LV_PCT(100), LV_SIZE_CONTENT);
    lv_obj_set_flex_flow(hours, LV_FLEX_FLOW_ROW);
    lv_obj_set_style_pad_column(hours, 4, 0);
    lv_obj_set_scroll_dir(hours, LV_DIR_HOR);
    lv_obj_set_scrollbar_mode(hours, LV_SCROLLBAR_MODE_OFF);
    lv_obj_set_clickable(hours, false);
    return hours;
}

static bool is_day_at(const ds_weather_t *w, int64_t t)
{
    if (w->today.sunrise <= 0 || w->today.sunset <= w->today.sunrise) {
        return w->is_day;
    }
    /* Sunrise and sunset from today moved to the day of hour t. */
    const int64_t day = 86400;
    int64_t shift = t - w->today.sunrise;
    int64_t days = shift >= 0 ? shift / day : -((-shift + day - 1) / day);
    int64_t rise = w->today.sunrise + days * day;
    return t >= rise && t < rise + (w->today.sunset - w->today.sunrise);
}

static void add_hour(lv_obj_t *strip, const ds_model_t *m, const ds_weather_t *w,
                     const ds_weather_hour_t *h)
{
    lv_obj_t *item = ds_scr_box(strip);
    lv_obj_set_width(item, HOUR_W);
    lv_obj_set_flex_flow(item, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_flex_align(item, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_row(item, 0, 0);

    char hhmm[6];
    ds_scr_hhmm(m, h->time, hhmm);
    ds_scr_label(item, &ds_font_16, DS_C_MUTED, hhmm);
    lv_obj_t *img = lv_image_create(item);
    lv_image_set_src(img, ds_weather_icon(h->weather_code, is_day_at(w, h->time), false));
    lv_image_set_inner_align(img, LV_IMAGE_ALIGN_CENTER);
    lv_image_set_scale(img, HOUR_ICON_SCALE);
    lv_obj_set_size(img, HOUR_ICON + 4, HOUR_ICON + 4);
    char t[16];
    ds_scr_temp(t, sizeof(t), h->temp_c);
    ds_scr_label(item, &ds_font_20, DS_C_TEXT, t);
}

void ds_wstart_hours_fill(lv_obj_t *strip, const ds_model_t *m, const ds_weather_t *w)
{
    lv_obj_clean(strip);
    for (uint8_t i = 0; w != NULL && i < w->n_hours; i++) {
        add_hour(strip, m, w, &w->hours[i]);
    }
}
