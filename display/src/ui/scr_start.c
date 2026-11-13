/*
 * Start screen: the next meeting with a countdown and "Dołącz" (Join), today's meetings,
 * weather now and for 12 hours.
 *
 * The cards and the "Dołącz" button are created once (create), and update only changes
 * their content: the clock every minute does not interrupt the button's action. The meeting list
 * and the weather hours are rebuilt (without actions).
 */
#include "scr_start.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "assets/ds_fonts.h"
#include "assets/ds_icons.h"
#include "assets/ds_weather_icons.h"
#include "cJSON.h"
#include "model/ds_text.h"
#include "ui/ds_theme.h"
#include "ui/ds_toast.h"
#include "ui/ds_widgets.h"
#include "ui/scr_util.h"

#define LEFT_W 440
#define HOUR_W 54
#define HOUR_ICON 40
/* Scale of the 64 px icon to HOUR_ICON (256 = 1:1). */
#define HOUR_ICON_SCALE (256 * HOUR_ICON / 64)

/* Screen state (part of the ds_ui singleton: objects on the Start tile). */
static struct {
    lv_obj_t *tile;
    /* Left column: calendar. */
    lv_obj_t *left;
    lv_obj_t *left_unavailable;
    lv_obj_t *next_card;
    lv_obj_t *next_stale;
    lv_obj_t *next_badge;
    lv_obj_t *next_body;
    lv_obj_t *next_title;
    lv_obj_t *next_time;
    lv_obj_t *join;
    lv_obj_t *next_empty;
    lv_obj_t *next_empty_text;
    lv_obj_t *today_card;
    lv_obj_t *today_count;
    lv_obj_t *today_list;
    /* Day and number of rows of the last rebuild of the "Dziś" list. */
    int32_t today_day;
    int today_rows;
    /* Event id for "Dołącz" (a copy from the time of the update). */
    char join_id[DS_STR_MEET_ID];
    /* Right column: weather. */
    ds_scr_panel_t weather;
    lv_obj_t *wx_body;
    lv_obj_t *wx_stale;
    lv_obj_t *wx_icon;
    lv_obj_t *wx_temp;
    lv_obj_t *wx_desc;
    lv_obj_t *wx_feels;
    lv_obj_t *wx_range;
    lv_obj_t *wx_precip;
    lv_obj_t *wx_wind;
    lv_obj_t *wx_hours;
} s_start;

/* --- Helpers ------------------------------------------------------------------ */

