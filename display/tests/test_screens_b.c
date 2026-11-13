/* Agents, Music and Macros screens (task 11, Codex E3): scr_{agents,music,macros}* snapshots and touch. */
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "assets/ds_fonts.h"
#include "assets/ds_icons.h"
#include "cJSON.h"
#include "ds_platform.h"
#include "ds_samples.h"
#include "ds_test_display.h"
#include "model/ds_model.h"
#include "model/ds_proto.h"
#include "src/libs/lodepng/lodepng.h"
#include "ui/ds_art.h"
#include "ui/ds_carousel.h"
#include "ui/ds_fmt.h"
#include "ui/ds_macro_look.h"
#include "ui/ds_modal.h"
#include "ui/ds_theme.h"
#include "ui/ds_toast.h"
#include "ui/ds_ui.h"
#include "ui/scr_agents.h"
#include "ui/scr_macros.h"
#include "ui/scr_music.h"
#include "ds_test_model.h"
#include "unity.h"

#define EPOCH_0941 1791272460 /* 2026-10-06 09:41 in Warsaw */

/* The model is about 270 KB: static only. */
static ds_model_t s_model;

/* --- Dependency fakes ------------------------------------------------------ */

#define MAX_CALLS 16

typedef struct {
    char name[64];
    bool has_params;
    char params[256];
    ds_ui_action_cb_t cb;
    void *user;
} call_t;

static struct {
    call_t calls[MAX_CALLS];
    int n;
    int cancels;
    uint32_t last_cancel;
    int fetches;
    bool fetch_ret;
    ds_ui_http_cb_t fetch_cb;
    void *fetch_user;
} s_fake;

static uint32_t fake_action(const char *name, const char *params_json, ds_ui_action_cb_t cb,
                            void *user)
{
    TEST_ASSERT_TRUE(s_fake.n < MAX_CALLS);
    call_t *c = &s_fake.calls[s_fake.n++];
    snprintf(c->name, sizeof(c->name), "%s", name);
    c->has_params = params_json != NULL;
    snprintf(c->params, sizeof(c->params), "%s", params_json != NULL ? params_json : "");
    c->cb = cb;
    c->user = user;
    return (uint32_t)s_fake.n;
}

static void fake_cancel(uint32_t id)
{
    s_fake.cancels++;
    s_fake.last_cancel = id;
}

static bool fake_fetch_art(ds_ui_http_cb_t cb, void *user)
{
    s_fake.fetches++;
    s_fake.fetch_cb = cb;
    s_fake.fetch_user = user;
    return s_fake.fetch_ret;
}

static const ds_ui_deps_t s_deps = {fake_action, fake_cancel, fake_fetch_art};

/* --- Helpers ----------------------------------------------------------------- */

static void at_ms(uint32_t ms)
{
    ds_platform_host_set_ms(ms);
    ds_test_render();
}

/* Test time forward by 50 ms (after show: from 1000 ms). */
static uint32_t s_step_ms;

static void step(void)
{
    s_step_ms = s_step_ms < 1000 ? 1050 : s_step_ms + 50;
    at_ms(s_step_ms);
}

static void apply_json(const char *json)
{
    ds_slot_mask_t changed = 0;
    ds_event_t ev;
    ds_action_result_t res;
    ds_msg_kind_t kind = ds_proto_apply(&s_model, json, strlen(json), &changed, &ev, &res);
    if (kind == DS_MSG_ACTION_RESULT) {
        free(res.result_json);
    }
    if (changed != 0) {
        ds_ui_model_changed(&s_model, changed);
    }
    if (kind == DS_MSG_EVENT) {
        ds_ui_event(&ev);
    }
}

static void apply_sample(const char *name)
{
    char *json = ds_samples_load(name);
    TEST_ASSERT_NOT_NULL_MESSAGE(json, name);
    apply_json(json);
    free(json);
}

/* Action result from a sample (result_json to be freed by free). */
static ds_action_result_t load_result(const char *name)
{
    char *json = ds_samples_load(name);
    TEST_ASSERT_NOT_NULL_MESSAGE(json, name);
    ds_action_result_t res;
    TEST_ASSERT_EQUAL(DS_MSG_ACTION_RESULT,
                      ds_proto_apply(&s_model, json, strlen(json), NULL, NULL, &res));
    free(json);
    return res;
}

static ds_action_result_t result_ok(const char *result_json)
{
    ds_action_result_t res;
    memset(&res, 0, sizeof(res));
    res.ok = true;
    if (result_json != NULL) {
        res.result_json = malloc(strlen(result_json) + 1);
        strcpy(res.result_json, result_json);
    }
    return res;
}

static ds_action_result_t result_error(const char *code, const char *message)
{
    ds_action_result_t res;
    memset(&res, 0, sizeof(res));
    snprintf(res.error_code, sizeof(res.error_code), "%s", code);
    snprintf(res.error_message, sizeof(res.error_message), "%s", message);
    return res;
}

static void deliver(int i, ds_action_result_t *res)
{
    TEST_ASSERT_TRUE(i < s_fake.n);
    s_fake.calls[i].cb(s_fake.calls[i].user, res);
    free(res->result_json);
    res->result_json = NULL;
}

static bool read_fixture(const char *name, uint8_t **out, size_t *len)
{
    char path[512];
    snprintf(path, sizeof(path), "%s/%s", DS_FIXTURE_DIR, name);
    FILE *f = fopen(path, "rb");
    if (f == NULL) {
        return false;
    }
    fseek(f, 0, SEEK_END);
    long n = ftell(f);
    fseek(f, 0, SEEK_SET);
    *out = malloc((size_t)n);
    *len = (size_t)n;
    bool ok = *out != NULL && fread(*out, 1, (size_t)n, f) == (size_t)n;
    fclose(f);
    return ok;
}

/* The fake fetch_art's response to the last request. */
static void deliver_art(int status, const uint8_t *data, size_t len, const char *type)
{
    TEST_ASSERT_NOT_NULL(s_fake.fetch_cb);
    ds_ui_http_cb_t cb = s_fake.fetch_cb;
    s_fake.fetch_cb = NULL;
    cb(s_fake.fetch_user, status, data, len, type);
}

static void deliver_fixture_art(void)
{
    uint8_t *jpg = NULL;
    size_t len = 0;
    TEST_ASSERT_TRUE(read_fixture("art_baseline.jpg", &jpg, &len));
    deliver_art(200, jpg, len, "image/jpeg");
    free(jpg);
}

static void start_active(void)
{
    ds_ui_connection(true);
    apply_sample("hello.json");
    apply_sample("snapshot_active.json");
    ds_test_render();
}

static void show(ds_screen_t s)
{
    ds_ui_show_screen(s, false);
    at_ms(1000);
}

static lv_point_t center_of(lv_obj_t *obj)
{
    lv_area_t a;
    lv_obj_get_coords(obj, &a);
    lv_point_t p = {(a.x1 + a.x2) / 2, (a.y1 + a.y2) / 2};
    return p;
}

/* Touch pointer driven from the test. */
static lv_indev_t *s_indev;
static lv_point_t s_touch_point;
static lv_indev_state_t s_touch_state;

static void touch_read(lv_indev_t *indev, lv_indev_data_t *data)
{
    (void)indev;
    data->point = s_touch_point;
    data->state = s_touch_state;
}

static void tap(lv_obj_t *obj)
{
    TEST_ASSERT_NOT_NULL(obj);
    s_touch_point = center_of(obj);
    s_touch_state = LV_INDEV_STATE_PRESSED;
    lv_indev_read(s_indev);
    s_touch_state = LV_INDEV_STATE_RELEASED;
    lv_indev_read(s_indev);
}

static bool tree_visible(lv_obj_t *obj)
{
    for (lv_obj_t *o = obj; o != NULL; o = lv_obj_get_parent(o)) {
        if (lv_obj_is_hidden(o) || lv_obj_get_style_opa(o, LV_PART_MAIN) == LV_OPA_TRANSP) {
            return false;
        }
    }
    return true;
}

/* Number of visible labels under root whose text contains needle (exact: equal). */
static int count_labels(lv_obj_t *root, const char *needle, bool exact)
{
    int n = 0;
    if (lv_obj_check_type(root, &lv_label_class) && tree_visible(root)) {
        const char *text = lv_label_get_text(root);
        if (text != NULL && (exact ? strcmp(text, needle) == 0 : strstr(text, needle) != NULL)) {
            n++;
        }
    }
    uint32_t cnt = lv_obj_get_child_count(root);
    for (uint32_t i = 0; i < cnt; i++) {
        n += count_labels(lv_obj_get_child(root, (int32_t)i), needle, exact);
    }
    return n;
}

/* Like count_labels, but hidden labels too (content in object memory). */
static int count_all_labels(lv_obj_t *root, const char *needle)
{
    int n = 0;
    if (lv_obj_check_type(root, &lv_label_class)) {
        const char *text = lv_label_get_text(root);
        if (text != NULL && strstr(text, needle) != NULL) {
            n++;
        }
    }
    uint32_t cnt = lv_obj_get_child_count(root);
    for (uint32_t i = 0; i < cnt; i++) {
        n += count_all_labels(lv_obj_get_child(root, (int32_t)i), needle);
    }
    return n;
}

/* Changes the cover art address in topic_media_ok.json (character c in "cover/42.jpg") and applies the topic. */
static void apply_media_url(char c)
{
    char *json = ds_samples_load("topic_media_ok.json");
    TEST_ASSERT_NOT_NULL(json);
    char *p = strstr(json, "cover/42.jpg");
    TEST_ASSERT_NOT_NULL(p);
    p[6] = c;
    apply_json(json);
    free(json);
}

static lv_obj_t *tile(ds_screen_t s)
{
    return ds_carousel_tile(s);
}

void setUp(void)
{
    memset(&s_fake, 0, sizeof(s_fake));
    s_fake.fetch_ret = true;
    s_step_ms = 0;
    ds_platform_host_set_ms(0);
    ds_platform_host_set_epoch(EPOCH_0941);
    ds_model_deinit(&s_model);
    ds_tm_model_init_all(&s_model);
    lv_display_t *disp = ds_test_display_create();
    TEST_ASSERT_NOT_NULL(disp);
    ds_theme_init(disp);
    ds_ui_register_screen(DS_SCR_AGENTS, ds_scr_agents_ops());
    ds_ui_register_screen(DS_SCR_MUSIC, ds_scr_music_ops());
    ds_ui_register_screen(DS_SCR_MACROS, ds_scr_macros_ops());
    ds_ui_init(disp, &s_deps);
    s_indev = lv_indev_create();
    lv_indev_set_type(s_indev, LV_INDEV_TYPE_POINTER);
    lv_indev_set_read_cb(s_indev, touch_read);
    s_touch_state = LV_INDEV_STATE_RELEASED;
}

void tearDown(void)
{
    /* Rounding mask cache: a full refresh before lv_deinit. */
    lv_obj_invalidate(lv_screen_active());
    lv_refr_now(NULL);
    lv_deinit();
}

/* --- Snapshots --------------------------------------------------------------- */

static void test_snapshot_music(void)
{
    start_active();
    TEST_ASSERT_EQUAL(1, s_fake.fetches);
    deliver_fixture_art();
    TEST_ASSERT_TRUE(ds_scr_music_has_art());
    show(DS_SCR_MUSIC);
    TEST_ASSERT_TRUE(ds_test_snapshot_check(lv_screen_active(), "scr_music"));
}

static void test_snapshot_music_unavailable(void)
{
    start_active();
    apply_sample("topic_media_unavailable.json");
    show(DS_SCR_MUSIC);
    TEST_ASSERT_EQUAL(1, count_labels(tile(DS_SCR_MUSIC), "Spotify nie gra", true));
    TEST_ASSERT_TRUE(ds_test_snapshot_check(lv_screen_active(), "scr_music_unavailable"));
}

static void test_snapshot_music_no_art(void)
{
    start_active();
    deliver_art(404, (const uint8_t *)"{}", 2, "application/json");
    TEST_ASSERT_FALSE(ds_scr_music_has_art());
    show(DS_SCR_MUSIC);
    TEST_ASSERT_TRUE(ds_test_snapshot_check(lv_screen_active(), "scr_music_no_art"));
}

static void test_snapshot_macros(void)
{
    start_active();
    show(DS_SCR_MACROS);
    TEST_ASSERT_TRUE(ds_test_snapshot_check(lv_screen_active(), "scr_macros"));
}

static void test_snapshot_macros_standup_modal(void)
{
    start_active();
    show(DS_SCR_MACROS);
    tap(ds_scr_macros_button("standup"));
    TEST_ASSERT_EQUAL(1, s_fake.n);
    TEST_ASSERT_EQUAL_STRING("macro.run", s_fake.calls[0].name);
    TEST_ASSERT_EQUAL_STRING("{\"id\":\"standup\"}", s_fake.calls[0].params);
    ds_action_result_t res = load_result("action_result_standup.json");
    deliver(0, &res);
    at_ms(1100);
    TEST_ASSERT_TRUE(ds_modal_is_open());
    TEST_ASSERT_EQUAL(1, count_labels(lv_screen_active(), "Standup (od", false));
    /* The window title is the macro's name from the topic (also on the favorite's tile under the window). */
    TEST_ASSERT_EQUAL(2, count_labels(lv_screen_active(), "Podsumowanie wczoraj", true));
    TEST_ASSERT_TRUE(ds_test_snapshot_check(lv_screen_active(), "scr_macros_standup_modal"));
}

