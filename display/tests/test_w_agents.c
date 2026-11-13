/* Agents widgets (layouts plan E7): agent_usage and agent_sessions. */
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "assets/ds_icons.h"
#include "ds_test_model.h"
#include "ui/w_agent_sessions.h"
#include "ui/w_agent_usage.h"
#include "w_e7_support.h"

static void register_types(void)
{
    ds_widget_register(ds_w_agent_usage_type());
    ds_widget_register(ds_w_agent_sessions_type());
}

void setUp(void)
{
    e7_set_up(register_types);
}

void tearDown(void)
{
    e7_tear_down();
}

/* --- Helpers ----------------------------------------------------------------------------- */

/* Default layout: Claude's usage and sessions on top, Codex's below. */
#define W_CLAUDE_USAGE 0
#define W_CLAUDE_SESSIONS 1
#define W_CODEX_USAGE 2
#define W_CODEX_SESSIONS 3

static lv_obj_t *agents_tile(void)
{
    return ds_carousel_tile(E7_SCR_AGENTS);
}

static lv_obj_t *agents_box(int w)
{
    return box_of(E7_SCR_AGENTS, w);
}

/* Usage topic of an agent with both windows given as JSON (a window object or null). */
static void apply_usage(bool codex, const char *five_hour, const char *weekly)
{
    char json[512];
    snprintf(json, sizeof(json),
             "{\"v\":1,\"type\":\"topic\",\"name\":\"%s\",\"state\":{\"status\":\"ok\","
             "\"updated_at\":\"2026-10-06T09:39:00+02:00\",\"error\":null,"
             "\"data\":{\"%s\":%s,\"weekly\":%s}}}",
             codex ? "codex_usage" : "claude_usage", codex ? "five_hour" : "session_5h",
             five_hour, weekly);
    apply_json(json);
}

/* One usage or sessions widget of an agent at w×h, with that agent's samples. */
static void layout_one(const char *type, bool codex, int w, int h)
{
    const char *kind = strcmp(type, "agent_usage") == 0 ? "usage" : "sessions";
    char topic[32];
    snprintf(topic, sizeof(topic), "%s_%s", codex ? "codex" : "claude", kind);
    apply_layout_with(type, w, h, codex ? "{'agent':'codex'}" : "{'agent':'claude'}", topic);
    char sample[64];
    snprintf(sample, sizeof(sample), "topic_%s_ok.json", topic);
    apply_sample(sample);
}

/* Nearest ancestor with a covering background: the card the arc is drawn in. */
static lv_obj_t *card_of(lv_obj_t *obj)
{
    for (lv_obj_t *o = lv_obj_get_parent(obj); o != NULL; o = lv_obj_get_parent(o)) {
        if (lv_obj_get_style_bg_opa(o, LV_PART_MAIN) == LV_OPA_COVER) {
            return o;
        }
    }
    return NULL;
}

static void assert_centred_in_card(lv_obj_t *arc)
{
    TEST_ASSERT_NOT_NULL(arc);
    lv_obj_update_layout(arc);
    lv_obj_t *card = card_of(arc);
    TEST_ASSERT_NOT_NULL(card);
    lv_area_t a;
    lv_area_t c;
    lv_obj_get_coords(arc, &a);
    lv_obj_get_coords(card, &c);
    TEST_ASSERT_INT32_WITHIN(1, (c.x1 + c.x2) / 2, (a.x1 + a.x2) / 2);
}

static void set_5h(bool codex, bool has, double pct)
{
    ds_agent_usage_t *u = codex ? DS_TM_CODEX_USAGE(&s_model) : DS_TM_CLAUDE_USAGE(&s_model);
    TEST_ASSERT_NOT_NULL(u);
    u->five_hour.present = true;
    u->five_hour.has_used_pct = has;
    u->five_hour.used_pct = pct;
    ds_ui_model_changed(&s_model, ds_model_mask(&s_model, codex ? "codex_usage" : "claude_usage"));
}

