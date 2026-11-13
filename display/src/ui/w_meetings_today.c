/*
 * meetings_today: today's meetings (local date, plus one going on since yesterday) with a
 * count, a bar showing past, ongoing and next, and a Meet icon; a tap on a row with a
 * meeting link joins it, a long press refreshes the calendar.
 *
 * The list is rebuilt on new data or a new day; a clock change alone only restyles the rows
 * (no rebuild, no lost scroll position, an action in progress continues).
 */
#include "ui/w_meetings_today.h"

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "assets/ds_fonts.h"
#include "assets/ds_icons.h"
#include "ui/ds_theme.h"
#include "ui/ds_widgets.h"
#include "ui/scr_util.h"
#include "ui/w_start_util.h"

typedef struct {
    const char *topic; /* the layout's, valid until destroy; NULL: off */
    lv_obj_t *box;
    lv_obj_t *card;
    lv_obj_t *unavailable;
    lv_obj_t *count;
    lv_obj_t *list;
    /* Day and number of rows of the last rebuild. */
    int32_t day;
    int rows;
} today_t;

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

/*
 * Row with Meet: meet.join with this meeting's id. The widget's state is reached through the
 * row's parent, the list (its user data); rows and list are deleted before the state.
 */
static void on_row_clicked(lv_event_t *e)
{
    lv_obj_t *row = lv_event_get_current_target(e);
    uint32_t i = (uint32_t)(uintptr_t)lv_event_get_user_data(e);
    const today_t *st = lv_obj_get_user_data(lv_obj_get_parent(row));
    const ds_model_t *m = ds_ui_model();
    const ds_calendar_t *cal =
        m != NULL && st != NULL && st->topic != NULL ? ds_model_calendar(m, st->topic) : NULL;
    if (cal == NULL || i >= cal->n_events || cal->events[i].id[0] == '\0') {
        return;
    }
    ds_wstart_join(row, DS_SCR_BUSY_DISABLE, cal->events[i].id);
}

/* Long press on the card (also on a row): calendar refresh. */
static void on_long_pressed(lv_event_t *e)
{
    ds_scr_refresh(lv_event_get_current_target(e), DS_T_CALENDAR);
}

