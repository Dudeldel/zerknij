/* ds_model: initial state, session activity, content clearing and counters. */
#include <stdlib.h>
#include <string.h>

#include "ds_samples.h"
#include "model/ds_model.h"
#include "model/ds_proto.h"
#include "ds_test_model.h"
#include "unity.h"

static ds_model_t s_m;

void setUp(void)
{
    memset(&s_m, 0x5a, sizeof(s_m));
    ds_tm_model_init_all(&s_m);
}

void tearDown(void)
{
    ds_model_deinit(&s_m);
}

static void set_session(ds_status_t st, const char *state)
{
    ds_tm_meta(&s_m, "session")->status = st;
    strcpy(DS_TM_SESSION(&s_m)->state, state);
}

static void test_init_is_empty(void)
{
    for (int t = 0; t < DS_T__COUNT; t++) {
        TEST_ASSERT_EQUAL_INT(DS_ST_NONE, ds_tm_meta(&s_m, ds_topic_name((ds_topic_t)t))->status);
        TEST_ASSERT_EQUAL_STRING("", ds_tm_meta(&s_m, ds_topic_name((ds_topic_t)t))->error);
        TEST_ASSERT_EQUAL_INT32(-1, ds_tm_meta(&s_m, ds_topic_name((ds_topic_t)t))->redacted_count);
        TEST_ASSERT_EQUAL_INT32(-1, (*ds_tm_count(&s_m, ds_topic_name((ds_topic_t)t))));
        TEST_ASSERT_EQUAL_INT32(-1, ds_model_count(&s_m, ds_topic_name((ds_topic_t)t)));
    }
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "mail"), "mail");
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "health"), "health");
    TEST_ASSERT_FALSE(s_m.connected);
    TEST_ASSERT_FALSE(ds_model_active(&s_m));
}

static void test_active_needs_ok_and_active_state(void)
{
    set_session(DS_ST_OK, "active");
    TEST_ASSERT_TRUE(ds_model_active(&s_m));
    set_session(DS_ST_OK, "locked");
    TEST_ASSERT_FALSE(ds_model_active(&s_m));
    set_session(DS_ST_OK, "unknown");
    TEST_ASSERT_FALSE(ds_model_active(&s_m));
    set_session(DS_ST_STALE, "active");
    TEST_ASSERT_FALSE(ds_model_active(&s_m));
    set_session(DS_ST_ERROR, "active");
    TEST_ASSERT_FALSE(ds_model_active(&s_m));
    set_session(DS_ST_OK, "activeX");
    TEST_ASSERT_FALSE(ds_model_active(&s_m));
}

static void test_clear_content_keeps_clock_session_weather(void)
{
    set_session(DS_ST_OK, "active");
    ds_tm_meta(&s_m, "clock")->status = DS_ST_OK;
    strcpy(DS_TM_CLOCK(&s_m)->time, "09:41");
    ds_tm_meta(&s_m, "weather")->status = DS_ST_STALE;
    strcpy(ds_tm_meta(&s_m, "weather")->error, "Open-Meteo: HTTP 500");
    DS_TM_WEATHER(&s_m)->temp_c = 13.4;
    ds_tm_meta(&s_m, "mail")->status = DS_ST_OK;
    strcpy(ds_tm_meta(&s_m, "mail")->error, "x");
    (*ds_tm_count(&s_m, "mail")) = 27;
    DS_TM_MAIL(&s_m)->unread_total = 27;
    strcpy(DS_TM_MAIL(&s_m)->messages[0].subject, "Faktura");
    DS_TM_MAIL(&s_m)->n_messages = 1;
    ds_tm_meta(&s_m, "jira")->status = DS_ST_REDACTED;
    ds_tm_meta(&s_m, "jira")->redacted_count = 9;
    ds_tm_meta(&s_m, "health")->status = DS_ST_OK;
    strcpy(DS_TM_HEALTH(&s_m)->daemon.version, "0.1.0");
    s_m.connected = true;

    ds_model_clear_content(&s_m);

    TEST_ASSERT_TRUE(ds_model_active(&s_m));
    TEST_ASSERT_EQUAL_INT(DS_ST_OK, ds_tm_meta(&s_m, "clock")->status);
    TEST_ASSERT_EQUAL_STRING("09:41", DS_TM_CLOCK(&s_m)->time);
    TEST_ASSERT_EQUAL_INT(DS_ST_STALE, ds_tm_meta(&s_m, "weather")->status);
    TEST_ASSERT_EQUAL_STRING("Open-Meteo: HTTP 500", ds_tm_meta(&s_m, "weather")->error);
    TEST_ASSERT_TRUE(DS_TM_WEATHER(&s_m)->temp_c == 13.4);
    TEST_ASSERT_TRUE(s_m.connected);

    for (int t = 0; t < DS_T__COUNT; t++) {
        if (t == DS_T_CLOCK || t == DS_T_SESSION || t == DS_T_WEATHER) {
            continue;
        }
        TEST_ASSERT_EQUAL_INT(DS_ST_NONE, ds_tm_meta(&s_m, ds_topic_name((ds_topic_t)t))->status);
        TEST_ASSERT_EQUAL_STRING("", ds_tm_meta(&s_m, ds_topic_name((ds_topic_t)t))->error);
        TEST_ASSERT_EQUAL_INT32(-1, ds_tm_meta(&s_m, ds_topic_name((ds_topic_t)t))->redacted_count);
        TEST_ASSERT_EQUAL_INT32(-1, ds_model_count(&s_m, ds_topic_name((ds_topic_t)t)));
    }
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "mail"), "mail");
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "health"), "health");
}