static void assert_arc_color(lv_obj_t *box, uint32_t hex)
{
    lv_obj_t *arc = ds_w_agent_usage_arc(box, DS_W_AGENT_5H);
    TEST_ASSERT_NOT_NULL(arc);
    lv_color_t c = lv_obj_get_style_arc_color(arc, LV_PART_INDICATOR);
    TEST_ASSERT_EQUAL_HEX32(hex, lv_color_to_u32(c) & 0xffffff);
}

/* --- Types ------------------------------------------------------------------------------- */

static void test_types(void)
{
    TEST_ASSERT_EQUAL_STRING("agent_usage", ds_w_agent_usage_type()->name);
    TEST_ASSERT_EQUAL_UINT8(3, ds_w_agent_usage_type()->min_w);
    TEST_ASSERT_EQUAL_UINT8(2, ds_w_agent_usage_type()->min_h);
    TEST_ASSERT_EQUAL_STRING("agent_sessions", ds_w_agent_sessions_type()->name);
    TEST_ASSERT_EQUAL_UINT8(3, ds_w_agent_sessions_type()->min_w);
    TEST_ASSERT_EQUAL_UINT8(2, ds_w_agent_sessions_type()->min_h);
}

/* --- Default layout ------------------------------------------------------------------- */

static void test_default_layout_texts(void)
{
    start_active();
    lv_obj_t *t = agents_tile();
    TEST_ASSERT_EQUAL(1, count_labels(agents_box(W_CLAUDE_USAGE), "Limity Claude", true));
    TEST_ASSERT_EQUAL(1, count_labels(agents_box(W_CLAUDE_SESSIONS), "Sesje Claude Code", true));
    TEST_ASSERT_EQUAL(1, count_labels(agents_box(W_CODEX_USAGE), "Limity Codex", true));
    TEST_ASSERT_EQUAL(1, count_labels(agents_box(W_CODEX_SESSIONS), "Sesje Codex", true));
    TEST_ASSERT_EQUAL(2, count_labels(t, "Limit 5 h", true));
    TEST_ASSERT_EQUAL(2, count_labels(t, "Tydzień", true));
    TEST_ASSERT_EQUAL(1, count_labels(agents_box(W_CLAUDE_USAGE), "100%", true));
    TEST_ASSERT_EQUAL(1, count_labels(agents_box(W_CLAUDE_USAGE), "43%", true));
    TEST_ASSERT_EQUAL(1, count_labels(agents_box(W_CODEX_USAGE), "12%", true));
    TEST_ASSERT_EQUAL(1, count_labels(agents_box(W_CODEX_USAGE), "40%", true));
    TEST_ASSERT_EQUAL(2, count_labels(t, "reset dziś 13:20", true));
    TEST_ASSERT_EQUAL(2, count_labels(t, "reset pt 10:00", true));
    /* Compact arcs at 3×2, no "wykorzystane". */
    TEST_ASSERT_FALSE(ds_w_agent_usage_large(agents_box(W_CLAUDE_USAGE)));
    TEST_ASSERT_EQUAL(0, count_labels(t, "wykorzystane", true));
    /* The cost from the daemon (stats) is not shown. */
    TEST_ASSERT_TRUE(DS_TM_CLAUDE_USAGE(&s_model)->stats.present);
    TEST_ASSERT_EQUAL(0, count_labels(t, "USD", false));
    TEST_ASSERT_EQUAL(0, count_labels(t, "tokenów", false));
    /* Sessions. */
    lv_obj_t *codex = agents_box(W_CODEX_SESSIONS);
    TEST_ASSERT_EQUAL(1, count_labels(codex, "demo-cli", true));
    TEST_ASSERT_EQUAL(1, count_labels(codex, "czeka na odpowiedź · od 09:40", true));
    TEST_ASSERT_EQUAL(1, count_labels(codex, "skończone · od 09:36", true));
    TEST_ASSERT_EQUAL(1, count_labels(codex, "pracuje · od 09:12", true));
    lv_obj_t *claude = agents_box(W_CLAUDE_SESSIONS);
    TEST_ASSERT_EQUAL(1, count_labels(claude, "zażółć", true));
    TEST_ASSERT_EQUAL(1, count_labels(claude, "pracuje · od 09:02", true));
    TEST_ASSERT_EQUAL(1, count_labels(claude, "od 09:30", false));
    TEST_ASSERT_EQUAL(2, count_labels(t, "demo-api", true));
}

