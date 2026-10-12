/*
 * Claude screen: on the left a card with the arcs of the 5 h and weekly limits, on the
 * right a card with the list of Claude Code sessions (both the full height of the tile).
 * The cost from claude_usage (stats) is not shown. Sections are rebuilt
 * when their topic changes (few objects, no state to preserve).
 */
#include "scr_claude.h"

#include <stdio.h>
#include <string.h>

#include "assets/ds_fonts.h"
#include "assets/ds_icons.h"
#include "ui/ds_fmt.h"
#include "ui/ds_theme.h"
#include "ui/ds_widgets.h"

#define DS_SCR_CLAUDE_PAD 16
#define DS_SCR_CLAUDE_GAP 16
#define DS_SCR_CLAUDE_LEFT_W 404
#define DS_SCR_CLAUDE_ARC 180
#define DS_SCR_CLAUDE_ARC_W 16
/* Arc background and the no-data dash. */
#define DS_SCR_CLAUDE_TRACK 0xeee6dc

/* Arc color thresholds (usage percentage). */
#define DS_SCR_CLAUDE_WARN_PCT 70
#define DS_SCR_CLAUDE_DANGER_PCT 90

#define DS_SCR_CLAUDE_TOPICS                                                                     \
    (DS_TOPIC_BIT(DS_T_CLAUDE_USAGE) | DS_TOPIC_BIT(DS_T_CLAUDE_SESSIONS) |                  \
     DS_TOPIC_BIT(DS_T_SESSION))

/* Part of the ds_ui singleton: objects of the current tile. */
static struct {
    lv_obj_t *root;
    lv_obj_t *left;     /* left column: limits card */
    lv_obj_t *sessions; /* right column: sessions card */
    lv_obj_t *arcs[2];
} s_claude;

uint32_t ds_scr_claude_arc_color(int32_t pct)
{
    if (pct >= DS_SCR_CLAUDE_DANGER_PCT) {
        return DS_C_DANGER;
    }
    if (pct >= DS_SCR_CLAUDE_WARN_PCT) {
        return DS_C_ACCENT;
    }
    return DS_C_OK;
}

lv_obj_t *ds_scr_claude_arc(ds_scr_claude_window_t w)
{
    if ((unsigned)w > (unsigned)DS_SCR_CLAUDE_WEEKLY) {
        return NULL;
    }
    return s_claude.arcs[w];
}

/* --- Helpers ------------------------------------------------------------------------ */

static lv_obj_t *plain_box(lv_obj_t *parent)
{
    lv_obj_t *box = lv_obj_create(parent);
    lv_obj_remove_style_all(box);
    lv_obj_set_scrollable(box, false);
    lv_obj_set_clickable(box, false);
    return box;
}

static lv_obj_t *label(lv_obj_t *parent, const lv_font_t *font, uint32_t color, const char *text)
{
    lv_obj_t *l = lv_label_create(parent);
    lv_obj_set_style_text_font(l, font, 0);
    lv_obj_set_style_text_color(l, lv_color_hex(color), 0);
    lv_label_set_text(l, text);
    return l;
}

