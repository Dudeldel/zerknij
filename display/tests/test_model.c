/* ds_model: initial state, session activity, content clearing and counters. */
#include <stdlib.h>
#include <string.h>

#include "ds_samples.h"
#include "model/ds_model.h"
#include "model/ds_proto.h"
#include "unity.h"

static ds_model_t s_m;
static ds_model_t s_zero;

void setUp(void)
{
    memset(&s_zero, 0, sizeof(s_zero));
    memset(&s_m, 0x5a, sizeof(s_m));
    ds_model_init(&s_m);
}

void tearDown(void) {}

static void set_session(ds_status_t st, const char *state)
{
    s_m.meta[DS_T_SESSION].status = st;
    strcpy(s_m.session.state, state);
}

static void test_init_is_empty(void)
{
    for (int t = 0; t < DS_T__COUNT; t++) {
        TEST_ASSERT_EQUAL_INT(DS_ST_NONE, s_m.meta[t].status);
        TEST_ASSERT_EQUAL_STRING("", s_m.meta[t].error);
        TEST_ASSERT_EQUAL_INT32(-1, s_m.meta[t].redacted_count);
        TEST_ASSERT_EQUAL_INT32(-1, s_m.data_count[t]);
        TEST_ASSERT_EQUAL_INT32(-1, ds_model_count(&s_m, (ds_topic_t)t));
    }
    TEST_ASSERT_EQUAL_MEMORY(&s_zero.mail, &s_m.mail, sizeof(s_m.mail));
    TEST_ASSERT_EQUAL_MEMORY(&s_zero.health, &s_m.health, sizeof(s_m.health));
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
    s_m.meta[DS_T_CLOCK].status = DS_ST_OK;
    strcpy(s_m.clock.time, "09:41");
    s_m.meta[DS_T_WEATHER].status = DS_ST_STALE;
    strcpy(s_m.meta[DS_T_WEATHER].error, "Open-Meteo: HTTP 500");
    s_m.weather.temp_c = 13.4;
    s_m.meta[DS_T_MAIL].status = DS_ST_OK;
    strcpy(s_m.meta[DS_T_MAIL].error, "x");
    s_m.data_count[DS_T_MAIL] = 27;
    s_m.mail.unread_total = 27;
    strcpy(s_m.mail.messages[0].subject, "Faktura");
    s_m.mail.n_messages = 1;
    s_m.meta[DS_T_JIRA].status = DS_ST_REDACTED;
    s_m.meta[DS_T_JIRA].redacted_count = 9;
    s_m.meta[DS_T_HEALTH].status = DS_ST_OK;
    strcpy(s_m.health.daemon.version, "0.1.0");
    s_m.connected = true;

    ds_model_clear_content(&s_m);

    TEST_ASSERT_TRUE(ds_model_active(&s_m));
    TEST_ASSERT_EQUAL_INT(DS_ST_OK, s_m.meta[DS_T_CLOCK].status);
    TEST_ASSERT_EQUAL_STRING("09:41", s_m.clock.time);
    TEST_ASSERT_EQUAL_INT(DS_ST_STALE, s_m.meta[DS_T_WEATHER].status);
    TEST_ASSERT_EQUAL_STRING("Open-Meteo: HTTP 500", s_m.meta[DS_T_WEATHER].error);
    TEST_ASSERT_TRUE(s_m.weather.temp_c == 13.4);
    TEST_ASSERT_TRUE(s_m.connected);

    for (int t = 0; t < DS_T__COUNT; t++) {
        if (t == DS_T_CLOCK || t == DS_T_SESSION || t == DS_T_WEATHER) {
            continue;
        }
        TEST_ASSERT_EQUAL_INT(DS_ST_NONE, s_m.meta[t].status);
        TEST_ASSERT_EQUAL_STRING("", s_m.meta[t].error);
        TEST_ASSERT_EQUAL_INT32(-1, s_m.meta[t].redacted_count);
        TEST_ASSERT_EQUAL_INT32(-1, ds_model_count(&s_m, (ds_topic_t)t));
    }
    TEST_ASSERT_EQUAL_MEMORY(&s_zero.mail, &s_m.mail, sizeof(s_m.mail));
    TEST_ASSERT_EQUAL_MEMORY(&s_zero.health, &s_m.health, sizeof(s_m.health));
}