static void test_sessions_empty_list(void)
{
    start_active();
    apply_json("{\"v\":1,\"type\":\"topic\",\"name\":\"codex_sessions\",\"state\":{\"status\":"
               "\"ok\",\"updated_at\":null,\"error\":null,\"data\":{\"sessions\":[]}}}");
    TEST_ASSERT_EQUAL(1, count_labels(agents_box(W_CODEX_SESSIONS), "Brak sesji", true));
    TEST_ASSERT_EQUAL(0, count_labels(agents_box(W_CODEX_SESSIONS), "demo-cli", true));
    TEST_ASSERT_EQUAL(0, count_labels(agents_box(W_CLAUDE_SESSIONS), "Brak sesji", true));
    TEST_ASSERT_EQUAL(1, count_labels(agents_box(W_CLAUDE_SESSIONS), "demo-api", true));
}

/* --- Topics and options from the layout ------------------------------------------------ */

static void test_topic_from_layout(void)
{
    start_active();
    /* The Codex option with its topic: Codex's card and data. */
    layout_one("agent_usage", true, 3, 2);
    TEST_ASSERT_EQUAL(1, count_labels(widget_box(), "Limity Codex", true));
    TEST_ASSERT_EQUAL(1, count_labels(widget_box(), "12%", true));
    TEST_ASSERT_EQUAL(0, count_labels(widget_box(), "100%", true));
    /* A topic that is off (not in layout.topics): no content. */
    apply_layout_widgets("{'type':'agent_usage','at':[0,0],'size':[3,2],"
                         "'options':{'agent':'claude'},'topics':['claude_usage'],"
                         "'available':true,'reason':null}",
                         "[]");
    apply_sample("topic_claude_usage_ok.json");
    TEST_ASSERT_EQUAL(0, count_labels(widget_box(), "Limity Claude", true));
    TEST_ASSERT_EQUAL(0, count_labels(widget_box(), "100%", true));
    /* Two instances of one type on a screen, each with its own topic. */
    apply_layout_widgets(
        "{'type':'agent_sessions','at':[0,0],'size':[3,2],'options':{'agent':'claude'},"
        "'topics':['claude_sessions'],'available':true,'reason':null},"
        "{'type':'agent_sessions','at':[3,0],'size':[3,2],'options':{'agent':'codex'},"
        "'topics':['codex_sessions'],'available':true,'reason':null}",
        "['claude_sessions','codex_sessions']");
    apply_sample("topic_claude_sessions_ok.json");
    apply_sample("topic_codex_sessions_ok.json");
    TEST_ASSERT_EQUAL(1, count_labels(box_of(0, 0), "Sesje Claude Code", true));
    TEST_ASSERT_EQUAL(0, count_labels(box_of(0, 0), "demo-cli", true));
    TEST_ASSERT_EQUAL(1, count_labels(box_of(0, 1), "Sesje Codex", true));
    TEST_ASSERT_EQUAL(1, count_labels(box_of(0, 1), "demo-cli", true));
    /* Only the changed topic's widget is rebuilt. */
    lv_obj_t *first = lv_obj_get_child(lv_obj_get_child(box_of(0, 1), 0), 0);
    TEST_ASSERT_NOT_NULL(first);
    apply_json("{\"v\":1,\"type\":\"topic\",\"name\":\"claude_sessions\",\"state\":{\"status\":"
               "\"ok\",\"updated_at\":null,\"error\":null,\"data\":{\"sessions\":[]}}}");
    TEST_ASSERT_EQUAL(1, count_labels(box_of(0, 0), "Brak sesji", true));
    TEST_ASSERT_EQUAL_PTR(first, lv_obj_get_child(lv_obj_get_child(box_of(0, 1), 0), 0));
    TEST_ASSERT_EQUAL(1, count_labels(box_of(0, 1), "demo-cli", true));
}

