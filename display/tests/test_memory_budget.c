/*
 * Memory budget and bounds on the full UI (layouts spec §9, plan E10): ds_main_start with
 * ds_app and the network fake, topic data counted through the model's allocator hook.
 */
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "app/ds_app.h"
#include "cJSON.h"
#include "ds_fake_net.h"
#include "ds_platform.h"
#include "ds_samples.h"
#include "ds_test_display.h"
#include "main/ds_main.h"
#include "model/ds_layout.h"
#include "model/ds_model.h"
#include "model/ds_views.h"
#include "ui/ds_carousel.h"
#include "ui/ds_locked.h"
#include "ui/ds_ui.h"
#include "ui/scr_layout.h"
#include "unity.h"

#define EPOCH_0941 1791272460 /* 2026-10-06 09:41 in Warsaw */
#define BUDGET (512u * 1024u)
/* The full topic limit: 17 typed topics and the largest view (list) in the other 23. */
#define LISTS (DS_LAYOUT_MAX_TOPICS - 17)

/* --- Counting allocator for the model's blocks (installed once, before any model) ---------- */

#define HDR 16u

static struct {
    size_t live;
    size_t peak;
    int blocks;
} s_alloc;

static void *count_alloc(size_t n)
{
    unsigned char *p = malloc(HDR + n);
    if (p == NULL) {
        return NULL;
    }
    memcpy(p, &n, sizeof(n));
    s_alloc.blocks++;
    s_alloc.live += n;
    if (s_alloc.live > s_alloc.peak) {
        s_alloc.peak = s_alloc.live;
    }
    return p + HDR;
}

static void count_free(void *ptr)
{
    if (ptr == NULL) {
        return;
    }
    unsigned char *p = (unsigned char *)ptr - HDR;
    size_t n;
    memcpy(&n, p, sizeof(n));
    s_alloc.blocks--;
    s_alloc.live -= n;
    free(p);
}

void setUp(void)
{
    ds_platform_host_set_ms(0);
    ds_platform_host_set_epoch(EPOCH_0941);
    ds_platform_host_set_token(NULL);
    ds_fake_net_reset();
    lv_display_t *disp = ds_test_display_create();
    TEST_ASSERT_NOT_NULL(disp);
    ds_main_start(disp, NULL);
    ds_fake_net_open();
    s_alloc.peak = s_alloc.live;
}

void tearDown(void)
{
    lv_obj_invalidate(lv_screen_active());
    lv_refr_now(NULL);
    lv_deinit();
    ds_app_set_listener(NULL);
    ds_app_init();
    ds_fake_net_reset();
}

/* --- Helpers ------------------------------------------------------------------------------- */

static void send_sample(const char *name)
{
    char *json = ds_samples_load(name);
    TEST_ASSERT_NOT_NULL_MESSAGE(json, name);
    ds_fake_net_message(json);
    free(json);
}

static void send_json(cJSON *root)
{
    char *json = cJSON_PrintUnformatted(root);
    TEST_ASSERT_NOT_NULL(json);
    ds_fake_net_message(json);
    cJSON_free(json);
}

/* {"v":1,"type":"topic","name":name,"state":{"status":status,"data":{}}}; returns data. */
static cJSON *topic_message(cJSON **root, const char *name, const char *status)
{
    *root = cJSON_CreateObject();
    cJSON_AddNumberToObject(*root, "v", 1);
    cJSON_AddStringToObject(*root, "type", "topic");
    cJSON_AddStringToObject(*root, "name", name);
    cJSON *state = cJSON_AddObjectToObject(*root, "state");
    cJSON_AddStringToObject(state, "status", status);
    cJSON_AddStringToObject(state, "updated_at", "2026-10-06T09:41:00+02:00");
    cJSON_AddNullToObject(state, "error");
    return cJSON_AddObjectToObject(state, "data");
}

