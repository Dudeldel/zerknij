/* The layout topic, view topics and the slots that follow the layout (layouts plan E2). */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "cJSON.h"
#include "ds_samples.h"
#include "ds_test_model.h"
#include "model/ds_layout.h"
#include "model/ds_model.h"
#include "model/ds_proto.h"
#include "model/ds_views.h"
#include "unity.h"

static ds_model_t s_m;

void setUp(void)
{
    ds_model_init(&s_m);
}

void tearDown(void)
{
    ds_model_deinit(&s_m);
}

static ds_msg_kind_t apply_text(const char *json, ds_slot_mask_t *changed)
{
    return ds_proto_apply(&s_m, json, strlen(json), changed, NULL, NULL);
}

static ds_msg_kind_t apply_sample(const char *name, ds_slot_mask_t *changed)
{
    char *json = ds_samples_load(name);
    TEST_ASSERT_NOT_NULL_MESSAGE(json, name);
    ds_msg_kind_t kind = apply_text(json, changed);
    free(json);
    return kind;
}

/* The sample as a cJSON tree (freed by the caller) and its layout data. */
static cJSON *load_tree(const char *name, cJSON **data)
{
    char *json = ds_samples_load(name);
    TEST_ASSERT_NOT_NULL_MESSAGE(json, name);
    cJSON *root = cJSON_Parse(json);
    free(json);
    TEST_ASSERT_NOT_NULL(root);
    *data = cJSON_GetObjectItemCaseSensitive(cJSON_GetObjectItemCaseSensitive(root, "state"), "data");
    TEST_ASSERT_NOT_NULL(*data);
    return root;
}

static ds_msg_kind_t apply_tree(cJSON *root, ds_slot_mask_t *changed)
{
    char *text = cJSON_PrintUnformatted(root);
    TEST_ASSERT_NOT_NULL(text);
    ds_msg_kind_t kind = apply_text(text, changed);
    cJSON_free(text);
    return kind;
}

static void set_topics(cJSON *data, const char *const *topics, int n)
{
    cJSON *arr = cJSON_CreateArray();
    for (int i = 0; i < n; i++) {
        cJSON_AddItemToArray(arr, cJSON_CreateString(topics[i]));
    }
    cJSON_ReplaceItemInObjectCaseSensitive(data, "topics", arr);
}

static void apply_active_session(void)
{
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_sample("topic_session_ok.json", NULL));
    TEST_ASSERT_TRUE(ds_model_active(&s_m));
}

/* --- parsing ----------------------------------------------------------------- */