/* --- Agents -------------------------------------------------------------------- */

/* Topic with the given status and no data (disabled, redacted, ...). */
static void apply_status(const char *topic, const char *status)
{
    char json[256];
    snprintf(json, sizeof(json),
             "{\"v\":1,\"type\":\"topic\",\"name\":\"%s\",\"state\":{\"status\":\"%s\","
             "\"updated_at\":null,\"error\":null,\"data\":null}}",
             topic, status);
    apply_json(json);
}

static void disable_agent(ds_agent_t agent)
{
    apply_status(agent == DS_AGENT_CLAUDE ? "claude_usage" : "codex_usage", "disabled");
    apply_status(agent == DS_AGENT_CLAUDE ? "claude_sessions" : "codex_sessions", "disabled");
}

/* Usage topic of an agent with both windows given as JSON (a window object or null). */
static void apply_usage(ds_agent_t agent, const char *five_hour, const char *weekly)
{
    char json[512];
    snprintf(json, sizeof(json),
             "{\"v\":1,\"type\":\"topic\",\"name\":\"%s\",\"state\":{\"status\":\"ok\","
             "\"updated_at\":\"2026-10-06T09:39:00+02:00\",\"error\":null,"
             "\"data\":{\"%s\":%s,\"weekly\":%s}}}",
             agent == DS_AGENT_CLAUDE ? "claude_usage" : "codex_usage",
             agent == DS_AGENT_CLAUDE ? "session_5h" : "five_hour", five_hour, weekly);
    apply_json(json);
}

/* Number of objects: obj and all its descendants (hidden ones too). */
static int objects(lv_obj_t *obj)
{
    int n = 1;
    uint32_t cnt = lv_obj_get_child_count(obj);
    for (uint32_t i = 0; i < cnt; i++) {
        n += objects(lv_obj_get_child(obj, (int32_t)i));
    }
    return n;
}

/* The Agents tile with only the layout frame: the tile, the root and the section boxes. */
static int frame_objects(void)
{
    return 2 + (ds_scr_agents_layout() == DS_AGENTS_GRID ? 4 : 2);
}

static void assert_only_frame(lv_obj_t *t)
{
    TEST_ASSERT_EQUAL(frame_objects(), objects(t));
}

static void assert_content(lv_obj_t *t)
{
    TEST_ASSERT_TRUE(objects(t) > frame_objects());
}

/* snapshot_active.json with both Codex topics disabled. */
static void apply_snapshot_codex_disabled(void)
{
    char *json = ds_samples_load("snapshot_active.json");
    TEST_ASSERT_NOT_NULL(json);
    cJSON *root = cJSON_Parse(json);
    free(json);
    TEST_ASSERT_NOT_NULL(root);
    cJSON *topics = cJSON_GetObjectItemCaseSensitive(root, "topics");
    static const char *const k_codex[] = {"codex_usage", "codex_sessions"};
    for (size_t i = 0; i < 2; i++) {
        cJSON *st = cJSON_GetObjectItemCaseSensitive(topics, k_codex[i]);
        TEST_ASSERT_NOT_NULL(st);
        cJSON_ReplaceItemInObjectCaseSensitive(st, "status", cJSON_CreateString("disabled"));
        cJSON_ReplaceItemInObjectCaseSensitive(st, "data", cJSON_CreateNull());
    }
    char *out = cJSON_PrintUnformatted(root);
    cJSON_Delete(root);
    TEST_ASSERT_NOT_NULL(out);
    apply_json(out);
    cJSON_free(out);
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
    lv_obj_t *card = card_of(arc);
    TEST_ASSERT_NOT_NULL(card);
    lv_area_t a;
    lv_area_t c;
    lv_obj_get_coords(arc, &a);
    lv_obj_get_coords(card, &c);
    TEST_ASSERT_INT32_WITHIN(1, (c.x1 + c.x2) / 2, (a.x1 + a.x2) / 2);
}

static void test_snapshot_agents_grid(void)
{
    start_active();
    show(DS_SCR_AGENTS);
    TEST_ASSERT_EQUAL(DS_AGENTS_GRID, ds_scr_agents_layout());
    TEST_ASSERT_TRUE(ds_test_snapshot_check(lv_screen_active(), "scr_agents_grid"));
}

static void test_snapshot_agents_claude(void)
{
    start_active();
    disable_agent(DS_AGENT_CODEX);
    show(DS_SCR_AGENTS);
    TEST_ASSERT_EQUAL(DS_AGENTS_CLAUDE, ds_scr_agents_layout());
    TEST_ASSERT_TRUE(ds_test_snapshot_check(lv_screen_active(), "scr_agents_claude"));
}

static void test_snapshot_agents_codex(void)
{
    start_active();
    disable_agent(DS_AGENT_CLAUDE);
    show(DS_SCR_AGENTS);
    TEST_ASSERT_EQUAL(DS_AGENTS_CODEX, ds_scr_agents_layout());
    TEST_ASSERT_TRUE(ds_test_snapshot_check(lv_screen_active(), "scr_agents_codex"));
}

static void test_snapshot_agents_weekly_only(void)
{
    start_active();
    apply_sample("topic_codex_usage_weekly_only.json");
    show(DS_SCR_AGENTS);
    TEST_ASSERT_EQUAL(DS_AGENTS_GRID, ds_scr_agents_layout());
    TEST_ASSERT_TRUE(ds_test_snapshot_check(lv_screen_active(), "scr_agents_weekly_only"));
}

static void test_agents_layout_rules(void)
{
    enum { N = DS_ST_NONE, OK = DS_ST_OK, ST = DS_ST_STALE, ER = DS_ST_ERROR,
           DI = DS_ST_DISABLED, RE = DS_ST_REDACTED };
    static const struct {
        int claude_usage, claude_sessions, codex_usage, codex_sessions;
        ds_agents_layout_t previous, expected;
    } k_cases[] = {
        {OK, OK, OK, OK, DS_AGENTS_CLAUDE, DS_AGENTS_GRID},
        {ST, ER, ER, ST, DS_AGENTS_CODEX, DS_AGENTS_GRID},
        {OK, N, N, OK, DS_AGENTS_CLAUDE, DS_AGENTS_GRID},
        {OK, OK, DI, DI, DS_AGENTS_GRID, DS_AGENTS_CLAUDE},
        {DI, DI, OK, OK, DS_AGENTS_GRID, DS_AGENTS_CODEX},
        /* Either topic disabled: the agent is off. */
        {OK, OK, OK, DI, DS_AGENTS_GRID, DS_AGENTS_CLAUDE},
        {DI, OK, OK, OK, DS_AGENTS_GRID, DS_AGENTS_CODEX},
        {ER, DI, OK, OK, DS_AGENTS_GRID, DS_AGENTS_CODEX},
        /* Both off: Claude's layout (with the unavailable cards). */
        {DI, DI, DI, DI, DS_AGENTS_GRID, DS_AGENTS_CLAUDE},
        {DI, OK, OK, DI, DS_AGENTS_CODEX, DS_AGENTS_CLAUDE},
        /* An unknown agent counts as off when the other one is known. */
        {OK, OK, N, N, DS_AGENTS_GRID, DS_AGENTS_CLAUDE},
        {N, N, OK, ST, DS_AGENTS_GRID, DS_AGENTS_CODEX},
        {RE, RE, DI, DI, DS_AGENTS_GRID, DS_AGENTS_CLAUDE},
        {N, N, DI, DI, DS_AGENTS_CODEX, DS_AGENTS_CLAUDE},
        /* Both unknown (start, lock, disconnect): the previous layout stays. */
        {N, N, N, N, DS_AGENTS_GRID, DS_AGENTS_GRID},
        {N, N, N, N, DS_AGENTS_CODEX, DS_AGENTS_CODEX},
        {RE, RE, RE, RE, DS_AGENTS_GRID, DS_AGENTS_GRID},
        {RE, RE, RE, RE, DS_AGENTS_CODEX, DS_AGENTS_CODEX},
        {RE, N, N, RE, DS_AGENTS_CLAUDE, DS_AGENTS_CLAUDE},
    };
    for (size_t i = 0; i < sizeof(k_cases) / sizeof(k_cases[0]); i++) {
        ds_model_deinit(&s_model);
        ds_tm_model_init_all(&s_model);
        ds_tm_meta(&s_model, "claude_usage")->status = (ds_status_t)k_cases[i].claude_usage;
        ds_tm_meta(&s_model, "claude_sessions")->status = (ds_status_t)k_cases[i].claude_sessions;
        ds_tm_meta(&s_model, "codex_usage")->status = (ds_status_t)k_cases[i].codex_usage;
        ds_tm_meta(&s_model, "codex_sessions")->status = (ds_status_t)k_cases[i].codex_sessions;
        char msg[32];
        snprintf(msg, sizeof(msg), "case %u", (unsigned)i);
        TEST_ASSERT_EQUAL_MESSAGE(k_cases[i].expected,
                                  ds_agents_layout_for(&s_model, k_cases[i].previous), msg);
    }
    TEST_ASSERT_EQUAL(DS_AGENTS_CODEX, ds_agents_layout_for(NULL, DS_AGENTS_CODEX));

    /* On the screen: lock, unlock and disconnect keep the layout. */
    ds_model_deinit(&s_model);
    ds_tm_model_init_all(&s_model);
    TEST_ASSERT_EQUAL(DS_AGENTS_CLAUDE, ds_scr_agents_layout());
    start_active();
    TEST_ASSERT_EQUAL(DS_AGENTS_GRID, ds_scr_agents_layout());
    apply_sample("snapshot_locked.json");
    TEST_ASSERT_EQUAL(DS_AGENTS_GRID, ds_scr_agents_layout());
    apply_sample("snapshot_active.json");
    TEST_ASSERT_EQUAL(DS_AGENTS_GRID, ds_scr_agents_layout());
    disable_agent(DS_AGENT_CLAUDE);
    TEST_ASSERT_EQUAL(DS_AGENTS_CODEX, ds_scr_agents_layout());
    apply_sample("snapshot_locked.json");
    TEST_ASSERT_EQUAL(DS_AGENTS_CODEX, ds_scr_agents_layout());
    ds_model_clear_content(&s_model);
    ds_ui_connection(false);
    TEST_ASSERT_EQUAL(DS_AGENTS_CODEX, ds_scr_agents_layout());
}

static void test_agents_layout_rebuilt_only_on_change(void)
{
    start_active();
    show(DS_SCR_AGENTS);
    lv_obj_t *arc = ds_scr_agents_arc(DS_AGENT_CODEX, DS_SCR_AGENTS_5H);
    TEST_ASSERT_NOT_NULL(arc);
    /* A Claude topic change keeps the Codex sections. */
    apply_sample("topic_claude_sessions_ok.json");
    TEST_ASSERT_EQUAL_PTR(arc, ds_scr_agents_arc(DS_AGENT_CODEX, DS_SCR_AGENTS_5H));
    /* Codex switched off and on again: one layout, then the other, then the grid. */
    disable_agent(DS_AGENT_CODEX);
    TEST_ASSERT_EQUAL(DS_AGENTS_CLAUDE, ds_scr_agents_layout());
    TEST_ASSERT_NULL(ds_scr_agents_arc(DS_AGENT_CODEX, DS_SCR_AGENTS_5H));
    TEST_ASSERT_EQUAL(0, count_labels(tile(DS_SCR_AGENTS), "Limity Codex", true));
    TEST_ASSERT_EQUAL(0, count_labels(tile(DS_SCR_AGENTS), "demo-cli", true));
    TEST_ASSERT_EQUAL(1, count_labels(tile(DS_SCR_AGENTS), "Limity Claude", true));
    TEST_ASSERT_EQUAL(1, count_labels(tile(DS_SCR_AGENTS), "zażółć", true));
    apply_sample("topic_codex_usage_ok.json");
    apply_sample("topic_codex_sessions_ok.json");
    TEST_ASSERT_EQUAL(DS_AGENTS_GRID, ds_scr_agents_layout());
    TEST_ASSERT_EQUAL(1, count_labels(tile(DS_SCR_AGENTS), "Limity Codex", true));
    TEST_ASSERT_EQUAL(1, count_labels(tile(DS_SCR_AGENTS), "Sesje Codex", true));
    TEST_ASSERT_EQUAL(1, count_labels(tile(DS_SCR_AGENTS), "demo-cli", true));
    TEST_ASSERT_EQUAL(1, count_labels(tile(DS_SCR_AGENTS), "Sesje Claude Code", true));
    TEST_ASSERT_EQUAL(2, count_labels(tile(DS_SCR_AGENTS), "zażółć", true));
}

