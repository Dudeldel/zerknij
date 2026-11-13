/* Shared screen parts: actions attached to objects, list widgets, local time. */
#include "scr_util.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "assets/ds_fonts.h"
#include "assets/ds_icons.h"
#include "cJSON.h"
#include "ds_platform.h"
#include "ui/ds_fmt.h"
#include "ui/ds_theme.h"
#include "ui/ds_toast.h"
#include "ui/ds_widgets.h"

/* --- Actions attached to an object ---------------------------------------- */

/*
 * Action in flight. Lives until the result or until owner is removed (then cancelled).
 * calling: ds_ui_action is in progress (a synchronous result does not release the entry, the
 * caller does after returning).
 */
typedef struct {
    lv_obj_t *owner;
    uint32_t id;
    ds_scr_busy_t busy;
    ds_scr_done_fn done;
    bool calling;
    bool finished;
} ds_scr_act_t;

static void on_owner_delete(lv_event_t *e);

static ds_scr_act_t *find_act(lv_obj_t *owner)
{
    uint32_t n = lv_obj_get_event_count(owner);
    for (uint32_t i = 0; i < n; i++) {
        lv_event_dsc_t *dsc = lv_obj_get_event_dsc(owner, i);
        if (dsc != NULL && lv_event_dsc_get_cb(dsc) == on_owner_delete) {
            return lv_event_dsc_get_user_data(dsc);
        }
    }
    return NULL;
}

static void set_busy(lv_obj_t *owner, ds_scr_busy_t busy, bool on)
{
    switch (busy) {
    case DS_SCR_BUSY_BUTTON:
        ds_action_button_set_busy(owner, on);
        break;
    case DS_SCR_BUSY_DISABLE:
        if (on) {
            lv_obj_add_state(owner, LV_STATE_DISABLED);
        } else {
            lv_obj_remove_state(owner, LV_STATE_DISABLED);
        }
        break;
    default:
        break;
    }
}

static void on_owner_delete(lv_event_t *e)
{
    if (lv_event_get_target(e) != lv_event_get_current_target(e)) {
        return;
    }
    ds_scr_act_t *a = lv_event_get_user_data(e);
    if (!a->finished) {
        /* The result will no longer reach the removed object. */
        ds_ui_cancel(a->id);
    }
    free(a);
}

static void on_result(void *user, const ds_action_result_t *res)
{
    ds_scr_act_t *a = user;
    lv_obj_t *owner = a->owner;
    ds_scr_done_fn done = a->done;
    a->finished = true;
    set_busy(owner, a->busy, false);
    lv_obj_remove_event_cb_with_user_data(owner, on_owner_delete, a);
    if (!a->calling) {
        free(a);
    }
    if (done != NULL) {
        done(owner, res);
    } else {
        ds_scr_check_result(res);
    }
}

bool ds_scr_action(lv_obj_t *owner, ds_scr_busy_t busy, const char *name, const char *params_json,
                   ds_scr_done_fn done)
{
    if (owner == NULL || params_json == NULL || find_act(owner) != NULL) {
        return false;
    }
    ds_scr_act_t *a = calloc(1, sizeof(*a));
    if (a == NULL) {
        return false;
    }
    a->owner = owner;
    a->busy = busy;
    a->done = done;
    a->calling = true;
    lv_obj_add_event_cb(owner, on_owner_delete, LV_EVENT_DELETE, a);
    /* "In progress" state before sending: the result may arrive immediately and clear it. */
    set_busy(owner, busy, true);
    uint32_t id = ds_ui_action(name, params_json, on_result, a);
    a->calling = false;
    if (a->finished) {
        free(a);
    } else {
        a->id = id;
    }
    return true;
}

bool ds_scr_action_pending(lv_obj_t *owner)
{
    return owner != NULL && find_act(owner) != NULL;
}

void ds_scr_action_cancel(lv_obj_t *owner)
{
    if (owner == NULL) {
        return;
    }
    ds_scr_act_t *a = find_act(owner);
    if (a == NULL) {
        return;
    }
    ds_ui_cancel(a->id);
    set_busy(owner, a->busy, false);
    lv_obj_remove_event_cb_with_user_data(owner, on_owner_delete, a);
    free(a);
}

bool ds_scr_check_result(const ds_action_result_t *res)
{
    if (res != NULL && res->ok) {
        return true;
    }
    ds_toast_error(ds_ui_action_error_text(res));
    return false;
}