static void test_parse_layout_sample(void)
{
    TEST_ASSERT_NULL(ds_model_layout(&s_m));
    ds_slot_mask_t changed = 0;
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_sample("topic_layout_ok.json", &changed));
    const ds_layout_t *l = ds_model_layout(&s_m);
    TEST_ASSERT_NOT_NULL(l);
    TEST_ASSERT_TRUE((changed & ds_model_mask(&s_m, "layout")) != 0);

    TEST_ASSERT_EQUAL_INT(6, l->cols);
    TEST_ASSERT_EQUAL_INT(4, l->rows);
    TEST_ASSERT_EQUAL_INT(7, l->n_screens);
    TEST_ASSERT_EQUAL_STRING("Start", l->screens[0].name);
    TEST_ASSERT_EQUAL_STRING("schedule", l->screens[0].icon);
    TEST_ASSERT_EQUAL_STRING("orange", l->screens[0].color);
    TEST_ASSERT_EQUAL_INT(4, l->screens[0].n_widgets);
    const ds_layout_widget_t *w = &l->screens[0].widgets[0];
    TEST_ASSERT_EQUAL_STRING("meeting_next", w->type);
    TEST_ASSERT_EQUAL_UINT8(0, w->at[0]);
    TEST_ASSERT_EQUAL_UINT8(0, w->at[1]);
    TEST_ASSERT_EQUAL_UINT8(3, w->size[0]);
    TEST_ASSERT_EQUAL_UINT8(2, w->size[1]);
    TEST_ASSERT_EQUAL_INT(1, w->n_topics);
    TEST_ASSERT_EQUAL_STRING("calendar", w->topics[0]);
    TEST_ASSERT_TRUE(w->available);
    TEST_ASSERT_EQUAL_INT(DS_LAYOUT_REASON_NONE, w->reason);
    TEST_ASSERT_EQUAL_STRING("", w->agent);
    TEST_ASSERT_EQUAL_STRING("", w->app);
    TEST_ASSERT_EQUAL_STRING("", w->topic);
    TEST_ASSERT_EQUAL_UINT8(3, l->screens[0].widgets[3].at[0]);
    TEST_ASSERT_EQUAL_UINT8(2, l->screens[0].widgets[3].at[1]);

    /* Komunikacja: chats reads two topics, messenger has the app option. */
    const ds_layout_screen_t *comm = &l->screens[1];
    TEST_ASSERT_EQUAL_STRING("Komunikacja", comm->name);
    TEST_ASSERT_EQUAL_STRING("chats", comm->widgets[1].type);
    TEST_ASSERT_EQUAL_INT(2, comm->widgets[1].n_topics);
    TEST_ASSERT_EQUAL_STRING("discord", comm->widgets[1].topics[1]);
    TEST_ASSERT_EQUAL_STRING("messenger", comm->widgets[2].app);
    TEST_ASSERT_EQUAL_STRING("whatsapp", comm->widgets[3].app);
    /* Agenci: agent option. */
    TEST_ASSERT_EQUAL_STRING("claude", l->screens[3].widgets[0].agent);
    TEST_ASSERT_EQUAL_STRING("codex", l->screens[3].widgets[2].agent);
    TEST_ASSERT_EQUAL_INT(6, l->screens[4].n_widgets);
    TEST_ASSERT_EQUAL_STRING("Makra", l->screens[6].name);

    TEST_ASSERT_EQUAL_INT(5, l->n_bar);
    TEST_ASSERT_EQUAL_INT(DS_LAYOUT_BAR_MAIL, l->bar[0].kind);
    TEST_ASSERT_EQUAL_STRING("mail", l->bar[0].topic);
    TEST_ASSERT_EQUAL_INT(1, l->bar[0].screen);
    TEST_ASSERT_EQUAL_INT(DS_LAYOUT_BAR_CHATS, l->bar[1].kind);
    TEST_ASSERT_EQUAL_STRING("chat", l->bar[1].topic);
    TEST_ASSERT_EQUAL_INT(DS_LAYOUT_BAR_MESSENGERS, l->bar[2].kind);
    TEST_ASSERT_EQUAL_INT(DS_LAYOUT_BAR_JIRA, l->bar[3].kind);
    TEST_ASSERT_EQUAL_INT(2, l->bar[3].screen);
    TEST_ASSERT_EQUAL_INT(DS_LAYOUT_BAR_BITBUCKET, l->bar[4].kind);

    TEST_ASSERT_EQUAL_INT(6, l->macros_screen);
    TEST_ASSERT_EQUAL_INT(17, l->n_topics);
    TEST_ASSERT_EQUAL_STRING("bitbucket", l->topics[0]);
    TEST_ASSERT_EQUAL_STRING("weather", l->topics[16]);
    TEST_ASSERT_TRUE(ds_layout_lists(l, "mail"));
    TEST_ASSERT_FALSE(ds_layout_lists(l, "session"));
}

static void test_parse_layout_unavailable_sample(void)
{
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_sample("topic_layout_unavailable.json", NULL));
    const ds_layout_t *l = ds_model_layout(&s_m);
    TEST_ASSERT_NOT_NULL(l);
    TEST_ASSERT_EQUAL_INT(1, l->n_screens);
    TEST_ASSERT_EQUAL_INT(3, l->screens[0].n_widgets);
    const ds_layout_widget_t *jira = &l->screens[0].widgets[0];
    TEST_ASSERT_FALSE(jira->available);
    TEST_ASSERT_EQUAL_INT(DS_LAYOUT_REASON_MODULE_OFF, jira->reason);
    TEST_ASSERT_EQUAL_STRING("jira", jira->topics[0]);
    const ds_layout_widget_t *holo = &l->screens[0].widgets[2];
    TEST_ASSERT_EQUAL_STRING("hologram", holo->type);
    TEST_ASSERT_FALSE(holo->available);
    TEST_ASSERT_EQUAL_INT(DS_LAYOUT_REASON_UNKNOWN_TYPE, holo->reason);
    TEST_ASSERT_EQUAL_INT(0, holo->n_topics);
    TEST_ASSERT_EQUAL_INT(-1, l->macros_screen);
    TEST_ASSERT_EQUAL_INT(1, l->n_bar);
    TEST_ASSERT_EQUAL_INT(0, l->bar[0].screen);
    TEST_ASSERT_EQUAL_INT(3, l->n_topics);
}

