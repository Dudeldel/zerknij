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
    TEST_ASSERT_EQUAL_INT(3, l->screens[0].n_widgets);
    const ds_layout_widget_t *w = &l->screens[0].widgets[0];
    TEST_ASSERT_EQUAL_STRING("meeting_next", w->type);
    TEST_ASSERT_EQUAL_UINT8(0, w->at[0]);
    TEST_ASSERT_EQUAL_UINT8(0, w->at[1]);
    TEST_ASSERT_EQUAL_UINT8(3, w->size[0]);
    TEST_ASSERT_EQUAL_UINT8(2, w->size[1]);
    TEST_ASSERT_EQUAL_INT(1, w->n_topics);
    TEST_ASSERT_EQUAL_STRING("calendar", ds_layout_widget_topic(l, w, 0));
    TEST_ASSERT_EQUAL_UINT8(1, w->topics[0]); /* index in layout.topics */
    TEST_ASSERT_NULL(ds_layout_widget_topic(l, w, 1));
    TEST_ASSERT_TRUE(w->available);
    TEST_ASSERT_EQUAL_INT(DS_LAYOUT_REASON_NONE, w->reason);
    TEST_ASSERT_EQUAL_INT(DS_LAYOUT_AGENT_NONE, w->agent);
    TEST_ASSERT_EQUAL_INT(DS_LAYOUT_APP_NONE, w->app);
    /* weather_now: today's tall card, 3×4 beside the meetings. */
    const ds_layout_widget_t *wx = &l->screens[0].widgets[2];
    TEST_ASSERT_EQUAL_STRING("weather_now", wx->type);
    TEST_ASSERT_EQUAL_UINT8(3, wx->at[0]);
    TEST_ASSERT_EQUAL_UINT8(0, wx->at[1]);
    TEST_ASSERT_EQUAL_UINT8(3, wx->size[0]);
    TEST_ASSERT_EQUAL_UINT8(4, wx->size[1]);

    /* Komunikacja: chats reads two topics, messenger has the app option. */
    const ds_layout_screen_t *comm = &l->screens[1];
    TEST_ASSERT_EQUAL_STRING("Komunikacja", comm->name);
    TEST_ASSERT_EQUAL_STRING("chats", comm->widgets[1].type);
    TEST_ASSERT_EQUAL_INT(2, comm->widgets[1].n_topics);
    TEST_ASSERT_EQUAL_STRING("chat", ds_layout_widget_topic(l, &comm->widgets[1], 0));
    TEST_ASSERT_EQUAL_STRING("discord", ds_layout_widget_topic(l, &comm->widgets[1], 1));
    TEST_ASSERT_EQUAL_INT(DS_LAYOUT_APP_MESSENGER, comm->widgets[2].app);
    TEST_ASSERT_EQUAL_INT(DS_LAYOUT_APP_WHATSAPP, comm->widgets[3].app);
    /* Agenci: agent option. */
    TEST_ASSERT_EQUAL_INT(DS_LAYOUT_AGENT_CLAUDE, l->screens[3].widgets[0].agent);
    TEST_ASSERT_EQUAL_INT(DS_LAYOUT_AGENT_CODEX, l->screens[3].widgets[2].agent);
    TEST_ASSERT_EQUAL_STRING("codex_usage", ds_layout_widget_topic(l, &l->screens[3].widgets[2], 0));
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
    TEST_ASSERT_TRUE(l->auto_advance);
    TEST_ASSERT_EQUAL_UINT32(15000u, l->advance_ms);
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
    /* jira is off: not in layout.topics, so its index names nothing. */
    TEST_ASSERT_EQUAL_INT(1, jira->n_topics);
    TEST_ASSERT_EQUAL_UINT8(DS_LAYOUT_NO_TOPIC, jira->topics[0]);
    TEST_ASSERT_NULL(ds_layout_widget_topic(l, jira, 0));
    TEST_ASSERT_EQUAL_STRING("bitbucket", ds_layout_widget_topic(l, &l->screens[0].widgets[1], 0));
    const ds_layout_widget_t *holo = &l->screens[0].widgets[2];
    TEST_ASSERT_EQUAL_STRING("hologram", holo->type);
    TEST_ASSERT_FALSE(holo->available);
    TEST_ASSERT_EQUAL_INT(DS_LAYOUT_REASON_UNKNOWN_TYPE, holo->reason);
    TEST_ASSERT_EQUAL_INT(0, holo->n_topics);
    TEST_ASSERT_EQUAL_INT(-1, l->macros_screen);
    TEST_ASSERT_EQUAL_INT(1, l->n_bar);
    TEST_ASSERT_EQUAL_INT(0, l->bar[0].screen);
    TEST_ASSERT_EQUAL_INT(3, l->n_topics);
    /* The sample's carousel: auto-advance off, 30 s. */
    TEST_ASSERT_FALSE(l->auto_advance);
    TEST_ASSERT_EQUAL_UINT32(30000u, l->advance_ms);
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
    /* No carousel (an older daemon): auto-advance every 15 s. */
    TEST_ASSERT_TRUE(l->auto_advance);
    TEST_ASSERT_EQUAL_UINT32(DS_LAYOUT_ADVANCE_MS, l->advance_ms);
}