static char *print_object(cJSON *obj)
{
    char *out = NULL;
    if (obj != NULL) {
        out = cJSON_PrintUnformatted(obj);
        cJSON_Delete(obj);
    }
    return out;
}

char *ds_scr_params1(const char *k1, const char *v1)
{
    cJSON *obj = cJSON_CreateObject();
    if (obj != NULL && cJSON_AddStringToObject(obj, k1, v1) == NULL) {
        cJSON_Delete(obj);
        return NULL;
    }
    return print_object(obj);
}

char *ds_scr_params2(const char *k1, const char *v1, const char *k2, const char *v2)
{
    cJSON *obj = cJSON_CreateObject();
    if (obj != NULL &&
        (cJSON_AddStringToObject(obj, k1, v1) == NULL || cJSON_AddStringToObject(obj, k2, v2) == NULL)) {
        cJSON_Delete(obj);
        return NULL;
    }
    return print_object(obj);
}

void ds_scr_refresh(lv_obj_t *owner, ds_topic_t t)
{
    const char *topic = ds_topic_name(t);
    if (topic == NULL || ds_scr_action_pending(owner)) {
        return;
    }
    char *params = ds_scr_params1("topic", topic);
    /* Information only when the action is waiting for a result (an error has already shown its own tile). */
    if (ds_scr_action(owner, DS_SCR_BUSY_NONE, "source.refresh", params, NULL) &&
        ds_scr_action_pending(owner)) {
        ds_toast_info(topic, "Odświeżanie…");
    }
    cJSON_free(params);
}

/* --- Time ------------------------------------------------------------------------ */

int64_t ds_scr_now(const ds_model_t *m)
{
    const ds_clock_t *clock = m != NULL ? ds_model_clock(m, "clock") : NULL;
    if (clock != NULL && clock->epoch > 0) {
        return clock->epoch;
    }
    return ds_platform_epoch();
}

static bool two_digits(const char *s, int *out)
{
    if (s[0] < '0' || s[0] > '9' || s[1] < '0' || s[1] > '9') {
        return false;
    }
    *out = (s[0] - '0') * 10 + (s[1] - '0');
    return true;
}

void ds_scr_hhmm(const ds_model_t *m, int64_t epoch, char out[6])
{
    int64_t local = epoch + ds_fmt_offset_s(m);
    int64_t sec = local % 86400;
    if (sec < 0) {
        sec += 86400;
    }
    int h = (int)(sec / 3600);
    int min = (int)((sec % 3600) / 60);
    out[0] = (char)('0' + h / 10);
    out[1] = (char)('0' + h % 10);
    out[2] = ':';
    out[3] = (char)('0' + min / 10);
    out[4] = (char)('0' + min % 10);
    out[5] = '\0';
}

bool ds_scr_date_days(const char *date, int32_t *out)
{
    if (date == NULL || strlen(date) != 10 || date[4] != '-' || date[7] != '-') {
        return false;
    }
    int yh = 0;
    int yl = 0;
    int mo = 0;
    int d = 0;
    if (!two_digits(date, &yh) || !two_digits(date + 2, &yl) || !two_digits(date + 5, &mo) ||
        !two_digits(date + 8, &d) || mo < 1 || mo > 12 || d < 1 || d > 31) {
        return false;
    }
    /* Days since the epoch for the Gregorian calendar ("days from civil" algorithm). */
    int32_t y = yh * 100 + yl - (mo <= 2 ? 1 : 0);
    int32_t era = y / 400;
    int32_t yoe = y - era * 400;
    int32_t mp = mo > 2 ? mo - 3 : mo + 9;
    int32_t doy = (153 * mp + 2) / 5 + d - 1;
    int32_t doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    *out = era * 146097 + doe - 719468;
    return true;
}

int32_t ds_scr_local_day(const ds_model_t *m, int64_t epoch)
{
    int64_t local = epoch + ds_fmt_offset_s(m);
    int64_t day = local >= 0 ? local / 86400 : -((-local + 86399) / 86400);
    return (int32_t)day;
}

int32_t ds_scr_today(const ds_model_t *m)
{
    int32_t d = 0;
    const ds_clock_t *clock = m != NULL ? ds_model_clock(m, "clock") : NULL;
    if (clock != NULL && ds_scr_date_days(clock->date, &d)) {
        return d;
    }
    return ds_scr_local_day(m, ds_scr_now(m));
}