/* A layout with nothing enabled: zero screens, no bar, no topics (D6 review). */
static void test_parse_layout_zero_screens(void)
{
    const char *json =
        "{\"v\":1,\"type\":\"topic\",\"name\":\"layout\",\"state\":{\"status\":\"ok\","
        "\"updated_at\":\"2026-10-06T09:41:00+02:00\",\"error\":null,\"data\":{\"version\":1,"
        "\"grid\":{\"cols\":6,\"rows\":4},\"bar\":[],\"screens\":[],\"macros_screen\":null,"
        "\"topics\":[]}}}";
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_text(json, NULL));
    const ds_layout_t *l = ds_model_layout(&s_m);
    TEST_ASSERT_NOT_NULL(l);
    TEST_ASSERT_EQUAL_INT(0, l->n_screens);
    TEST_ASSERT_EQUAL_INT(0, l->n_bar);
    TEST_ASSERT_EQUAL_INT(0, l->n_topics);
    TEST_ASSERT_EQUAL_INT(-1, l->macros_screen);
}

/* A broken copy of the ok sample is rejected and the previous layout stays. */
typedef void (*breaker_t)(cJSON *data);

static void break_screens(cJSON *data)
{
    cJSON *screens = cJSON_GetObjectItemCaseSensitive(data, "screens");
    cJSON_AddItemToArray(screens, cJSON_Duplicate(cJSON_GetArrayItem(screens, 0), 1));
    cJSON_AddItemToArray(screens, cJSON_Duplicate(cJSON_GetArrayItem(screens, 0), 1)); /* 9 */
}

static void break_name(cJSON *data)
{
    /* 25 characters, 50 bytes: fits the buffer, over the character limit. */
    char name[64] = "";
    for (int i = 0; i < 25; i++) {
        strcat(name, "\xc4\x85"); /* ą */
    }
    cJSON *screen = cJSON_GetArrayItem(cJSON_GetObjectItemCaseSensitive(data, "screens"), 0);
    cJSON_ReplaceItemInObjectCaseSensitive(screen, "name", cJSON_CreateString(name));
}

static void break_widgets(cJSON *data)
{
    cJSON *screen = cJSON_GetArrayItem(cJSON_GetObjectItemCaseSensitive(data, "screens"), 0);
    cJSON *widgets = cJSON_GetObjectItemCaseSensitive(screen, "widgets");
    while (cJSON_GetArraySize(widgets) <= DS_LAYOUT_MAX_WIDGETS) {
        cJSON_AddItemToArray(widgets, cJSON_Duplicate(cJSON_GetArrayItem(widgets, 0), 1));
    }
}

static void break_bar(cJSON *data)
{
    cJSON *bar = cJSON_GetObjectItemCaseSensitive(data, "bar");
    cJSON_AddItemToArray(bar, cJSON_Duplicate(cJSON_GetArrayItem(bar, 0), 1));
    cJSON_AddItemToArray(bar, cJSON_Duplicate(cJSON_GetArrayItem(bar, 0), 1)); /* 7 */
}

static void break_topics(cJSON *data)
{
    cJSON *topics = cJSON_GetObjectItemCaseSensitive(data, "topics");
    char name[32];
    for (int i = 0; cJSON_GetArraySize(topics) <= DS_LAYOUT_MAX_TOPICS; i++) {
        snprintf(name, sizeof(name), "view.t%d.list", i);
        cJSON_AddItemToArray(topics, cJSON_CreateString(name));
    }
}

static void break_long_topic(cJSON *data)
{
    char name[DS_STR_TOPIC + 8];
    memset(name, 'x', sizeof(name) - 1);
    name[sizeof(name) - 1] = '\0';
    cJSON_AddItemToArray(cJSON_GetObjectItemCaseSensitive(data, "topics"), cJSON_CreateString(name));
}