static void test_system_topic(void)
{
    TEST_ASSERT_EQUAL_STRING("system", ds_topic_name(DS_T_SYSTEM));
    ds_topic_t t = DS_T_MAIL;
    TEST_ASSERT_TRUE(ds_topic_from_name("system", &t));
    TEST_ASSERT_EQUAL_INT(DS_T_SYSTEM, t);
    TEST_ASSERT_EQUAL_INT(DS_T_HEALTH + 1, DS_T_SYSTEM);

    /* Content topic: cleared together with the others, the counter is always -1. */
    TEST_ASSERT_EQUAL_INT32(-1, (*ds_tm_count(&s_m, "system")));
    set_session(DS_ST_OK, "active");
    ds_tm_meta(&s_m, "system")->status = DS_ST_OK;
    DS_TM_SYSTEM(&s_m)->cpu_pct = 23;
    DS_TM_SYSTEM(&s_m)->cpu_history.n = 2;
    DS_TM_SYSTEM(&s_m)->cpu_history.v[1] = 23;
    DS_TM_SYSTEM(&s_m)->temp_present = true;
    DS_TM_SYSTEM(&s_m)->disk_present = true;
    strcpy(DS_TM_SYSTEM(&s_m)->disk_path, "/");
    strcpy(DS_TM_SYSTEM(&s_m)->top_cpu[0].name, "chrome");
    DS_TM_SYSTEM(&s_m)->n_top_cpu = 1;
    TEST_ASSERT_EQUAL_INT32(-1, ds_model_count(&s_m, "system"));

    ds_model_clear_content(&s_m);
    TEST_ASSERT_EQUAL_INT(DS_ST_NONE, ds_tm_meta(&s_m, "system")->status);
    TEST_ASSERT_EQUAL_INT32(-1, ds_tm_meta(&s_m, "system")->redacted_count);
    TEST_ASSERT_EQUAL_INT32(-1, (*ds_tm_count(&s_m, "system")));
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "system"), "system");

    /* Resetting a single topic does not touch its neighbors. */
    DS_TM_MIC(&s_m)->muted = true;
    DS_TM_SYSTEM(&s_m)->cpu_pct = 5;
    ds_model_reset_topic(&s_m, "system");
    TEST_ASSERT_TRUE(DS_TM_MIC(&s_m)->muted);
    TEST_ASSERT_EQUAL_INT32(0, DS_TM_SYSTEM(&s_m)->cpu_pct);
}

/* Daemon samples: the system topic is redacted on lock, and health knows it. */
static void test_system_in_samples(void)
{
    char *json = ds_samples_load("snapshot_locked.json");
    TEST_ASSERT_NOT_NULL(json);
    TEST_ASSERT_EQUAL_INT(DS_MSG_SNAPSHOT, ds_proto_apply(&s_m, json, strlen(json), NULL, NULL, NULL));
    free(json);
    TEST_ASSERT_FALSE(ds_model_active(&s_m));
    TEST_ASSERT_EQUAL_INT(DS_ST_REDACTED, ds_tm_meta(&s_m, "system")->status);
    TEST_ASSERT_EQUAL_INT32(-1, ds_tm_meta(&s_m, "system")->redacted_count);
    TEST_ASSERT_EQUAL_INT32(-1, ds_model_count(&s_m, "system"));
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "system"), "system");

    json = ds_samples_load("topic_health_ok.json");
    TEST_ASSERT_NOT_NULL(json);
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, ds_proto_apply(&s_m, json, strlen(json), NULL, NULL, NULL));
    free(json);
    TEST_ASSERT_TRUE(DS_TM_HEALTH(&s_m)->sources[DS_T_SYSTEM].present);
    TEST_ASSERT_EQUAL_INT(DS_ST_OK, DS_TM_HEALTH(&s_m)->sources[DS_T_SYSTEM].status);
}

