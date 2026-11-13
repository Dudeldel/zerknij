/*
 * meeting_next: the next meeting with a countdown badge, its hours and "Dołącz" (Join).
 *
 * The card and the button are created once (create); update only changes their content, so
 * the clock every minute does not interrupt the button's action. Without a next meeting the
 * card says so ("Brak spotkań dziś" or "Brak kolejnych spotkań dziś").
 */
#include "ui/w_meeting_next.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "assets/ds_fonts.h"
#include "assets/ds_icons.h"
#include "model/ds_text.h"
#include "ui/ds_theme.h"
#include "ui/ds_widgets.h"
#include "ui/scr_util.h"
#include "ui/w_start_util.h"

typedef struct {
    const char *topic; /* the layout's, valid until destroy; NULL: off */
    lv_obj_t *box;
    lv_obj_t *card;
    lv_obj_t *unavailable;
    lv_obj_t *stale;
    lv_obj_t *badge;
    lv_obj_t *body;
    lv_obj_t *title;
    lv_obj_t *time;
    lv_obj_t *join;
    lv_obj_t *empty;
    lv_obj_t *empty_text;
    /* Event id for "Dołącz" (a copy from the time of the update). */
    char join_id[DS_STR_MEET_ID];
} next_t;

static void on_join_clicked(lv_event_t *e)
{
    /* The button is a child of the widget's box: deleted before the state. */
    next_t *st = lv_event_get_user_data(e);
    lv_obj_t *btn = lv_event_get_current_target(e);
    if (st->join_id[0] == '\0' || ds_scr_action_pending(btn)) {
        return;
    }
    ds_wstart_join(btn, DS_SCR_BUSY_BUTTON, st->join_id);
}

