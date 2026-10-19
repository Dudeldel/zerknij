/*
 * Agents screen: Claude Code and Codex. Both agents on: a 2×2 grid (top row Claude, bottom
 * row Codex; limits on the left, sessions on the right) with compact arcs. One agent:
 * that agent's full layout (a limits card with large arcs on the left, a sessions card on
 * the right). The layout frame is rebuilt only when the layout changes; sections are
 * rebuilt when their topic changes (few objects, no state to preserve). The cost from
 * claude_usage (stats) is not shown.
 */
#include "scr_agents.h"

#include <stdio.h>
#include <string.h>

#include "assets/ds_fonts.h"
#include "assets/ds_icons.h"
#include "ui/ds_fmt.h"
#include "ui/ds_theme.h"
#include "ui/ds_widgets.h"

/* One agent: tile padding, column gap, limits column, large arcs. */
#define DS_SCR_AGENTS_PAD 16
#define DS_SCR_AGENTS_GAP 16
#define DS_SCR_AGENTS_LEFT_W 404
#define DS_SCR_AGENTS_ARC 180
#define DS_SCR_AGENTS_ARC_W 16
#define DS_SCR_AGENTS_ICON 32

/* Grid: four equal quadrants, compact cards and arcs. */
#define DS_SCR_AGENTS_GRID_PAD 12
#define DS_SCR_AGENTS_GRID_GAP 12
#define DS_SCR_AGENTS_QUAD_W                                                                   \
    ((DS_UI_SCREEN_W - 2 * DS_SCR_AGENTS_GRID_PAD - DS_SCR_AGENTS_GRID_GAP) / 2)
#define DS_SCR_AGENTS_QUAD_H                                                                   \
    ((DS_UI_TILE_H - 2 * DS_SCR_AGENTS_GRID_PAD - DS_SCR_AGENTS_GRID_GAP) / 2)
#define DS_SCR_AGENTS_GRID_CARD_PAD 10
#define DS_SCR_AGENTS_GRID_ICON 28
#define DS_SCR_AGENTS_GRID_GAUGE_W 160
#define DS_SCR_AGENTS_GRID_ARC 80
#define DS_SCR_AGENTS_GRID_ARC_W 8

/* Arc background and the no-data dash. */
#define DS_SCR_AGENTS_TRACK 0xeee6dc

/* Arc color thresholds (usage percentage). */
#define DS_SCR_AGENTS_WARN_PCT 70
#define DS_SCR_AGENTS_DANGER_PCT 90

#define DS_SCR_AGENTS_TOPICS                                                                   \
    (DS_TOPIC_BIT(DS_T_CLAUDE_USAGE) | DS_TOPIC_BIT(DS_T_CLAUDE_SESSIONS) |                  \
     DS_TOPIC_BIT(DS_T_CODEX_USAGE) | DS_TOPIC_BIT(DS_T_CODEX_SESSIONS) |                    \
     DS_TOPIC_BIT(DS_T_SESSION))

typedef struct {
    ds_topic_t usage;
    ds_topic_t sessions;
    const char *usage_title;
    const char *sessions_title;
} ds_agent_info_t;

static const ds_agent_info_t k_agents[DS_AGENT__COUNT] = {
    [DS_AGENT_CLAUDE] = {DS_T_CLAUDE_USAGE, DS_T_CLAUDE_SESSIONS, "Limity Claude",
                         "Sesje Claude Code"},
    [DS_AGENT_CODEX] = {DS_T_CODEX_USAGE, DS_T_CODEX_SESSIONS, "Limity Codex", "Sesje Codex"},
};

/* Part of the ds_ui singleton: objects of the current tile. */
static struct {
    lv_obj_t *root;
    ds_agents_layout_t layout;
    /* Section containers of the agents in the layout (NULL: agent not shown). */
    lv_obj_t *usage[DS_AGENT__COUNT];
    lv_obj_t *sessions[DS_AGENT__COUNT];
    lv_obj_t *arcs[DS_AGENT__COUNT][2];
} s_agents;