static const ds_calendar_event_t *find_event(const ds_model_t *m, const char *id)
{
    const ds_calendar_t *cal = ds_model_calendar(m, "calendar");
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

static bool is_ongoing(const ds_calendar_event_t *ev, int64_t now)
{
    return now >= ev->start && now < ev->end;
}

/* "trwa", "za N min", "za N h", "za N h M min" or "zakończone". */
static void countdown(char *out, size_t cap, const ds_calendar_event_t *ev, int64_t now)
{
    if (is_ongoing(ev, now)) {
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

/* "1 spotkanie", "2 spotkania", "5 spotkań". */
static void meetings_count(char *out, size_t cap, int n)
{
    const char *word = "spotkań";
    if (n == 1) {
        word = "spotkanie";
    } else if (n % 10 >= 2 && n % 10 <= 4 && (n % 100 < 12 || n % 100 > 14)) {
        word = "spotkania";
    }
    snprintf(out, cap, "%d %s", n, word);
}

/* --- Join ------------------------------------------------------------------------ */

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

/* Row of the "Dziś" list with Meet: meet.join with this meeting's id. */
static void on_today_row_clicked(lv_event_t *e)
{
    lv_obj_t *row = lv_event_get_current_target(e);
    uint32_t i = (uint32_t)(uintptr_t)lv_event_get_user_data(e);
    const ds_model_t *m = ds_ui_model();
    const ds_calendar_t *cal = m != NULL ? ds_model_calendar(m, "calendar") : NULL;
    if (cal == NULL || i >= cal->n_events || cal->events[i].id[0] == '\0') {
        return;
    }
    char *params = ds_scr_params1("event_id", cal->events[i].id);
    ds_scr_action(row, DS_SCR_BUSY_DISABLE, "meet.join", params, on_join_done);
    cJSON_free(params);
}

/* Long press on the "Dziś" card (also on a row): calendar refresh. */
static void on_today_long_pressed(lv_event_t *e)
{
    ds_scr_refresh(lv_event_get_current_target(e), DS_T_CALENDAR);
}

static void on_join_clicked(lv_event_t *e)
{
    lv_obj_t *btn = lv_event_get_current_target(e);
    if (s_start.join_id[0] == '\0' || ds_scr_action_pending(btn)) {
        return;
    }
    char *params = ds_scr_params1("event_id", s_start.join_id);
    ds_scr_action(btn, DS_SCR_BUSY_BUTTON, "meet.join", params, on_join_done);
    cJSON_free(params);
}

/* --- Build ------------------------------------------------------------------------- */

static lv_obj_t *card_in(lv_obj_t *parent)
{
    lv_obj_t *card = ds_card_create(parent);
    lv_obj_set_width(card, LV_PCT(100));
    lv_obj_set_flex_flow(card, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_style_pad_all(card, 14, 0);
    lv_obj_set_style_pad_row(card, 8, 0);
    return card;
}

static void create_next_card(lv_obj_t *parent)
{
    lv_obj_t *card = card_in(parent);
    s_start.next_card = card;

    lv_obj_t *head = ds_scr_box(card);
    lv_obj_set_width(head, LV_PCT(100));
    lv_obj_set_flex_flow(head, LV_FLEX_FLOW_ROW);
    lv_obj_set_flex_align(head, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_column(head, 10, 0);
    lv_obj_set_overflow_visible(head, true);
    ds_source_icon_create(head, DS_ICON_EVENT, DS_C_CALENDAR, 34);
    ds_scr_label(head, &ds_font_16, DS_C_MUTED, "Następne spotkanie");
    s_start.next_stale = ds_stale_mark_create(head);
    lv_obj_set_hidden(s_start.next_stale, true);
    lv_obj_t *spacer = ds_scr_box(head);
    lv_obj_set_flex_grow(spacer, 1);
    s_start.next_badge = ds_scr_pill(head, "", DS_C_SOON_BG, DS_C_ACCENT_DARK);
    lv_obj_set_hidden(s_start.next_badge, true);

    lv_obj_t *body = ds_scr_box(card);
    lv_obj_set_width(body, LV_PCT(100));
    lv_obj_set_flex_flow(body, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_style_pad_row(body, 2, 0);
    lv_obj_set_overflow_visible(body, true);
    s_start.next_body = body;
    s_start.next_title = ds_scr_label_dots(body, &ds_font_28, DS_C_TEXT, "");

    /* Hours on the left, "Dołącz" on the right. */
    lv_obj_t *line = ds_scr_box(body);
    lv_obj_set_width(line, LV_PCT(100));
    lv_obj_set_flex_flow(line, LV_FLEX_FLOW_ROW);
    lv_obj_set_flex_align(line, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_top(line, 4, 0);
    lv_obj_set_overflow_visible(line, true);
    s_start.next_time = ds_scr_label(line, &ds_font_20, DS_C_MUTED, "");
    lv_obj_set_flex_grow(s_start.next_time, 1);
    ds_scr_one_line(s_start.next_time);
    s_start.join = ds_action_button_create(line, DS_ICON_MEET, "Dołącz");
    lv_obj_add_event_cb(s_start.join, on_join_clicked, LV_EVENT_CLICKED, NULL);

    /* Without meetings: a large icon and text in the middle of the card. */
    s_start.next_empty = ds_scr_box(card);
    lv_obj_set_width(s_start.next_empty, LV_PCT(100));
    lv_obj_set_flex_grow(s_start.next_empty, 1);
    lv_obj_set_flex_flow(s_start.next_empty, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_flex_align(s_start.next_empty, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER,
                          LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_row(s_start.next_empty, 14, 0);
    lv_obj_set_overflow_visible(s_start.next_empty, true);
    ds_source_icon_create(s_start.next_empty, DS_ICON_DONE, DS_C_OK, 64);
    s_start.next_empty_text = ds_scr_label(s_start.next_empty, &ds_font_28, DS_C_TEXT, "");
    lv_obj_set_hidden(s_start.next_empty, true);
}

static void create_today_card(lv_obj_t *parent)
{
    lv_obj_t *card = card_in(parent);
    lv_obj_set_flex_grow(card, 1);
    lv_obj_set_style_pad_bottom(card, 6, 0);
    lv_obj_add_event_cb(card, on_today_long_pressed, LV_EVENT_LONG_PRESSED, NULL);
    s_start.today_card = card;

    lv_obj_t *head = ds_scr_box(card);
    lv_obj_set_width(head, LV_PCT(100));
    lv_obj_set_flex_flow(head, LV_FLEX_FLOW_ROW);
    lv_obj_set_flex_align(head, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_END, LV_FLEX_ALIGN_END);
    lv_obj_set_style_pad_column(head, 8, 0);
    lv_obj_set_style_pad_left(head, 4, 0);
    ds_scr_label(head, &ds_font_20, DS_C_TEXT, "Dziś");
    s_start.today_count = ds_scr_label(head, &ds_font_16, DS_C_MUTED, "");

    s_start.today_list = ds_scr_list(card);
    lv_obj_set_event_bubble(s_start.today_list, true);
    lv_obj_set_style_pad_row(s_start.today_list, 0, 0);
}

static lv_obj_t *wx_stat(lv_obj_t *parent, const char *caption)
{
    lv_obj_t *box = ds_scr_box(parent);
    lv_obj_set_flex_grow(box, 1);
    lv_obj_set_flex_flow(box, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_style_pad_row(box, 0, 0);
    lv_obj_set_style_bg_color(box, lv_color_hex(DS_C_BG), 0);
    lv_obj_set_style_bg_opa(box, LV_OPA_COVER, 0);
    lv_obj_set_style_radius(box, 12, 0);
    lv_obj_set_style_pad_hor(box, 10, 0);
    lv_obj_set_style_pad_ver(box, 6, 0);
    ds_scr_label(box, &ds_font_16, DS_C_MUTED, caption);
    return ds_scr_label(box, &ds_font_20, DS_C_TEXT, "");
}

static void create_weather(lv_obj_t *parent)
{
    ds_scr_panel_create(&s_start.weather, parent, DS_T_WEATHER, "Pogoda");
    lv_obj_set_height(s_start.weather.slot, LV_PCT(100));
    lv_obj_set_flex_grow(s_start.weather.slot, 1);
    lv_obj_t *card = s_start.weather.card;
    /* Subtle warm gradient from the top of the weather card. */
    lv_obj_set_style_bg_color(card, lv_color_hex(DS_C_WEATHER_TOP), 0);
    lv_obj_set_style_bg_grad_color(card, lv_color_hex(DS_C_CARD), 0);
    lv_obj_set_style_bg_grad_dir(card, LV_GRAD_DIR_VER, 0);

    lv_obj_t *body = ds_scr_box(card);
    lv_obj_set_size(body, LV_PCT(100), LV_PCT(100));
    lv_obj_set_flex_flow(body, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_style_pad_row(body, 10, 0);
    s_start.wx_body = body;

    /* "Stale" mark in the top right corner of the card. */
    s_start.wx_stale = ds_stale_mark_create(card);
    lv_obj_set_floating(s_start.wx_stale, true);
    lv_obj_align(s_start.wx_stale, LV_ALIGN_TOP_RIGHT, 0, 0);
    lv_obj_set_hidden(s_start.wx_stale, true);

    lv_obj_t *now = ds_scr_box(body);
    lv_obj_set_width(now, LV_PCT(100));
    lv_obj_set_flex_flow(now, LV_FLEX_FLOW_ROW);
    lv_obj_set_flex_align(now, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_column(now, 6, 0);
    s_start.wx_icon = lv_image_create(now);
    lv_image_set_src(s_start.wx_icon, ds_weather_icon(-1, true, true));

    lv_obj_t *col = ds_scr_box(now);
    lv_obj_set_flex_grow(col, 1);
    lv_obj_set_flex_flow(col, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_style_pad_row(col, 2, 0);
    s_start.wx_temp = ds_scr_label(col, &ds_font_28, DS_C_TEXT, "");
    s_start.wx_desc = ds_scr_label_dots(col, &ds_font_20, DS_C_TEXT, "");
    s_start.wx_feels = ds_scr_label_dots(col, &ds_font_16, DS_C_MUTED, "");

    lv_obj_t *stats = ds_scr_box(body);
    lv_obj_set_width(stats, LV_PCT(100));
    lv_obj_set_flex_flow(stats, LV_FLEX_FLOW_ROW);
    lv_obj_set_style_pad_column(stats, 8, 0);
    s_start.wx_range = wx_stat(stats, "Min / maks");
    s_start.wx_precip = wx_stat(stats, "Opady");
    s_start.wx_wind = wx_stat(stats, "Wiatr");

    lv_obj_t *spacer = ds_scr_box(body);
    lv_obj_set_flex_grow(spacer, 1);
    ds_scr_label(body, &ds_font_16, DS_C_MUTED, "Najbliższe godziny");

    lv_obj_t *hours = lv_obj_create(body);
    lv_obj_remove_style_all(hours);
    lv_obj_set_size(hours, LV_PCT(100), LV_SIZE_CONTENT);
    lv_obj_set_flex_flow(hours, LV_FLEX_FLOW_ROW);
    lv_obj_set_style_pad_column(hours, 4, 0);
    lv_obj_set_scroll_dir(hours, LV_DIR_HOR);
    lv_obj_set_scrollbar_mode(hours, LV_SCROLLBAR_MODE_OFF);
    lv_obj_set_clickable(hours, false);
    s_start.wx_hours = hours;
}

static void on_left_delete(lv_event_t *e)
{
    (void)e;
    /* Tile cleared (new create or lv_deinit): update does nothing. */
    s_start.tile = NULL;
}

static void create(lv_obj_t *tile)
{
    memset(&s_start, 0, sizeof(s_start));
    s_start.tile = tile;
    s_start.today_day = INT32_MIN;
    lv_obj_set_flex_flow(tile, LV_FLEX_FLOW_ROW);
    lv_obj_set_style_pad_all(tile, DS_SCR_PAD, 0);
    lv_obj_set_style_pad_column(tile, DS_SCR_GAP, 0);
    lv_obj_set_scrollable(tile, false);

    lv_obj_t *left = ds_scr_box(tile);
    lv_obj_set_size(left, LEFT_W, LV_PCT(100));
    lv_obj_set_flex_flow(left, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_style_pad_row(left, DS_SCR_GAP, 0);
    lv_obj_set_overflow_visible(left, true);
    lv_obj_add_event_cb(left, on_left_delete, LV_EVENT_DELETE, NULL);
    s_start.left = left;
    create_next_card(left);
    create_today_card(left);

    create_weather(tile);
}

/* --- Update -------------------------------------------------------------------------- */

static bool is_today(const ds_model_t *m, const ds_calendar_event_t *ev, int64_t now, int32_t today)
{
    /* Today's: starts today (local date) or has been going on since yesterday. */
    return ds_scr_local_day(m, ev->start) == today || is_ongoing(ev, now);
}

static int count_today(const ds_model_t *m, int64_t now, int32_t today)
{
    int n = 0;
    const ds_calendar_t *cal = ds_model_calendar(m, "calendar");
    for (uint8_t i = 0; cal != NULL && i < cal->n_events; i++) {
        if (is_today(m, &cal->events[i], now, today)) {
            n++;
        }
    }
    return n;
}

static void update_next(const ds_model_t *m, ds_topic_view_t view, int64_t now, int32_t today,
                        int n_today)
{
    bool data = view == DS_VIEW_DATA || view == DS_VIEW_STALE;
    const ds_calendar_t *cal = ds_model_calendar(m, "calendar");
    const ds_calendar_event_t *ev = data && cal != NULL ? find_event(m, cal->next_id) : NULL;
    lv_obj_set_hidden(s_start.next_stale, view != DS_VIEW_STALE);

    lv_obj_set_hidden(s_start.next_body, ev == NULL);
    lv_obj_set_hidden(s_start.next_badge, ev == NULL);
    lv_obj_set_hidden(s_start.next_empty, ev != NULL || !data);
    /* Without meetings today and without a next one the card takes up the whole column. */
    bool alone = data && ev == NULL && n_today == 0;
    lv_obj_set_flex_grow(s_start.next_card, alone ? 1 : 0);
    lv_obj_set_hidden(s_start.today_card, alone);
    if (ev == NULL) {
        s_start.join_id[0] = '\0';
        lv_label_set_text(s_start.next_title, "");
        lv_label_set_text(s_start.next_time, "");
        lv_label_set_text(s_start.next_badge, "");
        lv_label_set_text(s_start.next_empty_text,
                          n_today == 0 ? "Brak spotkań dziś" : "Brak kolejnych spotkań dziś");
        return;
    }

    lv_label_set_text(s_start.next_title, ev->title);
    char a[6];
    char b[6];
    ds_scr_hhmm(m, ev->start, a);
    ds_scr_hhmm(m, ev->end, b);
    lv_label_set_text_fmt(s_start.next_time, DS_ICON_SCHEDULE " %s – %s", a, b);

    /* Tomorrow's (the daemon gives the calendar 24 h ahead): "jutro" instead of a countdown. */
    char buf[48];
    bool ongoing = is_ongoing(ev, now);
    if (!ongoing && ds_scr_local_day(m, ev->start) == today + 1) {
        snprintf(buf, sizeof(buf), "jutro");
    } else {
        countdown(buf, sizeof(buf), ev, now);
    }
    lv_label_set_text(s_start.next_badge, buf);
    lv_obj_set_style_bg_color(s_start.next_badge, lv_color_hex(ongoing ? DS_C_OK : DS_C_SOON_BG), 0);
    lv_obj_set_style_text_color(s_start.next_badge,
                                lv_color_hex(ongoing ? DS_C_WHITE : DS_C_ACCENT_DARK), 0);

    /* "Dołącz" when there is a meeting link; empty id: the button is inactive. */
    ds_text_copy(s_start.join_id, sizeof(s_start.join_id), ev->id);
    lv_obj_set_hidden(s_start.join, !ev->has_meet);
    if (!ds_scr_action_pending(s_start.join)) {
        if (s_start.join_id[0] == '\0') {
            lv_obj_add_state(s_start.join, LV_STATE_DISABLED);
        } else {
            lv_obj_remove_state(s_start.join, LV_STATE_DISABLED);
        }
    }
}

/* Row of the "Dziś" list: time, bar, title, "trwa", Meet icon (children 0–4). */
enum { ROW_TIME, ROW_BAR, ROW_TITLE, ROW_ONGOING, ROW_MEET };

/* Time-dependent row state: ongoing, past, upcoming. */
static void style_today_row(lv_obj_t *row, const ds_calendar_event_t *ev, int64_t now, bool next)
{
    bool ongoing = is_ongoing(ev, now);
    bool past = ev->end > 0 && now >= ev->end;
    uint32_t text = past ? DS_C_MUTED : DS_C_TEXT;
    lv_obj_set_style_text_color(lv_obj_get_child(row, ROW_TIME), lv_color_hex(text), 0);
    lv_obj_set_style_text_color(lv_obj_get_child(row, ROW_TITLE), lv_color_hex(text), 0);
    uint32_t bar = ongoing ? DS_C_OK : next ? DS_C_ACCENT : past ? DS_C_PAST : DS_C_CALENDAR;
    lv_obj_set_style_bg_color(lv_obj_get_child(row, ROW_BAR), lv_color_hex(bar), 0);
    lv_obj_set_hidden(lv_obj_get_child(row, ROW_ONGOING), !ongoing);
    lv_obj_t *meet = lv_obj_get_child(row, ROW_MEET);
    lv_obj_set_hidden(meet, ongoing || !ev->has_meet);
    lv_obj_set_style_text_color(meet, lv_color_hex(past ? DS_C_PAST : DS_C_MUTED), 0);
}

static void add_today_row(const ds_model_t *m, uint8_t index, int64_t now)
{
    /* Called for an existing event only (fill_today). */
    const ds_calendar_t *cal = ds_model_calendar(m, "calendar");
    const ds_calendar_event_t *ev = &cal->events[index];
    /* Meeting with Meet and an id: a tap joins; other rows without an action. */
    bool joinable = ev->has_meet && ev->id[0] != '\0';
    lv_obj_t *row;
    if (joinable) {
        row = ds_scr_action_row(s_start.today_list, true, on_today_row_clicked, index);
    } else {
        row = ds_scr_box(s_start.today_list);
        lv_obj_set_event_bubble(row, true);
    }
    lv_obj_set_size(row, LV_PCT(100), 32);
    lv_obj_set_flex_flow(row, LV_FLEX_FLOW_ROW);
    lv_obj_set_flex_align(row, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_column(row, 10, 0);
    lv_obj_set_style_pad_hor(row, 4, 0);
    lv_obj_set_style_pad_ver(row, 0, 0);
    lv_obj_set_style_radius(row, 8, 0);
    lv_obj_set_user_data(row, (void *)(uintptr_t)index);

    char hhmm[6];
    ds_scr_hhmm(m, ev->start, hhmm);
    lv_obj_t *time = ds_scr_label(row, &ds_font_20, DS_C_TEXT, hhmm);
    lv_obj_set_width(time, 58);

    lv_obj_t *bar = ds_scr_box(row);
    lv_obj_set_size(bar, 4, 24);
    lv_obj_set_style_radius(bar, 2, 0);
    lv_obj_set_style_bg_opa(bar, LV_OPA_COVER, 0);

    lv_obj_t *title = ds_scr_label(row, &ds_font_20, DS_C_TEXT, ev->title);
    lv_obj_set_flex_grow(title, 1);
    ds_scr_one_line(title);

    ds_scr_pill(row, "trwa", DS_C_OK, DS_C_WHITE);
    ds_scr_label(row, &ds_icons_24, DS_C_MUTED, DS_ICON_MEET);
    style_today_row(row, ev, now, strcmp(ev->id, cal->next_id) == 0);
}

static void fill_today(const ds_model_t *m, ds_topic_view_t view, int64_t now, int32_t today,
                       int n_today)
{
    int32_t y = ds_scr_list_begin(s_start.today_list);
    bool data = view == DS_VIEW_DATA || view == DS_VIEW_STALE;
    if (!data) {
        lv_label_set_text(s_start.today_count, "");
        return;
    }
    char buf[32];
    meetings_count(buf, sizeof(buf), n_today);
    /* Without meetings the counter is redundant: the list says "Brak spotkań dziś". */
    lv_label_set_text(s_start.today_count, n_today > 0 ? buf : "");
    const ds_calendar_t *cal = ds_model_calendar(m, "calendar");
    for (uint8_t i = 0; cal != NULL && i < cal->n_events; i++) {
        if (is_today(m, &cal->events[i], now, today)) {
            add_today_row(m, i, now);
        }
    }
    if (n_today == 0) {
        ds_scr_empty(s_start.today_list, DS_ICON_EVENT, "Brak spotkań dziś");
    }
    ds_scr_list_end(s_start.today_list, y);
}

/* Clock change only: just the row states (without a rebuild and losing the scroll position). */
static void restyle_today(const ds_model_t *m, int64_t now)
{
    const ds_calendar_t *cal = ds_model_calendar(m, "calendar");
    uint32_t n = cal != NULL ? lv_obj_get_child_count(s_start.today_list) : 0;
    for (uint32_t i = 0; i < n; i++) {
        lv_obj_t *row = lv_obj_get_child(s_start.today_list, (int32_t)i);
        if (lv_obj_get_child_count(row) <= ROW_MEET) {
            continue; /* the "Brak spotkań dziś" label */
        }
        uint32_t idx = (uint32_t)(uintptr_t)lv_obj_get_user_data(row);
        if (idx < cal->n_events) {
            const ds_calendar_event_t *ev = &cal->events[idx];
            style_today_row(row, ev, now, strcmp(ev->id, cal->next_id) == 0);
        }
    }
}

static void update_calendar(const ds_model_t *m, ds_slot_mask_t changed)
{
    ds_topic_view_t view = ds_ui_topic_view(m, DS_T_CALENDAR);
    if (s_start.left_unavailable != NULL) {
        lv_obj_delete(s_start.left_unavailable);
        s_start.left_unavailable = NULL;
    }
    bool unavailable = view == DS_VIEW_UNAVAILABLE;
    lv_obj_set_hidden(s_start.next_card, unavailable);
    lv_obj_set_hidden(s_start.today_card, unavailable);
    if (unavailable) {
        s_start.join_id[0] = '\0';
        s_start.today_day = INT32_MIN;
        lv_obj_clean(s_start.today_list);
        s_start.left_unavailable = ds_ui_unavailable_card(s_start.left, m, DS_T_CALENDAR, "Kalendarz");
        if (s_start.left_unavailable != NULL) {
            lv_obj_set_flex_grow(s_start.left_unavailable, 1);
        }
        return;
    }
    int64_t now = ds_scr_now(m);
    int32_t today = ds_scr_today(m);
    int n_today = count_today(m, now, today);
    update_next(m, view, now, today, n_today);
    /* New data or a new day: the list from scratch; clock alone: row states. */
    if (ds_model_changed(m, changed, "calendar") || today != s_start.today_day ||
        n_today != s_start.today_rows) {
        fill_today(m, view, now, today, n_today);
        s_start.today_day = today;
        s_start.today_rows = n_today;
    } else {
        restyle_today(m, now);
    }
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

static void add_hour(const ds_model_t *m, const ds_weather_t *w, const ds_weather_hour_t *h)
{
    lv_obj_t *item = ds_scr_box(s_start.wx_hours);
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

static void update_weather(const ds_model_t *m)
{
    ds_topic_view_t view = ds_scr_panel_update(&s_start.weather, m);
    lv_obj_clean(s_start.wx_hours);
    bool data = view == DS_VIEW_DATA || view == DS_VIEW_STALE;
    lv_obj_set_hidden(s_start.wx_body, !data);
    lv_obj_set_hidden(s_start.wx_stale, view != DS_VIEW_STALE);
    const ds_weather_t *w = ds_model_weather(m, "weather");
    if (!data || w == NULL) {
        return;
    }
    char a[16];
    char b[16];
    lv_image_set_src(s_start.wx_icon, ds_weather_icon(w->weather_code, w->is_day, true));
    ds_scr_temp(a, sizeof(a), w->temp_c);
    lv_label_set_text(s_start.wx_temp, a);
    lv_label_set_text(s_start.wx_desc, w->description);
    ds_scr_temp(a, sizeof(a), w->apparent_c);
    lv_label_set_text_fmt(s_start.wx_feels, "Odczuwalna %s", a);
    ds_scr_temp(a, sizeof(a), w->today.min_c);
    ds_scr_temp(b, sizeof(b), w->today.max_c);
    lv_label_set_text_fmt(s_start.wx_range, "%s / %s", a, b);
    if (w->today.has_precip_prob_pct) {
        int32_t pct = w->today.precip_prob_pct;
        lv_label_set_text_fmt(s_start.wx_precip, "%d%%", (int)(pct < 0 ? 0 : pct > 100 ? 100 : pct));
    } else {
        lv_label_set_text(s_start.wx_precip, "–");
    }
    lv_label_set_text_fmt(s_start.wx_wind, "%d km/h", (int)ds_scr_round(w->wind_kmh, 0, 999));
    for (uint8_t i = 0; i < w->n_hours; i++) {
        add_hour(m, w, &w->hours[i]);
    }
}

static void update(const ds_model_t *m, ds_slot_mask_t changed)
{
    if (s_start.tile == NULL || m == NULL) {
        return;
    }
    /* The countdown and the past part of the list also depend on the clock. */
    if (ds_model_changed(m, changed, "calendar") || ds_model_changed(m, changed, "clock")) {
        update_calendar(m, changed);
    }
    /* Weather hours only on a weather change (a scrolled list stays). */
    if (ds_model_changed(m, changed, "weather")) {
        update_weather(m);
    }
}

static const char *const k_topics[] = {"calendar", "weather", "clock", NULL};

static const ds_screen_ops_t k_ops = {
    create,
    update,
    k_topics,
};

const ds_screen_ops_t *ds_scr_start_ops(void)
{
    return &k_ops;
}