static void test_agents_single_window_is_centred(void)
{
    /* Grid: Codex without the 5-hour window. */
    start_active();
    apply_sample("topic_codex_usage_weekly_only.json");
    show(DS_SCR_AGENTS);
    TEST_ASSERT_NULL(ds_scr_agents_arc(DS_AGENT_CODEX, DS_SCR_AGENTS_5H));
    assert_centred_in_card(ds_scr_agents_arc(DS_AGENT_CODEX, DS_SCR_AGENTS_WEEKLY));
    TEST_ASSERT_NOT_NULL(ds_scr_agents_arc(DS_AGENT_CLAUDE, DS_SCR_AGENTS_5H));
    TEST_ASSERT_NOT_NULL(ds_scr_agents_arc(DS_AGENT_CLAUDE, DS_SCR_AGENTS_WEEKLY));
    TEST_ASSERT_EQUAL(1, count_labels(tile(DS_SCR_AGENTS), "40%", true));

    /* Claude's layout: Claude without the weekly window. */
    disable_agent(DS_AGENT_CODEX);
    apply_usage(DS_AGENT_CLAUDE, "{\"used_pct\":12.0,\"resets_at\":\"2026-10-06T13:20:00+02:00\"}",
                "null");
    at_ms(1100);
    TEST_ASSERT_EQUAL(DS_AGENTS_CLAUDE, ds_scr_agents_layout());
    TEST_ASSERT_NULL(ds_scr_agents_arc(DS_AGENT_CLAUDE, DS_SCR_AGENTS_WEEKLY));
    assert_centred_in_card(ds_scr_agents_arc(DS_AGENT_CLAUDE, DS_SCR_AGENTS_5H));
    TEST_ASSERT_EQUAL(0, count_labels(tile(DS_SCR_AGENTS), "Tydzień", true));

    /* Codex's layout: Codex without the 5-hour window. */
    apply_sample("topic_codex_usage_weekly_only.json");
    apply_sample("topic_codex_sessions_ok.json");
    disable_agent(DS_AGENT_CLAUDE);
    at_ms(1200);
    TEST_ASSERT_EQUAL(DS_AGENTS_CODEX, ds_scr_agents_layout());
    TEST_ASSERT_NULL(ds_scr_agents_arc(DS_AGENT_CODEX, DS_SCR_AGENTS_5H));
    assert_centred_in_card(ds_scr_agents_arc(DS_AGENT_CODEX, DS_SCR_AGENTS_WEEKLY));
    TEST_ASSERT_EQUAL(0, count_labels(tile(DS_SCR_AGENTS), "Limit 5 h", true));
}

static void test_agents_no_window_shows_two_dashes(void)
{
    start_active();
    apply_usage(DS_AGENT_CODEX, "null", "null");
    show(DS_SCR_AGENTS);
    TEST_ASSERT_NOT_NULL(ds_scr_agents_arc(DS_AGENT_CODEX, DS_SCR_AGENTS_5H));
    TEST_ASSERT_NOT_NULL(ds_scr_agents_arc(DS_AGENT_CODEX, DS_SCR_AGENTS_WEEKLY));
    TEST_ASSERT_EQUAL(2, count_labels(tile(DS_SCR_AGENTS), "—", true));
    /* Claude's layout, also with used_pct null in a present window. */
    disable_agent(DS_AGENT_CODEX);
    apply_usage(DS_AGENT_CLAUDE, "{\"used_pct\":null,\"resets_at\":null}", "null");
    TEST_ASSERT_EQUAL(DS_AGENTS_CLAUDE, ds_scr_agents_layout());
    TEST_ASSERT_NOT_NULL(ds_scr_agents_arc(DS_AGENT_CLAUDE, DS_SCR_AGENTS_5H));
    TEST_ASSERT_NULL(ds_scr_agents_arc(DS_AGENT_CLAUDE, DS_SCR_AGENTS_WEEKLY));
    TEST_ASSERT_EQUAL(1, count_labels(tile(DS_SCR_AGENTS), "—", true));
    TEST_ASSERT_EQUAL(0, count_labels(tile(DS_SCR_AGENTS), "0%", true));
    apply_usage(DS_AGENT_CLAUDE, "null", "null");
    TEST_ASSERT_EQUAL(2, count_labels(tile(DS_SCR_AGENTS), "—", true));
    TEST_ASSERT_EQUAL(0, count_labels(tile(DS_SCR_AGENTS), "reset pt", false));
}

static void set_5h(ds_agent_t agent, bool has, double pct)
{
    ds_agent_usage_t *u = agent == DS_AGENT_CLAUDE ? &(*DS_TM_CLAUDE_USAGE(&s_model)) : &(*DS_TM_CODEX_USAGE(&s_model));
    u->five_hour.present = true;
    u->five_hour.has_used_pct = has;
    u->five_hour.used_pct = pct;
    ds_ui_model_changed(&s_model, DS_TM_BIT(&s_model, agent == DS_AGENT_CLAUDE ? DS_T_CLAUDE_USAGE
                                                                       : DS_T_CODEX_USAGE));
}

static void assert_arc_color(ds_agent_t agent, uint32_t hex)
{
    lv_obj_t *arc = ds_scr_agents_arc(agent, DS_SCR_AGENTS_5H);
    TEST_ASSERT_NOT_NULL(arc);
    lv_color_t c = lv_obj_get_style_arc_color(arc, LV_PART_INDICATOR);
    TEST_ASSERT_EQUAL_HEX32(hex, lv_color_to_u32(c) & 0xffffff);
}

static void test_agents_arc_colors_follow_thresholds(void)
{
    start_active();
    for (int a = 0; a < DS_AGENT__COUNT; a++) {
        ds_agent_t agent = (ds_agent_t)a;
        set_5h(agent, true, 65.0);
        assert_arc_color(agent, DS_C_OK);
        TEST_ASSERT_EQUAL(1, count_labels(tile(DS_SCR_AGENTS), "65%", true));
        TEST_ASSERT_EQUAL(65, lv_arc_get_value(ds_scr_agents_arc(agent, DS_SCR_AGENTS_5H)));
        set_5h(agent, true, 85.0);
        assert_arc_color(agent, DS_C_ACCENT);
        set_5h(agent, true, 250.0);
        assert_arc_color(agent, DS_C_DANGER);
        TEST_ASSERT_EQUAL(1, count_labels(tile(DS_SCR_AGENTS), "250%", true));
        TEST_ASSERT_EQUAL(100, lv_arc_get_value(ds_scr_agents_arc(agent, DS_SCR_AGENTS_5H)));
        /* Boundaries: 70% is already accent, 90% already red. */
        set_5h(agent, true, 69.4);
        assert_arc_color(agent, DS_C_OK);
        TEST_ASSERT_EQUAL(1, count_labels(tile(DS_SCR_AGENTS), "69%", true));
        /* Color from the rounded value as in the text: 69.6% is "70%" and accent. */
        set_5h(agent, true, 69.6);
        assert_arc_color(agent, DS_C_ACCENT);
        TEST_ASSERT_EQUAL(1, count_labels(tile(DS_SCR_AGENTS), "70%", true));
        set_5h(agent, true, 90.0);
        assert_arc_color(agent, DS_C_DANGER);
        /* used_pct null: "—" and a muted arc, not 0%. */
        set_5h(agent, false, 0.0);
        assert_arc_color(agent, DS_C_MUTED);
        TEST_ASSERT_EQUAL(0, count_labels(tile(DS_SCR_AGENTS), "0%", true));
        TEST_ASSERT_EQUAL(1, count_labels(tile(DS_SCR_AGENTS), "—", true));
        set_5h(agent, true, 12.0);
    }
    TEST_ASSERT_EQUAL_HEX32(DS_C_OK, ds_scr_agents_arc_color(0));
    TEST_ASSERT_EQUAL_HEX32(DS_C_OK, ds_scr_agents_arc_color(69));
    TEST_ASSERT_EQUAL_HEX32(DS_C_ACCENT, ds_scr_agents_arc_color(70));
    TEST_ASSERT_EQUAL_HEX32(DS_C_ACCENT, ds_scr_agents_arc_color(89));
    TEST_ASSERT_EQUAL_HEX32(DS_C_DANGER, ds_scr_agents_arc_color(90));
    TEST_ASSERT_EQUAL_HEX32(DS_C_DANGER, ds_scr_agents_arc_color(250));
}

static void test_agents_claude_texts_from_samples(void)
{
    start_active();
    disable_agent(DS_AGENT_CODEX);
    lv_obj_t *t = tile(DS_SCR_AGENTS);
    TEST_ASSERT_EQUAL(1, count_labels(t, "Limity Claude", true));
    TEST_ASSERT_EQUAL(1, count_labels(t, "Sesje Claude Code", true));
    TEST_ASSERT_EQUAL(1, count_labels(t, "Limit 5 h", true));
    TEST_ASSERT_EQUAL(1, count_labels(t, "Tydzień", true));
    TEST_ASSERT_EQUAL(1, count_labels(t, "43%", true));
    TEST_ASSERT_EQUAL(1, count_labels(t, "reset dziś 13:20", true));
    TEST_ASSERT_EQUAL(1, count_labels(t, "reset pt 10:00", true));
    /* The cost from the daemon (stats) is not shown. */
    TEST_ASSERT_TRUE(DS_TM_CLAUDE_USAGE(&s_model)->stats.present);
    TEST_ASSERT_EQUAL(0, count_labels(t, "Koszt", true));
    TEST_ASSERT_EQUAL(0, count_labels(t, "USD", false));
    TEST_ASSERT_EQUAL(0, count_labels(t, "tokenów", false));
    TEST_ASSERT_EQUAL(1, count_labels(t, "zażółć", true));
    TEST_ASSERT_EQUAL(1, count_labels(t, "od 09:02", false));
    TEST_ASSERT_EQUAL(1, count_labels(t, "od 09:30", false));
}

static void test_agents_codex_rows_from_samples(void)
{
    start_active();
    lv_obj_t *t = tile(DS_SCR_AGENTS);
    TEST_ASSERT_EQUAL(1, count_labels(t, "Limity Claude", true));
    TEST_ASSERT_EQUAL(1, count_labels(t, "Sesje Claude Code", true));
    TEST_ASSERT_EQUAL(1, count_labels(t, "Limity Codex", true));
    TEST_ASSERT_EQUAL(1, count_labels(t, "Sesje Codex", true));
    TEST_ASSERT_EQUAL(2, count_labels(t, "Limit 5 h", true));
    TEST_ASSERT_EQUAL(2, count_labels(t, "Tydzień", true));
    TEST_ASSERT_EQUAL(1, count_labels(t, "12%", true));
    TEST_ASSERT_EQUAL(1, count_labels(t, "40%", true));
    TEST_ASSERT_EQUAL(2, count_labels(t, "reset dziś 13:20", true));
    TEST_ASSERT_EQUAL(2, count_labels(t, "reset pt 10:00", true));
    TEST_ASSERT_EQUAL(1, count_labels(t, "demo-cli", true));
    TEST_ASSERT_EQUAL(1, count_labels(t, "czeka na odpowiedź · od 09:40", true));
    TEST_ASSERT_EQUAL(1, count_labels(t, "skończone · od 09:36", true));
    TEST_ASSERT_EQUAL(1, count_labels(t, "pracuje · od 09:12", true));
    /* demo-api and zażółć are in both lists. */
    TEST_ASSERT_EQUAL(2, count_labels(t, "demo-api", true));
    TEST_ASSERT_EQUAL(2, count_labels(t, "zażółć", true));
    /* Empty Codex list. */
    apply_json("{\"v\":1,\"type\":\"topic\",\"name\":\"codex_sessions\",\"state\":{\"status\":"
               "\"ok\",\"updated_at\":null,\"error\":null,\"data\":{\"sessions\":[]}}}");
    TEST_ASSERT_EQUAL(1, count_labels(t, "Brak sesji", true));
    TEST_ASSERT_EQUAL(0, count_labels(t, "demo-cli", true));
    TEST_ASSERT_EQUAL(1, count_labels(t, "demo-api", true));
}