void ds_scr_due_text(const ds_model_t *m, const char *due, char *out, size_t cap,
                     uint32_t *color)
{
    static const char *const k_months[12] = {
        "stycznia", "lutego",   "marca",    "kwietnia",     "maja",      "czerwca",
        "lipca",    "sierpnia", "września", "października", "listopada", "grudnia",
    };
    *color = DS_C_MUTED;
    if (cap == 0) {
        return;
    }
    out[0] = '\0';
    int32_t d = 0;
    if (!ds_scr_date_days(due, &d)) {
        return;
    }
    int32_t today = ds_scr_today(m);
    if (d < today) {
        snprintf(out, cap, "Po terminie");
        *color = DS_C_DANGER;
    } else if (d == today) {
        snprintf(out, cap, "Dziś");
        *color = DS_C_ACCENT_DARK;
    } else if (d == today + 1) {
        snprintf(out, cap, "Jutro");
    } else {
        /* ds_scr_date_days checked the form and the month range. */
        int month = (due[5] - '0') * 10 + (due[6] - '0');
        int day = (due[8] - '0') * 10 + (due[9] - '0');
        snprintf(out, cap, "%d %s", day, k_months[month - 1]);
    }
}

int32_t ds_scr_round(double v, int32_t lo, int32_t hi)
{
    if (!(v == v)) {
        return lo <= 0 && hi >= 0 ? 0 : lo;
    }
    if (v <= (double)lo) {
        return lo;
    }
    if (v >= (double)hi) {
        return hi;
    }
    return (int32_t)(v >= 0 ? v + 0.5 : v - 0.5);
}

void ds_scr_temp(char *out, size_t cap, double c)
{
    snprintf(out, cap, "%d°", (int)ds_scr_round(c, -999, 999));
}

/* --- Widgets ---------------------------------------------------------------------- */

lv_obj_t *ds_scr_box(lv_obj_t *parent)
{
    lv_obj_t *box = lv_obj_create(parent);
    lv_obj_remove_style_all(box);
    lv_obj_set_size(box, LV_SIZE_CONTENT, LV_SIZE_CONTENT);
    lv_obj_set_scrollable(box, false);
    lv_obj_set_clickable(box, false);
    return box;
}

lv_obj_t *ds_scr_label(lv_obj_t *parent, const lv_font_t *font, uint32_t color, const char *text)
{
    lv_obj_t *l = lv_label_create(parent);
    lv_obj_set_style_text_font(l, font, 0);
    lv_obj_set_style_text_color(l, lv_color_hex(color), 0);
    lv_label_set_text(l, text != NULL ? text : "");
    return l;
}

void ds_scr_one_line(lv_obj_t *label)
{
    lv_label_set_long_mode(label, LV_LABEL_LONG_MODE_DOTS);
    const lv_font_t *font = lv_obj_get_style_text_font(label, LV_PART_MAIN);
    lv_obj_set_height(label, lv_font_get_line_height(font));
}

lv_obj_t *ds_scr_label_dots(lv_obj_t *parent, const lv_font_t *font, uint32_t color,
                            const char *text)
{
    lv_obj_t *l = ds_scr_label(parent, font, color, text);
    lv_obj_set_width(l, LV_PCT(100));
    ds_scr_one_line(l);
    return l;
}

lv_obj_t *ds_scr_pill(lv_obj_t *parent, const char *text, uint32_t bg, uint32_t fg)
{
    lv_obj_t *p = ds_scr_label(parent, &ds_font_16, fg, text);
    lv_obj_set_style_bg_color(p, lv_color_hex(bg), 0);
    lv_obj_set_style_bg_opa(p, LV_OPA_COVER, 0);
    lv_obj_set_style_radius(p, LV_RADIUS_CIRCLE, 0);
    lv_obj_set_style_pad_hor(p, 9, 0);
    lv_obj_set_style_pad_ver(p, 2, 0);
    lv_obj_set_style_text_align(p, LV_TEXT_ALIGN_CENTER, 0);
    lv_obj_set_style_min_width(p, 28, 0);
    return p;
}