/* A carousel this display cannot use keeps the layout, with the default carousel. */
static void test_carousel_invalid_gives_default(void)
{
    static const char *const k_carousels[] = {
        "null",
        "[]",
        "{\"auto_advance\":false,\"interval_s\":0}",
        "{\"auto_advance\":false,\"interval_s\":-5}",
        "{\"auto_advance\":false,\"interval_s\":3601}",
        "{\"auto_advance\":false,\"interval_s\":2.5}",
        "{\"auto_advance\":false,\"interval_s\":\"30\"}",
        "{\"auto_advance\":false}",
        "{\"auto_advance\":0,\"interval_s\":30}",
        "{\"interval_s\":30}",
    };
    for (size_t i = 0; i < sizeof(k_carousels) / sizeof(k_carousels[0]); i++) {
        cJSON *data;
        cJSON *root = load_tree("topic_layout_ok.json", &data);
        cJSON *carousel = cJSON_Parse(k_carousels[i]);
        TEST_ASSERT_NOT_NULL_MESSAGE(carousel, k_carousels[i]);
        cJSON_ReplaceItemInObjectCaseSensitive(data, "carousel", carousel);
        ds_model_forget_layout(&s_m);
        TEST_ASSERT_EQUAL_INT_MESSAGE(DS_MSG_TOPIC, apply_tree(root, NULL), k_carousels[i]);
        cJSON_Delete(root);
        const ds_layout_t *l = ds_model_layout(&s_m);
        TEST_ASSERT_NOT_NULL_MESSAGE(l, k_carousels[i]);
        TEST_ASSERT_EQUAL_INT_MESSAGE(7, l->n_screens, k_carousels[i]);
        TEST_ASSERT_TRUE_MESSAGE(l->auto_advance, k_carousels[i]);
        TEST_ASSERT_EQUAL_UINT32_MESSAGE(DS_LAYOUT_ADVANCE_MS, l->advance_ms, k_carousels[i]);
        ds_model_release_retired(&s_m);
    }
}