/* A layout's data (no screens yet): version, grid, empty bar, no macros screen, topics. */
static cJSON *layout_data(const char *const *topics, int n)
{
    cJSON *data = cJSON_CreateObject();
    cJSON_AddNumberToObject(data, "version", 1);
    cJSON *grid = cJSON_AddObjectToObject(data, "grid");
    cJSON_AddNumberToObject(grid, "cols", 6);
    cJSON_AddNumberToObject(grid, "rows", 4);
    cJSON_AddArrayToObject(data, "bar");
    cJSON_AddNullToObject(data, "macros_screen");
    cJSON_AddArrayToObject(data, "screens");
    cJSON *arr = cJSON_AddArrayToObject(data, "topics");
    for (int i = 0; i < n; i++) {
        cJSON_AddItemToArray(arr, cJSON_CreateString(topics[i]));
    }
    return data;
}

static cJSON *add_screen(cJSON *data, const char *name)
{
    cJSON *scr = cJSON_CreateObject();
    cJSON_AddStringToObject(scr, "name", name);
    cJSON_AddStringToObject(scr, "icon", "home");
    cJSON_AddStringToObject(scr, "color", "blue");
    cJSON_AddArrayToObject(scr, "widgets");
    cJSON_AddItemToArray(cJSON_GetObjectItemCaseSensitive(data, "screens"), scr);
    return cJSON_GetObjectItemCaseSensitive(scr, "widgets");
}

/* A widget: type, place, one option (key NULL: none) and up to two topics. */
static void add_widget(cJSON *widgets, const char *type, int x, int y, int w, int h,
                       const char *key, const char *value, const char *t0, const char *t1)
{
    cJSON *wd = cJSON_CreateObject();
    cJSON_AddStringToObject(wd, "type", type);
    int at[2] = {x, y};
    int size[2] = {w, h};
    cJSON_AddItemToObject(wd, "at", cJSON_CreateIntArray(at, 2));
    cJSON_AddItemToObject(wd, "size", cJSON_CreateIntArray(size, 2));
    cJSON *opts = cJSON_AddObjectToObject(wd, "options");
    if (key != NULL) {
        cJSON_AddStringToObject(opts, key, value);
    }
    cJSON *topics = cJSON_AddArrayToObject(wd, "topics");
    cJSON_AddItemToArray(topics, cJSON_CreateString(t0));
    if (t1 != NULL) {
        cJSON_AddItemToArray(topics, cJSON_CreateString(t1));
    }
    cJSON_AddBoolToObject(wd, "available", true);
    cJSON_AddNullToObject(wd, "reason");
    cJSON_AddItemToArray(widgets, wd);
}

/* --- Worst case --------------------------------------------------------------------------- */

static char s_lists[LISTS][DS_STR_TOPIC];

/*
 * Every typed topic (one widget each, on four screens) plus LISTS list views (list widgets,
 * six per screen, on four more); name0 names the first screen (a different name is a new
 * layout).
 */
static cJSON *worst_layout(const char *name0)
{
    const char *topics[DS_LAYOUT_MAX_TOPICS];
    int n = 0;
    for (int t = 0; t < DS_T__COUNT; t++) {
        const char *name = ds_topic_name((ds_topic_t)t);
        if (strcmp(name, "session") != 0 && strcmp(name, "clock") != 0 &&
            strcmp(name, "health") != 0) {
            topics[n++] = name;
        }
    }
    for (int i = 0; i < LISTS; i++) {
        snprintf(s_lists[i], sizeof(s_lists[i]), "view.l%d.list", i);
        topics[n++] = s_lists[i];
    }
    TEST_ASSERT_TRUE(n <= DS_LAYOUT_MAX_TOPICS);
    cJSON *data = layout_data(topics, n);

    cJSON *w = add_screen(data, name0);
    add_widget(w, "meeting_next", 0, 0, 3, 2, NULL, NULL, "calendar", NULL);
    add_widget(w, "weather_now", 3, 0, 3, 2, NULL, NULL, "weather", NULL);
    add_widget(w, "mail", 0, 2, 3, 2, NULL, NULL, "mail", NULL);
    add_widget(w, "chats", 3, 2, 3, 2, NULL, NULL, "chat", "discord");
    w = add_screen(data, "Praca");
    add_widget(w, "jira", 0, 0, 2, 3, NULL, NULL, "jira", NULL);
    add_widget(w, "bitbucket", 2, 0, 2, 3, NULL, NULL, "bitbucket", NULL);
    add_widget(w, "tasks", 4, 0, 2, 3, NULL, NULL, "tasks", NULL);
    add_widget(w, "messenger", 0, 3, 3, 1, "app", "messenger", "messengers", NULL);
    add_widget(w, "mic", 3, 3, 2, 1, NULL, NULL, "mic", NULL);
    w = add_screen(data, "Agenci");
    add_widget(w, "agent_usage", 0, 0, 3, 2, "agent", "claude", "claude_usage", NULL);
    add_widget(w, "agent_sessions", 3, 0, 3, 2, "agent", "claude", "claude_sessions", NULL);
    add_widget(w, "agent_usage", 0, 2, 3, 2, "agent", "codex", "codex_usage", NULL);
    add_widget(w, "agent_sessions", 3, 2, 3, 2, "agent", "codex", "codex_sessions", NULL);
    w = add_screen(data, "Inne");
    add_widget(w, "player", 0, 0, 4, 3, NULL, NULL, "media", NULL);
    add_widget(w, "macros", 4, 0, 2, 2, NULL, NULL, "macros", NULL);
    add_widget(w, "cpu", 4, 2, 2, 2, NULL, NULL, "system", NULL);
    add_widget(w, "disk", 0, 3, 2, 1, NULL, NULL, "system", NULL);
    for (int i = 0; i < LISTS; i++) {
        if (i % 6 == 0) {
            w = add_screen(data, "Listy");
        }
        char opt[16];
        snprintf(opt, sizeof(opt), "l%d", i);
        add_widget(w, "list", (i % 6) % 3 * 2, (i % 6) / 3 * 2, 2, 2, "topic", opt, s_lists[i],
                   NULL);
    }
    return data;
}

