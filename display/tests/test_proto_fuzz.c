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
#include "unity.h"

#define ROUNDS_PER_FILE 250
#define MAX_NODES 4096

static ds_model_t s_active;
static ds_model_t s_locked;
static ds_model_t s_m;
static ds_model_t s_zero;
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
    TEST_ASSERT_TRUE_MESSAGE(nul_terminated(s_m.session.state, sizeof(s_m.session.state)), what);
    TEST_ASSERT_TRUE_MESSAGE(nul_terminated(s_m.clock.time, sizeof(s_m.clock.time)), what);
    for (int i = 0; i < DS_MAX_ITEMS; i++) {
        TEST_ASSERT_TRUE_MESSAGE(nul_terminated(s_m.mail.messages[i].subject, DS_STR_TEXT), what);
        TEST_ASSERT_TRUE_MESSAGE(nul_terminated(s_m.jira.issues[i].key, DS_STR_ID), what);
    }
    TEST_ASSERT_TRUE_MESSAGE(s_m.mail.n_messages <= DS_MAX_ITEMS, what);
    TEST_ASSERT_TRUE_MESSAGE(s_m.weather.n_hours <= DS_MAX_HOURS, what);
    TEST_ASSERT_TRUE_MESSAGE(s_m.macros.n_macros <= DS_MAX_MACROS, what);
    TEST_ASSERT_TRUE_MESSAGE(s_m.macros.n_favorites <= DS_MAX_FAVORITES, what);
    for (int i = 0; i < DS_MAX_MACROS; i++) {
        TEST_ASSERT_TRUE_MESSAGE(nul_terminated(s_m.macros.macros[i].icon, DS_STR_MACRO_LOOK), what);
        TEST_ASSERT_TRUE_MESSAGE(nul_terminated(s_m.macros.macros[i].color, DS_STR_MACRO_LOOK), what);
    }
    for (int i = 0; i < DS_MAX_FAVORITES; i++) {
        TEST_ASSERT_TRUE_MESSAGE(nul_terminated(s_m.macros.favorites[i], DS_STR_MACRO_ID), what);
    }
    TEST_ASSERT_TRUE_MESSAGE(s_m.mail.n_accounts <= DS_MAX_ACCOUNTS, what);
    TEST_ASSERT_TRUE_MESSAGE(s_m.discord.n_conversations <= DS_MAX_ITEMS, what);
    TEST_ASSERT_TRUE_MESSAGE(s_m.claude_sessions.n_sessions <= DS_MAX_ITEMS, what);
    TEST_ASSERT_TRUE_MESSAGE(s_m.codex_sessions.n_sessions <= DS_MAX_ITEMS, what);
    const ds_agent_sessions_t *agents[] = {&s_m.claude_sessions, &s_m.codex_sessions};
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
        const ds_discord_conversation_t *c = &s_m.discord.conversations[i];
        TEST_ASSERT_TRUE_MESSAGE(nul_terminated(c->name, DS_STR_NAME), what);
        TEST_ASSERT_TRUE_MESSAGE(nul_terminated(c->last.text, DS_STR_TEXT), what);
    }

    if (ds_model_active(&s_m)) {
        return;
    }
    /* Outside active: topics with content are only redacted or empty, without data and messages. */
    for (int t = 0; t < DS_T__COUNT; t++) {
        if ((DS_CONTENT_MASK & DS_TOPIC_BIT(t)) == 0 || t == DS_T_HEALTH) {
            continue;
        }
        TEST_ASSERT_TRUE_MESSAGE(s_m.meta[t].status == DS_ST_NONE || s_m.meta[t].status == DS_ST_REDACTED,
                                 what);
        TEST_ASSERT_EQUAL_STRING_MESSAGE("", s_m.meta[t].error, what);
    }
    TEST_ASSERT_EQUAL_MEMORY_MESSAGE(&s_zero.jira, &s_m.jira, sizeof(s_m.jira), what);
    TEST_ASSERT_EQUAL_MEMORY_MESSAGE(&s_zero.bitbucket, &s_m.bitbucket, sizeof(s_m.bitbucket), what);
    TEST_ASSERT_EQUAL_MEMORY_MESSAGE(&s_zero.calendar, &s_m.calendar, sizeof(s_m.calendar), what);
    TEST_ASSERT_EQUAL_MEMORY_MESSAGE(&s_zero.chat, &s_m.chat, sizeof(s_m.chat), what);
    TEST_ASSERT_EQUAL_MEMORY_MESSAGE(&s_zero.tasks, &s_m.tasks, sizeof(s_m.tasks), what);
    TEST_ASSERT_EQUAL_MEMORY_MESSAGE(&s_zero.claude_sessions, &s_m.claude_sessions,
                                     sizeof(s_m.claude_sessions), what);
    TEST_ASSERT_EQUAL_MEMORY_MESSAGE(&s_zero.claude_usage, &s_m.claude_usage, sizeof(s_m.claude_usage),
                                     what);
    TEST_ASSERT_EQUAL_MEMORY_MESSAGE(&s_zero.messengers, &s_m.messengers, sizeof(s_m.messengers), what);
    TEST_ASSERT_EQUAL_MEMORY_MESSAGE(&s_zero.mail, &s_m.mail, sizeof(s_m.mail), what);
    TEST_ASSERT_EQUAL_MEMORY_MESSAGE(&s_zero.media, &s_m.media, sizeof(s_m.media), what);
    TEST_ASSERT_EQUAL_MEMORY_MESSAGE(&s_zero.mic, &s_m.mic, sizeof(s_m.mic), what);
    TEST_ASSERT_EQUAL_MEMORY_MESSAGE(&s_zero.macros, &s_m.macros, sizeof(s_m.macros), what);
    TEST_ASSERT_EQUAL_MEMORY_MESSAGE(&s_zero.discord, &s_m.discord, sizeof(s_m.discord), what);
    TEST_ASSERT_EQUAL_MEMORY_MESSAGE(&s_zero.codex_sessions, &s_m.codex_sessions,
                                     sizeof(s_m.codex_sessions), what);
    TEST_ASSERT_EQUAL_MEMORY_MESSAGE(&s_zero.codex_usage, &s_m.codex_usage, sizeof(s_m.codex_usage),
                                     what);
}

/* Frame to the base starting model; action result outside active without result_json. */
static void apply_frame(const ds_model_t *base, const char *frame, size_t len, const char *what)
{
    uint32_t changed;
    ds_event_t ev;
    ds_action_result_t res;
    memcpy(&s_m, base, sizeof(s_m));
    ds_msg_kind_t kind = ds_proto_apply(&s_m, frame, len, &changed, &ev, &res);
    if (kind == DS_MSG_ACTION_RESULT) {
        if (!ds_model_active(&s_m)) {
            TEST_ASSERT_NULL_MESSAGE(res.result_json, what);
            TEST_ASSERT_EQUAL_STRING_MESSAGE("", res.error_message, what);
        }
        free(res.result_json);
    }
    if (kind == DS_MSG_IGNORED) {
        TEST_ASSERT_EQUAL_HEX32_MESSAGE(0, changed, what);
    }
    check_invariants(what);
}

static void load_base(ds_model_t *m, const char *name)
{
    char *json = ds_samples_load(name);
    TEST_ASSERT_NOT_NULL_MESSAGE(json, name);
    ds_model_init(m);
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

int main(void)
{
    UNITY_BEGIN();
    RUN_TEST(test_structural_fuzz);
    return UNITY_END();
}
