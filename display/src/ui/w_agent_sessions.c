/*
 * Widget "agent_sessions": the sessions card of one agent (ported from the Agents screen's
 * sessions card), rebuilt on every change of the topic. Below three rows the compact card of
 * the former 2×2 grid (padding 10, 28 px logo), from three rows the single-agent one.
 */
#include "ui/w_agent_sessions.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "assets/ds_fonts.h"
#include "assets/ds_icons.h"
#include "model/ds_topics.h"
#include "ui/ds_fmt.h"
#include "ui/ds_theme.h"
#include "ui/ds_widgets.h"
#include "ui/scr_util.h"
#include "ui/w_agent.h"
#include "ui/w_generic.h"

/* A box at least this high (three grid rows) gets the single-agent card. */
#define W_SESSIONS_LARGE_H 270

typedef struct {
    char topic[DS_STR_TOPIC];
    bool codex;
    bool large;
    lv_obj_t *root; /* the box's only child, user data: this state */
} w_sessions_t;

static const char *title_of(const w_sessions_t *st)
{
    return st->codex ? "Sesje Codex" : "Sesje Claude Code";
}

static void session_style(const char *state, const char **icon, uint32_t *color,
                          const char **text)
{
    if (strcmp(state, "working") == 0) {
        *icon = DS_ICON_SYNC;
        *color = DS_C_JIRA;
        *text = "pracuje";
    } else if (strcmp(state, "waiting_input") == 0) {
        *icon = DS_ICON_HOURGLASS;
        *color = DS_C_ACCENT;
        *text = "czeka na odpowiedź";
    } else if (strcmp(state, "done") == 0) {
        *icon = DS_ICON_DONE;
        *color = DS_C_OK;
        *text = "skończone";
    } else {
        *icon = DS_ICON_DONE;
        *color = DS_C_MUTED;
        *text = state[0] != '\0' && strcmp(state, "idle") != 0 ? state : "bezczynna";
    }
}

static void session_row(lv_obj_t *list, const ds_agent_session_t *s, int32_t off)
{
    const char *icon;
    uint32_t color;
    const char *text;
    session_style(s->state, &icon, &color, &text);

    lv_obj_t *row = ds_scr_box(list);
    lv_obj_set_size(row, LV_PCT(100), LV_SIZE_CONTENT);
    lv_obj_set_flex_flow(row, LV_FLEX_FLOW_ROW);
    lv_obj_set_flex_align(row, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_column(row, 12, 0);
    ds_source_icon_create(row, icon, color, 34);

    lv_obj_t *col = ds_scr_box(row);
    lv_obj_set_flex_grow(col, 1);
    lv_obj_set_flex_flow(col, LV_FLEX_FLOW_COLUMN);
    lv_obj_t *name =
        ds_scr_label(col, &ds_font_20, DS_C_TEXT, s->project[0] != '\0' ? s->project : "—");
    lv_obj_set_width(name, LV_PCT(100));
    lv_label_set_long_mode(name, LV_LABEL_LONG_MODE_DOTS);

    char hhmm[8];
    ds_fmt_hhmm(s->since, off, hhmm);
    char buf[DS_STR_SHORT + 32];
    snprintf(buf, sizeof(buf), "%s · od %s", text, hhmm);
    /* State text in color only when waiting for a reply (needs attention), the rest dimmed. */
    uint32_t text_color = strcmp(s->state, "waiting_input") == 0 ? DS_C_ACCENT_DARK : DS_C_MUTED;
    lv_obj_t *st = ds_scr_label(col, &ds_font_16, text_color, buf);
    lv_obj_set_width(st, LV_PCT(100));
    lv_label_set_long_mode(st, LV_LABEL_LONG_MODE_DOTS);
}

static void rebuild(w_sessions_t *st, const ds_model_t *m)
{
    lv_obj_clean(st->root);
    ds_wg_state_t state = ds_wg_state(m, st->topic);
    if (state == DS_WG_UNAVAILABLE) {
        ds_wg_unavailable_create(st->root, m, st->topic, title_of(st));
        return;
    }
    const ds_agent_sessions_t *cs = state == DS_WG_DATA || state == DS_WG_STALE
                                        ? ds_model_agent_sessions(m, st->topic)
                                        : NULL;
    if (cs == NULL) {
        return;
    }
    lv_obj_t *card = ds_card_create(st->root);
    lv_obj_set_size(card, LV_PCT(100), LV_PCT(100));
    lv_obj_set_flex_flow(card, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_style_pad_row(card, 8, 0);
    if (!st->large) {
        lv_obj_set_style_pad_all(card, 10, 0);
    }
    ds_w_agent_header(card, st->codex, st->large ? 32 : 28, title_of(st),
                      state == DS_WG_STALE);

    lv_obj_t *list = ds_scr_box(card);
    lv_obj_set_width(list, LV_PCT(100));
    lv_obj_set_flex_grow(list, 1);
    lv_obj_set_flex_flow(list, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_style_pad_row(list, 6, 0);
    lv_obj_set_scrollable(list, true);
    lv_obj_set_scroll_dir(list, LV_DIR_VER);
    lv_obj_set_scrollbar_mode(list, LV_SCROLLBAR_MODE_AUTO);

    if (cs->n_sessions == 0) {
        ds_scr_label(list, &ds_font_16, DS_C_MUTED, "Brak sesji");
        return;
    }
    int32_t off = ds_fmt_offset_s(m);
    for (uint8_t i = 0; i < cs->n_sessions && i < DS_MAX_ITEMS; i++) {
        session_row(list, &cs->sessions[i], off);
    }
}

static void *sessions_create(lv_obj_t *parent, const ds_layout_t *l,
                             const ds_layout_widget_t *cfg)
{
    w_sessions_t *st = calloc(1, sizeof(*st));
    if (st == NULL) {
        return NULL;
    }
    const char *topic = ds_layout_widget_topic(l, cfg, 0);
    snprintf(st->topic, sizeof(st->topic), "%s", topic != NULL ? topic : "");
    st->codex = ds_w_agent_is_codex(cfg);
    int32_t w = ds_wg_box_w(parent);
    int32_t h = ds_wg_box_h(parent);
    st->large = h >= W_SESSIONS_LARGE_H;
    st->root = ds_scr_box(parent);
    lv_obj_set_size(st->root, w, h);
    lv_obj_set_user_data(st->root, st);
    return st;
}

static void sessions_update(void *state, const ds_model_t *m, ds_slot_mask_t changed)
{
    w_sessions_t *st = state;
    if (st == NULL || !ds_model_changed(m, changed, st->topic)) {
        return;
    }
    rebuild(st, m);
}

static void sessions_destroy(void *state)
{
    free(state);
}

static const ds_widget_type_t k_type = {"agent_sessions", 3, 2, sessions_create,
                                        sessions_update, sessions_destroy, NULL};

const ds_widget_type_t *ds_w_agent_sessions_type(void)
{
    return &k_type;
}