static void *create(lv_obj_t *parent, const ds_layout_t *l, const ds_layout_widget_t *cfg)
{
    next_t *st = calloc(1, sizeof(*st));
    if (st == NULL) {
        return NULL;
    }
    st->topic = ds_wstart_topic(l, cfg);
    st->box = parent;

    lv_obj_t *card = ds_card_create(parent);
    st->card = card;
    lv_obj_set_size(card, LV_PCT(100), LV_PCT(100));
    lv_obj_set_flex_flow(card, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_style_pad_all(card, 12, 0);
    lv_obj_set_style_pad_row(card, 6, 0);

    lv_obj_t *head = ds_scr_box(card);
    lv_obj_set_width(head, LV_PCT(100));
    lv_obj_set_flex_flow(head, LV_FLEX_FLOW_ROW);
    lv_obj_set_flex_align(head, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_column(head, 10, 0);
    lv_obj_set_overflow_visible(head, true);
    ds_source_icon_create(head, DS_ICON_EVENT, DS_C_CALENDAR, 34);
    ds_scr_label(head, &ds_font_16, DS_C_MUTED, "Następne spotkanie");
    st->stale = ds_stale_mark_create(head);
    lv_obj_set_hidden(st->stale, true);
    lv_obj_t *spacer = ds_scr_box(head);
    lv_obj_set_flex_grow(spacer, 1);
    st->badge = ds_scr_pill(head, "", DS_C_SOON_BG, DS_C_ACCENT_DARK);
    lv_obj_set_hidden(st->badge, true);

    lv_obj_t *body = ds_scr_box(card);
    lv_obj_set_width(body, LV_PCT(100));
    lv_obj_set_flex_flow(body, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_style_pad_row(body, 2, 0);
    lv_obj_set_overflow_visible(body, true);
    st->body = body;
    st->title = ds_scr_label_dots(body, &ds_font_28, DS_C_TEXT, "");

    /* Hours on the left, "Dołącz" on the right. */
    lv_obj_t *line = ds_scr_box(body);
    lv_obj_set_width(line, LV_PCT(100));
    lv_obj_set_flex_flow(line, LV_FLEX_FLOW_ROW);
    lv_obj_set_flex_align(line, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_top(line, 4, 0);
    lv_obj_set_overflow_visible(line, true);
    st->time = ds_scr_label(line, &ds_font_20, DS_C_MUTED, "");
    lv_obj_set_flex_grow(st->time, 1);
    ds_scr_one_line(st->time);
    st->join = ds_action_button_create(line, DS_ICON_MEET, "Dołącz");
    lv_obj_add_event_cb(st->join, on_join_clicked, LV_EVENT_CLICKED, st);

    /* Without meetings: an icon and text in the middle of the card. */
    st->empty = ds_scr_box(card);
    lv_obj_set_width(st->empty, LV_PCT(100));
    lv_obj_set_flex_grow(st->empty, 1);
    lv_obj_set_flex_flow(st->empty, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_flex_align(st->empty, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER,
                          LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_row(st->empty, 8, 0);
    lv_obj_set_overflow_visible(st->empty, true);
    ds_source_icon_create(st->empty, DS_ICON_DONE, DS_C_OK, 48);
    st->empty_text = ds_scr_label(st->empty, &ds_font_28, DS_C_TEXT, "");
    lv_obj_set_hidden(st->empty, true);
    return st;
}

static void update(void *state, const ds_model_t *m, ds_slot_mask_t changed)
{
    next_t *st = state;
    (void)changed;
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
        st->join_id[0] = '\0';
        st->unavailable = ds_wstart_unavailable(st->box, m, st->topic, "Kalendarz");
        if (st->unavailable != NULL) {
            lv_obj_set_height(st->unavailable, LV_PCT(100));
        }
        return;
    }

    bool data = view == DS_VIEW_DATA || view == DS_VIEW_STALE;
    const ds_calendar_t *cal = data ? ds_model_calendar(m, st->topic) : NULL;
    const ds_calendar_event_t *ev = cal != NULL ? ds_wstart_find_event(cal, cal->next_id) : NULL;
    int64_t now = ds_scr_now(m);
    int32_t today = ds_scr_today(m);
    lv_obj_set_hidden(st->stale, view != DS_VIEW_STALE);
    lv_obj_set_hidden(st->body, ev == NULL);
    lv_obj_set_hidden(st->badge, ev == NULL);
    lv_obj_set_hidden(st->empty, ev != NULL || !data);
    if (ev == NULL) {
        int n_today = ds_wstart_count_today(m, cal, now, today);
        st->join_id[0] = '\0';
        lv_label_set_text(st->title, "");
        lv_label_set_text(st->time, "");
        lv_label_set_text(st->badge, "");
        lv_label_set_text(st->empty_text,
                          n_today == 0 ? "Brak spotkań dziś" : "Brak kolejnych spotkań dziś");
        return;
    }

    lv_label_set_text(st->title, ev->title);
    char a[6];
    char b[6];
    ds_scr_hhmm(m, ev->start, a);
    ds_scr_hhmm(m, ev->end, b);
    lv_label_set_text_fmt(st->time, DS_ICON_SCHEDULE " %s – %s", a, b);

    /* Tomorrow's (the daemon gives the calendar 24 h ahead): "jutro" instead of a countdown. */
    char buf[48];
    bool ongoing = ds_wstart_ongoing(ev, now);
    if (!ongoing && ds_scr_local_day(m, ev->start) == today + 1) {
        snprintf(buf, sizeof(buf), "jutro");
    } else {
        ds_wstart_countdown(buf, sizeof(buf), ev, now);
    }
    lv_label_set_text(st->badge, buf);
    lv_obj_set_style_bg_color(st->badge, lv_color_hex(ongoing ? DS_C_OK : DS_C_SOON_BG), 0);
    lv_obj_set_style_text_color(st->badge, lv_color_hex(ongoing ? DS_C_WHITE : DS_C_ACCENT_DARK),
                                0);

    /* "Dołącz" when there is a meeting link; empty id: the button is inactive. */
    ds_text_copy(st->join_id, sizeof(st->join_id), ev->id);
    lv_obj_set_hidden(st->join, !ev->has_meet);
    if (!ds_scr_action_pending(st->join)) {
        if (st->join_id[0] == '\0') {
            lv_obj_add_state(st->join, LV_STATE_DISABLED);
        } else {
            lv_obj_remove_state(st->join, LV_STATE_DISABLED);
        }
    }
}

static void destroy(void *state)
{
    free(state);
}

static const char *const k_extra[] = {"clock", NULL};

static const ds_widget_type_t k_type = {
    "meeting_next", 3, 2, create, update, destroy, k_extra,
};

const ds_widget_type_t *ds_w_meeting_next_type(void)
{
    return &k_type;
}