static void test_brand_icons(void)
{
    start_active();
    /* OpenAI mark: the glyph in DS_C_CODEX on a white tile. */
    lv_obj_t *codex = agents_box(W_CODEX_USAGE);
    TEST_ASSERT_EQUAL(1, count_labels(codex, DS_ICON_OPENAI, true));
    TEST_ASSERT_EQUAL(1, count_labels(agents_box(W_CODEX_SESSIONS), DS_ICON_OPENAI, true));
    TEST_ASSERT_EQUAL(0, count_labels(codex, DS_ICON_CLAUDE_LOGO, true));
    /* Find the glyph label. */
    lv_obj_t *stack[64];
    int top = 0;
    lv_obj_t *glyph = NULL;
    stack[top++] = codex;
    while (top > 0 && glyph == NULL) {
        lv_obj_t *o = stack[--top];
        if (lv_obj_check_type(o, &lv_label_class) &&
            strcmp(lv_label_get_text(o), DS_ICON_OPENAI) == 0) {
            glyph = o;
        }
        for (uint32_t i = 0; i < lv_obj_get_child_count(o) && top < 64; i++) {
            stack[top++] = lv_obj_get_child(o, (int32_t)i);
        }
    }
    TEST_ASSERT_NOT_NULL(glyph);
    TEST_ASSERT_EQUAL_HEX32(DS_C_CODEX,
                            lv_color_to_u32(lv_obj_get_style_text_color(glyph, 0)) & 0xffffff);
    lv_obj_t *tile = lv_obj_get_parent(glyph);
    TEST_ASSERT_EQUAL_HEX32(DS_C_WHITE,
                            lv_color_to_u32(lv_obj_get_style_bg_color(tile, 0)) & 0xffffff);
    /* Claude: its logo, no OpenAI mark. */
    TEST_ASSERT_EQUAL(1, count_labels(agents_box(W_CLAUDE_USAGE), DS_ICON_CLAUDE_LOGO, true));
    TEST_ASSERT_EQUAL(0, count_labels(agents_box(W_CLAUDE_USAGE), DS_ICON_OPENAI, true));
}

/* --- Usage arcs ---------------------------------------------------------------------- */

static void test_usage_single_window_centred(void)
{
    start_active();
    /* Codex without the 5-hour window (compact). */
    apply_sample("topic_codex_usage_weekly_only.json");
    lv_obj_t *codex = agents_box(W_CODEX_USAGE);
    TEST_ASSERT_NULL(ds_w_agent_usage_arc(codex, DS_W_AGENT_5H));
    assert_centred_in_card(ds_w_agent_usage_arc(codex, DS_W_AGENT_WEEKLY));
    TEST_ASSERT_EQUAL(0, count_labels(codex, "Limit 5 h", true));
    TEST_ASSERT_EQUAL(1, count_labels(codex, "40%", true));
    TEST_ASSERT_NOT_NULL(ds_w_agent_usage_arc(agents_box(W_CLAUDE_USAGE), DS_W_AGENT_5H));
    TEST_ASSERT_NOT_NULL(ds_w_agent_usage_arc(agents_box(W_CLAUDE_USAGE), DS_W_AGENT_WEEKLY));

    /* Claude without the weekly window, large arcs at 3×4. */
    layout_one("agent_usage", false, 3, 4);
    apply_usage(false, "{\"used_pct\":12.0,\"resets_at\":\"2026-10-06T13:20:00+02:00\"}", "null");
    TEST_ASSERT_TRUE(ds_w_agent_usage_large(widget_box()));
    TEST_ASSERT_NULL(ds_w_agent_usage_arc(widget_box(), DS_W_AGENT_WEEKLY));
    assert_centred_in_card(ds_w_agent_usage_arc(widget_box(), DS_W_AGENT_5H));
    TEST_ASSERT_EQUAL(0, count_labels(widget_box(), "Tydzień", true));
}