static void test_agents_unavailable_and_cleared(void)
{
    start_active();
    lv_obj_t *t = tile(DS_SCR_AGENTS);
    apply_json("{\"v\":1,\"type\":\"topic\",\"name\":\"claude_usage\",\"state\":{\"status\":"
               "\"error\",\"updated_at\":null,\"error\":{\"code\":\"failed\",\"message\":"
               "\"ccusage: błąd uruchomienia\"},\"data\":null}}");
    apply_json("{\"v\":1,\"type\":\"topic\",\"name\":\"codex_sessions\",\"state\":{\"status\":"
               "\"error\",\"updated_at\":null,\"error\":{\"code\":\"failed\",\"message\":"
               "\"codex: brak hooków\"},\"data\":null}}");
    TEST_ASSERT_EQUAL(DS_AGENTS_GRID, ds_scr_agents_layout());
    TEST_ASSERT_EQUAL(1, count_labels(t, "ccusage: błąd uruchomienia", true));
    TEST_ASSERT_EQUAL(1, count_labels(t, "codex: brak hooków", true));
    TEST_ASSERT_EQUAL(1, count_labels(t, "Limit 5 h", true));
    TEST_ASSERT_NULL(ds_scr_agents_arc(DS_AGENT_CLAUDE, DS_SCR_AGENTS_5H));
    TEST_ASSERT_NOT_NULL(ds_scr_agents_arc(DS_AGENT_CODEX, DS_SCR_AGENTS_5H));
    /* Lock: nothing but the frame of the layout. */
    apply_sample("snapshot_locked.json");
    TEST_ASSERT_EQUAL(DS_AGENTS_GRID, ds_scr_agents_layout());
    assert_only_frame(t);
    TEST_ASSERT_NULL(ds_scr_agents_arc(DS_AGENT_CODEX, DS_SCR_AGENTS_5H));
    TEST_ASSERT_NULL(ds_scr_agents_arc(DS_AGENT_CODEX, DS_SCR_AGENTS_WEEKLY));

    /* Both off: Claude's layout with the unavailable cards; then a disconnect. */
    apply_sample("snapshot_active.json");
    assert_content(t);
    disable_agent(DS_AGENT_CLAUDE);
    disable_agent(DS_AGENT_CODEX);
    TEST_ASSERT_EQUAL(DS_AGENTS_CLAUDE, ds_scr_agents_layout());
    TEST_ASSERT_EQUAL(2, count_labels(t, "Wyłączone w configu", true));
    TEST_ASSERT_EQUAL(1, count_labels(t, "Limity Claude", true));
    TEST_ASSERT_EQUAL(1, count_labels(t, "Sesje Claude Code", true));
    TEST_ASSERT_EQUAL(0, count_labels(t, "Limity Codex", true));
    ds_model_clear_content(&s_model);
    ds_ui_connection(false);
    TEST_ASSERT_EQUAL(DS_AGENTS_CLAUDE, ds_scr_agents_layout());
    assert_only_frame(t);

    /* Each layout is emptied by a lock and a disconnect. */
    static const ds_agent_t k_off[] = {DS_AGENT__COUNT, DS_AGENT_CODEX, DS_AGENT_CLAUDE};
    for (size_t i = 0; i < sizeof(k_off) / sizeof(k_off[0]); i++) {
        ds_ui_connection(true);
        apply_sample("hello.json");
        apply_sample("snapshot_active.json");
        if (k_off[i] != DS_AGENT__COUNT) {
            disable_agent(k_off[i]);
        }
        assert_content(t);
        apply_sample("event_session_changed.json");
        apply_sample("snapshot_locked.json");
        assert_only_frame(t);
        apply_sample("snapshot_active.json");
        if (k_off[i] != DS_AGENT__COUNT) {
            disable_agent(k_off[i]);
        }
        assert_content(t);
        ds_model_clear_content(&s_model);
        ds_ui_connection(false);
        assert_only_frame(t);
    }
}

static void test_agents_lock_keeps_single_layout_frame(void)
{
    start_active();
    disable_agent(DS_AGENT_CODEX);
    TEST_ASSERT_EQUAL(DS_AGENTS_CLAUDE, ds_scr_agents_layout());
    lv_obj_t *t = tile(DS_SCR_AGENTS);
    lv_obj_t *root = lv_obj_get_child(t, 0);
    TEST_ASSERT_NOT_NULL(root);
    lv_obj_t *first = lv_obj_get_child(root, 0);
    TEST_ASSERT_NOT_NULL(first);
    assert_content(t);
    apply_sample("snapshot_locked.json");
    TEST_ASSERT_EQUAL(DS_AGENTS_CLAUDE, ds_scr_agents_layout());
    assert_only_frame(t);
    TEST_ASSERT_EQUAL_PTR(first, lv_obj_get_child(root, 0));
    /* Unlock with Codex still disabled: the same frame, filled again. */
    apply_snapshot_codex_disabled();
    TEST_ASSERT_EQUAL(DS_AGENTS_CLAUDE, ds_scr_agents_layout());
    TEST_ASSERT_EQUAL_PTR(root, lv_obj_get_child(t, 0));
    TEST_ASSERT_EQUAL_PTR(first, lv_obj_get_child(root, 0));
    assert_content(t);
    TEST_ASSERT_EQUAL(1, count_labels(t, "Limity Claude", true));
    TEST_ASSERT_EQUAL(0, count_labels(t, "Limity Codex", true));
}

/* --- Music ---------------------------------------------------------------------- */

static void test_music_art_fetched_once_per_url(void)
{
    start_active();
    TEST_ASSERT_EQUAL(1, s_fake.fetches);
    apply_sample("topic_media_ok.json");
    TEST_ASSERT_EQUAL(1, s_fake.fetches);
    deliver_fixture_art();
    apply_sample("topic_media_ok.json");
    TEST_ASSERT_EQUAL(1, s_fake.fetches);
    /* New address: a new fetch, and the old cover art stays until the result. */
    char *json = ds_samples_load("topic_media_ok.json");
    char *p = strstr(json, "cover/42.jpg");
    TEST_ASSERT_NOT_NULL(p);
    p[6] = '7';
    apply_json(json);
    free(json);
    TEST_ASSERT_EQUAL(2, s_fake.fetches);
    TEST_ASSERT_TRUE(ds_scr_music_has_art());
    deliver_fixture_art();
    TEST_ASSERT_TRUE(ds_scr_music_has_art());
    /* No cover art (Spotify not playing): placeholder tile without fetching. */
    apply_sample("topic_media_unavailable.json");
    TEST_ASSERT_EQUAL(2, s_fake.fetches);
    TEST_ASSERT_FALSE(ds_scr_music_has_art());
}

static void test_music_art_retried_when_fetch_not_started(void)
{
    s_fake.fetch_ret = false;
    start_active();
    TEST_ASSERT_EQUAL(1, s_fake.fetches);
    TEST_ASSERT_FALSE(ds_scr_music_has_art());
    s_fake.fetch_ret = true;
    apply_sample("topic_media_ok.json");
    TEST_ASSERT_EQUAL(2, s_fake.fetches);
    deliver_fixture_art();
    TEST_ASSERT_TRUE(ds_scr_music_has_art());
}

static void test_music_stale_art_result_ignored(void)
{
    start_active();
    ds_ui_http_cb_t old_cb = s_fake.fetch_cb;
    void *old_user = s_fake.fetch_user;
    char *json = ds_samples_load("topic_media_ok.json");
    char *p = strstr(json, "cover/42.jpg");
    p[6] = '7';
    apply_json(json);
    free(json);
    TEST_ASSERT_EQUAL(2, s_fake.fetches);
    /* Result of the first request after the address change: skipped. */
    uint8_t *jpg = NULL;
    size_t len = 0;
    TEST_ASSERT_TRUE(read_fixture("art_baseline.jpg", &jpg, &len));
    old_cb(old_user, 200, jpg, len, "image/jpeg");
    TEST_ASSERT_FALSE(ds_scr_music_has_art());
    deliver_art(200, jpg, len, "image/jpeg");
    TEST_ASSERT_TRUE(ds_scr_music_has_art());
    free(jpg);
}

static void test_music_bad_art_gives_placeholder(void)
{
    start_active();
    uint8_t *jpg = NULL;
    size_t len = 0;
    TEST_ASSERT_TRUE(read_fixture("art_baseline.jpg", &jpg, &len));

    /* 404, network error, truncated JPEG, garbage with a JPEG header, empty: placeholder tile. */
    deliver_art(404, NULL, 0, "");
    TEST_ASSERT_FALSE(ds_scr_music_has_art());
    at_ms(100);

    const struct {
        int status;
        size_t len;
        bool garbage;
    } cases[] = {
        {0, 0, false},
        {200, 600, false},
        {200, 3, false},
        {200, 4000, true},
        {200, 0, false},
    };
    for (size_t i = 0; i < sizeof(cases) / sizeof(cases[0]); i++) {
        /* Each case with a new address (a new request). */
        char *json = ds_samples_load("topic_media_ok.json");
        char *p = strstr(json, "cover/42.jpg");
        p[6] = (char)('a' + i);
        apply_json(json);
        free(json);
        uint8_t *data = malloc(cases[i].len + 1);
        memcpy(data, jpg, cases[i].len < len ? cases[i].len : len);
        if (cases[i].garbage) {
            for (size_t k = 3; k < cases[i].len; k++) {
                data[k] = (uint8_t)(k * 131u + 7u);
            }
        }
        deliver_art(cases[i].status, cases[i].len > 0 ? data : NULL, cases[i].len, "image/jpeg");
        free(data);
        TEST_ASSERT_FALSE_MESSAGE(ds_scr_music_has_art(), "cover art case");
        at_ms(200 + (uint32_t)i * 50);
    }
    free(jpg);
}

static void test_music_png_art(void)
{
    start_active();
    /* A 16×8 PNG in memory: two colors. */
    uint8_t rgba[16 * 8 * 4];
    for (size_t i = 0; i < 16 * 8; i++) {
        rgba[i * 4 + 0] = (uint8_t)(i % 16 < 8 ? 0x1d : 0xe0);
        rgba[i * 4 + 1] = (uint8_t)(i % 16 < 8 ? 0xb9 : 0x66);
        rgba[i * 4 + 2] = (uint8_t)(i % 16 < 8 ? 0x54 : 0x2b);
        rgba[i * 4 + 3] = 0xff;
    }
    unsigned char *png = NULL;
    size_t png_len = 0;
    TEST_ASSERT_EQUAL(0, lodepng_encode32(&png, &png_len, rgba, 16, 8));
    deliver_art(200, png, png_len, "image/png");
    lv_free(png);
    TEST_ASSERT_TRUE(ds_scr_music_has_art());
}

static void test_music_art_dropped_on_lock_and_refetched(void)
{
    start_active();
    deliver_fixture_art();
    TEST_ASSERT_TRUE(ds_scr_music_has_art());
    apply_sample("snapshot_locked.json");
    TEST_ASSERT_FALSE(ds_scr_music_has_art());
    apply_sample("snapshot_active.json");
    TEST_ASSERT_EQUAL(2, s_fake.fetches);
    deliver_fixture_art();
    TEST_ASSERT_TRUE(ds_scr_music_has_art());
    /* Disconnect: model cleared, cover art freed. */
    ds_model_clear_content(&s_model);
    ds_ui_connection(false);
    TEST_ASSERT_FALSE(ds_scr_music_has_art());
}

static void test_music_buttons_send_actions(void)
{
    start_active();
    show(DS_SCR_MUSIC);
    const char *names[] = {"media.previous", "media.play_pause", "media.next"};
    const ds_scr_music_button_t btns[] = {DS_SCR_MUSIC_PREV, DS_SCR_MUSIC_PLAY, DS_SCR_MUSIC_NEXT};
    for (int i = 0; i < 3; i++) {
        lv_obj_t *b = ds_scr_music_button(btns[i]);
        tap(b);
        TEST_ASSERT_EQUAL(i + 1, s_fake.n);
        TEST_ASSERT_EQUAL_STRING(names[i], s_fake.calls[i].name);
        TEST_ASSERT_FALSE(s_fake.calls[i].has_params);
        /* In progress inactive: a second tap sends nothing. */
        TEST_ASSERT_TRUE(lv_obj_has_state(b, LV_STATE_DISABLED));
        tap(b);
        TEST_ASSERT_EQUAL(i + 1, s_fake.n);
    }
    ds_action_result_t ok = result_ok("{}");
    deliver(1, &ok);
    TEST_ASSERT_FALSE(lv_obj_has_state(ds_scr_music_button(DS_SCR_MUSIC_PLAY), LV_STATE_DISABLED));
    TEST_ASSERT_TRUE(lv_obj_has_state(ds_scr_music_button(DS_SCR_MUSIC_NEXT), LV_STATE_DISABLED));
    ds_action_result_t err = result_error("unavailable", "Spotify nie działa");
    deliver(2, &err);
    TEST_ASSERT_FALSE(lv_obj_has_state(ds_scr_music_button(DS_SCR_MUSIC_NEXT), LV_STATE_DISABLED));
    at_ms(1300);
    TEST_ASSERT_EQUAL(1, count_labels(lv_screen_active(), "Spotify nie działa", true));
}

static void test_music_buttons_disabled_when_unavailable(void)
{
    start_active();
    apply_sample("topic_media_unavailable.json");
    show(DS_SCR_MUSIC);
    lv_obj_t *play = ds_scr_music_button(DS_SCR_MUSIC_PLAY);
    TEST_ASSERT_TRUE(lv_obj_has_state(play, LV_STATE_DISABLED));
    tap(play);
    TEST_ASSERT_EQUAL(0, s_fake.n);
}