static void test_system_topic(void)
{
    TEST_ASSERT_EQUAL_STRING("system", ds_topic_name(DS_T_SYSTEM));
    ds_topic_t t = DS_T_MAIL;
    TEST_ASSERT_TRUE(ds_topic_from_name("system", &t));
    TEST_ASSERT_EQUAL_INT(DS_T_SYSTEM, t);
    TEST_ASSERT_EQUAL_INT(DS_T_HEALTH + 1, DS_T_SYSTEM);

    /* Content topic: cleared together with the others, the counter is always -1. */
    TEST_ASSERT_EQUAL_INT32(-1, s_m.data_count[DS_T_SYSTEM]);
    set_session(DS_ST_OK, "active");
    s_m.meta[DS_T_SYSTEM].status = DS_ST_OK;
    s_m.system.cpu_pct = 23;
    s_m.system.cpu_history.n = 2;
    s_m.system.cpu_history.v[1] = 23;
    s_m.system.temp_present = true;
    s_m.system.disk_present = true;
    strcpy(s_m.system.disk_path, "/");
    strcpy(s_m.system.top_cpu[0].name, "chrome");
    s_m.system.n_top_cpu = 1;
    TEST_ASSERT_EQUAL_INT32(-1, ds_model_count(&s_m, DS_T_SYSTEM));

    ds_model_clear_content(&s_m);
    TEST_ASSERT_EQUAL_INT(DS_ST_NONE, s_m.meta[DS_T_SYSTEM].status);
    TEST_ASSERT_EQUAL_INT32(-1, s_m.meta[DS_T_SYSTEM].redacted_count);
    TEST_ASSERT_EQUAL_INT32(-1, s_m.data_count[DS_T_SYSTEM]);
    TEST_ASSERT_EQUAL_MEMORY(&s_zero.system, &s_m.system, sizeof(s_m.system));

    /* Resetting a single topic does not touch its neighbors. */
    s_m.mic.muted = true;
    s_m.system.cpu_pct = 5;
    ds_model_reset_topic(&s_m, DS_T_SYSTEM);
    TEST_ASSERT_TRUE(s_m.mic.muted);
    TEST_ASSERT_EQUAL_INT32(0, s_m.system.cpu_pct);
}

/* Daemon samples: the system topic is redacted on lock, and health knows it. */
static void test_system_in_samples(void)
{
    char *json = ds_samples_load("snapshot_locked.json");
    TEST_ASSERT_NOT_NULL(json);
    TEST_ASSERT_EQUAL_INT(DS_MSG_SNAPSHOT, ds_proto_apply(&s_m, json, strlen(json), NULL, NULL, NULL));
    free(json);
    TEST_ASSERT_FALSE(ds_model_active(&s_m));
    TEST_ASSERT_EQUAL_INT(DS_ST_REDACTED, s_m.meta[DS_T_SYSTEM].status);
    TEST_ASSERT_EQUAL_INT32(-1, s_m.meta[DS_T_SYSTEM].redacted_count);
    TEST_ASSERT_EQUAL_INT32(-1, ds_model_count(&s_m, DS_T_SYSTEM));
    TEST_ASSERT_EQUAL_MEMORY(&s_zero.system, &s_m.system, sizeof(s_m.system));

    json = ds_samples_load("topic_health_ok.json");
    TEST_ASSERT_NOT_NULL(json);
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, ds_proto_apply(&s_m, json, strlen(json), NULL, NULL, NULL));
    free(json);
    TEST_ASSERT_TRUE(s_m.health.sources[DS_T_SYSTEM].present);
    TEST_ASSERT_EQUAL_INT(DS_ST_OK, s_m.health.sources[DS_T_SYSTEM].status);
}

static void test_discord_topic(void)
{
    TEST_ASSERT_EQUAL_STRING("discord", ds_topic_name(DS_T_DISCORD));
    ds_topic_t t = DS_T_MAIL;
    TEST_ASSERT_TRUE(ds_topic_from_name("discord", &t));
    TEST_ASSERT_EQUAL_INT(DS_T_DISCORD, t);
    TEST_ASSERT_EQUAL_INT(DS_T_SYSTEM + 1, DS_T_DISCORD);
    TEST_ASSERT_EQUAL_INT(DS_T_DISCORD + 1, DS_T__COUNT);
    TEST_ASSERT_TRUE((DS_CONTENT_MASK & DS_TOPIC_BIT(DS_T_DISCORD)) != 0);

    /* Content topic: cleared together with the others. */
    set_session(DS_ST_OK, "active");
    s_m.meta[DS_T_DISCORD].status = DS_ST_OK;
    s_m.data_count[DS_T_DISCORD] = 5;
    s_m.discord.running = true;
    s_m.discord.unread = 5;
    strcpy(s_m.discord.conversations[0].name, "Rozmowa");
    strcpy(s_m.discord.conversations[0].last.text, "tekst");
    s_m.discord.conversations[0].last.present = true;
    s_m.discord.n_conversations = 1;
    TEST_ASSERT_EQUAL_INT32(5, ds_model_count(&s_m, DS_T_DISCORD));

    ds_model_clear_content(&s_m);
    TEST_ASSERT_EQUAL_INT(DS_ST_NONE, s_m.meta[DS_T_DISCORD].status);
    TEST_ASSERT_EQUAL_INT32(-1, s_m.meta[DS_T_DISCORD].redacted_count);
    TEST_ASSERT_EQUAL_INT32(-1, s_m.data_count[DS_T_DISCORD]);
    TEST_ASSERT_EQUAL_INT32(-1, ds_model_count(&s_m, DS_T_DISCORD));
    TEST_ASSERT_EQUAL_MEMORY(&s_zero.discord, &s_m.discord, sizeof(s_m.discord));
}