static void test_usage_no_window_shows_two_dashes(void)
{
    start_active();
    apply_usage(true, "null", "null");
    lv_obj_t *codex = agents_box(W_CODEX_USAGE);
    TEST_ASSERT_NOT_NULL(ds_w_agent_usage_arc(codex, DS_W_AGENT_5H));
    TEST_ASSERT_NOT_NULL(ds_w_agent_usage_arc(codex, DS_W_AGENT_WEEKLY));
    TEST_ASSERT_EQUAL(2, count_labels(codex, "—", true));
    /* used_pct null in a present window: "—", not 0%. */
    apply_usage(false, "{\"used_pct\":null,\"resets_at\":null}", "null");
    lv_obj_t *claude = agents_box(W_CLAUDE_USAGE);
    TEST_ASSERT_NOT_NULL(ds_w_agent_usage_arc(claude, DS_W_AGENT_5H));
    TEST_ASSERT_NULL(ds_w_agent_usage_arc(claude, DS_W_AGENT_WEEKLY));
    TEST_ASSERT_EQUAL(1, count_labels(claude, "—", true));
    TEST_ASSERT_EQUAL(0, count_labels(claude, "0%", true));
    apply_usage(false, "null", "null");
    TEST_ASSERT_EQUAL(2, count_labels(claude, "—", true));
    TEST_ASSERT_EQUAL(0, count_labels(claude, "reset pt", false));
}

static void test_usage_arc_colors_follow_thresholds(void)
{
    start_active();
    for (int a = 0; a < 2; a++) {
        bool codex = a == 1;
        lv_obj_t *box = agents_box(codex ? W_CODEX_USAGE : W_CLAUDE_USAGE);
        set_5h(codex, true, 65.0);
        assert_arc_color(box, DS_C_OK);
        TEST_ASSERT_EQUAL(1, count_labels(box, "65%", true));
        TEST_ASSERT_EQUAL(65, lv_arc_get_value(ds_w_agent_usage_arc(box, DS_W_AGENT_5H)));
        set_5h(codex, true, 85.0);
        assert_arc_color(box, DS_C_ACCENT);
        set_5h(codex, true, 250.0);
        assert_arc_color(box, DS_C_DANGER);
        TEST_ASSERT_EQUAL(1, count_labels(box, "250%", true));
        TEST_ASSERT_EQUAL(100, lv_arc_get_value(ds_w_agent_usage_arc(box, DS_W_AGENT_5H)));
        set_5h(codex, true, 69.4);
        assert_arc_color(box, DS_C_OK);
        TEST_ASSERT_EQUAL(1, count_labels(box, "69%", true));
        /* Color from the rounded value as in the text: 69.6% is "70%" and accent. */
        set_5h(codex, true, 69.6);
        assert_arc_color(box, DS_C_ACCENT);
        TEST_ASSERT_EQUAL(1, count_labels(box, "70%", true));
        set_5h(codex, true, 90.0);
        assert_arc_color(box, DS_C_DANGER);
        set_5h(codex, false, 0.0);
        assert_arc_color(box, DS_C_MUTED);
        TEST_ASSERT_EQUAL(0, count_labels(box, "0%", true));
        TEST_ASSERT_EQUAL(1, count_labels(box, "—", true));
    }
}