/* The bounds of interval_s this display takes: 1 s to an hour. */
static void test_carousel_interval_bounds(void)
{
    static const int k_seconds[] = {1, 3600};
    for (size_t i = 0; i < sizeof(k_seconds) / sizeof(k_seconds[0]); i++) {
        cJSON *data;
        cJSON *root = load_tree("topic_layout_ok.json", &data);
        cJSON *carousel = cJSON_CreateObject();
        cJSON_AddBoolToObject(carousel, "auto_advance", true);
        cJSON_AddNumberToObject(carousel, "interval_s", k_seconds[i]);
        cJSON_ReplaceItemInObjectCaseSensitive(data, "carousel", carousel);
        ds_model_forget_layout(&s_m);
        TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_tree(root, NULL));
        cJSON_Delete(root);
        const ds_layout_t *l = ds_model_layout(&s_m);
        TEST_ASSERT_NOT_NULL(l);
        TEST_ASSERT_EQUAL_UINT32((uint32_t)k_seconds[i] * 1000u, l->advance_ms);
        ds_model_release_retired(&s_m);
    }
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
        break_topics,        break_outside_grid,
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
    TEST_ASSERT_EQUAL_STRING("Przykład", ds_view_list_header(list));
    TEST_ASSERT_EQUAL_INT(3, list->n_items);
    TEST_ASSERT_EQUAL_STRING("Zaktualizować dokumentację", ds_view_item_title(list, 0));
    TEST_ASSERT_EQUAL_STRING("Dziś", ds_view_item_subtitle(list, 0));
    TEST_ASSERT_EQUAL_STRING("description", ds_view_item_icon(list, 0));
    TEST_ASSERT_EQUAL_STRING("2", ds_view_item_badge(list, 0));
    TEST_ASSERT_TRUE(ds_view_item_has_action(list, 0));
    TEST_ASSERT_EQUAL_STRING("example.open", ds_view_item_action(list, 0));
    TEST_ASSERT_EQUAL_STRING("{\"id\":\"item-1\"}", ds_view_item_params(list, 0));
    TEST_ASSERT_EQUAL_STRING("", ds_view_item_subtitle(list, 1));
    TEST_ASSERT_EQUAL_STRING("", ds_view_item_icon(list, 1));
    TEST_ASSERT_EQUAL_STRING("", ds_view_item_badge(list, 1));
    TEST_ASSERT_TRUE(ds_view_item_has_action(list, 1));
    TEST_ASSERT_FALSE(ds_view_item_has_action(list, 2));
    TEST_ASSERT_EQUAL_STRING("", ds_view_item_action(list, 2));
    TEST_ASSERT_EQUAL_STRING("star", ds_view_item_icon(list, 2));
    TEST_ASSERT_EQUAL_STRING("", ds_view_item_title(list, 3));
    TEST_ASSERT_EQUAL_STRING("", ds_view_item_title(NULL, 0));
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

/* --- per-widget tolerance (I2) --------------------------------------------------- */

static cJSON *widget_of(cJSON *data, int screen, int widget)
{
    cJSON *sc = cJSON_GetArrayItem(cJSON_GetObjectItemCaseSensitive(data, "screens"), screen);
    return cJSON_GetArrayItem(cJSON_GetObjectItemCaseSensitive(sc, "widgets"), widget);
}

static void set_option(cJSON *w, const char *key, const char *value)
{
    cJSON *options = cJSON_GetObjectItemCaseSensitive(w, "options");
    cJSON_DeleteItemFromObjectCaseSensitive(options, key);
    cJSON_AddItemToObject(options, key, cJSON_CreateString(value));
}

static void assert_over_bounds(const ds_layout_widget_t *w, uint8_t col, uint8_t row)
{
    TEST_ASSERT_FALSE(w->available);
    TEST_ASSERT_EQUAL_INT(DS_LAYOUT_REASON_OTHER, w->reason);
    TEST_ASSERT_EQUAL_UINT8(col, w->at[0]);
    TEST_ASSERT_EQUAL_UINT8(row, w->at[1]);
    TEST_ASSERT_EQUAL_INT(0, w->n_topics);
}

/*
 * A widget over the display's bounds stays in the layout as unavailable (reason OTHER,
 * "Nieznany widget"); so do layout topics and bar topics that do not fit: no whole-layout reject.
 */
