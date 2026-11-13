/*
 * Structural parser fuzz: protocol samples with replaced and removed
 * cJSON nodes, printed back into a frame of exactly n bytes without NUL.
 * Each frame goes once to an active model, once to a locked one.
 * Fixed seed, so the run is repeatable. Looks for ASan/UBSan errors
 * and violations of the invariant "no content outside active" (Review Focus 1 and 2).
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "cJSON.h"
#include "ds_samples.h"
#include "model/ds_proto.h"
#include "ds_test_model.h"
#include "unity.h"

#define ROUNDS_PER_FILE 250
#define MAX_NODES 4096

static ds_model_t s_active;
static ds_model_t s_locked;
static ds_model_t s_m;
static uint32_t s_seed = 777u;

void setUp(void) {}
void tearDown(void) {}

static uint32_t rnd(void)
{
    s_seed = s_seed * 1103515245u + 12345u;
    return s_seed >> 8;
}

/* Document nodes with parents (the root is skipped). */
typedef struct {
    cJSON *node;
    cJSON *parent;
} node_ref_t;

static node_ref_t s_nodes[MAX_NODES];
static int s_n_nodes;

static void collect(cJSON *parent)
{
    for (cJSON *x = parent->child; x != NULL && s_n_nodes < MAX_NODES; x = x->next) {
        s_nodes[s_n_nodes].node = x;
        s_nodes[s_n_nodes].parent = parent;
        s_n_nodes++;
        collect(x);
    }
}

static cJSON *random_value(void)
{
    static const double k_numbers[] = {-1, 0, 1.5, 2147483648.0, -2147483649.0, 1e300, -1e300,
                                       9007199254740993.0, 255, 256, -0.0};
    static const char k_chars[] = "a\xc5\xbc\xff\x80 ";
    static char text[2600];
    switch (rnd() % 10) {
    case 0:
        return cJSON_CreateNull();
    case 1:
        return cJSON_CreateTrue();
    case 2:
        return cJSON_CreateNumber(k_numbers[rnd() % (sizeof(k_numbers) / sizeof(k_numbers[0]))]);
    case 3:
        return cJSON_CreateString("");
    case 4: {
        size_t len = rnd() % 2500;
        for (size_t i = 0; i < len; i++) {
            text[i] = k_chars[rnd() % (sizeof(k_chars) - 1)];
        }
        text[len] = '\0';
        return cJSON_CreateString(text);
    }
    case 5:
        return cJSON_CreateArray();
    case 6:
        return cJSON_CreateObject();
    case 7: {
        cJSON *arr = cJSON_CreateArray();
        int n = (int)(rnd() % 60);
        for (int i = 0; i < n; i++) {
            cJSON_AddItemToArray(arr, rnd() % 2 ? cJSON_CreateObject() : cJSON_CreateNumber(i));
        }
        return arr;
    }
    case 8:
        return cJSON_CreateString("2026-13-40T99:99:99Z");
    default:
        return cJSON_CreateString("active");
    }
}

/* 1-4 mutations: removing an object field or replacing a node with a random value. */
static void mutate(cJSON *doc)
{
    int muts = 1 + (int)(rnd() % 4);
    for (int k = 0; k < muts; k++) {
        s_n_nodes = 0;
        collect(doc);
        if (s_n_nodes == 0) {
            return;
        }
        node_ref_t ref = s_nodes[rnd() % (uint32_t)s_n_nodes];
        if (rnd() % 5 == 0 && cJSON_IsObject(ref.parent)) {
            cJSON_Delete(cJSON_DetachItemViaPointer(ref.parent, ref.node));
        } else {
            cJSON_ReplaceItemViaPointer(ref.parent, ref.node, random_value());
        }
    }
}

static bool nul_terminated(const char *s, size_t cap)
{
    return memchr(s, '\0', cap) != NULL;
}