/* snapshot_active.json with the given layout data instead of its own. */
static void send_snapshot_with(cJSON *layout)
{
    char *snap = ds_samples_load("snapshot_active.json");
    TEST_ASSERT_NOT_NULL(snap);
    cJSON *s = cJSON_Parse(snap);
    free(snap);
    TEST_ASSERT_NOT_NULL(s);
    /* topics maps a name to its state. */
    cJSON *state =
        cJSON_GetObjectItemCaseSensitive(cJSON_GetObjectItemCaseSensitive(s, "topics"), "layout");
    TEST_ASSERT_NOT_NULL(state);
    TEST_ASSERT_TRUE(cJSON_ReplaceItemInObjectCaseSensitive(state, "data", layout));
    send_json(s);
    cJSON_Delete(s);
}

static void send_layout(cJSON *layout)
{
    cJSON *root;
    topic_message(&root, "layout", "ok");
    cJSON_ReplaceItemInObjectCaseSensitive(cJSON_GetObjectItemCaseSensitive(root, "state"), "data",
                                           layout);
    send_json(root);
    cJSON_Delete(root);
}

/* Each list view full: 20 items, header, titles and subtitles of 4-byte characters. */
static void send_full_lists(void)
{
    char text[400] = "";
    for (int i = 0; i < 96; i++) {
        strcat(text, "\xf0\x9f\x98\x80");
    }
    for (int v = 0; v < LISTS; v++) {
        cJSON *root;
        cJSON *data = topic_message(&root, s_lists[v], "ok");
        cJSON_AddStringToObject(data, "header", text);
        cJSON *items = cJSON_AddArrayToObject(data, "items");
        for (int i = 0; i < DS_VIEW_MAX_ITEMS; i++) {
            cJSON *it = cJSON_CreateObject();
            cJSON_AddStringToObject(it, "title", text);
            cJSON_AddStringToObject(it, "subtitle", text);
            cJSON_AddItemToArray(items, it);
        }
        send_json(root);
        cJSON_Delete(root);
        const ds_view_list_t *l = ds_model_view_list(ds_app_model(), s_lists[v]);
        TEST_ASSERT_NOT_NULL(l);
        TEST_ASSERT_EQUAL_INT(DS_VIEW_MAX_ITEMS, l->n_items);
        TEST_ASSERT_TRUE(l->used > DS_VIEW_LIST_ARENA * 9u / 10u);
        TEST_ASSERT_TRUE(l->used <= DS_VIEW_LIST_ARENA);
    }
}

static int slot_count(void)
{
    int n = 0;
    for (int i = 0; i < DS_MAX_SLOTS; i++) {
        n += ds_app_model()->slots[i].meta != NULL;
    }
    return n;
}