static void test_music_mic_switch(void)
{
    start_active();
    show(DS_SCR_MUSIC);
    lv_obj_t *sw = ds_scr_music_mic_switch();
    TEST_ASSERT_TRUE(lv_obj_has_state(sw, LV_STATE_CHECKED));

    /* Turning off: mic.set_mute {"muted": true}, inactive while in progress. */
    tap(sw);
    TEST_ASSERT_EQUAL(1, s_fake.n);
    TEST_ASSERT_EQUAL_STRING("mic.set_mute", s_fake.calls[0].name);
    TEST_ASSERT_EQUAL_STRING("{\"muted\":true}", s_fake.calls[0].params);
    TEST_ASSERT_FALSE(lv_obj_has_state(sw, LV_STATE_CHECKED));
    TEST_ASSERT_TRUE(lv_obj_has_state(sw, LV_STATE_DISABLED));
    /* The mic topic in progress does not move the switch. */
    apply_sample("topic_mic_ok.json");
    TEST_ASSERT_FALSE(lv_obj_has_state(sw, LV_STATE_CHECKED));

    /* Error: the previous position. */
    ds_action_result_t err = result_error("failed", "pactl: błąd");
    deliver(0, &err);
    TEST_ASSERT_TRUE(lv_obj_has_state(sw, LV_STATE_CHECKED));
    TEST_ASSERT_FALSE(lv_obj_has_state(sw, LV_STATE_DISABLED));

    /* Success: the position from the result. */
    tap(sw);
    TEST_ASSERT_EQUAL(2, s_fake.n);
    TEST_ASSERT_EQUAL_STRING("{\"muted\":true}", s_fake.calls[1].params);
    ds_action_result_t ok = result_ok("{\"muted\":true}");
    deliver(1, &ok);
    TEST_ASSERT_FALSE(lv_obj_has_state(sw, LV_STATE_CHECKED));
    TEST_ASSERT_FALSE(lv_obj_has_state(sw, LV_STATE_DISABLED));

    /* Turning back on: {"muted": false}. */
    tap(sw);
    TEST_ASSERT_EQUAL_STRING("{\"muted\":false}", s_fake.calls[2].params);
}

static void test_music_pending_canceled_when_screen_deleted(void)
{
    start_active();
    show(DS_SCR_MUSIC);
    tap(ds_scr_music_button(DS_SCR_MUSIC_NEXT));
    tap(ds_scr_music_mic_switch());
    TEST_ASSERT_EQUAL(2, s_fake.n);
    ds_ui_register_screen(DS_SCR_MUSIC, ds_scr_music_ops());
    TEST_ASSERT_EQUAL(2, s_fake.cancels);
    /* A late result does not touch the new screen. */
    ds_action_result_t ok = result_ok("{\"muted\":true}");
    deliver(1, &ok);
    TEST_ASSERT_TRUE(lv_obj_has_state(ds_scr_music_mic_switch(), LV_STATE_CHECKED));
}

/* --- Macros ----------------------------------------------------------------------- */

static void test_macros_texts_and_running(void)
{
    start_active();
    lv_obj_t *t = tile(DS_SCR_MACROS);
    /* Favorites from the sample: startup, lock, standup; then the "Wszystkie" tile. */
    TEST_ASSERT_EQUAL(1, count_labels(t, "Startup", true));
    TEST_ASSERT_EQUAL(1, count_labels(t, "ok 07:59", true));
    TEST_ASSERT_EQUAL(1, count_labels(t, "błąd: failed", true));
    TEST_ASSERT_EQUAL(1, count_labels(t, "nie uruchamiano", true));
    TEST_ASSERT_EQUAL(0, count_labels(t, "w trakcie…", true));
    TEST_ASSERT_EQUAL(1, count_labels(t, "Wszystkie", true));
    TEST_ASSERT_EQUAL(1, count_labels(t, "7 makr", true));
    /* "Skupienie" is not a favorite: no tile on the screen. */
    TEST_ASSERT_EQUAL(0, count_labels(t, "Skupienie", true));
    TEST_ASSERT_NULL(ds_scr_macros_button("focus"));
    TEST_ASSERT_FALSE(lv_obj_has_state(ds_scr_macros_button("startup"), LV_STATE_DISABLED));
    TEST_ASSERT_NULL(ds_scr_macros_button("nieznane"));
}

/* Tile icon glyph (the source icon is the button's first child). */
static const char *button_glyph(lv_obj_t *b)
{
    TEST_ASSERT_NOT_NULL(b);
    return lv_label_get_text(lv_obj_get_child(lv_obj_get_child(b, 0), 0));
}

static uint32_t button_color(lv_obj_t *b)
{
    TEST_ASSERT_NOT_NULL(b);
    lv_color_t c = lv_obj_get_style_bg_color(lv_obj_get_child(b, 0), LV_PART_MAIN);
    return lv_color_to_u32(c) & 0xffffffu;
}

/* The topic_macros_ok.json sample as a cJSON tree (for changes in the test). */
static cJSON *macros_doc(void)
{
    char *json = ds_samples_load("topic_macros_ok.json");
    TEST_ASSERT_NOT_NULL(json);
    cJSON *root = cJSON_Parse(json);
    free(json);
    TEST_ASSERT_NOT_NULL(root);
    return root;
}

static cJSON *doc_data(cJSON *root)
{
    cJSON *data = cJSON_GetObjectItemCaseSensitive(
        cJSON_GetObjectItemCaseSensitive(root, "state"), "data");
    TEST_ASSERT_NOT_NULL(data);
    return data;
}

static cJSON *doc_macro(cJSON *root, const char *id)
{
    cJSON *it = NULL;
    cJSON_ArrayForEach(it, cJSON_GetObjectItemCaseSensitive(doc_data(root), "macros"))
    {
        if (strcmp(cJSON_GetObjectItemCaseSensitive(it, "id")->valuestring, id) == 0) {
            return it;
        }
    }
    TEST_FAIL_MESSAGE(id);
    return NULL;
}

/* Applies the tree as a topic and frees it. */
static void apply_doc(cJSON *root)
{
    char *json = cJSON_PrintUnformatted(root);
    cJSON_Delete(root);
    TEST_ASSERT_NOT_NULL(json);
    apply_json(json);
    cJSON_free(json);
}

static void set_running(cJSON *root, const char *id, bool running)
{
    cJSON_ReplaceItemInObjectCaseSensitive(doc_macro(root, id), "running",
                                           cJSON_CreateBool(running));
}

/* The sample with the favorites field replaced by favorites_json (NULL: no field, older daemon). */
static void apply_favorites(const char *favorites_json)
{
    cJSON *root = macros_doc();
    cJSON_DeleteItemFromObjectCaseSensitive(doc_data(root), "favorites");
    if (favorites_json != NULL) {
        cJSON *fav = cJSON_Parse(favorites_json);
        TEST_ASSERT_NOT_NULL(fav);
        cJSON_AddItemToObject(doc_data(root), "favorites", fav);
    }
    apply_doc(root);
}

static void assert_favorites(const char *const *ids, int n)
{
    static const char *const all[] = {"startup", "lock",    "standup",           "focus",
                                      "jira",    "docs",    "branch.open_ticket"};
    for (size_t i = 0; i < sizeof(all) / sizeof(all[0]); i++) {
        bool fav = false;
        for (int k = 0; k < n; k++) {
            fav = fav || strcmp(ids[k], all[i]) == 0;
        }
        if (fav) {
            TEST_ASSERT_NOT_NULL_MESSAGE(ds_scr_macros_button(all[i]), all[i]);
        } else {
            TEST_ASSERT_NULL_MESSAGE(ds_scr_macros_button(all[i]), all[i]);
        }
    }
    /* Order as in the list: successive tiles further in the grid (row, then column). */
    for (int k = 1; k < n; k++) {
        lv_obj_update_layout(ds_scr_macros_button(ids[k]));
        lv_area_t a;
        lv_area_t b;
        lv_obj_get_coords(ds_scr_macros_button(ids[k - 1]), &a);
        lv_obj_get_coords(ds_scr_macros_button(ids[k]), &b);
        TEST_ASSERT_TRUE(b.y1 > a.y1 || (b.y1 == a.y1 && b.x1 > a.x1));
    }
    TEST_ASSERT_NOT_NULL(ds_scr_macros_all_button());
    TEST_ASSERT_EQUAL(1, count_labels(ds_scr_macros_all_button(), "Wszystkie", true));
    TEST_ASSERT_EQUAL(1, count_labels(ds_scr_macros_all_button(), "7 makr", true));
    /* Grid: favorites and "Wszystkie". */
    lv_obj_t *grid = lv_obj_get_parent(ds_scr_macros_all_button());
    TEST_ASSERT_EQUAL(n + 1, (int)lv_obj_get_child_count(grid));
}

static void test_macros_favorites_from_sample(void)
{
    start_active();
    static const char *const fav[] = {"startup", "lock", "standup"};
    assert_favorites(fav, 3);
    TEST_ASSERT_EQUAL_STRING(DS_ICON_APPS, button_glyph(ds_scr_macros_all_button()));
    TEST_ASSERT_EQUAL_HEX32(DS_C_MUTED, button_color(ds_scr_macros_all_button()));
}

static void test_macros_favorites_edge_cases(void)
{
    start_active();
    /* Older daemon without the field: the first three macros. */
    apply_favorites(NULL);
    static const char *const first3[] = {"startup", "lock", "standup"};
    assert_favorites(first3, 3);
    /* Explicit empty list: just the "Wszystkie" tile. */
    apply_favorites("[]");
    assert_favorites(NULL, 0);
    /* Unknown id skipped. */
    apply_favorites("[\"x\",\"jira\"]");
    static const char *const jira[] = {"jira"};
    assert_favorites(jira, 1);
    /* An id too long (empty in the model) and a repeat skipped. */
    apply_favorites("[\"bardzo-dlugie-id-ulubionego-makra-ktore-nie-miesci-sie-w-polu-modelu-"
                    "ekranu-xxxxxxxxxxxx\",\"jira\",\"jira\"]");
    assert_favorites(jira, 1);
    TEST_ASSERT_NULL(ds_scr_macros_button(""));
    /* Order from the list, not from the topic. */
    apply_favorites("[\"standup\",\"startup\"]");
    static const char *const order[] = {"standup", "startup"};
    assert_favorites(order, 2);
}

static void test_macros_empty_topic(void)
{
    start_active();
    apply_json("{\"v\":1,\"type\":\"topic\",\"name\":\"macros\",\"state\":{\"status\":\"ok\","
               "\"updated_at\":null,\"error\":null,\"data\":{\"macros\":[],\"favorites\":[]}}}");
    TEST_ASSERT_NULL(ds_scr_macros_all_button());
    TEST_ASSERT_EQUAL(1, count_labels(tile(DS_SCR_MACROS), "Brak makr w configu", true));
}

static void test_macros_icons_from_topic(void)
{
    start_active();
    TEST_ASSERT_EQUAL_STRING(ds_macro_icon_glyph("rocket_launch"),
                             button_glyph(ds_scr_macros_button("startup")));
    uint32_t orange = 0;
    TEST_ASSERT_TRUE(ds_macro_color_hex("orange", &orange));
    TEST_ASSERT_EQUAL_HEX32(orange, button_color(ds_scr_macros_button("startup")));
    TEST_ASSERT_EQUAL_STRING(DS_ICON_LOCK, button_glyph(ds_scr_macros_button("lock")));
    /* color: null gives the macro color. */
    TEST_ASSERT_EQUAL_HEX32(DS_C_MACROS, button_color(ds_scr_macros_button("lock")));
    TEST_ASSERT_EQUAL_STRING(ds_macro_icon_glyph("record_voice_over"),
                             button_glyph(ds_scr_macros_button("standup")));

    /* Older daemon (without icon, color, favorites) and unknown names: lightning bolt in the macro color. */
    cJSON *root = macros_doc();
    cJSON_DeleteItemFromObjectCaseSensitive(doc_data(root), "favorites");
    cJSON_DeleteItemFromObjectCaseSensitive(doc_macro(root, "startup"), "icon");
    cJSON_DeleteItemFromObjectCaseSensitive(doc_macro(root, "startup"), "color");
    cJSON_ReplaceItemInObjectCaseSensitive(doc_macro(root, "lock"), "icon",
                                           cJSON_CreateString("nowa_ikona"));
    cJSON_ReplaceItemInObjectCaseSensitive(doc_macro(root, "standup"), "color",
                                           cJSON_CreateString("magenta"));
    apply_doc(root);
    TEST_ASSERT_EQUAL_STRING(DS_ICON_BOLT, button_glyph(ds_scr_macros_button("startup")));
    TEST_ASSERT_EQUAL_HEX32(DS_C_MACROS, button_color(ds_scr_macros_button("startup")));
    TEST_ASSERT_EQUAL_STRING(DS_ICON_BOLT, button_glyph(ds_scr_macros_button("lock")));
    TEST_ASSERT_EQUAL_HEX32(DS_C_MACROS, button_color(ds_scr_macros_button("standup")));
}

