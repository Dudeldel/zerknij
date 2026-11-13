/*
 * Widget "agent_usage": the limits card of one agent with the 5-hour and the weekly arc
 * (ported from the Agents screen's limits card). The card is rebuilt on every change of the
 * topic (few objects, no state to keep).
 */
#include "ui/w_agent_usage.h"

#include <stdio.h>
#include <stdlib.h>

#include "assets/ds_fonts.h"
#include "model/ds_topics.h"
#include "ui/ds_fmt.h"
#include "ui/ds_theme.h"
#include "ui/ds_widgets.h"
#include "ui/scr_util.h"
#include "ui/w_agent.h"
#include "ui/w_generic.h"

/* Large arcs: the former single-agent look (card padding 14, 32 px logo). */
#define W_USAGE_ARC_MAX 180
#define W_USAGE_ARC_MIN_LARGE 120
#define W_USAGE_ARC_W 16
#define W_USAGE_ICON 32
#define W_USAGE_PAD 14
#define W_USAGE_ROW 10

/* Compact arcs: the former 2×2 grid's card (padding 10, 28 px logo, 80 px arcs). */
#define W_USAGE_C_ARC 80
#define W_USAGE_C_ARC_W 8
#define W_USAGE_C_ICON 28
#define W_USAGE_C_PAD 10
#define W_USAGE_C_ROW 8
#define W_USAGE_C_GAUGE_W 160

/* Arc background. */
#define W_USAGE_TRACK 0xeee6dc

/* Arc color thresholds (usage percentage). */
#define W_USAGE_WARN_PCT 70
#define W_USAGE_DANGER_PCT 90

typedef struct {
    char topic[DS_STR_TOPIC];
    bool codex;
    bool large;
    int32_t arc;         /* arc size in px */
    bool between;        /* large arcs pushed to the edges (narrow card) */
    lv_obj_t *root;      /* the box's only child, user data: this state */
    lv_obj_t *arcs[2];   /* by ds_w_agent_window_t; NULL when not drawn */
} w_usage_t;

static uint32_t arc_color(int32_t pct)
{
    if (pct >= W_USAGE_DANGER_PCT) {
        return DS_C_DANGER;
    }
    if (pct >= W_USAGE_WARN_PCT) {
        return DS_C_ACCENT;
    }
    return DS_C_OK;
}

static const char *title_of(const w_usage_t *st)
{
    return st->codex ? "Limity Codex" : "Limity Claude";
}