static void test_memory_budget_worst_case(void)
{
    send_sample("hello.json");
    send_snapshot_with(worst_layout("Start"));
    send_full_lists();
    ds_test_render();
    TEST_ASSERT_EQUAL_INT(8, ds_ui_screen_count());
    TEST_ASSERT_NOT_NULL(ds_scr_layout_box(7, 4));
    TEST_ASSERT_EQUAL_INT(DS_MAX_SLOTS, slot_count());
    TEST_ASSERT_EQUAL_INT(4 + 17 + LISTS, slot_count());
    /* Every typed topic has data from the snapshot. */
    for (int t = 0; t < DS_T__COUNT; t++) {
        const char *name = ds_topic_name((ds_topic_t)t);
        TEST_ASSERT_EQUAL_INT_MESSAGE(DS_ST_OK, ds_model_status(ds_app_model(), name), name);
    }
    /* A layout swap at full size: two layout blocks until the listener has run. */
    send_layout(worst_layout("Początek"));
    ds_test_render();
    TEST_ASSERT_EQUAL_STRING("Początek", ds_ui_screen_name(0));

    char msg[200];
    snprintf(msg, sizeof(msg), "slots %d, resident %zu B, peak %zu B (budget %u B)", slot_count(),
             s_alloc.live, s_alloc.peak, BUDGET);
    TEST_MESSAGE(msg);
    TEST_ASSERT_TRUE_MESSAGE(s_alloc.live <= BUDGET, msg);
    TEST_ASSERT_TRUE_MESSAGE(s_alloc.peak <= BUDGET, msg);

    /* Per-kind sizes of the slot data on this build (display/CLAUDE.md). */
    static const char *const kinds[DS_TK__COUNT] = {
        "session", "clock", "weather", "jira", "bitbucket", "calendar", "chat", "tasks",
        "agent_sessions", "claude_usage", "codex_usage", "messengers", "mail", "media", "mic",
        "macros", "health", "system", "discord", "view_list", "view_value", "view_counter",
        "layout",
    };
    char line[1024] = "data sizes:";
    for (int k = 0; k < DS_TK__COUNT; k++) {
        char item[48];
        snprintf(item, sizeof(item), " %s %zu", kinds[k], ds_model_data_size((ds_topic_kind_t)k));
        strncat(line, item, sizeof(line) - strlen(line) - 1);
    }
    TEST_MESSAGE(line);
    snprintf(msg, sizeof(msg), "meta %zu B, model table %zu B", sizeof(ds_topic_meta_t),
             sizeof(ds_model_t));
    TEST_MESSAGE(msg);
}

/* --- Bounds: eight screens of 24 one-cell counters on 40 view topics ---------------------- */

static char s_counters[DS_LAYOUT_MAX_TOPICS][DS_STR_TOPIC];

static cJSON *eight_screens(const char *name0)
{
    const char *topics[DS_LAYOUT_MAX_TOPICS];
    for (int i = 0; i < DS_LAYOUT_MAX_TOPICS; i++) {
        snprintf(s_counters[i], sizeof(s_counters[i]), "view.c%d.counter", i);
        topics[i] = s_counters[i];
    }
    cJSON *data = layout_data(topics, DS_LAYOUT_MAX_TOPICS);
    for (int s = 0; s < DS_LAYOUT_MAX_SCREENS; s++) {
        char name[16];
        snprintf(name, sizeof(name), "%s%d", s == 0 ? name0 : "E", s);
        cJSON *w = add_screen(data, name);
        for (int i = 0; i < DS_LAYOUT_MAX_WIDGETS; i++) {
            int t = (s * DS_LAYOUT_MAX_WIDGETS + i) % DS_LAYOUT_MAX_TOPICS;
            char opt[8];
            snprintf(opt, sizeof(opt), "c%d", t);
            add_widget(w, "counter", i % 6, i / 6, 1, 1, "topic", opt, s_counters[t], NULL);
        }
    }
    return data;
}

static void send_counters(int base)
{
    for (int i = 0; i < DS_LAYOUT_MAX_TOPICS; i++) {
        cJSON *root;
        cJSON *data = topic_message(&root, s_counters[i], "ok");
        cJSON_AddNumberToObject(data, "count", base + i);
        cJSON_AddStringToObject(data, "label", "Licznik");
        send_json(root);
        cJSON_Delete(root);
    }
}