static void check_invariants(const char *what)
{
    /* Texts always NUL-terminated. */
    TEST_ASSERT_TRUE_MESSAGE(nul_terminated(DS_TM_SESSION(&s_m)->state, sizeof(DS_TM_SESSION(&s_m)->state)), what);
    TEST_ASSERT_TRUE_MESSAGE(nul_terminated(DS_TM_CLOCK(&s_m)->time, sizeof(DS_TM_CLOCK(&s_m)->time)), what);
    for (int i = 0; i < DS_MAX_ITEMS; i++) {
        TEST_ASSERT_TRUE_MESSAGE(nul_terminated(DS_TM_MAIL(&s_m)->messages[i].subject, DS_STR_TEXT), what);
        TEST_ASSERT_TRUE_MESSAGE(nul_terminated(DS_TM_JIRA(&s_m)->issues[i].key, DS_STR_ID), what);
    }
    TEST_ASSERT_TRUE_MESSAGE(DS_TM_MAIL(&s_m)->n_messages <= DS_MAX_ITEMS, what);
    TEST_ASSERT_TRUE_MESSAGE(DS_TM_WEATHER(&s_m)->n_hours <= DS_MAX_HOURS, what);
    TEST_ASSERT_TRUE_MESSAGE(DS_TM_MACROS(&s_m)->n_macros <= DS_MAX_MACROS, what);
    TEST_ASSERT_TRUE_MESSAGE(DS_TM_MACROS(&s_m)->n_favorites <= DS_MAX_FAVORITES, what);
    for (int i = 0; i < DS_MAX_MACROS; i++) {
        TEST_ASSERT_TRUE_MESSAGE(nul_terminated(DS_TM_MACROS(&s_m)->macros[i].icon, DS_STR_MACRO_LOOK), what);
        TEST_ASSERT_TRUE_MESSAGE(nul_terminated(DS_TM_MACROS(&s_m)->macros[i].color, DS_STR_MACRO_LOOK), what);
    }
    for (int i = 0; i < DS_MAX_FAVORITES; i++) {
        TEST_ASSERT_TRUE_MESSAGE(nul_terminated(DS_TM_MACROS(&s_m)->favorites[i], DS_STR_MACRO_ID), what);
    }
    TEST_ASSERT_TRUE_MESSAGE(DS_TM_MAIL(&s_m)->n_accounts <= DS_MAX_ACCOUNTS, what);
    TEST_ASSERT_TRUE_MESSAGE(DS_TM_DISCORD(&s_m)->n_conversations <= DS_MAX_ITEMS, what);
    TEST_ASSERT_TRUE_MESSAGE(DS_TM_CLAUDE_SESSIONS(&s_m)->n_sessions <= DS_MAX_ITEMS, what);
    TEST_ASSERT_TRUE_MESSAGE(DS_TM_CODEX_SESSIONS(&s_m)->n_sessions <= DS_MAX_ITEMS, what);
    const ds_agent_sessions_t *agents[] = {&(*DS_TM_CLAUDE_SESSIONS(&s_m)), &(*DS_TM_CODEX_SESSIONS(&s_m))};
    for (size_t a = 0; a < sizeof(agents) / sizeof(agents[0]); a++) {
        for (int i = 0; i < DS_MAX_ITEMS; i++) {
            const ds_agent_session_t *x = &agents[a]->sessions[i];
            TEST_ASSERT_TRUE_MESSAGE(nul_terminated(x->id, DS_STR_ID), what);
            TEST_ASSERT_TRUE_MESSAGE(nul_terminated(x->project, DS_STR_NAME), what);
            TEST_ASSERT_TRUE_MESSAGE(nul_terminated(x->cwd, DS_STR_TEXT), what);
            TEST_ASSERT_TRUE_MESSAGE(nul_terminated(x->state, DS_STR_SHORT), what);
        }
    }
    for (int i = 0; i < DS_MAX_ITEMS; i++) {
        const ds_discord_conversation_t *c = &DS_TM_DISCORD(&s_m)->conversations[i];
        TEST_ASSERT_TRUE_MESSAGE(nul_terminated(c->name, DS_STR_NAME), what);
        TEST_ASSERT_TRUE_MESSAGE(nul_terminated(c->last.text, DS_STR_TEXT), what);
    }

    if (ds_model_active(&s_m)) {
        return;
    }
    /* Outside active: topics with content are only redacted or empty, without data and messages. */
    for (int t = 0; t < DS_T__COUNT; t++) {
        if ((ds_model_content_mask(&s_m) & DS_TM_BIT(&s_m, t)) == 0 || t == DS_T_HEALTH) {
            continue;
        }
        TEST_ASSERT_TRUE_MESSAGE(ds_tm_meta(&s_m, ds_topic_name((ds_topic_t)t))->status == DS_ST_NONE || ds_tm_meta(&s_m, ds_topic_name((ds_topic_t)t))->status == DS_ST_REDACTED,
                                 what);
        TEST_ASSERT_EQUAL_STRING_MESSAGE("", ds_tm_meta(&s_m, ds_topic_name((ds_topic_t)t))->error, what);
    }
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "jira"), what);
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "bitbucket"), what);
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "calendar"), what);
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "chat"), what);
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "tasks"), what);
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "claude_sessions"), what);
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "claude_usage"), what);
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "messengers"), what);
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "mail"), what);
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "media"), what);
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "mic"), what);
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "macros"), what);
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "discord"), what);
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "codex_sessions"), what);
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "codex_usage"), what);
}