static void test_widget_over_bounds_unavailable(void)
{
    cJSON *data;
    cJSON *root = load_tree("topic_layout_ok.json", &data);
    char long_name[DS_STR_TOPIC + 8];
    memset(long_name, 'x', sizeof(long_name) - 1);
    long_name[sizeof(long_name) - 1] = '\0';
    /* Start: a type too long for the buffer. */
    cJSON_ReplaceItemInObjectCaseSensitive(widget_of(data, 0, 0), "type",
                                           cJSON_CreateString("a_widget_type_from_the_future"));
    /* Komunikacja: an unknown app, an app too long, five topics. */
    set_option(widget_of(data, 1, 2), "app", "telegram");
    set_option(widget_of(data, 1, 3), "app", "whatsapp_business_edition");
    cJSON *topics = cJSON_GetObjectItemCaseSensitive(widget_of(data, 1, 1), "topics");
    while (cJSON_GetArraySize(topics) <= DS_LAYOUT_WIDGET_TOPICS) {
        cJSON_AddItemToArray(topics, cJSON_CreateString("chat"));
    }
    /* Agenci: an unknown agent; a topic name too long for a slot. */
    set_option(widget_of(data, 3, 0), "agent", "gemini");
    cJSON_AddItemToArray(cJSON_GetObjectItemCaseSensitive(widget_of(data, 3, 1), "topics"),
                         cJSON_CreateString(long_name));
    /* A layout topic and a bar topic too long. */
    cJSON_AddItemToArray(cJSON_GetObjectItemCaseSensitive(data, "topics"), cJSON_CreateString(long_name));
    cJSON_ReplaceItemInObjectCaseSensitive(cJSON_GetArrayItem(cJSON_GetObjectItemCaseSensitive(data, "bar"), 4),
                                           "topic", cJSON_CreateString(long_name));
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_tree(root, NULL));
    cJSON_Delete(root);

    const ds_layout_t *l = ds_model_layout(&s_m);
    TEST_ASSERT_NOT_NULL(l);
    assert_over_bounds(&l->screens[0].widgets[0], 0, 0);
    TEST_ASSERT_EQUAL_STRING("", l->screens[0].widgets[0].type);
    assert_over_bounds(&l->screens[1].widgets[2], 0, 3);
    assert_over_bounds(&l->screens[1].widgets[3], 3, 3);
    assert_over_bounds(&l->screens[1].widgets[1], 3, 0);
    assert_over_bounds(&l->screens[3].widgets[0], 0, 0);
    assert_over_bounds(&l->screens[3].widgets[1], 3, 0);
    /* Their neighbours are untouched. */
    TEST_ASSERT_TRUE(l->screens[0].widgets[1].available);
    TEST_ASSERT_TRUE(l->screens[1].widgets[0].available);
    TEST_ASSERT_EQUAL_INT(DS_LAYOUT_AGENT_CODEX, l->screens[3].widgets[2].agent);
    TEST_ASSERT_EQUAL_INT(2, l->screens[3].widgets[1].size[1]);
    /* The long layout topic is left out, the long bar topic gives an OTHER entry. */
    TEST_ASSERT_EQUAL_INT(17, l->n_topics);
    TEST_ASSERT_EQUAL_INT(DS_LAYOUT_BAR_OTHER, l->bar[4].kind);
    TEST_ASSERT_EQUAL_STRING("", l->bar[4].topic);
    TEST_ASSERT_EQUAL_INT(DS_LAYOUT_BAR_JIRA, l->bar[3].kind);

    /* An unknown type keeps its own reason. */
    root = load_tree("topic_layout_unavailable.json", &data);
    set_option(widget_of(data, 0, 2), "agent", "gemini");
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_tree(root, NULL));
    cJSON_Delete(root);
    TEST_ASSERT_EQUAL_INT(DS_LAYOUT_REASON_UNKNOWN_TYPE, ds_model_layout(&s_m)->screens[0].widgets[2].reason);
}

/* A layout with a status other than ok or stale is skipped; the previous one stays. */
static void test_layout_unavailable_status_ignored(void)
{
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_sample("topic_layout_unavailable.json", NULL));
    const char *json = "{\"v\":1,\"type\":\"topic\",\"name\":\"layout\",\"state\":{\"status\":\"error\","
                       "\"updated_at\":null,\"error\":{\"kind\":\"internal\",\"message\":\"x\"},\"data\":null}}";
    ds_slot_mask_t changed = 1;
    TEST_ASSERT_EQUAL_INT(DS_MSG_IGNORED, apply_text(json, &changed));
    TEST_ASSERT_EQUAL_UINT64(0, changed);
    TEST_ASSERT_EQUAL_INT(1, ds_model_layout(&s_m)->n_screens);
}

/* --- list arena (R4') ---------------------------------------------------------------- */