static void gauge(w_usage_t *st, lv_obj_t *parent, ds_w_agent_window_t which, const char *title,
                  const ds_usage_window_t *w, int32_t off)
{
    bool compact = !st->large;
    int32_t size = st->arc;
    int32_t width = compact ? W_USAGE_C_ARC_W : W_USAGE_ARC_W;

    lv_obj_t *col = ds_scr_box(parent);
    lv_obj_set_size(col, compact ? W_USAGE_C_GAUGE_W : size, LV_SIZE_CONTENT);
    lv_obj_set_flex_flow(col, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_flex_align(col, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_row(col, compact ? 2 : 4, 0);

    ds_scr_label(col, compact ? &ds_font_16 : &ds_font_20, DS_C_TEXT, title);

    bool has_pct = w->present && w->has_used_pct;
    /* Range before conversion to int (a value outside the int range is UB). */
    double pct = has_pct ? w->used_pct : 0.0;
    if (!(pct >= 0.0)) {
        pct = 0.0;
    } else if (pct > 999.0) {
        pct = 999.0;
    }
    int32_t value = (int32_t)(pct + 0.5);

    lv_obj_t *arc = lv_arc_create(col);
    lv_obj_set_size(arc, size, size);
    lv_arc_set_rotation(arc, 135);
    lv_arc_set_bg_angles(arc, 0, 270);
    lv_arc_set_range(arc, 0, 100);
    lv_arc_set_value(arc, value > 100 ? 100 : value);
    lv_obj_remove_style(arc, NULL, LV_PART_KNOB);
    lv_obj_set_clickable(arc, false);
    lv_obj_set_style_pad_all(arc, 0, 0);
    lv_obj_set_style_arc_width(arc, width, LV_PART_MAIN);
    lv_obj_set_style_arc_width(arc, width, LV_PART_INDICATOR);
    lv_obj_set_style_arc_rounded(arc, true, LV_PART_MAIN);
    lv_obj_set_style_arc_rounded(arc, true, LV_PART_INDICATOR);
    lv_obj_set_style_arc_color(arc, lv_color_hex(W_USAGE_TRACK), LV_PART_MAIN);
    /* Color from the rounded value, the same as in the label (69.6% is "70%" and accent). */
    uint32_t color = has_pct ? arc_color(value) : DS_C_MUTED;
    lv_obj_set_style_arc_color(arc, lv_color_hex(color), LV_PART_INDICATOR);
    st->arcs[which] = arc;

    /* Percentage in the middle of the arc, caption below it (large arcs only). */
    lv_obj_t *mid = ds_scr_box(arc);
    lv_obj_set_flex_flow(mid, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_flex_align(mid, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_center(mid);
    char buf[64];
    if (has_pct) {
        snprintf(buf, sizeof(buf), "%d%%", (int)value);
    } else {
        snprintf(buf, sizeof(buf), "%s", "—");
    }
    ds_scr_label(mid, compact ? &ds_font_20 : &ds_font_28, DS_C_TEXT, buf);
    if (!compact) {
        ds_scr_label(mid, &ds_font_16, DS_C_MUTED, "wykorzystane");
    }

    char when[40];
    ds_fmt_day_hhmm(w->present ? w->resets_at : 0, off, when, sizeof(when));
    snprintf(buf, sizeof(buf), "reset %s", when);
    ds_scr_label(col, &ds_font_16, DS_C_MUTED, buf);
}

static void rebuild(w_usage_t *st, const ds_model_t *m)
{
    lv_obj_clean(st->root);
    st->arcs[DS_W_AGENT_5H] = NULL;
    st->arcs[DS_W_AGENT_WEEKLY] = NULL;

    ds_wg_state_t state = ds_wg_state(m, st->topic);
    if (state == DS_WG_UNAVAILABLE) {
        ds_wg_unavailable_create(st->root, m, st->topic, title_of(st));
        return;
    }
    const ds_agent_usage_t *u =
        state == DS_WG_DATA || state == DS_WG_STALE ? ds_model_agent_usage(m, st->topic) : NULL;
    if (u == NULL) {
        return;
    }

    bool compact = !st->large;
    lv_obj_t *card = ds_card_create(st->root);
    lv_obj_set_size(card, LV_PCT(100), LV_PCT(100));
    lv_obj_set_flex_flow(card, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_style_pad_row(card, compact ? W_USAGE_C_ROW : W_USAGE_ROW, 0);
    lv_obj_set_style_pad_all(card, compact ? W_USAGE_C_PAD : W_USAGE_PAD, 0);
    ds_w_agent_header(card, st->codex, compact ? W_USAGE_C_ICON : W_USAGE_ICON, title_of(st),
                      state == DS_WG_STALE);

    lv_obj_t *row = ds_scr_box(card);
    lv_obj_set_width(row, LV_PCT(100));
    lv_obj_set_flex_grow(row, 1);
    lv_obj_set_flex_flow(row, LV_FLEX_FLOW_ROW);
    /* Only one window: its arc alone, centred; neither: both arcs with "—". */
    bool has_5h = u->five_hour.present;
    bool has_weekly = u->weekly.present;
    lv_flex_align_t main = has_5h != has_weekly ? LV_FLEX_ALIGN_CENTER
                           : st->between        ? LV_FLEX_ALIGN_SPACE_BETWEEN
                                                : LV_FLEX_ALIGN_SPACE_EVENLY;
    lv_obj_set_flex_align(row, main, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    int32_t off = ds_fmt_offset_s(m);
    if (has_5h || !has_weekly) {
        gauge(st, row, DS_W_AGENT_5H, "Limit 5 h", &u->five_hour, off);
    }
    if (has_weekly || !has_5h) {
        gauge(st, row, DS_W_AGENT_WEEKLY, "Tydzień", &u->weekly, off);
    }
}

/*
 * Large arcs when they can be at least W_USAGE_ARC_MIN_LARGE px: two side by side in the
 * card's width, below the header, the window title and the reset line.
 */
static void choose_size(w_usage_t *st, int32_t w, int32_t h)
{
    int32_t inner_w = w - 2 * W_USAGE_PAD;
    int32_t inner_h = h - 2 * W_USAGE_PAD;
    int32_t avail_h = inner_h - W_USAGE_ICON - W_USAGE_ROW - lv_font_get_line_height(&ds_font_20) -
                      lv_font_get_line_height(&ds_font_16) - 2 * 4;
    int32_t arc = (inner_w - 16) / 2;
    if (arc > W_USAGE_ARC_MAX) {
        arc = W_USAGE_ARC_MAX;
    }
    if (arc > avail_h) {
        arc = avail_h;
    }
    st->large = arc >= W_USAGE_ARC_MIN_LARGE;
    st->arc = st->large ? arc : W_USAGE_C_ARC;
    /* A narrow card (about the former 404 px column): arcs at the edges, as they were. */
    st->between = st->large && inner_w < 2 * arc + 64;
}

static void *usage_create(lv_obj_t *parent, const ds_layout_t *l, const ds_layout_widget_t *cfg)
{
    w_usage_t *st = calloc(1, sizeof(*st));
    if (st == NULL) {
        return NULL;
    }
    const char *topic = ds_layout_widget_topic(l, cfg, 0);
    snprintf(st->topic, sizeof(st->topic), "%s", topic != NULL ? topic : "");
    st->codex = ds_w_agent_is_codex(cfg);
    int32_t w = ds_wg_box_w(parent);
    int32_t h = ds_wg_box_h(parent);
    choose_size(st, w, h);
    st->root = ds_scr_box(parent);
    lv_obj_set_size(st->root, w, h);
    lv_obj_set_user_data(st->root, st);
    return st;
}

static void usage_update(void *state, const ds_model_t *m, ds_slot_mask_t changed)
{
    w_usage_t *st = state;
    if (st == NULL || !ds_model_changed(m, changed, st->topic)) {
        return;
    }
    rebuild(st, m);
}

static void usage_destroy(void *state)
{
    free(state);
}

static const ds_widget_type_t k_type = {"agent_usage", 3, 2, usage_create, usage_update,
                                        usage_destroy, NULL};

const ds_widget_type_t *ds_w_agent_usage_type(void)
{
    return &k_type;
}

static w_usage_t *state_of(lv_obj_t *box)
{
    lv_obj_t *root = box != NULL ? lv_obj_get_child(box, 0) : NULL;
    return root != NULL ? lv_obj_get_user_data(root) : NULL;
}

lv_obj_t *ds_w_agent_usage_arc(lv_obj_t *box, ds_w_agent_window_t w)
{
    w_usage_t *st = state_of(box);
    if (st == NULL || (unsigned)w > (unsigned)DS_W_AGENT_WEEKLY) {
        return NULL;
    }
    return st->arcs[w];
}

bool ds_w_agent_usage_large(lv_obj_t *box)
{
    w_usage_t *st = state_of(box);
    return st != NULL && st->large;
}