/* Frame to the base starting model; action result outside active without result_json. */
static void apply_frame(const ds_model_t *base, const char *frame, size_t len, const char *what)
{
    ds_slot_mask_t changed;
    ds_event_t ev;
    ds_action_result_t res;
    ds_model_deinit(&s_m);
    TEST_ASSERT_TRUE_MESSAGE(ds_model_copy(&s_m, base), what);
    ds_msg_kind_t kind = ds_proto_apply(&s_m, frame, len, &changed, &ev, &res);
    if (kind == DS_MSG_ACTION_RESULT) {
        if (!ds_model_active(&s_m)) {
            TEST_ASSERT_NULL_MESSAGE(res.result_json, what);
            TEST_ASSERT_EQUAL_STRING_MESSAGE("", res.error_message, what);
        }
        free(res.result_json);
    }
    if (kind == DS_MSG_IGNORED) {
        TEST_ASSERT_EQUAL_HEX64_MESSAGE(0, changed, what);
    }
    check_invariants(what);
}

static void load_base(ds_model_t *m, const char *name)
{
    char *json = ds_samples_load(name);
    TEST_ASSERT_NOT_NULL_MESSAGE(json, name);
    ds_model_deinit(m);
    ds_tm_model_init_all(m);
    TEST_ASSERT_EQUAL_INT(DS_MSG_SNAPSHOT, ds_proto_apply(m, json, strlen(json), NULL, NULL, NULL));
    free(json);
}

static void test_structural_fuzz(void)
{
    static const char *k_files[] = {
        "snapshot_active.json",       "snapshot_locked.json",        "topic_mail_ok.json",
        "topic_health_ok.json",       "topic_weather_ok.json",       "topic_macros_ok.json",
        "topic_calendar_ok.json",     "topic_chat_ok.json",          "topic_jira_ok.json",
        "topic_bitbucket_ok.json",    "topic_tasks_ok.json",         "topic_claude_usage_ok.json",
        "topic_claude_sessions_ok.json", "topic_messengers_ok.json", "topic_media_ok.json",
        "topic_mic_ok.json",          "topic_session_ok.json",       "topic_system_ok.json",
        "topic_discord_ok.json",      "topic_discord_redacted.json", "event_new_item.json",
        "event_session_changed.json", "event_meeting_soon.json",     "event_macro_finished.json",
        "action_result_ok.json",      "action_result_standup.json",  "topic_codex_sessions_ok.json",
        "topic_codex_usage_ok.json",  "event_codex_finished.json",   "event_codex_needs_input.json",
        "topic_codex_usage_weekly_only.json",
    };
    load_base(&s_active, "snapshot_active.json");
    TEST_ASSERT_TRUE(ds_model_active(&s_active));
    load_base(&s_locked, "snapshot_locked.json");
    TEST_ASSERT_FALSE(ds_model_active(&s_locked));

    for (size_t f = 0; f < sizeof(k_files) / sizeof(k_files[0]); f++) {
        char *src = ds_samples_load(k_files[f]);
        TEST_ASSERT_NOT_NULL_MESSAGE(src, k_files[f]);
        cJSON *orig = cJSON_Parse(src);
        free(src);
        TEST_ASSERT_NOT_NULL_MESSAGE(orig, k_files[f]);
        /* Without the layout: a mutated one would take slots away from the invariants
         * below (the layout has its own fuzz, test_layout_view_fuzz). */
        cJSON_DeleteItemFromObjectCaseSensitive(cJSON_GetObjectItemCaseSensitive(orig, "topics"),
                                                "layout");

        for (int r = 0; r < ROUNDS_PER_FILE; r++) {
            char what[128];
            snprintf(what, sizeof(what), "%s, round %d", k_files[f], r);
            cJSON *doc = cJSON_Duplicate(orig, 1);
            TEST_ASSERT_NOT_NULL(doc);
            mutate(doc);
            char *printed = cJSON_PrintUnformatted(doc);
            cJSON_Delete(doc);
            TEST_ASSERT_NOT_NULL(printed);

            /* Frame without NUL, exactly n bytes (like from a WebSocket). */
            size_t n = strlen(printed);
            char *frame = malloc(n == 0 ? 1 : n);
            TEST_ASSERT_NOT_NULL(frame);
            memcpy(frame, printed, n);
            free(printed);

            apply_frame(&s_active, frame, n, what);
            apply_frame(&s_locked, frame, n, what);
            free(frame);
        }
        cJSON_Delete(orig);
    }
}