static void test_discord_topic(void)
{
    TEST_ASSERT_EQUAL_STRING("discord", ds_topic_name(DS_T_DISCORD));
    ds_topic_t t = DS_T_MAIL;
    TEST_ASSERT_TRUE(ds_topic_from_name("discord", &t));
    TEST_ASSERT_EQUAL_INT(DS_T_DISCORD, t);
    TEST_ASSERT_EQUAL_INT(DS_T_SYSTEM + 1, DS_T_DISCORD);
    TEST_ASSERT_EQUAL_INT(DS_T_DISCORD + 1, DS_T_CODEX_SESSIONS);
    TEST_ASSERT_TRUE((ds_model_content_mask(&s_m) & DS_TM_BIT(&s_m, DS_T_DISCORD)) != 0);

    /* Content topic: cleared together with the others. */
    set_session(DS_ST_OK, "active");
    ds_tm_meta(&s_m, "discord")->status = DS_ST_OK;
    (*ds_tm_count(&s_m, "discord")) = 5;
    DS_TM_DISCORD(&s_m)->running = true;
    DS_TM_DISCORD(&s_m)->unread = 5;
    strcpy(DS_TM_DISCORD(&s_m)->conversations[0].name, "Rozmowa");
    strcpy(DS_TM_DISCORD(&s_m)->conversations[0].last.text, "tekst");
    DS_TM_DISCORD(&s_m)->conversations[0].last.present = true;
    DS_TM_DISCORD(&s_m)->n_conversations = 1;
    TEST_ASSERT_EQUAL_INT32(5, ds_model_count(&s_m, "discord"));

    ds_model_clear_content(&s_m);
    TEST_ASSERT_EQUAL_INT(DS_ST_NONE, ds_tm_meta(&s_m, "discord")->status);
    TEST_ASSERT_EQUAL_INT32(-1, ds_tm_meta(&s_m, "discord")->redacted_count);
    TEST_ASSERT_EQUAL_INT32(-1, (*ds_tm_count(&s_m, "discord")));
    TEST_ASSERT_EQUAL_INT32(-1, ds_model_count(&s_m, "discord"));
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "discord"), "discord");
}

/* Daemon samples: discord redacted with a counter on lock, and health knows it. */
static void test_discord_in_samples(void)
{
    char *json = ds_samples_load("snapshot_locked.json");
    TEST_ASSERT_NOT_NULL(json);
    TEST_ASSERT_EQUAL_INT(DS_MSG_SNAPSHOT, ds_proto_apply(&s_m, json, strlen(json), NULL, NULL, NULL));
    free(json);
    TEST_ASSERT_FALSE(ds_model_active(&s_m));
    TEST_ASSERT_EQUAL_INT(DS_ST_REDACTED, ds_tm_meta(&s_m, "discord")->status);
    TEST_ASSERT_EQUAL_INT32(5, ds_tm_meta(&s_m, "discord")->redacted_count);
    TEST_ASSERT_EQUAL_INT32(5, ds_model_count(&s_m, "discord"));
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "discord"), "discord");

    json = ds_samples_load("topic_health_ok.json");
    TEST_ASSERT_NOT_NULL(json);
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, ds_proto_apply(&s_m, json, strlen(json), NULL, NULL, NULL));
    free(json);
    TEST_ASSERT_TRUE(DS_TM_HEALTH(&s_m)->sources[DS_T_DISCORD].present);
    TEST_ASSERT_EQUAL_INT(DS_ST_OK, DS_TM_HEALTH(&s_m)->sources[DS_T_DISCORD].status);
}