static void break_widget_topics(cJSON *data)
{
    cJSON *screen = cJSON_GetArrayItem(cJSON_GetObjectItemCaseSensitive(data, "screens"), 0);
    cJSON *topics =
        cJSON_GetObjectItemCaseSensitive(cJSON_GetArrayItem(cJSON_GetObjectItemCaseSensitive(screen, "widgets"), 0), "topics");
    while (cJSON_GetArraySize(topics) <= DS_LAYOUT_WIDGET_TOPICS) {
        cJSON_AddItemToArray(topics, cJSON_CreateString("calendar"));
    }
}

static void break_outside_grid(cJSON *data)
{
    cJSON *screen = cJSON_GetArrayItem(cJSON_GetObjectItemCaseSensitive(data, "screens"), 0);
    cJSON *w = cJSON_GetArrayItem(cJSON_GetObjectItemCaseSensitive(screen, "widgets"), 0);
    cJSON *at = cJSON_CreateArray();
    cJSON_AddItemToArray(at, cJSON_CreateNumber(5));
    cJSON_AddItemToArray(at, cJSON_CreateNumber(0));
    cJSON_ReplaceItemInObjectCaseSensitive(w, "at", at); /* 5 + 3 > 6 */
}

static void break_screen_index(cJSON *data)
{
    cJSON_ReplaceItemInObjectCaseSensitive(data, "macros_screen", cJSON_CreateNumber(7));
}

static void break_version(cJSON *data)
{
    cJSON_ReplaceItemInObjectCaseSensitive(data, "version", cJSON_CreateNumber(2));
}

static void test_layout_bounds_reject(void)
{
    static const breaker_t k_breakers[] = {
        break_screens,       break_name,         break_widgets,      break_bar,
        break_topics,        break_long_topic,   break_widget_topics, break_outside_grid,
        break_screen_index,  break_version,
    };
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_sample("topic_layout_unavailable.json", NULL));
    for (size_t i = 0; i < sizeof(k_breakers) / sizeof(k_breakers[0]); i++) {
        cJSON *data;
        cJSON *root = load_tree("topic_layout_ok.json", &data);
        k_breakers[i](data);
        ds_slot_mask_t changed = 1;
        char msg[32];
        snprintf(msg, sizeof(msg), "breaker %zu", i);
        TEST_ASSERT_EQUAL_INT_MESSAGE(DS_MSG_IGNORED, apply_tree(root, &changed), msg);
        cJSON_Delete(root);
        TEST_ASSERT_EQUAL_UINT64_MESSAGE(0, changed, msg);
        /* The previous layout stays, with its slots. */
        const ds_layout_t *l = ds_model_layout(&s_m);
        TEST_ASSERT_NOT_NULL_MESSAGE(l, msg);
        TEST_ASSERT_EQUAL_INT_MESSAGE(1, l->n_screens, msg);
        TEST_ASSERT_EQUAL_STRING_MESSAGE("Praca", l->screens[0].name, msg);
        TEST_ASSERT_EQUAL_INT_MESSAGE(-1, ds_model_slot(&s_m, "mail"), msg);
    }

    /* At the limits: 24 characters (96 bytes) in a name and 8 screens are fine. */
    cJSON *data;
    cJSON *root = load_tree("topic_layout_ok.json", &data);
    char name[DS_LAYOUT_NAME] = "";
    for (int i = 0; i < DS_LAYOUT_NAME_CHARS; i++) {
        strcat(name, "\xf0\x9f\x98\x80"); /* a 4-byte character */
    }
    cJSON *screens = cJSON_GetObjectItemCaseSensitive(data, "screens");
    cJSON_ReplaceItemInObjectCaseSensitive(cJSON_GetArrayItem(screens, 0), "name",
                                           cJSON_CreateString(name));
    cJSON_AddItemToArray(screens, cJSON_Duplicate(cJSON_GetArrayItem(screens, 1), 1));
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_tree(root, NULL));
    cJSON_Delete(root);
    const ds_layout_t *l = ds_model_layout(&s_m);
    TEST_ASSERT_EQUAL_INT(8, l->n_screens);
    TEST_ASSERT_EQUAL_STRING(name, l->screens[0].name);
}

/* --- views -------------------------------------------------------------------- */

static const char *const k_view_topics[] = {
    "view.weather.value",
    "view.example.list",
    "view.example.counter",
};