/* --- layout and views ------------------------------------------------------------ */

static const char *const k_view_topics[] = {"view.weather.value", "view.example.list",
                                            "view.example.counter"};

/* Bounds and NUL terminators of the layout and the views; outside active no view data. */
static void check_layout_views(const char *what)
{
    const ds_layout_t *l = ds_model_layout(&s_m);
    if (l != NULL) {
        TEST_ASSERT_TRUE_MESSAGE(l->n_screens >= 0 && l->n_screens <= DS_LAYOUT_MAX_SCREENS, what);
        TEST_ASSERT_TRUE_MESSAGE(l->n_bar >= 0 && l->n_bar <= DS_LAYOUT_MAX_BAR, what);
        TEST_ASSERT_TRUE_MESSAGE(l->n_topics >= 0 && l->n_topics <= DS_LAYOUT_MAX_TOPICS, what);
        TEST_ASSERT_TRUE_MESSAGE(l->macros_screen >= -1 && l->macros_screen < l->n_screens, what);
        for (int s = 0; s < l->n_screens; s++) {
            const ds_layout_screen_t *sc = &l->screens[s];
            TEST_ASSERT_TRUE_MESSAGE(nul_terminated(sc->name, sizeof(sc->name)), what);
            TEST_ASSERT_TRUE_MESSAGE(sc->n_widgets >= 0 && sc->n_widgets <= DS_LAYOUT_MAX_WIDGETS, what);
            for (int w = 0; w < sc->n_widgets; w++) {
                const ds_layout_widget_t *x = &sc->widgets[w];
                TEST_ASSERT_TRUE_MESSAGE(x->at[0] + x->size[0] <= l->cols, what);
                TEST_ASSERT_TRUE_MESSAGE(x->at[1] + x->size[1] <= l->rows, what);
                TEST_ASSERT_TRUE_MESSAGE(x->n_topics <= DS_LAYOUT_WIDGET_TOPICS, what);
                for (int t = 0; t < x->n_topics; t++) {
                    TEST_ASSERT_TRUE_MESSAGE(x->topics[t] == DS_LAYOUT_NO_TOPIC || x->topics[t] < l->n_topics,
                                             what);
                }
            }
        }
        for (int b = 0; b < l->n_bar; b++) {
            TEST_ASSERT_TRUE_MESSAGE(l->bar[b].screen >= -1 && l->bar[b].screen < l->n_screens, what);
        }
    }
    const ds_view_list_t *list = ds_model_view_list(&s_m, "view.example.list");
    if (list != NULL) {
        TEST_ASSERT_TRUE_MESSAGE(list->n_items >= 0 && list->n_items <= DS_VIEW_MAX_ITEMS, what);
        /* used 0: never parsed (no state, redacted), then without items. */
        TEST_ASSERT_TRUE_MESSAGE(list->used <= DS_VIEW_LIST_ARENA, what);
        TEST_ASSERT_TRUE_MESSAGE(list->used > 0 || list->n_items == 0, what);
        TEST_ASSERT_TRUE_MESSAGE(list->used == 0 || list->arena[list->used - 1] == '\0', what);
        for (int i = 0; i < list->n_items; i++) {
            const ds_view_item_t *x = &list->items[i];
            const uint16_t offs[] = {x->title, x->subtitle, x->icon, x->badge, x->action, x->params};
            for (size_t k = 0; k < sizeof(offs) / sizeof(offs[0]); k++) {
                TEST_ASSERT_TRUE_MESSAGE(offs[k] < list->used, what);
            }
        }
    }
    if (!ds_model_active(&s_m)) {
        for (size_t v = 0; v < sizeof(k_view_topics) / sizeof(k_view_topics[0]); v++) {
            if (ds_model_slot(&s_m, k_view_topics[v]) >= 0) {
                TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, k_view_topics[v]), what);
            }
        }
    }
}