/* Codex topics: bits 18 and 19, the last ones before DS_T__COUNT (20). */
static void test_codex_topics(void)
{
    TEST_ASSERT_EQUAL_INT(18, DS_T_CODEX_SESSIONS);
    TEST_ASSERT_EQUAL_INT(19, DS_T_CODEX_USAGE);
    TEST_ASSERT_EQUAL_INT(20, DS_T__COUNT);
    TEST_ASSERT_EQUAL_INT(DS_T_CODEX_USAGE + 1, DS_T__COUNT);
    TEST_ASSERT_EQUAL_HEX64(0xFFFFFu, ds_tm_known_mask(&s_m));
    TEST_ASSERT_EQUAL_STRING("codex_sessions", ds_topic_name(DS_T_CODEX_SESSIONS));
    TEST_ASSERT_EQUAL_STRING("codex_usage", ds_topic_name(DS_T_CODEX_USAGE));
    ds_topic_t t = DS_T_MAIL;
    TEST_ASSERT_TRUE(ds_topic_from_name("codex_sessions", &t));
    TEST_ASSERT_EQUAL_INT(DS_T_CODEX_SESSIONS, t);
    TEST_ASSERT_TRUE(ds_topic_from_name("codex_usage", &t));
    TEST_ASSERT_EQUAL_INT(DS_T_CODEX_USAGE, t);
    TEST_ASSERT_TRUE((ds_model_content_mask(&s_m) & DS_TM_BIT(&s_m, DS_T_CODEX_SESSIONS)) != 0);
    TEST_ASSERT_TRUE((ds_model_content_mask(&s_m) & DS_TM_BIT(&s_m, DS_T_CODEX_USAGE)) != 0);
}

static void fill_codex(void)
{
    ds_tm_meta(&s_m, "codex_sessions")->status = DS_ST_OK;
    (*ds_tm_count(&s_m, "codex_sessions")) = 2;
    strcpy(DS_TM_CODEX_SESSIONS(&s_m)->sessions[0].id, "s1");
    strcpy(DS_TM_CODEX_SESSIONS(&s_m)->sessions[0].project, "demo-cli");
    DS_TM_CODEX_SESSIONS(&s_m)->n_sessions = 2;
    ds_tm_meta(&s_m, "codex_usage")->status = DS_ST_STALE;
    DS_TM_CODEX_USAGE(&s_m)->five_hour.present = true;
    DS_TM_CODEX_USAGE(&s_m)->five_hour.used_pct = 12.0;
    DS_TM_CODEX_USAGE(&s_m)->weekly.resets_at = 1791500000;
    ds_tm_meta(&s_m, "claude_usage")->status = DS_ST_OK;
    DS_TM_CLAUDE_USAGE(&s_m)->five_hour.present = true;
}

static void test_codex_reset_and_clear(void)
{
    set_session(DS_ST_OK, "active");
    fill_codex();
    TEST_ASSERT_EQUAL_INT32(2, ds_model_count(&s_m, "codex_sessions"));
    TEST_ASSERT_EQUAL_INT32(-1, ds_model_count(&s_m, "codex_usage"));

    /* Reset of one topic leaves the other agent's data. */
    ds_model_reset_topic(&s_m, "codex_sessions");
    TEST_ASSERT_EQUAL_INT(DS_ST_NONE, ds_tm_meta(&s_m, "codex_sessions")->status);
    TEST_ASSERT_EQUAL_INT32(-1, (*ds_tm_count(&s_m, "codex_sessions")));
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "codex_sessions"), "codex_sessions");
    TEST_ASSERT_EQUAL_INT(DS_ST_STALE, ds_tm_meta(&s_m, "codex_usage")->status);
    TEST_ASSERT_TRUE(DS_TM_CODEX_USAGE(&s_m)->five_hour.present);

    ds_model_reset_topic(&s_m, "codex_usage");
    TEST_ASSERT_EQUAL_INT(DS_ST_NONE, ds_tm_meta(&s_m, "codex_usage")->status);
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "codex_usage"), "codex_usage");
    TEST_ASSERT_TRUE(DS_TM_CLAUDE_USAGE(&s_m)->five_hour.present);

    /* Clear of the content zeroes both Codex topics. */
    fill_codex();
    ds_model_clear_content(&s_m);
    TEST_ASSERT_EQUAL_INT(DS_ST_NONE, ds_tm_meta(&s_m, "codex_sessions")->status);
    TEST_ASSERT_EQUAL_INT(DS_ST_NONE, ds_tm_meta(&s_m, "codex_usage")->status);
    TEST_ASSERT_EQUAL_INT32(-1, ds_tm_meta(&s_m, "codex_sessions")->redacted_count);
    TEST_ASSERT_EQUAL_INT32(-1, (*ds_tm_count(&s_m, "codex_sessions")));
    TEST_ASSERT_EQUAL_INT32(-1, ds_model_count(&s_m, "codex_sessions"));
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "codex_sessions"), "codex_sessions");
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "codex_usage"), "codex_usage");
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "claude_usage"), "claude_usage");
}