lv_obj_t *ds_scr_row(lv_obj_t *parent)
{
    lv_obj_t *row = lv_obj_create(parent);
    lv_obj_remove_style_all(row);
    lv_obj_set_size(row, LV_PCT(100), LV_SIZE_CONTENT);
    lv_obj_set_scrollable(row, false);
    lv_obj_set_clickable(row, true);
    lv_obj_set_flex_flow(row, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_style_pad_hor(row, 8, 0);
    lv_obj_set_style_pad_ver(row, 6, 0);
    lv_obj_set_style_pad_row(row, 1, 0);
    lv_obj_set_style_radius(row, 10, 0);
    lv_obj_set_style_bg_color(row, lv_color_hex(DS_C_PRESSED), LV_STATE_PRESSED);
    lv_obj_set_style_bg_opa(row, LV_OPA_COVER, LV_STATE_PRESSED);
    lv_obj_set_style_opa(row, LV_OPA_50, LV_STATE_DISABLED);
    return row;
}

lv_obj_t *ds_scr_action_row(lv_obj_t *parent, bool active, lv_event_cb_t cb, uint32_t index)
{
    lv_obj_t *row = ds_scr_row(parent);
    lv_obj_set_event_bubble(row, true);
    if (active) {
        lv_obj_add_event_cb(row, cb, LV_EVENT_SHORT_CLICKED, (void *)(uintptr_t)index);
    } else {
        lv_obj_add_state(row, LV_STATE_DISABLED);
    }
    return row;
}

int32_t ds_scr_list_begin(lv_obj_t *list)
{
    int32_t y = lv_obj_get_scroll_y(list);
    lv_obj_clean(list);
    return y;
}

void ds_scr_list_end(lv_obj_t *list, int32_t scroll_y)
{
    if (scroll_y <= 0) {
        return;
    }
    lv_obj_update_layout(list);
    lv_obj_scroll_to_y(list, scroll_y, LV_ANIM_OFF);
}

lv_obj_t *ds_scr_note(lv_obj_t *parent, const char *icon, const char *title, const char *message)
{
    lv_obj_t *card = ds_card_create(parent);
    lv_obj_set_width(card, LV_PCT(100));
    lv_obj_set_style_bg_color(card, lv_color_hex(DS_C_UNAVAILABLE), 0);
    lv_obj_set_style_shadow_opa(card, LV_OPA_TRANSP, 0);
    lv_obj_set_flex_flow(card, LV_FLEX_FLOW_ROW);
    lv_obj_set_flex_align(card, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_column(card, 12, 0);
    ds_scr_label(card, &ds_icons_32, DS_C_MUTED, icon);
    lv_obj_t *col = ds_scr_box(card);
    lv_obj_set_flex_grow(col, 1);
    lv_obj_set_flex_flow(col, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_style_pad_row(col, 2, 0);
    ds_scr_label(col, &ds_font_20, DS_C_MUTED, title);
    lv_obj_t *body = ds_scr_label(col, &ds_font_16, DS_C_MUTED, message);
    lv_obj_set_width(body, LV_PCT(100));
    lv_label_set_long_mode(body, LV_LABEL_LONG_MODE_WRAP);
    return card;
}

lv_obj_t *ds_scr_list(lv_obj_t *parent)
{
    lv_obj_t *list = lv_obj_create(parent);
    lv_obj_remove_style_all(list);
    lv_obj_set_width(list, LV_PCT(100));
    lv_obj_set_flex_grow(list, 1);
    lv_obj_set_flex_flow(list, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_style_pad_row(list, 2, 0);
    lv_obj_set_scroll_dir(list, LV_DIR_VER);
    lv_obj_set_scrollbar_mode(list, LV_SCROLLBAR_MODE_ACTIVE);
    lv_obj_set_clickable(list, false);
    lv_obj_set_style_bg_color(list, lv_color_hex(DS_C_MUTED), LV_PART_SCROLLBAR);
    lv_obj_set_style_bg_opa(list, LV_OPA_40, LV_PART_SCROLLBAR);
    lv_obj_set_style_width(list, 3, LV_PART_SCROLLBAR);
    lv_obj_set_style_radius(list, 2, LV_PART_SCROLLBAR);
    return list;
}

lv_obj_t *ds_scr_empty(lv_obj_t *parent, const char *icon, const char *text)
{
    lv_obj_t *box = ds_scr_box(parent);
    lv_obj_set_width(box, LV_PCT(100));
    lv_obj_set_flex_grow(box, 1);
    lv_obj_set_flex_flow(box, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_flex_align(box, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_row(box, 6, 0);
    lv_obj_t *g = ds_scr_label(box, &ds_icons_32, DS_C_MUTED, icon);
    lv_obj_set_style_text_opa(g, LV_OPA_70, 0);
    lv_obj_t *t = ds_scr_label(box, &ds_font_16, DS_C_MUTED, text);
    lv_obj_set_style_text_align(t, LV_TEXT_ALIGN_CENTER, 0);
    return box;
}

void ds_scr_header_create(ds_scr_header_t *h, lv_obj_t *parent, const char *icon, uint32_t color,
                          const char *title)
{
    h->box = ds_scr_box(parent);
    lv_obj_set_width(h->box, LV_PCT(100));
    lv_obj_set_flex_flow(h->box, LV_FLEX_FLOW_ROW);
    lv_obj_set_flex_align(h->box, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_column(h->box, 10, 0);
    lv_obj_set_overflow_visible(h->box, true);

    ds_source_icon_create(h->box, icon, color, 34);
    h->title = ds_scr_label(h->box, &ds_font_20, DS_C_TEXT, title);
    h->stale = ds_stale_mark_create(h->box);
    lv_obj_set_hidden(h->stale, true);
    lv_obj_t *spacer = ds_scr_box(h->box);
    lv_obj_set_flex_grow(spacer, 1);
    h->count = ds_scr_pill(h->box, "", DS_C_ACCENT, DS_C_WHITE);
    lv_obj_set_hidden(h->count, true);
}

void ds_scr_header_set(ds_scr_header_t *h, ds_topic_view_t view, int32_t count)
{
    lv_obj_set_hidden(h->stale, view != DS_VIEW_STALE);
    bool show = (view == DS_VIEW_DATA || view == DS_VIEW_STALE) && count > 0;
    if (!show) {
        lv_label_set_text(h->count, "");
    } else if (count > 99) {
        lv_label_set_text(h->count, "99+");
    } else {
        lv_label_set_text_fmt(h->count, "%d", (int)count);
    }
    lv_obj_set_hidden(h->count, !show);
}

static void on_panel_long_pressed(lv_event_t *e)
{
    ds_scr_panel_t *p = lv_event_get_user_data(e);
    ds_scr_refresh(p->slot, p->topic);
}

void ds_scr_panel_hold_to_refresh(ds_scr_panel_t *p, lv_obj_t *obj)
{
    lv_obj_set_clickable(obj, true);
    lv_obj_add_event_cb(obj, on_panel_long_pressed, LV_EVENT_LONG_PRESSED, p);
}

void ds_scr_panel_create(ds_scr_panel_t *p, lv_obj_t *parent, ds_topic_t topic, const char *title)
{
    memset(p, 0, sizeof(*p));
    p->topic = topic;
    p->title = title;
    p->slot = ds_scr_box(parent);
    lv_obj_set_overflow_visible(p->slot, true);

    p->card = ds_card_create(p->slot);
    lv_obj_set_size(p->card, LV_PCT(100), LV_PCT(100));
    lv_obj_set_flex_flow(p->card, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_style_pad_all(p->card, 12, 0);
    lv_obj_set_style_pad_row(p->card, 8, 0);
    ds_scr_panel_hold_to_refresh(p, p->card);
}

void ds_scr_panel_show(ds_scr_panel_t *p, const ds_model_t *m, ds_topic_view_t view,
                       ds_topic_t card_topic)
{
    if (p->unavailable != NULL) {
        lv_obj_delete(p->unavailable);
        p->unavailable = NULL;
    }
    if (view == DS_VIEW_UNAVAILABLE) {
        p->unavailable = ds_ui_unavailable_card(p->slot, m, card_topic, p->title);
        if (p->unavailable != NULL) {
            lv_obj_set_height(p->unavailable, LV_PCT(100));
            ds_scr_panel_hold_to_refresh(p, p->unavailable);
        }
    }
    lv_obj_set_hidden(p->card, view == DS_VIEW_UNAVAILABLE);
}

ds_topic_view_t ds_scr_panel_update(ds_scr_panel_t *p, const ds_model_t *m)
{
    ds_topic_view_t view = ds_ui_topic_view(m, p->topic);
    ds_scr_panel_show(p, m, view, p->topic);
    return view;
}