/* Card header: source icon, title and the "stale" mark when stale. */
static void card_header(lv_obj_t *card, const char *icon, uint32_t color, const char *title,
                        bool stale)
{
    lv_obj_t *row = plain_box(card);
    lv_obj_set_size(row, LV_PCT(100), LV_SIZE_CONTENT);
    lv_obj_set_flex_flow(row, LV_FLEX_FLOW_ROW);
    lv_obj_set_flex_align(row, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_column(row, 10, 0);
    ds_source_icon_create(row, icon, color, 32);
    label(row, &ds_font_20, DS_C_TEXT, title);
    if (stale) {
        ds_stale_mark_create(row);
    }
}

static lv_obj_t *column_card(lv_obj_t *parent)
{
    lv_obj_t *card = ds_card_create(parent);
    lv_obj_set_width(card, LV_PCT(100));
    lv_obj_set_flex_flow(card, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_style_pad_row(card, 10, 0);
    return card;
}

/* --- Limits (claude_usage) ------------------------------------------------------------ */

static void gauge(lv_obj_t *parent, ds_scr_claude_window_t which, const char *title,
                  const ds_usage_window_t *w, int32_t off)
{
    lv_obj_t *col = plain_box(parent);
    lv_obj_set_size(col, DS_SCR_CLAUDE_ARC, LV_SIZE_CONTENT);
    lv_obj_set_flex_flow(col, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_flex_align(col, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_row(col, 4, 0);

    label(col, &ds_font_20, DS_C_TEXT, title);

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
    lv_obj_set_size(arc, DS_SCR_CLAUDE_ARC, DS_SCR_CLAUDE_ARC);
    lv_arc_set_rotation(arc, 135);
    lv_arc_set_bg_angles(arc, 0, 270);
    lv_arc_set_range(arc, 0, 100);
    lv_arc_set_value(arc, value > 100 ? 100 : value);
    lv_obj_remove_style(arc, NULL, LV_PART_KNOB);
    lv_obj_set_clickable(arc, false);
    lv_obj_set_style_pad_all(arc, 0, 0);
    lv_obj_set_style_arc_width(arc, DS_SCR_CLAUDE_ARC_W, LV_PART_MAIN);
    lv_obj_set_style_arc_width(arc, DS_SCR_CLAUDE_ARC_W, LV_PART_INDICATOR);
    lv_obj_set_style_arc_rounded(arc, true, LV_PART_MAIN);
    lv_obj_set_style_arc_rounded(arc, true, LV_PART_INDICATOR);
    lv_obj_set_style_arc_color(arc, lv_color_hex(DS_SCR_CLAUDE_TRACK), LV_PART_MAIN);
    /* Color from the rounded value, the same as in the label (69.6% is "70%" and accent). */
    uint32_t color = has_pct ? ds_scr_claude_arc_color(value) : DS_C_MUTED;
    lv_obj_set_style_arc_color(arc, lv_color_hex(color), LV_PART_INDICATOR);
    s_claude.arcs[which] = arc;

    /* Percentage in the middle of the arc, caption below it. */
    lv_obj_t *mid = plain_box(arc);
    lv_obj_set_size(mid, LV_SIZE_CONTENT, LV_SIZE_CONTENT);
    lv_obj_set_flex_flow(mid, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_flex_align(mid, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_center(mid);
    char buf[64];
    if (has_pct) {
        snprintf(buf, sizeof(buf), "%d%%", (int)value);
    } else {
        snprintf(buf, sizeof(buf), "%s", "—");
    }
    label(mid, &ds_font_28, DS_C_TEXT, buf);
    label(mid, &ds_font_16, DS_C_MUTED, "wykorzystane");

    char when[40];
    ds_fmt_day_hhmm(w->present ? w->resets_at : 0, off, when, sizeof(when));
    snprintf(buf, sizeof(buf), "reset %s", when);
    label(col, &ds_font_16, DS_C_MUTED, buf);
}

static void build_usage(const ds_model_t *m)
{
    lv_obj_clean(s_claude.left);
    s_claude.arcs[0] = NULL;
    s_claude.arcs[1] = NULL;

    ds_topic_view_t view = ds_ui_topic_view(m, DS_T_CLAUDE_USAGE);
    if (view == DS_VIEW_UNAVAILABLE) {
        ds_ui_unavailable_card(s_claude.left, m, DS_T_CLAUDE_USAGE, "Limity Claude");
        return;
    }
    if (view != DS_VIEW_DATA && view != DS_VIEW_STALE) {
        return;
    }
    bool stale = view == DS_VIEW_STALE;
    const ds_claude_usage_t *u = &m->claude_usage;

    lv_obj_t *card = column_card(s_claude.left);
    lv_obj_set_flex_grow(card, 1);
    card_header(card, DS_ICON_CLAUDE_LOGO, DS_C_CLAUDE, "Limity Claude", stale);
    lv_obj_t *row = plain_box(card);
    lv_obj_set_width(row, LV_PCT(100));
    lv_obj_set_flex_grow(row, 1);
    lv_obj_set_flex_flow(row, LV_FLEX_FLOW_ROW);
    lv_obj_set_flex_align(row, LV_FLEX_ALIGN_SPACE_BETWEEN, LV_FLEX_ALIGN_CENTER,
                          LV_FLEX_ALIGN_CENTER);
    int32_t off = ds_fmt_offset_s(m);
    gauge(row, DS_SCR_CLAUDE_5H, "Limit 5 h", &u->session_5h, off);
    gauge(row, DS_SCR_CLAUDE_WEEKLY, "Tydzień", &u->weekly, off);
}

/* --- Sessions (claude_sessions) ------------------------------------------------------- */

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

static void session_row(lv_obj_t *list, const ds_claude_session_t *s, int32_t off)
{
    const char *icon;
    uint32_t color;
    const char *text;
    session_style(s->state, &icon, &color, &text);

    lv_obj_t *row = plain_box(list);
    lv_obj_set_size(row, LV_PCT(100), LV_SIZE_CONTENT);
    lv_obj_set_flex_flow(row, LV_FLEX_FLOW_ROW);
    lv_obj_set_flex_align(row, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_column(row, 12, 0);
    ds_source_icon_create(row, icon, color, 34);

    lv_obj_t *col = plain_box(row);
    lv_obj_set_height(col, LV_SIZE_CONTENT);
    lv_obj_set_flex_grow(col, 1);
    lv_obj_set_flex_flow(col, LV_FLEX_FLOW_COLUMN);
    lv_obj_t *name = label(col, &ds_font_20, DS_C_TEXT, s->project[0] != '\0' ? s->project : "—");
    lv_obj_set_width(name, LV_PCT(100));
    lv_label_set_long_mode(name, LV_LABEL_LONG_MODE_DOTS);

    char hhmm[8];
    ds_fmt_hhmm(s->since, off, hhmm);
    char buf[DS_STR_SHORT + 32];
    snprintf(buf, sizeof(buf), "%s · od %s", text, hhmm);
    /* State text in color only when waiting for a reply (needs attention), the rest dimmed. */
    uint32_t text_color = strcmp(s->state, "waiting_input") == 0 ? DS_C_ACCENT_DARK : DS_C_MUTED;
    lv_obj_t *st = label(col, &ds_font_16, text_color, buf);
    lv_obj_set_width(st, LV_PCT(100));
    lv_label_set_long_mode(st, LV_LABEL_LONG_MODE_DOTS);
}

static void build_sessions(const ds_model_t *m)
{
    lv_obj_clean(s_claude.sessions);
    ds_topic_view_t view = ds_ui_topic_view(m, DS_T_CLAUDE_SESSIONS);
    if (view == DS_VIEW_UNAVAILABLE) {
        ds_ui_unavailable_card(s_claude.sessions, m, DS_T_CLAUDE_SESSIONS, "Sesje Claude Code");
        return;
    }
    if (view != DS_VIEW_DATA && view != DS_VIEW_STALE) {
        return;
    }
    lv_obj_t *card = column_card(s_claude.sessions);
    lv_obj_set_height(card, LV_PCT(100));
    lv_obj_set_style_pad_row(card, 8, 0);
    card_header(card, DS_ICON_CLAUDE_LOGO, DS_C_CLAUDE, "Sesje Claude Code", view == DS_VIEW_STALE);

    lv_obj_t *list = plain_box(card);
    lv_obj_set_width(list, LV_PCT(100));
    lv_obj_set_flex_grow(list, 1);
    lv_obj_set_flex_flow(list, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_style_pad_row(list, 6, 0);
    lv_obj_set_scrollable(list, true);
    lv_obj_set_scroll_dir(list, LV_DIR_VER);
    lv_obj_set_scrollbar_mode(list, LV_SCROLLBAR_MODE_AUTO);

    const ds_claude_sessions_t *cs = &m->claude_sessions;
    if (cs->n_sessions == 0) {
        label(list, &ds_font_16, DS_C_MUTED, "Brak sesji");
        return;
    }
    for (uint8_t i = 0; i < cs->n_sessions && i < DS_MAX_ITEMS; i++) {
        session_row(list, &cs->sessions[i], ds_fmt_offset_s(m));
    }
}

/* --- Screen ---------------------------------------------------------------------------- */

static void on_root_delete(lv_event_t *e)
{
    (void)e;
    memset(&s_claude, 0, sizeof(s_claude));
}

static void create(lv_obj_t *tile)
{
    memset(&s_claude, 0, sizeof(s_claude));
    lv_obj_t *root = plain_box(tile);
    lv_obj_set_size(root, LV_PCT(100), LV_PCT(100));
    lv_obj_set_style_pad_all(root, DS_SCR_CLAUDE_PAD, 0);
    lv_obj_set_flex_flow(root, LV_FLEX_FLOW_ROW);
    lv_obj_set_style_pad_column(root, DS_SCR_CLAUDE_GAP, 0);
    lv_obj_add_event_cb(root, on_root_delete, LV_EVENT_DELETE, NULL);
    s_claude.root = root;

    lv_obj_t *left = plain_box(root);
    lv_obj_set_size(left, DS_SCR_CLAUDE_LEFT_W, LV_PCT(100));
    lv_obj_set_flex_flow(left, LV_FLEX_FLOW_COLUMN);
    s_claude.left = left;

    s_claude.sessions = plain_box(root);
    lv_obj_set_height(s_claude.sessions, LV_PCT(100));
    lv_obj_set_flex_grow(s_claude.sessions, 1);
    lv_obj_set_flex_flow(s_claude.sessions, LV_FLEX_FLOW_COLUMN);
}

static void update(const ds_model_t *m, uint32_t changed)
{
    if (s_claude.root == NULL || m == NULL) {
        return;
    }
    bool session = (changed & DS_TOPIC_BIT(DS_T_SESSION)) != 0;
    if (session || (changed & DS_TOPIC_BIT(DS_T_CLAUDE_USAGE)) != 0) {
        build_usage(m);
    }
    if (session || (changed & DS_TOPIC_BIT(DS_T_CLAUDE_SESSIONS)) != 0) {
        build_sessions(m);
    }
}

static const ds_screen_ops_t s_ops = {create, update, DS_SCR_CLAUDE_TOPICS};

const ds_screen_ops_t *ds_scr_claude_ops(void)
{
    return &s_ops;
}