static void apply_view_layout(void)
{
    cJSON *data;
    cJSON *root = load_tree("topic_layout_ok.json", &data);
    set_topics(data, k_view_topics, 3);
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_tree(root, NULL));
    cJSON_Delete(root);
}

static void test_view_samples_parse(void)
{
    apply_active_session();
    apply_view_layout();

    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_sample("topic_view_list_ok.json", NULL));
    const ds_view_list_t *list = ds_model_view_list(&s_m, "view.example.list");
    TEST_ASSERT_NOT_NULL(list);
    TEST_ASSERT_EQUAL_INT(DS_ST_OK, ds_model_status(&s_m, "view.example.list"));
    TEST_ASSERT_EQUAL_STRING("Przykład", list->header);
    TEST_ASSERT_EQUAL_INT(3, list->n_items);
    TEST_ASSERT_EQUAL_STRING("Zaktualizować dokumentację", list->items[0].title);
    TEST_ASSERT_EQUAL_STRING("Dziś", list->items[0].subtitle);
    TEST_ASSERT_EQUAL_STRING("description", list->items[0].icon);
    TEST_ASSERT_EQUAL_STRING("2", list->items[0].badge);
    TEST_ASSERT_TRUE(list->items[0].has_action);
    TEST_ASSERT_EQUAL_STRING("example.open", list->items[0].action);
    TEST_ASSERT_EQUAL_STRING("{\"id\":\"item-1\"}", list->items[0].params);
    TEST_ASSERT_EQUAL_STRING("", list->items[1].subtitle);
    TEST_ASSERT_EQUAL_STRING("", list->items[1].icon);
    TEST_ASSERT_EQUAL_STRING("", list->items[1].badge);
    TEST_ASSERT_TRUE(list->items[1].has_action);
    TEST_ASSERT_FALSE(list->items[2].has_action);
    TEST_ASSERT_EQUAL_STRING("star", list->items[2].icon);
    TEST_ASSERT_TRUE(list->has_count);
    TEST_ASSERT_EQUAL_INT(3, list->count);
    TEST_ASSERT_EQUAL_INT(3, ds_model_count(&s_m, "view.example.list"));

    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_sample("topic_view.weather.value_ok.json", NULL));
    const ds_view_value_t *value = ds_model_view_value(&s_m, "view.weather.value");
    TEST_ASSERT_NOT_NULL(value);
    TEST_ASSERT_EQUAL_STRING("Pogoda", value->label);
    TEST_ASSERT_EQUAL_STRING("13°", value->value);
    TEST_ASSERT_EQUAL_STRING("Pochmurno", value->detail);
    TEST_ASSERT_FALSE(value->has_count);
    TEST_ASSERT_EQUAL_INT(-1, ds_model_count(&s_m, "view.weather.value"));

    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_sample("topic_view_counter_ok.json", NULL));
    const ds_view_counter_t *counter = ds_model_view_counter(&s_m, "view.example.counter");
    TEST_ASSERT_NOT_NULL(counter);
    TEST_ASSERT_EQUAL_INT(3, counter->count);
    TEST_ASSERT_EQUAL_STRING("Przykład", counter->label);
    TEST_ASSERT_EQUAL_INT(3, ds_model_count(&s_m, "view.example.counter"));

    /* Wrong kind: NULL. */
    TEST_ASSERT_NULL(ds_model_view_value(&s_m, "view.example.list"));
    TEST_ASSERT_NULL(ds_model_view_list(&s_m, "view.example.counter"));

    /* Locked list: redacted with the count only. */
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_sample("topic_view_list_locked.json", NULL));
    TEST_ASSERT_EQUAL_INT(DS_ST_REDACTED, ds_model_status(&s_m, "view.example.list"));
    TEST_ASSERT_EQUAL_INT(3, ds_model_count(&s_m, "view.example.list"));
    TEST_ASSERT_TRUE(ds_tm_is_zero(&s_m, "view.example.list"));
}

/* A view message before its slot exists is skipped. */
static void test_view_before_slot_ignored(void)
{
    apply_active_session();
    ds_slot_mask_t changed = 1;
    TEST_ASSERT_EQUAL_INT(DS_MSG_IGNORED, apply_sample("topic_view_list_ok.json", &changed));
    TEST_ASSERT_EQUAL_UINT64(0, changed);
    TEST_ASSERT_EQUAL_INT(-1, ds_model_slot(&s_m, "view.example.list"));
    TEST_ASSERT_FALSE(ds_tm_contains(&s_m, "dokumentację"));
}