/* A list topic with n items whose title and subtitle repeat ch (a UTF-8 character) k times. */
static char *big_list(int n, const char *ch, int k)
{
    cJSON *root = cJSON_CreateObject();
    cJSON_AddNumberToObject(root, "v", 1);
    cJSON_AddStringToObject(root, "type", "topic");
    cJSON_AddStringToObject(root, "name", "view.example.list");
    cJSON *state = cJSON_AddObjectToObject(root, "state");
    cJSON_AddStringToObject(state, "status", "ok");
    cJSON *data = cJSON_AddObjectToObject(state, "data");
    cJSON_AddStringToObject(data, "header", "Nagłówek");
    cJSON *items = cJSON_AddArrayToObject(data, "items");
    char text[400] = "";
    for (int i = 0; i < k; i++) {
        strcat(text, ch);
    }
    for (int i = 0; i < n; i++) {
        cJSON *it = cJSON_CreateObject();
        cJSON_AddStringToObject(it, "title", text);
        cJSON_AddStringToObject(it, "subtitle", text);
        cJSON_AddStringToObject(it, "icon", "star");
        cJSON_AddStringToObject(it, "badge", "9");
        cJSON *action = cJSON_AddObjectToObject(it, "action");
        cJSON_AddStringToObject(action, "name", "example.open");
        cJSON_AddObjectToObject(action, "params");
        cJSON_AddItemToArray(items, it);
    }
    cJSON_AddNumberToObject(data, "count", n);
    char *json = cJSON_PrintUnformatted(root);
    cJSON_Delete(root);
    return json;
}

static void test_list_arena(void)
{
    apply_active_session();
    apply_view_layout();

    /* Fits: 20 items of 60 two-byte characters (2 × 121 B each): nothing trimmed. */
    char *json = big_list(20, "\xc5\x82", 60);
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_text(json, NULL));
    cJSON_free(json);
    const ds_view_list_t *list = ds_model_view_list(&s_m, "view.example.list");
    TEST_ASSERT_EQUAL_INT(20, list->n_items);
    TEST_ASSERT_EQUAL_size_t(120, strlen(ds_view_item_title(list, 19)));
    TEST_ASSERT_TRUE(list->used <= DS_VIEW_LIST_ARENA);

    /* Too much: 20 items of 96 four-byte characters (15 KB of text): every text trimmed
     * evenly with "…", the exact fields and the header intact, all inside the arena. */
    json = big_list(20, "\xf0\x9f\x98\x80", 96);
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_text(json, NULL));
    cJSON_free(json);
    list = ds_model_view_list(&s_m, "view.example.list");
    TEST_ASSERT_EQUAL_INT(20, list->n_items);
    TEST_ASSERT_TRUE(list->used <= DS_VIEW_LIST_ARENA);
    TEST_ASSERT_EQUAL_STRING("Nagłówek", ds_view_list_header(list));
    for (int i = 0; i < 20; i++) {
        const char *title = ds_view_item_title(list, i);
        size_t n = strlen(title);
        TEST_ASSERT_TRUE(n > 40);
        TEST_ASSERT_EQUAL_STRING("\xe2\x80\xa6", title + n - 3);
        TEST_ASSERT_EQUAL_STRING(title, ds_view_item_subtitle(list, i));
        TEST_ASSERT_EQUAL_STRING("star", ds_view_item_icon(list, i));
        TEST_ASSERT_EQUAL_STRING("9", ds_view_item_badge(list, i));
        TEST_ASSERT_EQUAL_STRING("example.open", ds_view_item_action(list, i));
        TEST_ASSERT_EQUAL_STRING("{}", ds_view_item_params(list, i));
        /* Valid UTF-8: the cut is at a character boundary (4-byte emoji, then "…"). */
        TEST_ASSERT_EQUAL_INT(0, (int)((n - 3) % 4));
    }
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

    /* The same layout again: nothing changed. */
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_sample("topic_layout_ok.json", &changed));
    TEST_ASSERT_EQUAL_UINT64(0, changed);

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