static void *create(lv_obj_t *parent, const ds_layout_t *l, const ds_layout_widget_t *cfg)
{
    today_t *st = calloc(1, sizeof(*st));
    if (st == NULL) {
        return NULL;
    }
    st->topic = ds_wstart_topic(l, cfg);
    st->box = parent;
    st->day = INT32_MIN;

    lv_obj_t *card = ds_card_create(parent);
    st->card = card;
    lv_obj_set_size(card, LV_PCT(100), LV_PCT(100));
    lv_obj_set_flex_flow(card, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_style_pad_all(card, 12, 0);
    lv_obj_set_style_pad_bottom(card, 6, 0);
    lv_obj_set_style_pad_row(card, 6, 0);
    lv_obj_add_event_cb(card, on_long_pressed, LV_EVENT_LONG_PRESSED, NULL);

    lv_obj_t *head = ds_scr_box(card);
    lv_obj_set_width(head, LV_PCT(100));
    lv_obj_set_flex_flow(head, LV_FLEX_FLOW_ROW);
    lv_obj_set_flex_align(head, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_END, LV_FLEX_ALIGN_END);
    lv_obj_set_style_pad_column(head, 8, 0);
    lv_obj_set_style_pad_left(head, 4, 0);
    ds_scr_label(head, &ds_font_20, DS_C_TEXT, "Dziś");
    st->count = ds_scr_label(head, &ds_font_16, DS_C_MUTED, "");

    st->list = ds_scr_list(card);
    lv_obj_set_user_data(st->list, st);
    lv_obj_set_event_bubble(st->list, true);
    lv_obj_set_style_pad_row(st->list, 0, 0);
    return st;
}

/* Row of the list: time, bar, title, "trwa", Meet icon (children 0–4). */
enum { ROW_TIME, ROW_BAR, ROW_TITLE, ROW_ONGOING, ROW_MEET };

/* Time-dependent row state: ongoing, past, upcoming. */
static void style_row(lv_obj_t *row, const ds_calendar_event_t *ev, int64_t now, bool next)
{
    bool ongoing = ds_wstart_ongoing(ev, now);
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

static void add_row(today_t *st, const ds_model_t *m, const ds_calendar_t *cal, uint8_t index,
                    int64_t now)
{
    const ds_calendar_event_t *ev = &cal->events[index];
    /* Meeting with Meet and an id: a tap joins; other rows without an action. */
    bool joinable = ev->has_meet && ev->id[0] != '\0';
    lv_obj_t *row;
    if (joinable) {
        row = ds_scr_action_row(st->list, true, on_row_clicked, index);
    } else {
        row = ds_scr_box(st->list);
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
    style_row(row, ev, now, strcmp(ev->id, cal->next_id) == 0);
}

static void fill(today_t *st, const ds_model_t *m, const ds_calendar_t *cal, int64_t now,
                 int32_t today, int n_today)
{
    int32_t y = ds_scr_list_begin(st->list);
    if (cal == NULL) {
        lv_label_set_text(st->count, "");
        return;
    }
    char buf[32];
    meetings_count(buf, sizeof(buf), n_today);
    /* Without meetings the counter is redundant: the list says "Brak spotkań dziś". */
    lv_label_set_text(st->count, n_today > 0 ? buf : "");
    for (uint8_t i = 0; i < cal->n_events; i++) {
        if (ds_wstart_is_today(m, &cal->events[i], now, today)) {
            add_row(st, m, cal, i, now);
        }
    }
    if (n_today == 0) {
        ds_scr_empty(st->list, DS_ICON_EVENT, "Brak spotkań dziś");
    }
    ds_scr_list_end(st->list, y);
}

/* Clock change only: just the row states (without a rebuild and losing the scroll position). */
static void restyle(today_t *st, const ds_calendar_t *cal, int64_t now)
{
    uint32_t n = cal != NULL ? lv_obj_get_child_count(st->list) : 0;
    for (uint32_t i = 0; i < n; i++) {
        lv_obj_t *row = lv_obj_get_child(st->list, (int32_t)i);
        if (lv_obj_get_child_count(row) <= ROW_MEET) {
            continue; /* the "Brak spotkań dziś" label */
        }
        uint32_t idx = (uint32_t)(uintptr_t)lv_obj_get_user_data(row);
        if (idx < cal->n_events) {
            const ds_calendar_event_t *ev = &cal->events[idx];
            style_row(row, ev, now, strcmp(ev->id, cal->next_id) == 0);
        }
    }
}

static void update(void *state, const ds_model_t *m, ds_slot_mask_t changed)
{
    today_t *st = state;
    if (st == NULL || m == NULL) {
        return;
    }
    ds_topic_view_t view = ds_wstart_view(m, st->topic);
    if (st->unavailable != NULL) {
        lv_obj_delete(st->unavailable);
        st->unavailable = NULL;
    }
    bool unavailable = view == DS_VIEW_UNAVAILABLE;
    lv_obj_set_hidden(st->card, unavailable);
    if (unavailable) {
        st->day = INT32_MIN;
        lv_obj_clean(st->list);
        st->unavailable = ds_wstart_unavailable(st->box, m, st->topic, "Kalendarz");
        if (st->unavailable != NULL) {
            lv_obj_set_height(st->unavailable, LV_PCT(100));
        }
        return;
    }
    bool data = view == DS_VIEW_DATA || view == DS_VIEW_STALE;
    const ds_calendar_t *cal = data ? ds_model_calendar(m, st->topic) : NULL;
    int64_t now = ds_scr_now(m);
    int32_t today = ds_scr_today(m);
    int n_today = ds_wstart_count_today(m, cal, now, today);
    /* New data or a new day: the list from scratch; clock alone: row states. */
    bool refill = st->topic != NULL && ds_model_changed(m, changed, st->topic);
    if (refill || today != st->day || n_today != st->rows) {
        fill(st, m, cal, now, today, n_today);
        st->day = today;
        st->rows = n_today;
    } else {
        restyle(st, cal, now);
    }
}

static void destroy(void *state)
{
    free(state);
}

static const char *const k_extra[] = {"clock", NULL};

static const ds_widget_type_t k_type = {
    "meetings_today", 3, 2, create, update, destroy, k_extra,
};

const ds_widget_type_t *ds_w_meetings_today_type(void)
{
    return &k_type;
}