static void test_macros_busy_until_result(void)
{
    start_active();
    show(DS_SCR_MACROS);
    lv_obj_t *b = ds_scr_macros_button("startup");
    tap(b);
    TEST_ASSERT_EQUAL(1, s_fake.n);
    TEST_ASSERT_EQUAL_STRING("{\"id\":\"startup\"}", s_fake.calls[0].params);
    TEST_ASSERT_TRUE(lv_obj_has_state(b, LV_STATE_DISABLED));
    tap(b);
    TEST_ASSERT_EQUAL(1, s_fake.n);
    /* A topic update in progress does not clear the "in progress" state. */
    apply_sample("topic_macros_ok.json");
    b = ds_scr_macros_button("startup");
    TEST_ASSERT_TRUE(lv_obj_has_state(b, LV_STATE_DISABLED));
    ds_action_result_t ok = result_ok("{\"ok\":true,\"steps\":[]}");
    deliver(0, &ok);
    TEST_ASSERT_FALSE(lv_obj_has_state(ds_scr_macros_button("startup"), LV_STATE_DISABLED));
    TEST_ASSERT_NULL(ds_toast_current());
}

static void test_macros_failed_step_toast(void)
{
    start_active();
    show(DS_SCR_MACROS);
    tap(ds_scr_macros_button("startup"));
    ds_action_result_t res = result_ok(
        "{\"ok\":false,\"steps\":[{\"index\":0,\"ok\":true,\"skipped\":false,\"error\":null},"
        "{\"index\":1,\"ok\":false,\"skipped\":false,\"error\":{\"code\":\"failed\","
        "\"message\":\"Chrome: nie uruchomiono\"}},{\"index\":2,\"ok\":false,\"skipped\":"
        "false,\"error\":{\"code\":\"timeout\",\"message\":\"Drugi błąd\"}}]}");
    deliver(0, &res);
    at_ms(1300);
    TEST_ASSERT_NOT_NULL(ds_toast_current());
    TEST_ASSERT_EQUAL(1, count_labels(lv_screen_active(), "Chrome: nie uruchomiono", false));
    TEST_ASSERT_EQUAL(0, count_labels(lv_screen_active(), "Drugi błąd", false));
    TEST_ASSERT_FALSE(ds_modal_is_open());
}

static void test_macros_action_error_toast(void)
{
    start_active();
    show(DS_SCR_MACROS);
    tap(ds_scr_macros_button("lock"));
    ds_action_result_t err = result_error("busy", "Makro lock już działa");
    deliver(0, &err);
    at_ms(1300);
    TEST_ASSERT_EQUAL(1, count_labels(lv_screen_active(), "Makro lock już działa", true));
    TEST_ASSERT_FALSE(lv_obj_has_state(ds_scr_macros_button("lock"), LV_STATE_DISABLED));
}

static void test_macros_pending_canceled_when_screen_deleted(void)
{
    start_active();
    show(DS_SCR_MACROS);
    tap(ds_scr_macros_button("standup"));
    ds_ui_register_screen(DS_SCR_MACROS, ds_scr_macros_ops());
    TEST_ASSERT_EQUAL(1, s_fake.cancels);
    TEST_ASSERT_EQUAL_UINT32(1, s_fake.last_cancel);
    ds_action_result_t res = load_result("action_result_standup.json");
    deliver(0, &res);
    TEST_ASSERT_FALSE(ds_modal_is_open());
}

static void test_macros_cleared_on_lock(void)
{
    start_active();
    apply_sample("snapshot_locked.json");
    TEST_ASSERT_NULL(ds_scr_macros_button("startup"));
    TEST_ASSERT_EQUAL(0, count_labels(tile(DS_SCR_MACROS), "Startup", true));
}

/* --- Local time (ds_fmt) ------------------------------------------------------------- */

static void test_fmt_plural(void)
{
    static const struct {
        uint32_t n;
        const char *want;
    } cases[] = {
        {0, "makr"},    {1, "makro"},   {2, "makra"},   {3, "makra"},   {4, "makra"},
        {5, "makr"},    {11, "makr"},   {12, "makr"},   {13, "makr"},   {14, "makr"},
        {15, "makr"},   {21, "makr"},   {22, "makra"},  {23, "makra"},  {24, "makra"},
        {25, "makr"},   {101, "makr"},  {112, "makr"},  {113, "makr"},  {114, "makr"},
        {122, "makra"}, {124, "makra"}, {1002, "makra"},
    };
    for (size_t i = 0; i < sizeof(cases) / sizeof(cases[0]); i++) {
        char msg[16];
        snprintf(msg, sizeof(msg), "%u", (unsigned)cases[i].n);
        TEST_ASSERT_EQUAL_STRING_MESSAGE(cases[i].want,
                                         ds_fmt_plural(cases[i].n, "makro", "makra", "makr"), msg);
    }
    for (uint32_t n = 5; n <= 21; n++) {
        TEST_ASSERT_EQUAL_STRING("makr", ds_fmt_plural(n, "makro", "makra", "makr"));
    }
}

static int32_t offset_of(const char *iso)
{
    snprintf(DS_TM_CLOCK(&s_model)->iso, sizeof(DS_TM_CLOCK(&s_model)->iso), "%s", iso);
    return ds_fmt_offset_s(&s_model);
}

static void test_fmt_offset_from_clock_iso(void)
{
    TEST_ASSERT_EQUAL_INT32(7200, offset_of("2026-10-06T09:41:00+02:00"));
    TEST_ASSERT_EQUAL_INT32(0, offset_of("2026-10-06T07:41:00Z"));
    TEST_ASSERT_EQUAL_INT32(-12600, offset_of("2026-10-06T04:11:00-03:30"));
    /* +13 and +14 without wrapping to -11 and -10. */
    TEST_ASSERT_EQUAL_INT32(13 * 3600, offset_of("2026-10-06T20:41:00+13:00"));
    TEST_ASSERT_EQUAL_INT32(14 * 3600, offset_of("2026-10-06T21:41:00+14:00"));
    /* Empty or invalid clock.iso: UTC. */
    TEST_ASSERT_EQUAL_INT32(0, offset_of(""));
    TEST_ASSERT_EQUAL_INT32(0, offset_of("wtorek"));
    TEST_ASSERT_EQUAL_INT32(0, offset_of("2026-10-06T09:41:00+2:00"));
    TEST_ASSERT_EQUAL_INT32(0, offset_of("2026-10-06T09:41:00+02:00x"));
    TEST_ASSERT_EQUAL_INT32(0, ds_fmt_offset_s(NULL));

    char out[40];
    /* 2026-10-06 09:41 UTC+2 (EPOCH_0941): reset 13:20 today, in the +14 zone already tomorrow 01:20. */
    int64_t reset = EPOCH_0941 + (13 * 60 + 20 - (9 * 60 + 41)) * 60;
    ds_fmt_day_hhmm(reset, 7200, out, sizeof(out));
    TEST_ASSERT_EQUAL_STRING("dziś 13:20", out);
    ds_fmt_day_hhmm(reset, 14 * 3600, out, sizeof(out));
    TEST_ASSERT_EQUAL_STRING("jutro 01:20", out);
    ds_fmt_day_hhmm(reset, 0, out, sizeof(out));
    TEST_ASSERT_EQUAL_STRING("dziś 11:20", out);
    ds_fmt_when(EPOCH_0941 - 86400, 7200, out, sizeof(out));
    TEST_ASSERT_EQUAL_STRING("05.10 09:41", out);
    char hhmm[8];
    ds_fmt_hhmm(0, 7200, hhmm);
    TEST_ASSERT_EQUAL_STRING("—", hhmm);
}

static void test_agents_times_follow_clock_offset(void)
{
    start_active();
    /* Daemon in the UTC zone: reset and session hours 2 h earlier. */
    char *json = ds_samples_load("topic_clock_ok.json");
    char *p = strstr(json, "\"iso\": \"2026-10-06T09:41:00+02:00\"");
    TEST_ASSERT_NOT_NULL(p);
    memcpy(p + 19, "07:41:00+00:00", 14);
    apply_json(json);
    free(json);
    apply_sample("topic_claude_usage_ok.json");
    apply_sample("topic_claude_sessions_ok.json");
    apply_sample("topic_codex_usage_ok.json");
    apply_sample("topic_codex_sessions_ok.json");
    /* Both 5-hour windows reset at 13:20 local. */
    TEST_ASSERT_EQUAL(2, count_labels(tile(DS_SCR_AGENTS), "reset dziś 11:20", true));
    TEST_ASSERT_EQUAL(1, count_labels(tile(DS_SCR_AGENTS), "od 07:02", false));
    TEST_ASSERT_EQUAL(1, count_labels(tile(DS_SCR_AGENTS), "pracuje · od 07:12", true));
}

/* --- Cover art: decoding (ds_art) ------------------------------------------------------- */

/* Pixel (x, y) of an RGB888 cover in LVGL byte order (B, G, R). */
static void assert_art_pixel(const lv_image_dsc_t *art, uint32_t x, uint32_t y, uint8_t r,
                             uint8_t g, uint8_t b, int tol)
{
    const uint8_t *p = art->data + (size_t)y * art->header.stride + (size_t)x * 3u;
    TEST_ASSERT_INT_WITHIN(tol, b, p[0]);
    TEST_ASSERT_INT_WITHIN(tol, g, p[1]);
    TEST_ASSERT_INT_WITHIN(tol, r, p[2]);
}

static void test_art_jpg_pixels_in_lvgl_order(void)
{
    uint8_t *jpg = NULL;
    size_t len = 0;
    TEST_ASSERT_TRUE(read_fixture("art_baseline.jpg", &jpg, &len));
    lv_image_dsc_t *art = ds_art_decode(jpg, len, DS_SCR_MUSIC_ART_SIZE);
    free(jpg);
    TEST_ASSERT_NOT_NULL(art);
    TEST_ASSERT_EQUAL(LV_COLOR_FORMAT_RGB888, art->header.cf);
    TEST_ASSERT_EQUAL(DS_SCR_MUSIC_ART_SIZE, art->header.w);
    TEST_ASSERT_EQUAL(DS_SCR_MUSIC_ART_SIZE, art->header.h);
    /* Yellow circle (250, 214, 120), dark center (40, 34, 30), gradient corner (38, 52, 120). */
    assert_art_pixel(art, 80, 120, 250, 214, 120, 12);
    assert_art_pixel(art, 120, 120, 40, 34, 30, 12);
    assert_art_pixel(art, 2, 236, 135, 81, 92, 16);
    ds_art_free(art);
}

static void test_art_png_pixels_in_lvgl_order(void)
{
    uint8_t rgba[16 * 8 * 4];
    for (size_t i = 0; i < 16 * 8; i++) {
        bool left = i % 16 < 8;
        rgba[i * 4 + 0] = left ? 0x1d : 0xe0;
        rgba[i * 4 + 1] = left ? 0xb9 : 0x66;
        rgba[i * 4 + 2] = left ? 0x54 : 0x2b;
        rgba[i * 4 + 3] = 0xff;
    }
    unsigned char *png = NULL;
    size_t png_len = 0;
    TEST_ASSERT_EQUAL(0, lodepng_encode32(&png, &png_len, rgba, 16, 8));
    lv_image_dsc_t *art = ds_art_decode(png, png_len, 240);
    lv_free(png);
    TEST_ASSERT_NOT_NULL(art);
    assert_art_pixel(art, 10, 100, 0x1d, 0xb9, 0x54, 0);
    assert_art_pixel(art, 230, 100, 0xe0, 0x66, 0x2b, 0);
    ds_art_free(art);
}

static void test_art_size_limits(void)
{
    uint8_t *jpg = NULL;
    size_t len = 0;
    TEST_ASSERT_TRUE(read_fixture("art_baseline.jpg", &jpg, &len));
    TEST_ASSERT_NULL(ds_art_decode(jpg, len, 0));
    TEST_ASSERT_NULL(ds_art_decode(jpg, len, DS_ART_MAX_SIZE + 1));
    lv_image_dsc_t *art = ds_art_decode(jpg, len, 1);
    TEST_ASSERT_NOT_NULL(art);
    ds_art_free(art);
    free(jpg);
}

static void test_art_damaged_jpg(void)
{
    uint8_t *jpg = NULL;
    size_t len = 0;
    TEST_ASSERT_TRUE(read_fixture("art_baseline.jpg", &jpg, &len));
    /* Truncations: half and without the last 100 bytes (headers whole, error in jd_decomp). */
    TEST_ASSERT_NULL(ds_art_decode(jpg, len / 2, 240));
    TEST_ASSERT_NULL(ds_art_decode(jpg, len - 100, 240));
    /* A marker in the middle of the image data (0xFF 0xD9, end of image): error in jd_decomp. */
    uint8_t *bad = malloc(len);
    memcpy(bad, jpg, len);
    for (size_t k = len / 2; k + 1 < len / 2 + 64; k += 2) {
        bad[k] = 0xff;
        bad[k + 1] = 0xd9;
    }
    TEST_ASSERT_NULL(ds_art_decode(bad, len, 240));
    free(bad);
    free(jpg);
}