static void apply_layout_frame(const ds_model_t *base, const char *frame, size_t len,
                               const char *what)
{
    ds_slot_mask_t changed;
    ds_model_deinit(&s_m);
    TEST_ASSERT_TRUE_MESSAGE(ds_model_copy(&s_m, base), what);
    if (ds_proto_apply(&s_m, frame, len, &changed, NULL, NULL) == DS_MSG_IGNORED) {
        TEST_ASSERT_EQUAL_HEX64_MESSAGE(0, changed, what);
    }
    check_layout_views(what);
}

static void test_layout_view_fuzz(void)
{
    static const char *k_files[] = {
        "topic_layout_ok.json",      "topic_layout_unavailable.json",
        "topic_view_list_ok.json",   "topic_view.weather.value_ok.json",
        "topic_view_counter_ok.json", "topic_view_list_locked.json",
    };
    load_base(&s_active, "snapshot_active.json");
    load_base(&s_locked, "snapshot_locked.json");
    for (size_t v = 0; v < sizeof(k_view_topics) / sizeof(k_view_topics[0]); v++) {
        TEST_ASSERT_TRUE(ds_model_add_slot(&s_active, k_view_topics[v]));
        TEST_ASSERT_TRUE(ds_model_add_slot(&s_locked, k_view_topics[v]));
    }
    for (size_t f = 0; f < sizeof(k_files) / sizeof(k_files[0]); f++) {
        char *src = ds_samples_load(k_files[f]);
        TEST_ASSERT_NOT_NULL_MESSAGE(src, k_files[f]);
        cJSON *orig = cJSON_Parse(src);
        free(src);
        TEST_ASSERT_NOT_NULL_MESSAGE(orig, k_files[f]);
        for (int r = 0; r < ROUNDS_PER_FILE; r++) {
            char what[128];
            snprintf(what, sizeof(what), "%s, round %d", k_files[f], r);
            cJSON *doc = cJSON_Duplicate(orig, 1);
            TEST_ASSERT_NOT_NULL(doc);
            mutate(doc);
            char *printed = cJSON_PrintUnformatted(doc);
            cJSON_Delete(doc);
            TEST_ASSERT_NOT_NULL(printed);
            size_t n = strlen(printed);
            char *frame = malloc(n == 0 ? 1 : n);
            TEST_ASSERT_NOT_NULL(frame);
            memcpy(frame, printed, n);
            free(printed);
            apply_layout_frame(&s_active, frame, n, what);
            apply_layout_frame(&s_locked, frame, n, what);
            free(frame);
        }
        cJSON_Delete(orig);
    }
    ds_model_deinit(&s_m);
    ds_model_deinit(&s_active);
    ds_model_deinit(&s_locked);
}

int main(void)
{
    UNITY_BEGIN();
    RUN_TEST(test_structural_fuzz);
    RUN_TEST(test_layout_view_fuzz);
    return UNITY_END();
}