uint32_t ds_scr_agents_arc_color(int32_t pct)
{
    if (pct >= DS_SCR_AGENTS_DANGER_PCT) {
        return DS_C_DANGER;
    }
    if (pct >= DS_SCR_AGENTS_WARN_PCT) {
        return DS_C_ACCENT;
    }
    return DS_C_OK;
}

lv_obj_t *ds_scr_agents_arc(ds_agent_t agent, ds_scr_agents_window_t w)
{
    if ((unsigned)agent >= (unsigned)DS_AGENT__COUNT ||
        (unsigned)w > (unsigned)DS_SCR_AGENTS_WEEKLY) {
        return NULL;
    }
    return s_agents.arcs[agent][w];
}

ds_agents_layout_t ds_scr_agents_layout(void)
{
    return s_agents.root != NULL ? s_agents.layout : DS_AGENTS_CLAUDE;
}

/* --- Layout ------------------------------------------------------------------------- */

typedef enum { DS_AGENT_ST_UNKNOWN, DS_AGENT_ST_OFF, DS_AGENT_ST_ON } ds_agent_state_t;

static ds_agent_state_t agent_state(const ds_model_t *m, ds_agent_t a)
{
    ds_status_t usage = m->meta[k_agents[a].usage].status;
    ds_status_t sessions = m->meta[k_agents[a].sessions].status;
    if (usage == DS_ST_DISABLED || sessions == DS_ST_DISABLED) {
        return DS_AGENT_ST_OFF;
    }
    ds_status_t st[2] = {usage, sessions};
    for (int i = 0; i < 2; i++) {
        if (st[i] == DS_ST_OK || st[i] == DS_ST_STALE || st[i] == DS_ST_ERROR) {
            return DS_AGENT_ST_ON;
        }
    }
    /* No state or redacted (lock, disconnect, start): says nothing about the agent. */
    return DS_AGENT_ST_UNKNOWN;
}