/* Daemon samples: discord redacted with a counter on lock, and health knows it. */
static void test_discord_in_samples(void)
{
    char *json = ds_samples_load("snapshot_locked.json");
    TEST_ASSERT_NOT_NULL(json);
    TEST_ASSERT_EQUAL_INT(DS_MSG_SNAPSHOT, ds_proto_apply(&s_m, json, strlen(json), NULL, NULL, NULL));
    free(json);
    TEST_ASSERT_FALSE(ds_model_active(&s_m));
    TEST_ASSERT_EQUAL_INT(DS_ST_REDACTED, s_m.meta[DS_T_DISCORD].status);
    TEST_ASSERT_EQUAL_INT32(5, s_m.meta[DS_T_DISCORD].redacted_count);
    TEST_ASSERT_EQUAL_INT32(5, ds_model_count(&s_m, DS_T_DISCORD));
    TEST_ASSERT_EQUAL_MEMORY(&s_zero.discord, &s_m.discord, sizeof(s_m.discord));

    json = ds_samples_load("topic_health_ok.json");
    TEST_ASSERT_NOT_NULL(json);
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, ds_proto_apply(&s_m, json, strlen(json), NULL, NULL, NULL));
    free(json);
    TEST_ASSERT_TRUE(s_m.health.sources[DS_T_DISCORD].present);
    TEST_ASSERT_EQUAL_INT(DS_ST_OK, s_m.health.sources[DS_T_DISCORD].status);
}

static void test_reset_topic_only_that_topic(void)
{
    s_m.meta[DS_T_CHAT].status = DS_ST_OK;
    s_m.chat.unread_total = 6;
    s_m.data_count[DS_T_CHAT] = 6;
    s_m.meta[DS_T_MAIL].status = DS_ST_OK;
    s_m.mail.unread_total = 3;

    ds_model_reset_topic(&s_m, DS_T_CHAT);

    TEST_ASSERT_EQUAL_INT(DS_ST_NONE, s_m.meta[DS_T_CHAT].status);
    TEST_ASSERT_EQUAL_INT32(0, s_m.chat.unread_total);
    TEST_ASSERT_EQUAL_INT32(-1, s_m.data_count[DS_T_CHAT]);
    TEST_ASSERT_EQUAL_INT(DS_ST_OK, s_m.meta[DS_T_MAIL].status);
    TEST_ASSERT_EQUAL_INT32(3, s_m.mail.unread_total);

    /* A topic outside the range changes nothing. */
    ds_model_reset_topic(&s_m, DS_T__COUNT);
    TEST_ASSERT_EQUAL_INT32(3, s_m.mail.unread_total);
}

static void test_count_by_status(void)
{
    s_m.data_count[DS_T_MAIL] = 27;
    s_m.meta[DS_T_MAIL].redacted_count = 5;

    s_m.meta[DS_T_MAIL].status = DS_ST_OK;
    TEST_ASSERT_EQUAL_INT32(27, ds_model_count(&s_m, DS_T_MAIL));
    s_m.meta[DS_T_MAIL].status = DS_ST_STALE;
    TEST_ASSERT_EQUAL_INT32(27, ds_model_count(&s_m, DS_T_MAIL));
    s_m.meta[DS_T_MAIL].status = DS_ST_REDACTED;
    TEST_ASSERT_EQUAL_INT32(5, ds_model_count(&s_m, DS_T_MAIL));
    s_m.meta[DS_T_MAIL].status = DS_ST_ERROR;
    TEST_ASSERT_EQUAL_INT32(-1, ds_model_count(&s_m, DS_T_MAIL));
    s_m.meta[DS_T_MAIL].status = DS_ST_DISABLED;
    TEST_ASSERT_EQUAL_INT32(-1, ds_model_count(&s_m, DS_T_MAIL));
    TEST_ASSERT_EQUAL_INT32(-1, ds_model_count(&s_m, DS_T__COUNT));
}

static void test_topic_names_round_trip(void)
{
    static const char *names[DS_T__COUNT] = {
        "session",  "clock",           "weather",      "jira",       "bitbucket", "calendar",
        "chat",     "tasks",           "claude_sessions", "claude_usage", "messengers", "mail",
        "media",    "mic",             "macros",       "health",
        "system",   "discord",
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
    RUN_TEST(test_reset_topic_only_that_topic);
    RUN_TEST(test_count_by_status);
    RUN_TEST(test_topic_names_round_trip);
    return UNITY_END();
}