/* Lock: the layout stays (visible), the views' data goes. */
static void test_lock_keeps_layout_clears_views(void)
{
    apply_active_session();
    apply_view_layout();
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_sample("topic_view_list_ok.json", NULL));
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_sample("topic_view.weather.value_ok.json", NULL));
    TEST_ASSERT_EQUAL_INT(DS_MSG_EVENT, apply_sample("event_session_changed.json", NULL));
    TEST_ASSERT_FALSE(ds_model_active(&s_m));
    TEST_ASSERT_NOT_NULL(ds_model_layout(&s_m));
    TEST_ASSERT_EQUAL_INT(3, ds_model_layout(&s_m)->n_topics);
    TEST_ASSERT_TRUE(ds_tm_is_zero(&s_m, "view.example.list"));
    TEST_ASSERT_TRUE(ds_tm_is_zero(&s_m, "view.weather.value"));
    TEST_ASSERT_FALSE(ds_tm_contains(&s_m, "dokumentację"));
    TEST_ASSERT_FALSE(ds_tm_contains(&s_m, "Pochmurno"));

    /* While locked a layout still parses in full, a view only as redacted. */
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_sample("topic_layout_ok.json", NULL));
    TEST_ASSERT_EQUAL_INT(7, ds_model_layout(&s_m)->n_screens);
    apply_view_layout();
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_sample("topic_view_list_ok.json", NULL));
    TEST_ASSERT_EQUAL_INT(DS_ST_REDACTED, ds_model_status(&s_m, "view.example.list"));
    TEST_ASSERT_FALSE(ds_tm_contains(&s_m, "dokumentację"));
}

/* --- slots ------------------------------------------------------------------- */

static void assert_fixed_slots(void)
{
    static const char *const k_fixed[] = {"session", "clock", "health", "layout", "weather", "mic"};
    for (size_t i = 0; i < sizeof(k_fixed) / sizeof(k_fixed[0]); i++) {
        TEST_ASSERT_TRUE_MESSAGE(ds_model_slot(&s_m, k_fixed[i]) >= 0, k_fixed[i]);
    }
}

static int slot_count(void)
{
    int n = 0;
    for (int i = 0; i < DS_MAX_SLOTS; i++) {
        n += s_m.slots[i].meta != NULL;
    }
    return n;
}

static void test_slots_follow_layout(void)
{
    /* Start: the core four plus weather and mic. */
    assert_fixed_slots();
    TEST_ASSERT_EQUAL_INT(6, slot_count());
    TEST_ASSERT_EQUAL_INT(-1, ds_model_slot(&s_m, "mail"));

    /* The default layout adds every topic it lists; the slot set changed: a full refresh. */
    ds_slot_mask_t changed = 0;
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_sample("topic_layout_ok.json", &changed));
    TEST_ASSERT_EQUAL_UINT64(DS_SLOT_MASK_ALL, changed);
    assert_fixed_slots();
    const ds_layout_t *l = ds_model_layout(&s_m);
    for (int i = 0; i < l->n_topics; i++) {
        TEST_ASSERT_TRUE_MESSAGE(ds_model_slot(&s_m, l->topics[i]) >= 0, l->topics[i]);
    }
    TEST_ASSERT_EQUAL_INT(6 + 17 - 2, slot_count()); /* weather and mic were there */
    TEST_ASSERT_NOT_NULL(ds_model_mail(&s_m, "mail"));

    /* The same layout again: only the layout's own bit. */
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_sample("topic_layout_ok.json", &changed));
    TEST_ASSERT_EQUAL_UINT64(ds_model_mask(&s_m, "layout"), changed);

    /* A smaller layout frees the slots it no longer lists, never the fixed ones. */
    int bitbucket = ds_model_slot(&s_m, "bitbucket");
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_sample("topic_layout_unavailable.json", &changed));
    TEST_ASSERT_EQUAL_UINT64(DS_SLOT_MASK_ALL, changed);
    assert_fixed_slots();
    TEST_ASSERT_EQUAL_INT(7, slot_count());
    TEST_ASSERT_EQUAL_INT(bitbucket, ds_model_slot(&s_m, "bitbucket"));
    TEST_ASSERT_EQUAL_INT(-1, ds_model_slot(&s_m, "mail"));
    TEST_ASSERT_NULL(ds_model_mail(&s_m, "mail"));
    TEST_ASSERT_EQUAL_INT(DS_MSG_IGNORED, apply_sample("topic_mail_ok.json", NULL));

    /* Views by shape. */
    apply_view_layout();
    ds_topic_kind_t kind;
    TEST_ASSERT_TRUE(ds_model_slot(&s_m, "view.example.list") >= 0);
    TEST_ASSERT_TRUE(ds_topic_kind_of("view.example.list", &kind));
    TEST_ASSERT_EQUAL_INT(DS_TK_VIEW_LIST, s_m.slots[ds_model_slot(&s_m, "view.example.list")].kind);
    TEST_ASSERT_EQUAL_INT(DS_TK_VIEW_VALUE, s_m.slots[ds_model_slot(&s_m, "view.weather.value")].kind);
    TEST_ASSERT_EQUAL_INT(-1, ds_model_slot(&s_m, "bitbucket"));
    TEST_ASSERT_EQUAL_INT(6 + 3, slot_count());

    /* Back to the default layout. */
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_sample("topic_layout_ok.json", NULL));
    TEST_ASSERT_EQUAL_INT(-1, ds_model_slot(&s_m, "view.example.list"));
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_sample("topic_mail_ok.json", NULL));
}