static void test_usage_large_from_three_rows(void)
{
    start_active();
    static const struct {
        int w, h;
        bool large;
    } k_cases[] = {{3, 2, false}, {6, 2, false}, {3, 3, true}, {3, 4, true}, {6, 4, true}};
    for (size_t i = 0; i < sizeof(k_cases) / sizeof(k_cases[0]); i++) {
        layout_one("agent_usage", false, k_cases[i].w, k_cases[i].h);
        char msg[32];
        snprintf(msg, sizeof(msg), "%d×%d", k_cases[i].w, k_cases[i].h);
        TEST_ASSERT_EQUAL_MESSAGE(k_cases[i].large, ds_w_agent_usage_large(widget_box()), msg);
        TEST_ASSERT_EQUAL_MESSAGE(k_cases[i].large ? 2 : 0,
                                  count_labels(widget_box(), "wykorzystane", true), msg);
    }
    /* Full height at 3×4: arcs of about the former single-agent size. */
    layout_one("agent_usage", false, 3, 4);
    lv_obj_t *arc = ds_w_agent_usage_arc(widget_box(), DS_W_AGENT_5H);
    TEST_ASSERT_GREATER_OR_EQUAL_INT32(160, lv_obj_get_width(arc));
}

/* --- States ---------------------------------------------------------------------------- */

static void test_unavailable_lock_and_disconnect(void)
{
    start_active();
    lv_obj_t *t = agents_tile();
    apply_error("claude_usage", "ccusage: błąd uruchomienia");
    apply_error("codex_sessions", "codex: brak hooków");
    TEST_ASSERT_EQUAL(1, count_labels(agents_box(W_CLAUDE_USAGE), "ccusage: błąd uruchomienia",
                                      true));
    TEST_ASSERT_EQUAL(1, count_labels(agents_box(W_CLAUDE_USAGE), "Limity Claude", true));
    TEST_ASSERT_EQUAL(1, count_labels(agents_box(W_CODEX_SESSIONS), "codex: brak hooków", true));
    TEST_ASSERT_EQUAL(1, count_labels(agents_box(W_CODEX_SESSIONS), "Sesje Codex", true));
    TEST_ASSERT_NULL(ds_w_agent_usage_arc(agents_box(W_CLAUDE_USAGE), DS_W_AGENT_5H));
    TEST_ASSERT_NOT_NULL(ds_w_agent_usage_arc(agents_box(W_CODEX_USAGE), DS_W_AGENT_5H));
    TEST_ASSERT_EQUAL(1, count_labels(t, "Limit 5 h", true));

    /* Lock: no content. */
    apply_sample("snapshot_locked.json");
    TEST_ASSERT_NULL(ds_w_agent_usage_arc(agents_box(W_CODEX_USAGE), DS_W_AGENT_5H));
    TEST_ASSERT_EQUAL(0, count_all_labels(t, "zażółć"));
    TEST_ASSERT_EQUAL(0, count_all_labels(t, "Limity"));
    TEST_ASSERT_EQUAL(0, count_all_labels(t, "Sesje"));
    TEST_ASSERT_EQUAL(0, count_all_labels(t, "%"));

    /* Unlock, then disabled: the grey cards with the titles. */
    apply_sample("snapshot_active.json");
    TEST_ASSERT_EQUAL(2, count_labels(t, "zażółć", true));
    apply_status("claude_usage", "disabled");
    apply_status("claude_sessions", "disabled");
    TEST_ASSERT_EQUAL(2, count_labels(t, "Wyłączone w configu", true));
    TEST_ASSERT_EQUAL(1, count_labels(t, "Limity Claude", true));
    TEST_ASSERT_EQUAL(1, count_labels(t, "Sesje Claude Code", true));
    TEST_ASSERT_EQUAL(1, count_labels(t, "Limity Codex", true));

    /* Disconnect: no content. */
    disconnect();
    TEST_ASSERT_EQUAL(0, count_all_labels(t, "Limity"));
    TEST_ASSERT_EQUAL(0, count_all_labels(t, "zażółć"));
    TEST_ASSERT_EQUAL(0, count_all_labels(t, "Wyłączone"));
    start_active();
    TEST_ASSERT_EQUAL(2, count_labels(t, "zażółć", true));
}