/* --- Cover art on the screen -------------------------------------------------------------- */

static void test_music_bad_art_after_good_shows_placeholder(void)
{
    start_active();
    deliver_fixture_art();
    TEST_ASSERT_TRUE(ds_scr_music_has_art());
    TEST_ASSERT_FALSE(lv_obj_is_hidden(ds_scr_music_art_image()));
    apply_media_url('7');
    TEST_ASSERT_FALSE(lv_obj_is_hidden(ds_scr_music_art_image()));
    uint8_t *jpg = NULL;
    size_t len = 0;
    TEST_ASSERT_TRUE(read_fixture("art_baseline.jpg", &jpg, &len));
    deliver_art(200, jpg, len / 2, "image/jpeg");
    free(jpg);
    TEST_ASSERT_FALSE(ds_scr_music_has_art());
    TEST_ASSERT_TRUE(lv_obj_is_hidden(ds_scr_music_art_image()));
    TEST_ASSERT_NULL(lv_image_get_src(ds_scr_music_art_image()));
    /* A good one after a bad one visible again. */
    apply_media_url('8');
    deliver_fixture_art();
    TEST_ASSERT_FALSE(lv_obj_is_hidden(ds_scr_music_art_image()));
}

static void test_music_art_result_after_lock_ignored(void)
{
    start_active();
    TEST_ASSERT_NOT_NULL(s_fake.fetch_cb);
    apply_sample("snapshot_locked.json");
    deliver_fixture_art();
    TEST_ASSERT_FALSE(ds_scr_music_has_art());
    TEST_ASSERT_TRUE(lv_obj_is_hidden(ds_scr_music_art_image()));
}

static void test_music_art_result_after_disconnect_ignored(void)
{
    start_active();
    TEST_ASSERT_NOT_NULL(s_fake.fetch_cb);
    ds_model_clear_content(&s_model);
    ds_ui_connection(false);
    deliver_fixture_art();
    TEST_ASSERT_FALSE(ds_scr_music_has_art());
    TEST_ASSERT_TRUE(lv_obj_is_hidden(ds_scr_music_art_image()));
}

static void test_music_no_content_after_lock(void)
{
    start_active();
    lv_obj_t *t = tile(DS_SCR_MUSIC);
    TEST_ASSERT_EQUAL(1, count_all_labels(t, "Pod wiatr"));
    TEST_ASSERT_EQUAL(1, count_all_labels(t, "Zespół Przykładowy"));
    apply_sample("snapshot_locked.json");
    TEST_ASSERT_EQUAL(0, count_all_labels(t, "Pod wiatr"));
    TEST_ASSERT_EQUAL(0, count_all_labels(t, "Zespół Przykładowy"));
    TEST_ASSERT_EQUAL(0, count_all_labels(tile(DS_SCR_AGENTS), "zażółć"));
    TEST_ASSERT_EQUAL(0, count_all_labels(tile(DS_SCR_MACROS), "Startup"));
}

/* --- Macros: in-place state ----------------------------------------------------------------- */

static void test_macros_state_updated_in_place(void)
{
    start_active();
    lv_obj_t *b = ds_scr_macros_button("startup");
    TEST_ASSERT_FALSE(lv_obj_has_state(b, LV_STATE_DISABLED));
    char *json = ds_samples_load("topic_macros_ok.json");
    /* Startup is running: the same button object, "in progress" state. */
    char *p = strstr(json, "\"running\": false");
    TEST_ASSERT_NOT_NULL(p);
    memcpy(p, "\"running\": true ", 16);
    apply_json(json);
    free(json);
    TEST_ASSERT_EQUAL_PTR(b, ds_scr_macros_button("startup"));
    TEST_ASSERT_TRUE(lv_obj_has_state(b, LV_STATE_DISABLED));
    TEST_ASSERT_EQUAL(1, count_labels(tile(DS_SCR_MACROS), "w trakcie…", true));
    apply_sample("topic_macros_ok.json");
    TEST_ASSERT_EQUAL_PTR(b, ds_scr_macros_button("startup"));
    TEST_ASSERT_FALSE(lv_obj_has_state(b, LV_STATE_DISABLED));
    TEST_ASSERT_EQUAL(1, count_labels(tile(DS_SCR_MACROS), "ok 07:59", true));
}

/* --- Macros: "Wszystkie" popup ----------------------------------------------------------- */

static const char *const k_sample_ids[] = {"startup", "lock", "standup", "focus",
                                           "jira",    "docs", "branch.open_ticket"};

static bool has_spinner(lv_obj_t *obj)
{
    if (lv_obj_check_type(obj, &lv_spinner_class) && !lv_obj_is_hidden(obj)) {
        return true;
    }
    for (uint32_t i = 0; i < lv_obj_get_child_count(obj); i++) {
        if (has_spinner(lv_obj_get_child(obj, (int32_t)i))) {
            return true;
        }
    }
    return false;
}

/* Popup tile name label (the tile's last child). */
static lv_obj_t *board_name(const char *id)
{
    lv_obj_t *t = ds_scr_macros_board_tile(id);
    TEST_ASSERT_NOT_NULL_MESSAGE(t, id);
    return lv_obj_get_child(t, -1);
}

static void open_board(void)
{
    step();
    tap(ds_scr_macros_all_button());
    step();
    TEST_ASSERT_TRUE(ds_modal_is_open());
}

static void test_macros_board_opens_and_runs(void)
{
    start_active();
    show(DS_SCR_MACROS);
    TEST_ASSERT_NULL(ds_scr_macros_board_tile("jira"));
    open_board();
    TEST_ASSERT_EQUAL(1, count_labels(lv_screen_active(), "Makra", true));
    for (size_t i = 0; i < sizeof(k_sample_ids) / sizeof(k_sample_ids[0]); i++) {
        TEST_ASSERT_NOT_NULL_MESSAGE(ds_scr_macros_board_tile(k_sample_ids[i]), k_sample_ids[i]);
    }
    TEST_ASSERT_NULL(ds_scr_macros_board_tile("nieznane"));
    /* A tile 118 wide and 120 high. */
    lv_area_t a;
    lv_obj_get_coords(ds_scr_macros_board_tile("startup"), &a);
    TEST_ASSERT_EQUAL_INT32(118, lv_area_get_width(&a));
    TEST_ASSERT_EQUAL_INT32(120, lv_area_get_height(&a));
    TEST_ASSERT_EQUAL_STRING("Skupienie", lv_label_get_text(board_name("focus")));
    /* focus works: a loading spinner instead of the icon, the tile inactive. */
    TEST_ASSERT_TRUE(lv_obj_has_state(ds_scr_macros_board_tile("focus"), LV_STATE_DISABLED));
    TEST_ASSERT_TRUE(has_spinner(ds_scr_macros_board_tile("focus")));
    TEST_ASSERT_FALSE(lv_obj_has_state(ds_scr_macros_board_tile("jira"), LV_STATE_DISABLED));
    TEST_ASSERT_FALSE(has_spinner(ds_scr_macros_board_tile("jira")));

    tap(ds_scr_macros_board_tile("jira"));
    TEST_ASSERT_EQUAL(1, s_fake.n);
    TEST_ASSERT_EQUAL_STRING("macro.run", s_fake.calls[0].name);
    TEST_ASSERT_EQUAL_STRING("{\"id\":\"jira\"}", s_fake.calls[0].params);
    TEST_ASSERT_FALSE(ds_modal_is_open());
    TEST_ASSERT_NULL(ds_scr_macros_board_tile("jira"));
    step();

    /* Reopening: jira waits for the result, so the tile is inactive and without a second action. */
    open_board();
    TEST_ASSERT_TRUE(lv_obj_has_state(ds_scr_macros_board_tile("jira"), LV_STATE_DISABLED));
    tap(ds_scr_macros_board_tile("jira"));
    TEST_ASSERT_EQUAL(1, s_fake.n);
    TEST_ASSERT_TRUE(ds_modal_is_open());
    ds_action_result_t ok = result_ok("{\"ok\":true,\"steps\":[]}");
    deliver(0, &ok);
    TEST_ASSERT_FALSE(lv_obj_has_state(ds_scr_macros_board_tile("jira"), LV_STATE_DISABLED));
}

static void test_macros_board_running_follows_topic(void)
{
    start_active();
    show(DS_SCR_MACROS);
    open_board();
    tap(ds_scr_macros_board_tile("focus"));
    TEST_ASSERT_EQUAL(0, s_fake.n);
    TEST_ASSERT_TRUE(ds_modal_is_open());

    cJSON *root = macros_doc();
    set_running(root, "focus", false);
    set_running(root, "docs", true);
    apply_doc(root);
    TEST_ASSERT_TRUE(ds_modal_is_open());
    TEST_ASSERT_FALSE(lv_obj_has_state(ds_scr_macros_board_tile("focus"), LV_STATE_DISABLED));
    TEST_ASSERT_FALSE(has_spinner(ds_scr_macros_board_tile("focus")));
    TEST_ASSERT_TRUE(lv_obj_has_state(ds_scr_macros_board_tile("docs"), LV_STATE_DISABLED));
    TEST_ASSERT_TRUE(has_spinner(ds_scr_macros_board_tile("docs")));
    tap(ds_scr_macros_board_tile("focus"));
    TEST_ASSERT_EQUAL(1, s_fake.n);
    TEST_ASSERT_EQUAL_STRING("{\"id\":\"focus\"}", s_fake.calls[0].params);
}

static void test_macros_board_follows_topic_changes(void)
{
    start_active();
    show(DS_SCR_MACROS);
    open_board();
    TEST_ASSERT_NOT_NULL(ds_scr_macros_board_tile("docs"));

    /* A topic without docs, with a different name and a jira icon. */
    cJSON *root = macros_doc();
    cJSON_DeleteItemFromArray(cJSON_GetObjectItemCaseSensitive(doc_data(root), "macros"), 5);
    cJSON_ReplaceItemInObjectCaseSensitive(doc_macro(root, "jira"), "label",
                                           cJSON_CreateString("Tablica"));
    cJSON_ReplaceItemInObjectCaseSensitive(doc_macro(root, "jira"), "icon",
                                           cJSON_CreateString("dashboard"));
    apply_doc(root);
    TEST_ASSERT_TRUE(ds_modal_is_open());
    TEST_ASSERT_NULL(ds_scr_macros_board_tile("docs"));
    TEST_ASSERT_EQUAL_STRING("Tablica", lv_label_get_text(board_name("jira")));
    /* Popup tile: icon slot, in it the source icon with a glyph. */
    lv_obj_t *slot = lv_obj_get_child(ds_scr_macros_board_tile("jira"), 0);
    TEST_ASSERT_EQUAL_STRING(ds_macro_icon_glyph("dashboard"),
                             lv_label_get_text(lv_obj_get_child(lv_obj_get_child(slot, 0), 0)));
    /* A re-fetched tile works and sends its id. */
    step();
    tap(ds_scr_macros_board_tile("branch.open_ticket"));
    TEST_ASSERT_EQUAL(1, s_fake.n);
    TEST_ASSERT_EQUAL_STRING("{\"id\":\"branch.open_ticket\"}", s_fake.calls[0].params);
    /* "Wszystkie" counts the current macros. */
    TEST_ASSERT_EQUAL(1, count_labels(ds_scr_macros_all_button(), "6 makr", true));
}

static void test_macros_board_closed_on_lock_and_disconnect(void)
{
    start_active();
    show(DS_SCR_MACROS);
    open_board();
    apply_sample("snapshot_locked.json");
    TEST_ASSERT_FALSE(ds_modal_is_open());
    TEST_ASSERT_NULL(ds_scr_macros_board_tile("jira"));
    apply_sample("snapshot_active.json");
    step();
    TEST_ASSERT_FALSE(ds_modal_is_open());
    TEST_ASSERT_EQUAL(0, s_fake.n);

    open_board();
    ds_model_clear_content(&s_model);
    ds_ui_connection(false);
    TEST_ASSERT_FALSE(ds_modal_is_open());
    TEST_ASSERT_NULL(ds_scr_macros_board_tile("jira"));
    start_active();
    step();
    TEST_ASSERT_FALSE(ds_modal_is_open());
    TEST_ASSERT_EQUAL(0, s_fake.n);
    /* After returning the popup opens anew. */
    open_board();
    TEST_ASSERT_NOT_NULL(ds_scr_macros_board_tile("jira"));
}