/* Snapshot: the layout is applied before the other topics, so they find their slots. */
static void test_snapshot_layout_first(void)
{
    ds_slot_mask_t changed = 0;
    TEST_ASSERT_EQUAL_INT(DS_MSG_SNAPSHOT, apply_sample("snapshot_active.json", &changed));
    TEST_ASSERT_NOT_NULL(ds_model_layout(&s_m));
    TEST_ASSERT_EQUAL_INT(DS_ST_OK, ds_model_status(&s_m, "mail"));
    TEST_ASSERT_EQUAL_INT(DS_ST_OK, ds_model_status(&s_m, "codex_usage"));
    TEST_ASSERT_EQUAL_UINT64(DS_SLOT_MASK_ALL, changed);
}

/* The core four plus weather and mic are never removed (remove_slot and layouts alike). */
static void test_fixed_slots_never_removed(void)
{
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_sample("topic_layout_ok.json", NULL));
    ds_model_remove_slot(&s_m, "layout");
    TEST_ASSERT_NOT_NULL(ds_model_layout(&s_m));
    const char *json =
        "{\"v\":1,\"type\":\"topic\",\"name\":\"layout\",\"state\":{\"status\":\"ok\","
        "\"updated_at\":null,\"error\":null,\"data\":{\"version\":1,"
        "\"grid\":{\"cols\":6,\"rows\":4},\"bar\":[],\"screens\":[],\"macros_screen\":null,"
        "\"topics\":[]}}}";
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_text(json, NULL));
    assert_fixed_slots();
    TEST_ASSERT_EQUAL_INT(6, slot_count());
}

/* A full refresh counts topics without a slot as changed. */
static void test_full_refresh_covers_missing_slots(void)
{
    TEST_ASSERT_TRUE(ds_model_changed(&s_m, DS_SLOT_MASK_ALL, "mail"));
    TEST_ASSERT_FALSE(ds_model_changed(&s_m, ds_model_mask(&s_m, "clock"), "mail"));
    TEST_ASSERT_TRUE(ds_model_changed(&s_m, ds_model_mask(&s_m, "clock"), "clock"));
    TEST_ASSERT_FALSE(ds_model_changed(&s_m, 0, "clock"));
}

int main(void)
{
    UNITY_BEGIN();
    RUN_TEST(test_parse_layout_sample);
    RUN_TEST(test_parse_layout_unavailable_sample);
    RUN_TEST(test_parse_layout_zero_screens);
    RUN_TEST(test_layout_bounds_reject);
    RUN_TEST(test_view_samples_parse);
    RUN_TEST(test_view_before_slot_ignored);
    RUN_TEST(test_lock_keeps_layout_clears_views);
    RUN_TEST(test_slots_follow_layout);
    RUN_TEST(test_snapshot_layout_first);
    RUN_TEST(test_fixed_slots_never_removed);
    RUN_TEST(test_full_refresh_covers_missing_slots);
    return UNITY_END();
}