static void test_times_follow_clock_offset(void)
{
    start_active();
    /* Daemon in the UTC zone: reset and session hours 2 h earlier. */
    char *json = ds_samples_load("topic_clock_ok.json");
    TEST_ASSERT_NOT_NULL(json);
    char *p = strstr(json, "\"iso\": \"2026-10-06T09:41:00+02:00\"");
    TEST_ASSERT_NOT_NULL(p);
    memcpy(p + 19, "07:41:00+00:00", 14);
    apply_json(json);
    free(json);
    apply_sample("topic_claude_usage_ok.json");
    apply_sample("topic_claude_sessions_ok.json");
    apply_sample("topic_codex_usage_ok.json");
    apply_sample("topic_codex_sessions_ok.json");
    TEST_ASSERT_EQUAL(2, count_labels(agents_tile(), "reset dziś 11:20", true));
    TEST_ASSERT_EQUAL(1, count_labels(agents_tile(), "od 07:02", false));
    TEST_ASSERT_EQUAL(1, count_labels(agents_tile(), "pracuje · od 07:12", true));
}

/* --- Every size draws within its box ------------------------------------------------- */

static void test_within_box_at_every_size(void)
{
    start_active();
    static const char *const k_types[] = {"agent_usage", "agent_sessions"};
    for (size_t t = 0; t < 2; t++) {
        for (int codex = 0; codex < 2; codex++) {
            for (int w = 3; w <= 6; w++) {
                for (int h = 2; h <= 4; h++) {
                    layout_one(k_types[t], codex != 0, w, h);
                    char what[64];
                    snprintf(what, sizeof(what), "%s %s %d×%d", k_types[t],
                             codex ? "codex" : "claude", w, h);
                    TEST_ASSERT_TRUE_MESSAGE(count_objects(widget_box()) > 3, what);
                    assert_within_box(widget_box(), what);
                }
            }
        }
    }
    /* Unavailable at the minimum. */
    layout_one("agent_usage", false, 3, 2);
    apply_error("claude_usage", "ccusage: błąd uruchomienia");
    assert_within_box(widget_box(), "agent_usage error 3×2");
}

/* --- Snapshots ------------------------------------------------------------------------- */

static void test_snapshots_usage(void)
{
    start_active();
    layout_one("agent_usage", false, 3, 2);
    snap(widget_box(), "w_agent_usage_min");
    layout_one("agent_usage", true, 3, 2);
    apply_sample("topic_codex_usage_weekly_only.json");
    snap(widget_box(), "w_agent_usage_codex_weekly_only");
    layout_one("agent_usage", false, 3, 4);
    snap(widget_box(), "w_agent_usage_full");
    layout_one("agent_usage", true, 6, 4);
    snap(widget_box(), "w_agent_usage_max");
}

static void test_snapshots_sessions(void)
{
    start_active();
    layout_one("agent_sessions", false, 3, 2);
    snap(widget_box(), "w_agent_sessions_min");
    layout_one("agent_sessions", true, 3, 2);
    snap(widget_box(), "w_agent_sessions_codex");
    layout_one("agent_sessions", false, 6, 4);
    snap(widget_box(), "w_agent_sessions_max");
}

static void test_snapshot_agents_screen(void)
{
    start_active();
    show(E7_SCR_AGENTS);
    snap(lv_screen_active(), "w_screen_agents");
}

int main(void)
{
    UNITY_BEGIN();
    RUN_TEST(test_types);
    RUN_TEST(test_default_layout_texts);
    RUN_TEST(test_sessions_empty_list);
    RUN_TEST(test_topic_from_layout);
    RUN_TEST(test_brand_icons);
    RUN_TEST(test_usage_single_window_centred);
    RUN_TEST(test_usage_no_window_shows_two_dashes);
    RUN_TEST(test_usage_arc_colors_follow_thresholds);
    RUN_TEST(test_usage_large_from_three_rows);
    RUN_TEST(test_unavailable_lock_and_disconnect);
    RUN_TEST(test_times_follow_clock_offset);
    RUN_TEST(test_within_box_at_every_size);
    RUN_TEST(test_snapshots_usage);
    RUN_TEST(test_snapshots_sessions);
    RUN_TEST(test_snapshot_agents_screen);
    return UNITY_END();
}