/* Labels under root with exactly this text. */
static int count_labels(lv_obj_t *root, const char *text)
{
    int n = 0;
    if (lv_obj_check_type(root, &lv_label_class) && strcmp(lv_label_get_text(root), text) == 0) {
        n++;
    }
    uint32_t cnt = lv_obj_get_child_count(root);
    for (uint32_t i = 0; i < cnt; i++) {
        n += count_labels(lv_obj_get_child(root, (int32_t)i), text);
    }
    return n;
}

#define OLD_HELLO                                                                                  \
    "{\"v\":1,\"type\":\"hello\",\"protocol\":1,\"daemon\":\"0.0.9\",\"topics\":[\"session\","      \
    "\"clock\",\"weather\",\"mail\",\"health\"]}"

static void test_eight_screens_bounds(void)
{
    int fixed_blocks = s_alloc.blocks;
    send_sample("hello.json");
    send_sample("topic_session_ok.json");
    send_layout(eight_screens("A"));
    send_counters(100);
    ds_test_render();
    TEST_ASSERT_EQUAL_INT(DS_LAYOUT_MAX_SCREENS, ds_ui_screen_count());
    TEST_ASSERT_EQUAL_INT(DS_LAYOUT_MAX_SCREENS, ds_carousel_count());
    TEST_ASSERT_EQUAL_INT(4 + DS_LAYOUT_MAX_TOPICS, slot_count());
    for (int s = 0; s < DS_LAYOUT_MAX_SCREENS; s++) {
        for (int w = 0; w < DS_LAYOUT_MAX_WIDGETS; w++) {
            TEST_ASSERT_NOT_NULL(ds_scr_layout_box(s, w));
        }
    }
    /* Widget 23 of screen 7 reads topic (7·24 + 23) mod 40 = 31. */
    TEST_ASSERT_EQUAL_INT(1, count_labels(ds_scr_layout_box(7, 23), "131"));

    /* Updates of every topic reach every widget. */
    send_counters(200);
    TEST_ASSERT_EQUAL_INT(1, count_labels(ds_scr_layout_box(7, 23), "231"));
    TEST_ASSERT_EQUAL_INT(1, count_labels(ds_scr_layout_box(0, 0), "200"));

    /* A rebuild at full size (another layout), then the walk through every screen. */
    send_layout(eight_screens("B"));
    TEST_ASSERT_EQUAL_STRING("B0", ds_ui_screen_name(0));
    TEST_ASSERT_EQUAL_INT(1, count_labels(ds_scr_layout_box(7, 23), "231"));
    for (int s = 0; s < DS_LAYOUT_MAX_SCREENS; s++) {
        ds_ui_show_screen(s, false);
        ds_test_render();
    }

    /* Lock clears the views, unlock fills them again. */
    send_sample("event_session_changed.json");
    TEST_ASSERT_EQUAL_INT(DS_LOCKED_SESSION, ds_locked_mode());
    TEST_ASSERT_EQUAL_INT(0, count_labels(ds_scr_layout_box(7, 23), "231"));
    send_sample("topic_session_ok.json");
    send_counters(300);
    TEST_ASSERT_EQUAL_INT(1, count_labels(ds_scr_layout_box(7, 23), "331"));

    /* Disconnect, then an older daemon: the layout and its slots are gone, blocks freed. */
    ds_fake_net_closed(1006);
    ds_platform_host_set_ms(2000);
    ds_app_tick();
    ds_fake_net_open();
    ds_fake_net_message(OLD_HELLO);
    ds_test_render();
    TEST_ASSERT_NULL(ds_model_layout(ds_app_model()));
    TEST_ASSERT_EQUAL_INT(0, ds_carousel_count());
    TEST_ASSERT_EQUAL_INT(fixed_blocks, s_alloc.blocks);
}

int main(void)
{
    /* Before the first model: every block of the app's model goes through the counter. */
    ds_model_set_alloc(count_alloc, count_free);
    UNITY_BEGIN();
    RUN_TEST(test_memory_budget_worst_case);
    RUN_TEST(test_eight_screens_bounds);
    return UNITY_END();
}