static void test_reset_topic_only_that_topic(void)
{
    ds_tm_meta(&s_m, "chat")->status = DS_ST_OK;
    DS_TM_CHAT(&s_m)->unread_total = 6;
    (*ds_tm_count(&s_m, "chat")) = 6;
    ds_tm_meta(&s_m, "mail")->status = DS_ST_OK;
    DS_TM_MAIL(&s_m)->unread_total = 3;

    ds_model_reset_topic(&s_m, "chat");

    TEST_ASSERT_EQUAL_INT(DS_ST_NONE, ds_tm_meta(&s_m, "chat")->status);
    TEST_ASSERT_EQUAL_INT32(0, DS_TM_CHAT(&s_m)->unread_total);
    TEST_ASSERT_EQUAL_INT32(-1, (*ds_tm_count(&s_m, "chat")));
    TEST_ASSERT_EQUAL_INT(DS_ST_OK, ds_tm_meta(&s_m, "mail")->status);
    TEST_ASSERT_EQUAL_INT32(3, DS_TM_MAIL(&s_m)->unread_total);

    /* A topic outside the range changes nothing. */
    ds_model_reset_topic(&s_m, ds_topic_name((ds_topic_t)(DS_T__COUNT)));
    TEST_ASSERT_EQUAL_INT32(3, DS_TM_MAIL(&s_m)->unread_total);
}

static void test_count_by_status(void)
{
    (*ds_tm_count(&s_m, "mail")) = 27;
    ds_tm_meta(&s_m, "mail")->redacted_count = 5;

    ds_tm_meta(&s_m, "mail")->status = DS_ST_OK;
    TEST_ASSERT_EQUAL_INT32(27, ds_model_count(&s_m, "mail"));
    ds_tm_meta(&s_m, "mail")->status = DS_ST_STALE;
    TEST_ASSERT_EQUAL_INT32(27, ds_model_count(&s_m, "mail"));
    ds_tm_meta(&s_m, "mail")->status = DS_ST_REDACTED;
    TEST_ASSERT_EQUAL_INT32(5, ds_model_count(&s_m, "mail"));
    ds_tm_meta(&s_m, "mail")->status = DS_ST_ERROR;
    TEST_ASSERT_EQUAL_INT32(-1, ds_model_count(&s_m, "mail"));
    ds_tm_meta(&s_m, "mail")->status = DS_ST_DISABLED;
    TEST_ASSERT_EQUAL_INT32(-1, ds_model_count(&s_m, "mail"));
    TEST_ASSERT_EQUAL_INT32(-1, ds_model_count(&s_m, ds_topic_name((ds_topic_t)(DS_T__COUNT))));
}

static void test_topic_names_round_trip(void)
{
    static const char *names[DS_T__COUNT] = {
        "session",  "clock",           "weather",      "jira",       "bitbucket", "calendar",
        "chat",     "tasks",           "claude_sessions", "claude_usage", "messengers", "mail",
        "media",    "mic",             "macros",       "health",
        "system",   "discord",         "codex_sessions", "codex_usage",
    };
    for (int t = 0; t < DS_T__COUNT; t++) {
        TEST_ASSERT_EQUAL_STRING(names[t], ds_topic_name((ds_topic_t)t));
        ds_topic_t back = DS_T__COUNT;
        TEST_ASSERT_TRUE(ds_topic_from_name(names[t], &back));
        TEST_ASSERT_EQUAL_INT(t, back);
    }
    ds_topic_t out = DS_T_MAIL;
    TEST_ASSERT_NULL(ds_topic_name(DS_T__COUNT));
    TEST_ASSERT_FALSE(ds_topic_from_name("Mail", &out));
    TEST_ASSERT_FALSE(ds_topic_from_name("", &out));
    TEST_ASSERT_FALSE(ds_topic_from_name(NULL, &out));
    TEST_ASSERT_EQUAL_INT(DS_T_MAIL, out);

    ds_status_t st = DS_ST_NONE;
    TEST_ASSERT_TRUE(ds_status_from_name("redacted", &st));
    TEST_ASSERT_EQUAL_INT(DS_ST_REDACTED, st);
    TEST_ASSERT_FALSE(ds_status_from_name("none", &st));
    TEST_ASSERT_FALSE(ds_status_from_name(NULL, &st));
}

int main(void)
{
    UNITY_BEGIN();
    RUN_TEST(test_init_is_empty);
    RUN_TEST(test_active_needs_ok_and_active_state);
    RUN_TEST(test_clear_content_keeps_clock_session_weather);
    RUN_TEST(test_system_topic);
    RUN_TEST(test_system_in_samples);
    RUN_TEST(test_discord_topic);
    RUN_TEST(test_discord_in_samples);
    RUN_TEST(test_codex_topics);
    RUN_TEST(test_codex_reset_and_clear);
    RUN_TEST(test_reset_topic_only_that_topic);
    RUN_TEST(test_count_by_status);
    RUN_TEST(test_topic_names_round_trip);
    return UNITY_END();
}