static void test_macros_board_result_after_close(void)
{
    start_active();
    show(DS_SCR_MACROS);
    open_board();
    tap(ds_scr_macros_board_tile("standup"));
    TEST_ASSERT_FALSE(ds_modal_is_open());
    TEST_ASSERT_EQUAL_STRING("{\"id\":\"standup\"}", s_fake.calls[0].params);
    /* The favorite standup shows "w trakcie…". */
    TEST_ASSERT_TRUE(lv_obj_has_state(ds_scr_macros_button("standup"), LV_STATE_DISABLED));
    TEST_ASSERT_EQUAL(1, count_labels(tile(DS_SCR_MACROS), "w trakcie…", true));
    ds_action_result_t res = load_result("action_result_standup.json");
    deliver(0, &res);
    step();
    TEST_ASSERT_TRUE(ds_modal_is_open());
    /* The window title is the macro's name (the same name is also on the favorite's tile). */
    TEST_ASSERT_EQUAL(2, count_labels(lv_screen_active(), "Podsumowanie wczoraj", true));
    TEST_ASSERT_FALSE(lv_obj_has_state(ds_scr_macros_button("standup"), LV_STATE_DISABLED));
    ds_modal_close();

    /* Macro action error from the popup: a toast. */
    open_board();
    tap(ds_scr_macros_board_tile("docs"));
    ds_action_result_t err = result_error("busy", "Makro docs już działa");
    deliver(1, &err);
    step();
    TEST_ASSERT_EQUAL(1, count_labels(lv_screen_active(), "Makro docs już działa", true));
    TEST_ASSERT_EQUAL(0, s_fake.cancels);
}

static void test_macros_text_window_title_falls_back_to_id(void)
{
    start_active();
    show(DS_SCR_MACROS);
    cJSON *root = macros_doc();
    cJSON_ReplaceItemInObjectCaseSensitive(doc_macro(root, "standup"), "label",
                                           cJSON_CreateString(""));
    apply_doc(root);
    step();
    tap(ds_scr_macros_button("standup"));
    ds_action_result_t res = load_result("action_result_standup.json");
    deliver(0, &res);
    step();
    TEST_ASSERT_TRUE(ds_modal_is_open());
    /* Tile and window title show the id. */
    TEST_ASSERT_EQUAL(2, count_labels(lv_screen_active(), "standup", true));
}

static void test_macros_board_closed_when_screen_deleted(void)
{
    start_active();
    show(DS_SCR_MACROS);
    open_board();
    ds_ui_register_screen(DS_SCR_MACROS, ds_scr_macros_ops());
    TEST_ASSERT_FALSE(ds_modal_is_open());
    TEST_ASSERT_NULL(ds_scr_macros_board_tile("jira"));
    step();
    /* New screen: the popup works anew. */
    open_board();
    tap(ds_scr_macros_board_tile("jira"));
    TEST_ASSERT_EQUAL(1, s_fake.n);
    /* Closing the popup does not cancel the action; removing the screen does. */
    TEST_ASSERT_EQUAL(0, s_fake.cancels);
    ds_ui_register_screen(DS_SCR_MACROS, ds_scr_macros_ops());
    TEST_ASSERT_EQUAL(1, s_fake.cancels);
}

/* A macros topic with macros m0..m<n-1> (icons and colors in order from macro_icons.json, no favorites
 * in the topic): running for index run, a 64-character name for long_at (-1: none), a name suffix. */
static void apply_board_macros(int n, int run, int long_at, const char *suffix)
{
    char path[1024];
    snprintf(path, sizeof(path), "%s/macro_icons.json", DS_PROTOCOL_DIR);
    FILE *f = fopen(path, "rb");
    TEST_ASSERT_NOT_NULL_MESSAGE(f, path);
    char *buf = malloc(65536);
    TEST_ASSERT_NOT_NULL(buf);
    size_t len = fread(buf, 1, 65535, f);
    fclose(f);
    buf[len] = '\0';
    cJSON *look = cJSON_Parse(buf);
    free(buf);
    TEST_ASSERT_NOT_NULL(look);
    const cJSON *icons = cJSON_GetObjectItemCaseSensitive(look, "icons");
    const cJSON *colors = cJSON_GetObjectItemCaseSensitive(look, "colors");
    int n_icons = cJSON_GetArraySize(icons);
    int n_colors = cJSON_GetArraySize(colors);

    cJSON *root = cJSON_Parse("{\"v\":1,\"type\":\"topic\",\"name\":\"macros\",\"state\":"
                              "{\"status\":\"ok\",\"updated_at\":null,\"error\":null,"
                              "\"data\":{\"macros\":[]}}}");
    cJSON *arr = cJSON_GetObjectItemCaseSensitive(doc_data(root), "macros");
    for (int i = 0; i < n; i++) {
        char id[16];
        char label[96];
        snprintf(id, sizeof(id), "m%d", i);
        if (i == long_at) {
            snprintf(label, sizeof(label), "%s",
                     "Porządki w repozytoriach, gałęziach i zadaniach naszego zespołu.");
        } else {
            snprintf(label, sizeof(label), "Makro %d%s", i, suffix);
        }
        cJSON *m = cJSON_CreateObject();
        cJSON_AddStringToObject(m, "id", id);
        cJSON_AddStringToObject(m, "label", label);
        cJSON_AddStringToObject(m, "icon", cJSON_GetArrayItem(icons, i % n_icons)->valuestring);
        cJSON_AddStringToObject(m, "color",
                                cJSON_GetArrayItem(colors, i % n_colors)->valuestring);
        cJSON_AddBoolToObject(m, "running", i == run);
        cJSON_AddNullToObject(m, "last_run");
        cJSON_AddItemToArray(arr, m);
    }
    cJSON_Delete(look);
    apply_doc(root);
}

#define LONG_NAME_AT 9

static void test_macros_board_limits(void)
{
    start_active();
    show(DS_SCR_MACROS);
    apply_board_macros(30, 4, LONG_NAME_AT, "");
    TEST_ASSERT_EQUAL(1, count_labels(ds_scr_macros_all_button(), "24 makra", true));
    open_board();
    char id[16];
    for (int i = 0; i < DS_MAX_MACROS; i++) {
        snprintf(id, sizeof(id), "m%d", i);
        TEST_ASSERT_NOT_NULL_MESSAGE(ds_scr_macros_board_tile(id), id);
    }
    TEST_ASSERT_NULL(ds_scr_macros_board_tile("m24"));
    /* A 64-character name: two ds_font_16 lines and an ellipsis. */
    snprintf(id, sizeof(id), "m%d", LONG_NAME_AT);
    lv_obj_t *name = board_name(id);
    lv_obj_update_layout(name);
    int32_t line = lv_font_get_line_height(&ds_font_16);
    TEST_ASSERT_GREATER_THAN_INT32(line, lv_obj_get_height(name));
    TEST_ASSERT_LESS_OR_EQUAL_INT32(2 * line + lv_obj_get_style_text_line_space(name, 0),
                                    lv_obj_get_height(name));
    TEST_ASSERT_NOT_NULL(strstr(lv_label_get_text(name), "..."));
    /* Label within the tile. */
    lv_area_t t;
    lv_area_t l;
    lv_obj_get_coords(ds_scr_macros_board_tile(id), &t);
    lv_obj_get_coords(name, &l);
    TEST_ASSERT_TRUE(l.x1 >= t.x1 && l.x2 <= t.x2 && l.y1 >= t.y1 && l.y2 <= t.y2);
    /* The last tile below the screen: the popup scrolls vertically. */
    lv_obj_t *content = lv_obj_get_parent(lv_obj_get_parent(ds_scr_macros_board_tile("m0")));
    TEST_ASSERT_GREATER_THAN_INT32(0, lv_obj_get_scroll_bottom(content));
}

static void test_macros_board_scroll_kept_on_rebuild(void)
{
    start_active();
    show(DS_SCR_MACROS);
    apply_board_macros(24, -1, -1, "");
    open_board();
    lv_obj_t *content = lv_obj_get_parent(lv_obj_get_parent(ds_scr_macros_board_tile("m0")));
    lv_obj_scroll_to_y(content, 60, LV_ANIM_OFF);
    TEST_ASSERT_EQUAL(60, lv_obj_get_scroll_y(content));
    /* Only running: the same tile and the same scroll. */
    lv_obj_t *t = ds_scr_macros_board_tile("m3");
    apply_board_macros(24, 3, -1, "");
    TEST_ASSERT_EQUAL_PTR(t, ds_scr_macros_board_tile("m3"));
    TEST_ASSERT_TRUE(lv_obj_has_state(t, LV_STATE_DISABLED));
    TEST_ASSERT_EQUAL(60, lv_obj_get_scroll_y(content));
    /* Name change: rebuild preserving the scroll. */
    apply_board_macros(24, 3, -1, "x");
    content = lv_obj_get_parent(lv_obj_get_parent(ds_scr_macros_board_tile("m0")));
    TEST_ASSERT_EQUAL(60, lv_obj_get_scroll_y(content));
    TEST_ASSERT_EQUAL_STRING("Makro 0x", lv_label_get_text(board_name("m0")));
}

static void test_snapshot_macros_board(void)
{
    start_active();
    show(DS_SCR_MACROS);
    open_board();
    TEST_ASSERT_TRUE(ds_test_snapshot_check(lv_screen_active(), "scr_macros_board"));
}

static void test_snapshot_macros_board_full(void)
{
    start_active();
    show(DS_SCR_MACROS);
    apply_board_macros(24, 4, LONG_NAME_AT, "");
    open_board();
    TEST_ASSERT_TRUE(ds_test_snapshot_check(lv_screen_active(), "scr_macros_board_full"));
}

int main(void)
{
    UNITY_BEGIN();
    RUN_TEST(test_snapshot_agents_grid);
    RUN_TEST(test_snapshot_agents_claude);
    RUN_TEST(test_snapshot_agents_codex);
    RUN_TEST(test_snapshot_agents_weekly_only);
    RUN_TEST(test_snapshot_music);
    RUN_TEST(test_snapshot_music_unavailable);
    RUN_TEST(test_snapshot_music_no_art);
    RUN_TEST(test_snapshot_macros);
    RUN_TEST(test_snapshot_macros_standup_modal);
    RUN_TEST(test_agents_layout_rules);
    RUN_TEST(test_agents_layout_rebuilt_only_on_change);
    RUN_TEST(test_agents_single_window_is_centred);
    RUN_TEST(test_agents_no_window_shows_two_dashes);
    RUN_TEST(test_agents_arc_colors_follow_thresholds);
    RUN_TEST(test_agents_claude_texts_from_samples);
    RUN_TEST(test_agents_codex_rows_from_samples);
    RUN_TEST(test_agents_unavailable_and_cleared);
    RUN_TEST(test_agents_lock_keeps_single_layout_frame);
    RUN_TEST(test_music_art_fetched_once_per_url);
    RUN_TEST(test_music_art_retried_when_fetch_not_started);
    RUN_TEST(test_music_stale_art_result_ignored);
    RUN_TEST(test_music_bad_art_gives_placeholder);
    RUN_TEST(test_music_png_art);
    RUN_TEST(test_music_art_dropped_on_lock_and_refetched);
    RUN_TEST(test_music_buttons_send_actions);
    RUN_TEST(test_music_buttons_disabled_when_unavailable);
    RUN_TEST(test_music_mic_switch);
    RUN_TEST(test_music_pending_canceled_when_screen_deleted);
    RUN_TEST(test_macros_texts_and_running);
    RUN_TEST(test_macros_favorites_from_sample);
    RUN_TEST(test_macros_favorites_edge_cases);
    RUN_TEST(test_macros_empty_topic);
    RUN_TEST(test_macros_icons_from_topic);
    RUN_TEST(test_macros_busy_until_result);
    RUN_TEST(test_macros_failed_step_toast);
    RUN_TEST(test_macros_action_error_toast);
    RUN_TEST(test_macros_pending_canceled_when_screen_deleted);
    RUN_TEST(test_macros_cleared_on_lock);
    RUN_TEST(test_fmt_offset_from_clock_iso);
    RUN_TEST(test_agents_times_follow_clock_offset);
    RUN_TEST(test_art_jpg_pixels_in_lvgl_order);
    RUN_TEST(test_art_png_pixels_in_lvgl_order);
    RUN_TEST(test_art_size_limits);
    RUN_TEST(test_art_damaged_jpg);
    RUN_TEST(test_music_bad_art_after_good_shows_placeholder);
    RUN_TEST(test_music_art_result_after_lock_ignored);
    RUN_TEST(test_music_art_result_after_disconnect_ignored);
    RUN_TEST(test_music_no_content_after_lock);
    RUN_TEST(test_macros_state_updated_in_place);
    RUN_TEST(test_macros_board_opens_and_runs);
    RUN_TEST(test_macros_board_running_follows_topic);
    RUN_TEST(test_macros_board_follows_topic_changes);
    RUN_TEST(test_macros_board_closed_on_lock_and_disconnect);
    RUN_TEST(test_macros_board_result_after_close);
    RUN_TEST(test_macros_text_window_title_falls_back_to_id);
    RUN_TEST(test_macros_board_closed_when_screen_deleted);
    RUN_TEST(test_macros_board_limits);
    RUN_TEST(test_macros_board_scroll_kept_on_rebuild);
    RUN_TEST(test_snapshot_macros_board);
    RUN_TEST(test_snapshot_macros_board_full);
    RUN_TEST(test_fmt_plural);
    return UNITY_END();
}