/* N1: the same layout keeps its block (stable pointers, no layout bit); another one replaces it. */
static void test_same_layout_keeps_block(void)
{
    ds_slot_mask_t changed = 0;
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_sample("topic_layout_ok.json", &changed));
    const ds_layout_t *first = ds_model_layout(&s_m);
    TEST_ASSERT_NOT_NULL(first);
    const ds_layout_screen_t *screen = &first->screens[0];

    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_sample("topic_layout_ok.json", &changed));
    TEST_ASSERT_EQUAL_PTR(first, ds_model_layout(&s_m));
    TEST_ASSERT_EQUAL_UINT64(0, changed & ds_model_mask(&s_m, "layout"));
    TEST_ASSERT_EQUAL_STRING("Start", screen->name);

    /* In a snapshot too (the answer to subscribe): no layout bit, the topics still change. */
    TEST_ASSERT_EQUAL_INT(DS_MSG_SNAPSHOT, apply_sample("snapshot_active.json", &changed));
    TEST_ASSERT_EQUAL_PTR(first, ds_model_layout(&s_m));
    TEST_ASSERT_EQUAL_UINT64(0, changed & ds_model_mask(&s_m, "layout"));
    TEST_ASSERT_TRUE((changed & ds_model_mask(&s_m, "mail")) != 0);

    /* A different layout: a new block and the bit. */
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_sample("topic_layout_unavailable.json", &changed));
    const ds_layout_t *second = ds_model_layout(&s_m);
    TEST_ASSERT_NOT_NULL(second);
    TEST_ASSERT_TRUE(second != first);
    TEST_ASSERT_TRUE((changed & ds_model_mask(&s_m, "layout")) != 0);
    TEST_ASSERT_EQUAL_INT(1, second->n_screens);

    /* The same small layout again: kept, nothing changed. */
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_sample("topic_layout_unavailable.json", &changed));
    TEST_ASSERT_EQUAL_PTR(second, ds_model_layout(&s_m));
    TEST_ASSERT_EQUAL_UINT64(0, changed);
}

/*
 * A replaced or forgotten layout block stays readable (content intact) until
 * ds_model_release_retired: the UI destroys the widgets that point into it in between.
 */
static void test_retired_layout_until_release(void)
{
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_sample("topic_layout_ok.json", NULL));
    const ds_layout_t *first = ds_model_layout(&s_m);
    const ds_layout_widget_t *w = &first->screens[0].widgets[0];
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_sample("topic_layout_unavailable.json", NULL));
    TEST_ASSERT_TRUE(ds_model_layout(&s_m) != first);
    TEST_ASSERT_NOT_NULL(s_m.retired);
    TEST_ASSERT_EQUAL_STRING("meeting_next", w->type);
    TEST_ASSERT_EQUAL_INT(7, first->n_screens);
    ds_model_release_retired(&s_m);
    TEST_ASSERT_NULL(s_m.retired);
    ds_model_release_retired(&s_m); /* nothing retired: no effect */

    /* Forget: the layout is gone from the model, the old block still readable. */
    const ds_layout_t *second = ds_model_layout(&s_m);
    TEST_ASSERT_TRUE(ds_model_forget_layout(&s_m));
    TEST_ASSERT_NULL(ds_model_layout(&s_m));
    TEST_ASSERT_EQUAL_INT(DS_ST_NONE, ds_model_status(&s_m, "layout"));
    TEST_ASSERT_TRUE(ds_tm_is_zero(&s_m, "layout"));
    TEST_ASSERT_EQUAL_INT(1, second->n_screens);
    TEST_ASSERT_EQUAL_STRING("Praca", second->screens[0].name);
    ds_model_release_retired(&s_m);

    /* Two changes without a release: the older retired block goes, the last one stays. */
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_sample("topic_layout_ok.json", NULL));
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_sample("topic_layout_unavailable.json", NULL));
    const ds_layout_t *third = ds_model_layout(&s_m);
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_sample("topic_layout_ok.json", NULL));
    TEST_ASSERT_EQUAL_INT(1, third->n_screens);
    /* deinit (tearDown) frees a block still retired. */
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
    RUN_TEST(test_carousel_invalid_gives_default);
    RUN_TEST(test_carousel_interval_bounds);
    RUN_TEST(test_layout_bounds_reject);
    RUN_TEST(test_widget_over_bounds_unavailable);
    RUN_TEST(test_layout_unavailable_status_ignored);
    RUN_TEST(test_list_arena);
    RUN_TEST(test_view_samples_parse);
    RUN_TEST(test_view_before_slot_ignored);
    RUN_TEST(test_lock_keeps_layout_clears_views);
    RUN_TEST(test_slots_follow_layout);
    RUN_TEST(test_snapshot_layout_first);
    RUN_TEST(test_same_layout_keeps_block);
    RUN_TEST(test_retired_layout_until_release);
    RUN_TEST(test_fixed_slots_never_removed);
    RUN_TEST(test_full_refresh_covers_missing_slots);
    return UNITY_END();
}