ds_agents_layout_t ds_agents_layout_for(const ds_model_t *m, ds_agents_layout_t previous)
{
    if (m == NULL) {
        return previous;
    }
    ds_agent_state_t claude = agent_state(m, DS_AGENT_CLAUDE);
    ds_agent_state_t codex = agent_state(m, DS_AGENT_CODEX);
    if (claude == DS_AGENT_ST_UNKNOWN && codex == DS_AGENT_ST_UNKNOWN) {
        return previous;
    }
    if (claude == DS_AGENT_ST_ON && codex == DS_AGENT_ST_ON) {
        return DS_AGENTS_GRID;
    }
    /* An unknown agent counts as off here; both off: Claude's layout. */
    return codex == DS_AGENT_ST_ON ? DS_AGENTS_CODEX : DS_AGENTS_CLAUDE;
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

static bool grid(void)
{
    return s_agents.layout == DS_AGENTS_GRID;
}

/*
 * Agent logo: Claude's in white on its colored tile like the other sources; the OpenAI
 * mark in its own DS_C_CODEX on a light tile, because its guidelines allow no other
 * colour (a white mark on a black tile would recolour it; assets-src/LICENSES.md).
 */
static void agent_icon(lv_obj_t *parent, ds_agent_t a, int32_t size)
{
    if (a == DS_AGENT_CLAUDE) {
        ds_source_icon_create(parent, DS_ICON_CLAUDE_LOGO, DS_C_CLAUDE, size);
        return;
    }
    lv_obj_t *box = plain_box(parent);
    lv_obj_set_size(box, size, size);
    lv_obj_set_style_radius(box, size * 2 / 7, 0);
    lv_obj_set_style_bg_opa(box, LV_OPA_COVER, 0);
    lv_obj_set_style_bg_color(box, lv_color_hex(DS_C_WHITE), 0);
    lv_obj_set_style_border_width(box, 1, 0);
    lv_obj_set_style_border_color(box, lv_color_hex(DS_C_CHIP), 0);
    lv_obj_t *glyph = label(box, &ds_icons_24, DS_C_CODEX, DS_ICON_OPENAI);
    lv_obj_center(glyph);
}

/* Card header: agent logo, title and the "stale" mark when stale. */
static void card_header(lv_obj_t *card, ds_agent_t a, const char *title, bool stale)
{
    lv_obj_t *row = plain_box(card);
    lv_obj_set_size(row, LV_PCT(100), LV_SIZE_CONTENT);
    lv_obj_set_flex_flow(row, LV_FLEX_FLOW_ROW);
    lv_obj_set_flex_align(row, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_column(row, 10, 0);
    agent_icon(row, a, grid() ? DS_SCR_AGENTS_GRID_ICON : DS_SCR_AGENTS_ICON);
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
    lv_obj_set_style_pad_row(card, grid() ? 8 : 10, 0);
    if (grid()) {
        lv_obj_set_style_pad_all(card, DS_SCR_AGENTS_GRID_CARD_PAD, 0);
    }
    return card;
}

static const ds_agent_usage_t *usage_of(const ds_model_t *m, ds_agent_t a)
{
    return a == DS_AGENT_CODEX ? &m->codex_usage : &m->claude_usage;
}

static const ds_agent_sessions_t *sessions_of(const ds_model_t *m, ds_agent_t a)
{
    return a == DS_AGENT_CODEX ? &m->codex_sessions : &m->claude_sessions;
}

/* --- Limits (claude_usage, codex_usage) --------------------------------------------- */

static void gauge(lv_obj_t *parent, ds_agent_t a, ds_scr_agents_window_t which, const char *title,
                  const ds_usage_window_t *w, int32_t off)
{
    bool compact = grid();
    int32_t size = compact ? DS_SCR_AGENTS_GRID_ARC : DS_SCR_AGENTS_ARC;
    int32_t width = compact ? DS_SCR_AGENTS_GRID_ARC_W : DS_SCR_AGENTS_ARC_W;

    lv_obj_t *col = plain_box(parent);
    lv_obj_set_size(col, compact ? DS_SCR_AGENTS_GRID_GAUGE_W : size, LV_SIZE_CONTENT);
    lv_obj_set_flex_flow(col, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_flex_align(col, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_row(col, compact ? 2 : 4, 0);

    label(col, compact ? &ds_font_16 : &ds_font_20, DS_C_TEXT, title);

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
    lv_obj_set_style_arc_color(arc, lv_color_hex(DS_SCR_AGENTS_TRACK), LV_PART_MAIN);
    /* Color from the rounded value, the same as in the label (69.6% is "70%" and accent). */
    uint32_t color = has_pct ? ds_scr_agents_arc_color(value) : DS_C_MUTED;
    lv_obj_set_style_arc_color(arc, lv_color_hex(color), LV_PART_INDICATOR);
    s_agents.arcs[a][which] = arc;

    /* Percentage in the middle of the arc, caption below it (large arcs only). */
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
    label(mid, compact ? &ds_font_20 : &ds_font_28, DS_C_TEXT, buf);
    if (!compact) {
        label(mid, &ds_font_16, DS_C_MUTED, "wykorzystane");
    }

    char when[40];
    ds_fmt_day_hhmm(w->present ? w->resets_at : 0, off, when, sizeof(when));
    snprintf(buf, sizeof(buf), "reset %s", when);
    label(col, &ds_font_16, DS_C_MUTED, buf);
}

static void build_usage(const ds_model_t *m, ds_agent_t a)
{
    lv_obj_t *box = s_agents.usage[a];
    lv_obj_clean(box);
    s_agents.arcs[a][DS_SCR_AGENTS_5H] = NULL;
    s_agents.arcs[a][DS_SCR_AGENTS_WEEKLY] = NULL;

    ds_topic_t topic = k_agents[a].usage;
    ds_topic_view_t view = ds_ui_topic_view(m, topic);
    if (view == DS_VIEW_UNAVAILABLE) {
        ds_ui_unavailable_card(box, m, topic, k_agents[a].usage_title);
        return;
    }
    if (view != DS_VIEW_DATA && view != DS_VIEW_STALE) {
        return;
    }
    const ds_agent_usage_t *u = usage_of(m, a);

    lv_obj_t *card = column_card(box);
    lv_obj_set_flex_grow(card, 1);
    card_header(card, a, k_agents[a].usage_title, view == DS_VIEW_STALE);
    lv_obj_t *row = plain_box(card);
    lv_obj_set_width(row, LV_PCT(100));
    lv_obj_set_flex_grow(row, 1);
    lv_obj_set_flex_flow(row, LV_FLEX_FLOW_ROW);
    /* Only one window: its arc alone, centred; neither: both arcs with "—". */
    bool has_5h = u->five_hour.present;
    bool has_weekly = u->weekly.present;
    lv_flex_align_t main = has_5h != has_weekly ? LV_FLEX_ALIGN_CENTER
                           : grid()             ? LV_FLEX_ALIGN_SPACE_EVENLY
                                                : LV_FLEX_ALIGN_SPACE_BETWEEN;
    lv_obj_set_flex_align(row, main, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    int32_t off = ds_fmt_offset_s(m);
    if (has_5h || !has_weekly) {
        gauge(row, a, DS_SCR_AGENTS_5H, "Limit 5 h", &u->five_hour, off);
    }
    if (has_weekly || !has_5h) {
        gauge(row, a, DS_SCR_AGENTS_WEEKLY, "Tydzień", &u->weekly, off);
    }
}

/* --- Sessions (claude_sessions, codex_sessions) ------------------------------------- */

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

static void build_sessions(const ds_model_t *m, ds_agent_t a)
{
    lv_obj_t *box = s_agents.sessions[a];
    lv_obj_clean(box);
    ds_topic_t topic = k_agents[a].sessions;
    ds_topic_view_t view = ds_ui_topic_view(m, topic);
    if (view == DS_VIEW_UNAVAILABLE) {
        ds_ui_unavailable_card(box, m, topic, k_agents[a].sessions_title);
        return;
    }
    if (view != DS_VIEW_DATA && view != DS_VIEW_STALE) {
        return;
    }
    lv_obj_t *card = column_card(box);
    lv_obj_set_height(card, LV_PCT(100));
    lv_obj_set_style_pad_row(card, 8, 0);
    card_header(card, a, k_agents[a].sessions_title, view == DS_VIEW_STALE);

    lv_obj_t *list = plain_box(card);
    lv_obj_set_width(list, LV_PCT(100));
    lv_obj_set_flex_grow(list, 1);
    lv_obj_set_flex_flow(list, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_style_pad_row(list, 6, 0);
    lv_obj_set_scrollable(list, true);
    lv_obj_set_scroll_dir(list, LV_DIR_VER);
    lv_obj_set_scrollbar_mode(list, LV_SCROLLBAR_MODE_AUTO);

    const ds_agent_sessions_t *cs = sessions_of(m, a);
    if (cs->n_sessions == 0) {
        label(list, &ds_font_16, DS_C_MUTED, "Brak sesji");
        return;
    }
    int32_t off = ds_fmt_offset_s(m);
    for (uint8_t i = 0; i < cs->n_sessions && i < DS_MAX_ITEMS; i++) {
        session_row(list, &cs->sessions[i], off);
    }
}

/* --- Layout frame ------------------------------------------------------------------- */

static lv_obj_t *section(lv_obj_t *parent)
{
    lv_obj_t *box = plain_box(parent);
    lv_obj_set_flex_flow(box, LV_FLEX_FLOW_COLUMN);
    return box;
}

/* Empty section containers of the layout (the content comes from build_usage/sessions). */
static void build_frame(ds_agents_layout_t layout)
{
    lv_obj_t *root = s_agents.root;
    lv_obj_clean(root);
    memset(s_agents.usage, 0, sizeof(s_agents.usage));
    memset(s_agents.sessions, 0, sizeof(s_agents.sessions));
    memset(s_agents.arcs, 0, sizeof(s_agents.arcs));
    s_agents.layout = layout;

    if (layout == DS_AGENTS_GRID) {
        lv_obj_set_style_pad_all(root, DS_SCR_AGENTS_GRID_PAD, 0);
        lv_obj_set_flex_flow(root, LV_FLEX_FLOW_ROW_WRAP);
        lv_obj_set_style_pad_column(root, DS_SCR_AGENTS_GRID_GAP, 0);
        lv_obj_set_style_pad_row(root, DS_SCR_AGENTS_GRID_GAP, 0);
        /* Rows in order: Claude (limits, sessions), then Codex. */
        for (int a = 0; a < DS_AGENT__COUNT; a++) {
            s_agents.usage[a] = section(root);
            lv_obj_set_size(s_agents.usage[a], DS_SCR_AGENTS_QUAD_W, DS_SCR_AGENTS_QUAD_H);
            s_agents.sessions[a] = section(root);
            lv_obj_set_size(s_agents.sessions[a], DS_SCR_AGENTS_QUAD_W, DS_SCR_AGENTS_QUAD_H);
        }
        return;
    }
    ds_agent_t a = layout == DS_AGENTS_CODEX ? DS_AGENT_CODEX : DS_AGENT_CLAUDE;
    lv_obj_set_style_pad_all(root, DS_SCR_AGENTS_PAD, 0);
    lv_obj_set_flex_flow(root, LV_FLEX_FLOW_ROW);
    lv_obj_set_style_pad_column(root, DS_SCR_AGENTS_GAP, 0);
    lv_obj_set_style_pad_row(root, 0, 0);
    s_agents.usage[a] = section(root);
    lv_obj_set_size(s_agents.usage[a], DS_SCR_AGENTS_LEFT_W, LV_PCT(100));
    s_agents.sessions[a] = section(root);
    lv_obj_set_height(s_agents.sessions[a], LV_PCT(100));
    lv_obj_set_flex_grow(s_agents.sessions[a], 1);
}

/* Bar tab: smart_toy for both agents, otherwise the shown agent's logo and color. */
static void apply_look(ds_agents_layout_t layout)
{
    switch (layout) {
    case DS_AGENTS_GRID:
        ds_ui_set_screen_look(DS_SCR_AGENTS, DS_ICON_CLAUDE, DS_C_CLAUDE);
        break;
    case DS_AGENTS_CODEX:
        ds_ui_set_screen_look(DS_SCR_AGENTS, DS_ICON_OPENAI, DS_C_CODEX);
        break;
    default:
        ds_ui_set_screen_look(DS_SCR_AGENTS, DS_ICON_CLAUDE_LOGO, DS_C_CLAUDE);
        break;
    }
}

/* --- Screen ---------------------------------------------------------------------------- */

static void on_root_delete(lv_event_t *e)
{
    (void)e;
    memset(&s_agents, 0, sizeof(s_agents));
    s_agents.layout = DS_AGENTS_CLAUDE;
}

static void create(lv_obj_t *tile)
{
    memset(&s_agents, 0, sizeof(s_agents));
    lv_obj_t *root = plain_box(tile);
    lv_obj_set_size(root, LV_PCT(100), LV_PCT(100));
    lv_obj_add_event_cb(root, on_root_delete, LV_EVENT_DELETE, NULL);
    s_agents.root = root;
    /* Until the first state: Claude's layout (the default look of the tab). */
    build_frame(DS_AGENTS_CLAUDE);
}

static void update(const ds_model_t *m, uint32_t changed)
{
    if (s_agents.root == NULL || m == NULL) {
        return;
    }
    ds_agents_layout_t layout = ds_agents_layout_for(m, s_agents.layout);
    if (layout != s_agents.layout) {
        build_frame(layout);
        apply_look(layout);
        changed = DS_SCR_AGENTS_TOPICS;
    }
    bool session = (changed & DS_TOPIC_BIT(DS_T_SESSION)) != 0;
    for (int i = 0; i < DS_AGENT__COUNT; i++) {
        ds_agent_t a = (ds_agent_t)i;
        if (s_agents.usage[a] != NULL &&
            (session || (changed & DS_TOPIC_BIT(k_agents[a].usage)) != 0)) {
            build_usage(m, a);
        }
        if (s_agents.sessions[a] != NULL &&
            (session || (changed & DS_TOPIC_BIT(k_agents[a].sessions)) != 0)) {
            build_sessions(m, a);
        }
    }
}

static const ds_screen_ops_t s_ops = {create, update, DS_SCR_AGENTS_TOPICS};

const ds_screen_ops_t *ds_scr_agents_ops(void)
{
    return &s_ops;
}
