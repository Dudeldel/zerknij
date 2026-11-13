/*
 * ds_proto_apply on samples from the daemon repo (DS_PROTOCOL_DIR/samples)
 * and on bad inputs (Review Focus 1 and 2).
 */
#define _POSIX_C_SOURCE 200809L

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "cJSON.h"
#include "ds_samples.h"
#include "model/ds_proto.h"
#include "model/ds_time.h"
#include "ds_test_model.h"
#include "unity.h"

static ds_model_t s_m;
static ds_model_t s_before;
static ds_slot_mask_t s_changed;
static ds_event_t s_ev;
static ds_action_result_t s_res;

#define ELLIPSIS "\xe2\x80\xa6"

void setUp(void)
{
    ds_model_deinit(&s_m);
    ds_tm_model_init_all(&s_m);
    s_changed = 0xdeadbeef;
    memset(&s_ev, 0x5a, sizeof(s_ev));
    memset(&s_res, 0, sizeof(s_res));
}

void tearDown(void)
{
    free(s_res.result_json);
    s_res.result_json = NULL;
}

static ds_msg_kind_t apply_len(const char *json, size_t len)
{
    free(s_res.result_json);
    s_res.result_json = NULL;
    return ds_proto_apply(&s_m, json, len, &s_changed, &s_ev, &s_res);
}

static ds_msg_kind_t apply(const char *json)
{
    return apply_len(json, strlen(json));
}

static ds_msg_kind_t apply_sample(const char *name)
{
    char *json = ds_samples_load(name);
    TEST_ASSERT_NOT_NULL_MESSAGE(json, name);
    ds_msg_kind_t kind = apply(json);
    free(json);
    return kind;
}

static void load_active(void)
{
    TEST_ASSERT_EQUAL_INT(DS_MSG_SNAPSHOT, apply_sample("snapshot_active.json"));
    TEST_ASSERT_TRUE(ds_model_active(&s_m));
}

static bool model_contains(const char *needle)
{
    return ds_tm_contains(&s_m, needle);
}

static int64_t iso(const char *s)
{
    int64_t out = 0;
    TEST_ASSERT_TRUE(ds_iso8601_to_epoch(s, &out));
    return out;
}

/* Content of all topics except clock, session and weather zeroed. */
static void assert_content_cleared(void)
{
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "jira"), "jira");
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "bitbucket"), "bitbucket");
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "calendar"), "calendar");
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "chat"), "chat");
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "tasks"), "tasks");
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "claude_sessions"), "claude_sessions");
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "claude_usage"), "claude_usage");
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "codex_sessions"), "codex_sessions");
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "codex_usage"), "codex_usage");
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "messengers"), "messengers");
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "mail"), "mail");
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "media"), "media");
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "mic"), "mic");
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "macros"), "macros");
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "system"), "system");
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "discord"), "discord");
    /* No text from the active sample remained in the model memory. */
    TEST_ASSERT_FALSE(model_contains("Wi\xc5\x9bniewska"));
    TEST_ASSERT_FALSE(model_contains("Ekipa z serwera"));
    TEST_ASSERT_FALSE(model_contains("\xc5\xbb\xc3\xb3\xc5\x82kiewska")); /* Żółkiewska */
    TEST_ASSERT_FALSE(model_contains("DEMO-412"));
    TEST_ASSERT_FALSE(model_contains("Faktura do akceptacji"));
    TEST_ASSERT_FALSE(model_contains("Pod wiatr"));
    TEST_ASSERT_FALSE(model_contains("demo-api"));
    TEST_ASSERT_FALSE(model_contains("demo-cli"));
    TEST_ASSERT_FALSE(model_contains("019a7b90"));
}

/* --- snapshot --------------------------------------------------------- */

static void test_snapshot_active_all_topics_ok(void)
{
    load_active();
    TEST_ASSERT_EQUAL_HEX64(ds_tm_known_mask(&s_m) | ds_model_mask(&s_m, "layout"), s_changed);
    for (int t = 0; t < DS_T__COUNT; t++) {
        TEST_ASSERT_EQUAL_INT_MESSAGE(DS_ST_OK, ds_tm_meta(&s_m, ds_topic_name((ds_topic_t)t))->status, ds_topic_name((ds_topic_t)t));
        TEST_ASSERT_EQUAL_STRING("", ds_tm_meta(&s_m, ds_topic_name((ds_topic_t)t))->error);
        TEST_ASSERT_EQUAL_INT32(-1, ds_tm_meta(&s_m, ds_topic_name((ds_topic_t)t))->redacted_count);
    }

    TEST_ASSERT_EQUAL_STRING("active", DS_TM_SESSION(&s_m)->state);
    TEST_ASSERT_EQUAL_INT64(iso("2026-10-06T07:58:12+02:00"), DS_TM_SESSION(&s_m)->since);

    TEST_ASSERT_EQUAL_STRING("09:41", DS_TM_CLOCK(&s_m)->time);
    TEST_ASSERT_EQUAL_STRING("2026-10-06", DS_TM_CLOCK(&s_m)->date);
    TEST_ASSERT_EQUAL_STRING("wtorek", DS_TM_CLOCK(&s_m)->weekday);
    TEST_ASSERT_EQUAL_STRING("Europe/Warsaw", DS_TM_CLOCK(&s_m)->tz);
    TEST_ASSERT_EQUAL_STRING("2026-10-06T09:41:00+02:00", DS_TM_CLOCK(&s_m)->iso);
    TEST_ASSERT_EQUAL_INT64(1791272460, DS_TM_CLOCK(&s_m)->epoch);
}

/* Macros from daemon samples (snapshot_active.json and topic_macros_ok.json are consistent). */
static void check_macros_sample(void)
{
    const ds_macros_t *ms = &(*DS_TM_MACROS(&s_m));
    TEST_ASSERT_EQUAL_UINT8(7, ms->n_macros);
    TEST_ASSERT_EQUAL_STRING("startup", ms->macros[0].id);
    TEST_ASSERT_EQUAL_STRING("Startup", ms->macros[0].label);
    TEST_ASSERT_EQUAL_STRING("rocket_launch", ms->macros[0].icon);
    TEST_ASSERT_EQUAL_STRING("orange", ms->macros[0].color);
    TEST_ASSERT_TRUE(ms->macros[0].last_run.present);
    TEST_ASSERT_TRUE(ms->macros[0].last_run.ok);
    TEST_ASSERT_FALSE(ms->macros[0].last_run.error.present);
    TEST_ASSERT_EQUAL_STRING("lock", ms->macros[1].id);
    TEST_ASSERT_EQUAL_STRING("lock", ms->macros[1].icon);
    TEST_ASSERT_EQUAL_STRING("", ms->macros[1].color); /* null */
    TEST_ASSERT_FALSE(ms->macros[1].last_run.present);
    TEST_ASSERT_EQUAL_STRING("standup", ms->macros[2].id);
    TEST_ASSERT_EQUAL_STRING("record_voice_over", ms->macros[2].icon);
    TEST_ASSERT_EQUAL_STRING("purple", ms->macros[2].color);
    TEST_ASSERT_FALSE(ms->macros[2].last_run.ok);
    TEST_ASSERT_TRUE(ms->macros[2].last_run.error.present);
    TEST_ASSERT_EQUAL_STRING("failed", ms->macros[2].last_run.error.code);
    TEST_ASSERT_EQUAL_STRING("Jira: b\xc5\x82\xc4\x85" "d HTTP 503", ms->macros[2].last_run.error.message);
    TEST_ASSERT_EQUAL_STRING("focus", ms->macros[3].id);
    TEST_ASSERT_EQUAL_STRING("", ms->macros[3].icon); /* null */
    TEST_ASSERT_EQUAL_STRING("", ms->macros[3].color);
    TEST_ASSERT_TRUE(ms->macros[3].running);
    TEST_ASSERT_EQUAL_STRING("jira", ms->macros[4].id);
    TEST_ASSERT_EQUAL_STRING("confirmation_number", ms->macros[4].icon);
    TEST_ASSERT_EQUAL_STRING("blue", ms->macros[4].color);
    TEST_ASSERT_EQUAL_STRING("docs", ms->macros[5].id);
    TEST_ASSERT_EQUAL_STRING("description", ms->macros[5].icon);
    TEST_ASSERT_EQUAL_STRING("green", ms->macros[5].color);
    TEST_ASSERT_EQUAL_STRING("branch.open_ticket", ms->macros[6].id);

    TEST_ASSERT_TRUE(ms->favorites_present);
    TEST_ASSERT_EQUAL_UINT8(3, ms->n_favorites);
    TEST_ASSERT_EQUAL_STRING("startup", ms->favorites[0]);
    TEST_ASSERT_EQUAL_STRING("lock", ms->favorites[1]);
    TEST_ASSERT_EQUAL_STRING("standup", ms->favorites[2]);
}

static void test_snapshot_active_values(void)
{
    load_active();

    /* weather */
    TEST_ASSERT_TRUE(DS_TM_WEATHER(&s_m)->temp_c == 13.4);
    TEST_ASSERT_TRUE(DS_TM_WEATHER(&s_m)->apparent_c == 11.9);
    TEST_ASSERT_EQUAL_INT32(3, DS_TM_WEATHER(&s_m)->weather_code);
    TEST_ASSERT_EQUAL_STRING("Pochmurno", DS_TM_WEATHER(&s_m)->description);
    TEST_ASSERT_TRUE(DS_TM_WEATHER(&s_m)->is_day);
    TEST_ASSERT_TRUE(DS_TM_WEATHER(&s_m)->today.max_c == 15.9);
    TEST_ASSERT_EQUAL_INT32(70, DS_TM_WEATHER(&s_m)->today.precip_prob_pct);
    TEST_ASSERT_TRUE(DS_TM_WEATHER(&s_m)->today.has_precip_prob_pct);
    /* Hour 5 has precip_prob_pct: null, hour 8 has 0. */
    TEST_ASSERT_FALSE(DS_TM_WEATHER(&s_m)->hours[5].has_precip_prob_pct);
    TEST_ASSERT_EQUAL_INT32(0, DS_TM_WEATHER(&s_m)->hours[5].precip_prob_pct);
    TEST_ASSERT_TRUE(DS_TM_WEATHER(&s_m)->hours[8].has_precip_prob_pct);
    TEST_ASSERT_EQUAL_INT32(0, DS_TM_WEATHER(&s_m)->hours[8].precip_prob_pct);
    TEST_ASSERT_EQUAL_INT64(iso("2026-10-06T06:21+02:00"), DS_TM_WEATHER(&s_m)->today.sunrise);
    TEST_ASSERT_EQUAL_UINT8(12, DS_TM_WEATHER(&s_m)->n_hours);
    TEST_ASSERT_EQUAL_INT64(iso("2026-10-06T10:00+02:00"), DS_TM_WEATHER(&s_m)->hours[0].time);
    TEST_ASSERT_EQUAL_INT64(iso("2026-10-06T21:00+02:00"), DS_TM_WEATHER(&s_m)->hours[11].time);
    TEST_ASSERT_EQUAL_INT32(45, DS_TM_WEATHER(&s_m)->hours[11].weather_code);

    /* jira */
    TEST_ASSERT_EQUAL_UINT8(6, DS_TM_JIRA(&s_m)->n_issues);
    TEST_ASSERT_EQUAL_STRING("DEMO-412", DS_TM_JIRA(&s_m)->issues[0].key);
    TEST_ASSERT_EQUAL_STRING("B\xc5\x82\xc4\x85" "d zaokr\xc4\x85glenia w podsumowaniu faktury",
                             DS_TM_JIRA(&s_m)->issues[0].summary);
    TEST_ASSERT_EQUAL_STRING("W toku", DS_TM_JIRA(&s_m)->issues[0].status);
    TEST_ASSERT_EQUAL_STRING("Bug", DS_TM_JIRA(&s_m)->issues[0].type);
    TEST_ASSERT_EQUAL_STRING("Wysoki", DS_TM_JIRA(&s_m)->issues[0].priority);
    TEST_ASSERT_EQUAL_STRING("DEMO", DS_TM_JIRA(&s_m)->issues[0].project);
    TEST_ASSERT_EQUAL_INT64(iso("2026-10-06T09:38:30+02:00"), DS_TM_JIRA(&s_m)->issues[0].updated_at);
    TEST_ASSERT_EQUAL_UINT8(4, DS_TM_JIRA(&s_m)->n_counts);
    TEST_ASSERT_EQUAL_STRING("Do zrobienia", DS_TM_JIRA(&s_m)->counts[0].status);
    TEST_ASSERT_EQUAL_INT32(3, DS_TM_JIRA(&s_m)->counts[0].n);

    /* bitbucket */
    TEST_ASSERT_EQUAL_UINT8(4, DS_TM_BITBUCKET(&s_m)->n_reviews);
    TEST_ASSERT_EQUAL_STRING("demo#57", DS_TM_BITBUCKET(&s_m)->reviews[0].id);
    TEST_ASSERT_EQUAL_INT32(57, DS_TM_BITBUCKET(&s_m)->reviews[0].number);
    TEST_ASSERT_EQUAL_STRING("feature/DEMO-412-rounding", DS_TM_BITBUCKET(&s_m)->reviews[0].source_branch);
    TEST_ASSERT_EQUAL_STRING("none", DS_TM_BITBUCKET(&s_m)->reviews[0].my_state);
    TEST_ASSERT_EQUAL_INT32(2, DS_TM_BITBUCKET(&s_m)->reviews[0].reviewers_count);
    TEST_ASSERT_EQUAL_INT32(3, DS_TM_BITBUCKET(&s_m)->reviews[0].comment_count);
    TEST_ASSERT_FALSE(DS_TM_BITBUCKET(&s_m)->reviews[0].draft);

    /* calendar */
    TEST_ASSERT_EQUAL_UINT8(5, DS_TM_CALENDAR(&s_m)->n_events);
    TEST_ASSERT_EQUAL_STRING("ev-002", DS_TM_CALENDAR(&s_m)->next_id);
    TEST_ASSERT_EQUAL_STRING("Daily zespo\xc5\x82u", DS_TM_CALENDAR(&s_m)->events[0].title);
    TEST_ASSERT_TRUE(DS_TM_CALENDAR(&s_m)->events[0].has_meet);
    TEST_ASSERT_EQUAL_STRING("", DS_TM_CALENDAR(&s_m)->events[0].organizer);
    TEST_ASSERT_EQUAL_STRING("accepted", DS_TM_CALENDAR(&s_m)->events[0].my_response);
    TEST_ASSERT_TRUE(DS_TM_CALENDAR(&s_m)->events[0].ongoing);
    TEST_ASSERT_EQUAL_INT64(iso("2026-10-06T09:30:00+02:00"), DS_TM_CALENDAR(&s_m)->events[0].start);
    TEST_ASSERT_EQUAL_INT64(iso("2026-10-06T10:00:00+02:00"), DS_TM_CALENDAR(&s_m)->events[0].end);

    /* chat */
    TEST_ASSERT_EQUAL_INT32(6, DS_TM_CHAT(&s_m)->unread_total);
    TEST_ASSERT_EQUAL_UINT8(4, DS_TM_CHAT(&s_m)->n_spaces);
    TEST_ASSERT_EQUAL_STRING("dm", DS_TM_CHAT(&s_m)->spaces[0].kind);
    TEST_ASSERT_EQUAL_INT32(2, DS_TM_CHAT(&s_m)->spaces[0].unread);
    TEST_ASSERT_TRUE(DS_TM_CHAT(&s_m)->spaces[0].last.present);
    TEST_ASSERT_EQUAL_STRING("Zofia \xc5\xbb\xc3\xb3\xc5\x82kiewska", DS_TM_CHAT(&s_m)->spaces[0].last.sender);
    TEST_ASSERT_EQUAL_INT64(iso("2026-10-06T09:36:00+02:00"), DS_TM_CHAT(&s_m)->spaces[0].last.at);
    TEST_ASSERT_FALSE(DS_TM_CHAT(&s_m)->spaces[3].last.present);
    TEST_ASSERT_EQUAL_STRING("", DS_TM_CHAT(&s_m)->spaces[3].last.text);

    /* tasks */
    TEST_ASSERT_EQUAL_UINT8(5, DS_TM_TASKS(&s_m)->n_tasks);
    TEST_ASSERT_EQUAL_STRING("list1/task1", DS_TM_TASKS(&s_m)->tasks[0].id);
    TEST_ASSERT_EQUAL_STRING("list1", DS_TM_TASKS(&s_m)->tasks[0].list_id);
    TEST_ASSERT_EQUAL_STRING("Moje zadania", DS_TM_TASKS(&s_m)->tasks[0].list_title);
    TEST_ASSERT_EQUAL_STRING("2026-10-06", DS_TM_TASKS(&s_m)->tasks[0].due);
    TEST_ASSERT_EQUAL_STRING("", DS_TM_TASKS(&s_m)->tasks[2].due);

    /* claude */
    TEST_ASSERT_EQUAL_UINT8(3, DS_TM_CLAUDE_SESSIONS(&s_m)->n_sessions);
    TEST_ASSERT_EQUAL_STRING("sess-a1", DS_TM_CLAUDE_SESSIONS(&s_m)->sessions[0].id);
    TEST_ASSERT_EQUAL_STRING("demo-api", DS_TM_CLAUDE_SESSIONS(&s_m)->sessions[0].project);
    TEST_ASSERT_EQUAL_STRING("/home/demo/projects/demo-api", DS_TM_CLAUDE_SESSIONS(&s_m)->sessions[0].cwd);
    TEST_ASSERT_EQUAL_STRING("done", DS_TM_CLAUDE_SESSIONS(&s_m)->sessions[0].state);
    TEST_ASSERT_TRUE(DS_TM_CLAUDE_USAGE(&s_m)->five_hour.present);
    TEST_ASSERT_TRUE(DS_TM_CLAUDE_USAGE(&s_m)->five_hour.used_pct == 100.0);
    TEST_ASSERT_TRUE(DS_TM_CLAUDE_USAGE(&s_m)->five_hour.has_used_pct);
    TEST_ASSERT_EQUAL_INT64(iso("2026-10-06T13:20:00+02:00"), DS_TM_CLAUDE_USAGE(&s_m)->five_hour.resets_at);
    TEST_ASSERT_TRUE(DS_TM_CLAUDE_USAGE(&s_m)->weekly.used_pct == 42.5);
    TEST_ASSERT_TRUE(DS_TM_CLAUDE_USAGE(&s_m)->stats.present);
    TEST_ASSERT_TRUE(DS_TM_CLAUDE_USAGE(&s_m)->stats.today.present);
    TEST_ASSERT_EQUAL_INT64(1843200, DS_TM_CLAUDE_USAGE(&s_m)->stats.today.tokens);
    TEST_ASSERT_TRUE(DS_TM_CLAUDE_USAGE(&s_m)->stats.month.cost_usd == 88.14);

    /* messengers */
    TEST_ASSERT_EQUAL_INT32(3, DS_TM_MESSENGERS(&s_m)->messenger.unread);
    TEST_ASSERT_TRUE(DS_TM_MESSENGERS(&s_m)->messenger.open);
    TEST_ASSERT_FALSE(DS_TM_MESSENGERS(&s_m)->whatsapp.open);

    /* mail */
    TEST_ASSERT_EQUAL_INT32(27, DS_TM_MAIL(&s_m)->unread_total);
    TEST_ASSERT_EQUAL_UINT8(3, DS_TM_MAIL(&s_m)->n_accounts);
    TEST_ASSERT_EQUAL_STRING("Praca", DS_TM_MAIL(&s_m)->accounts[0].label);
    TEST_ASSERT_EQUAL_STRING("ola.demo@example.invalid", DS_TM_MAIL(&s_m)->accounts[0].email);
    TEST_ASSERT_EQUAL_INT32(19, DS_TM_MAIL(&s_m)->accounts[0].unread);
    TEST_ASSERT_EQUAL_UINT8(20, DS_TM_MAIL(&s_m)->n_messages);
    TEST_ASSERT_EQUAL_STRING("msg-1000", DS_TM_MAIL(&s_m)->messages[0].id);
    TEST_ASSERT_EQUAL_STRING("work", DS_TM_MAIL(&s_m)->messages[0].account_id);
    TEST_ASSERT_EQUAL_STRING("Zofia \xc5\xbb\xc3\xb3\xc5\x82kiewska <zofia@example.invalid>",
                             DS_TM_MAIL(&s_m)->messages[0].from);
    TEST_ASSERT_EQUAL_STRING("Faktura do akceptacji", DS_TM_MAIL(&s_m)->messages[0].subject);
    TEST_ASSERT_EQUAL_INT64(iso("2026-10-06T09:40:00+02:00"), DS_TM_MAIL(&s_m)->messages[0].received_at);

    /* media, mic */
    TEST_ASSERT_TRUE(DS_TM_MEDIA(&s_m)->available);
    TEST_ASSERT_EQUAL_STRING("spotify", DS_TM_MEDIA(&s_m)->player);
    TEST_ASSERT_EQUAL_STRING("playing", DS_TM_MEDIA(&s_m)->status);
    TEST_ASSERT_EQUAL_STRING("Pod wiatr", DS_TM_MEDIA(&s_m)->title);
    TEST_ASSERT_EQUAL_STRING("Zesp\xc3\xb3\xc5\x82 Przyk\xc5\x82" "adowy", DS_TM_MEDIA(&s_m)->artist);
    TEST_ASSERT_EQUAL_STRING("", DS_TM_MEDIA(&s_m)->album);
    TEST_ASSERT_EQUAL_STRING("https://art.example.invalid/cover/42.jpg", DS_TM_MEDIA(&s_m)->art_url);
    TEST_ASSERT_FALSE(DS_TM_MIC(&s_m)->muted);
    TEST_ASSERT_EQUAL_STRING("alsa_input.usb-DEMO_Headset-00.mono-fallback", DS_TM_MIC(&s_m)->source);

    /* macros */
    check_macros_sample();

    /* health */
    TEST_ASSERT_EQUAL_STRING("0.1.0", DS_TM_HEALTH(&s_m)->daemon.version);
    TEST_ASSERT_EQUAL_INT64(iso("2026-10-06T07:58:05+02:00"), DS_TM_HEALTH(&s_m)->daemon.started_at);
    TEST_ASSERT_EQUAL_STRING("ok", DS_TM_HEALTH(&s_m)->session_detection.logind);
    TEST_ASSERT_EQUAL_STRING("ok", DS_TM_HEALTH(&s_m)->session_detection.gnome);
    TEST_ASSERT_TRUE(DS_TM_HEALTH(&s_m)->extensions.chrome.present);
    TEST_ASSERT_TRUE(DS_TM_HEALTH(&s_m)->extensions.chrome.connected);
    TEST_ASSERT_EQUAL_STRING("0.1.0", DS_TM_HEALTH(&s_m)->extensions.thunderbird.version);
    TEST_ASSERT_TRUE(DS_TM_HEALTH(&s_m)->sources[DS_T_MAIL].present);
    TEST_ASSERT_EQUAL_INT(DS_ST_OK, DS_TM_HEALTH(&s_m)->sources[DS_T_MAIL].status);
    TEST_ASSERT_EQUAL_INT64(iso("2026-10-06T09:40:30+02:00"), DS_TM_HEALTH(&s_m)->sources[DS_T_MAIL].last_ok_at);
    TEST_ASSERT_FALSE(DS_TM_HEALTH(&s_m)->sources[DS_T_HEALTH].present);
}

/* Counters as in the daemon gate: from data when active and from redacted on lock. */
static const struct {
    ds_topic_t t;
    int32_t n;
} k_counts[] = {
    {DS_T_JIRA, 9},  {DS_T_BITBUCKET, 4},       {DS_T_CALENDAR, 5},   {DS_T_CHAT, 6},
    {DS_T_TASKS, 5}, {DS_T_CLAUDE_SESSIONS, 3}, {DS_T_MESSENGERS, 3}, {DS_T_MAIL, 27},
    {DS_T_CLOCK, -1}, {DS_T_SESSION, -1},       {DS_T_WEATHER, -1},   {DS_T_HEALTH, -1},
    {DS_T_CLAUDE_USAGE, -1}, {DS_T_MEDIA, -1},  {DS_T_MIC, -1},       {DS_T_MACROS, -1},
    {DS_T_SYSTEM, -1},       {DS_T_DISCORD, 5},     {DS_T_CODEX_SESSIONS, 3}, {DS_T_CODEX_USAGE, -1},
};

static void test_counts_like_daemon_gate(void)
{
    load_active();
    for (size_t i = 0; i < sizeof(k_counts) / sizeof(k_counts[0]); i++) {
        TEST_ASSERT_EQUAL_INT32_MESSAGE(k_counts[i].n, ds_model_count(&s_m, ds_topic_name((ds_topic_t)(k_counts[i].t))),
                                        ds_topic_name(k_counts[i].t));
    }
    TEST_ASSERT_EQUAL_INT(DS_MSG_SNAPSHOT, apply_sample("snapshot_locked.json"));
    for (size_t i = 0; i < sizeof(k_counts) / sizeof(k_counts[0]); i++) {
        TEST_ASSERT_EQUAL_INT32_MESSAGE(k_counts[i].n, ds_model_count(&s_m, ds_topic_name((ds_topic_t)(k_counts[i].t))),
                                        ds_topic_name(k_counts[i].t));
    }
}

static void check_locked_model(void)
{
    TEST_ASSERT_FALSE(ds_model_active(&s_m));
    TEST_ASSERT_EQUAL_STRING("locked", DS_TM_SESSION(&s_m)->state);
    TEST_ASSERT_EQUAL_INT(DS_ST_REDACTED, ds_tm_meta(&s_m, "mail")->status);
    TEST_ASSERT_EQUAL_INT32(27, ds_tm_meta(&s_m, "mail")->redacted_count);
    TEST_ASSERT_EQUAL_INT(DS_ST_REDACTED, ds_tm_meta(&s_m, "media")->status);
    TEST_ASSERT_EQUAL_INT32(-1, ds_tm_meta(&s_m, "media")->redacted_count);
    TEST_ASSERT_EQUAL_INT32(9, ds_tm_meta(&s_m, "jira")->redacted_count);
    /* Clock, weather and health stay. */
    TEST_ASSERT_EQUAL_STRING("09:41", DS_TM_CLOCK(&s_m)->time);
    TEST_ASSERT_EQUAL_STRING("Pochmurno", DS_TM_WEATHER(&s_m)->description);
    TEST_ASSERT_EQUAL_INT(DS_ST_OK, ds_tm_meta(&s_m, "health")->status);
    assert_content_cleared();
}

static void test_snapshot_locked_from_empty(void)
{
    TEST_ASSERT_EQUAL_INT(DS_MSG_SNAPSHOT, apply_sample("snapshot_locked.json"));
    check_locked_model();
}

static void test_snapshot_locked_after_active(void)
{
    load_active();
    TEST_ASSERT_EQUAL_INT(DS_MSG_SNAPSHOT, apply_sample("snapshot_locked.json"));
    /* The same layout as before: not changed (layouts N1). */
    TEST_ASSERT_EQUAL_HEX64(ds_tm_known_mask(&s_m), s_changed);
    check_locked_model();

    /* Unlock: the snapshot with content returns in full. */
    load_active();
    TEST_ASSERT_EQUAL_INT(DS_ST_OK, ds_tm_meta(&s_m, "mail")->status);
    TEST_ASSERT_EQUAL_UINT8(20, DS_TM_MAIL(&s_m)->n_messages);
}

static void test_snapshot_keeps_missing_topics(void)
{
    load_active();
    TEST_ASSERT_EQUAL_INT(DS_MSG_SNAPSHOT,
                          apply("{\"v\":1,\"type\":\"snapshot\",\"topics\":{\"mic\":{\"status\":"
                                "\"ok\",\"data\":{\"muted\":true,\"source\":\"x\"}}}}"));
    TEST_ASSERT_EQUAL_HEX64(DS_TM_BIT(&s_m, DS_T_MIC), s_changed);
    TEST_ASSERT_TRUE(DS_TM_MIC(&s_m)->muted);
    TEST_ASSERT_EQUAL_UINT8(20, DS_TM_MAIL(&s_m)->n_messages);
    TEST_ASSERT_EQUAL_STRING("Pod wiatr", DS_TM_MEDIA(&s_m)->title);
}

/* --- topic -------------------------------------------------------------- */

static void test_topic_statuses(void)
{
    load_active();

    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_sample("topic_mail_stale.json"));
    TEST_ASSERT_EQUAL_HEX64(DS_TM_BIT(&s_m, DS_T_MAIL), s_changed);
    TEST_ASSERT_EQUAL_INT(DS_ST_STALE, ds_tm_meta(&s_m, "mail")->status);
    TEST_ASSERT_EQUAL_STRING("Thunderbird: brak po\xc5\x82\xc4\x85" "czenia z rozszerzeniem",
                             ds_tm_meta(&s_m, "mail")->error);
    TEST_ASSERT_EQUAL_INT32(27, DS_TM_MAIL(&s_m)->unread_total);
    TEST_ASSERT_EQUAL_INT32(27, ds_model_count(&s_m, "mail"));

    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_sample("topic_chat_error.json"));
    TEST_ASSERT_EQUAL_INT(DS_ST_ERROR, ds_tm_meta(&s_m, "chat")->status);
    TEST_ASSERT_EQUAL_STRING("Google: HTTP 401", ds_tm_meta(&s_m, "chat")->error);
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "chat"), "chat");
    TEST_ASSERT_EQUAL_INT32(-1, ds_model_count(&s_m, "chat"));

    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_sample("topic_tasks_disabled.json"));
    TEST_ASSERT_EQUAL_INT(DS_ST_DISABLED, ds_tm_meta(&s_m, "tasks")->status);
    TEST_ASSERT_EQUAL_STRING("Brak sekcji tasks w config.yaml", ds_tm_meta(&s_m, "tasks")->error);
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "tasks"), "tasks");
}

static void test_topic_ok_samples(void)
{
    static const struct {
        const char *file;
        ds_topic_t t;
    } k[] = {
        {"topic_bitbucket_ok.json", DS_T_BITBUCKET},
        {"topic_calendar_ok.json", DS_T_CALENDAR},
        {"topic_chat_ok.json", DS_T_CHAT},
        {"topic_claude_sessions_ok.json", DS_T_CLAUDE_SESSIONS},
        {"topic_claude_usage_ok.json", DS_T_CLAUDE_USAGE},
        {"topic_clock_ok.json", DS_T_CLOCK},
        {"topic_health_ok.json", DS_T_HEALTH},
        {"topic_jira_ok.json", DS_T_JIRA},
        {"topic_macros_ok.json", DS_T_MACROS},
        {"topic_mail_ok.json", DS_T_MAIL},
        {"topic_media_ok.json", DS_T_MEDIA},
        {"topic_messengers_ok.json", DS_T_MESSENGERS},
        {"topic_mic_ok.json", DS_T_MIC},
        {"topic_tasks_ok.json", DS_T_TASKS},
        {"topic_weather_ok.json", DS_T_WEATHER},
        {"topic_session_ok.json", DS_T_SESSION},
        {"topic_system_ok.json", DS_T_SYSTEM},
        {"topic_discord_ok.json", DS_T_DISCORD},
        {"topic_codex_sessions_ok.json", DS_T_CODEX_SESSIONS},
        {"topic_codex_usage_ok.json", DS_T_CODEX_USAGE},
        {"topic_codex_usage_weekly_only.json", DS_T_CODEX_USAGE},
    };
    load_active();
    for (size_t i = 0; i < sizeof(k) / sizeof(k[0]); i++) {
        TEST_ASSERT_EQUAL_INT_MESSAGE(DS_MSG_TOPIC, apply_sample(k[i].file), k[i].file);
        TEST_ASSERT_EQUAL_HEX64_MESSAGE(DS_TM_BIT(&s_m, k[i].t), s_changed, k[i].file);
        TEST_ASSERT_EQUAL_INT_MESSAGE(DS_ST_OK, ds_tm_meta(&s_m, ds_topic_name(k[i].t))->status, k[i].file);
    }
    TEST_ASSERT_TRUE(ds_model_active(&s_m));

    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_sample("topic_media_unavailable.json"));
    TEST_ASSERT_FALSE(DS_TM_MEDIA(&s_m)->available);
    TEST_ASSERT_EQUAL_STRING("stopped", DS_TM_MEDIA(&s_m)->status);
    TEST_ASSERT_EQUAL_STRING("", DS_TM_MEDIA(&s_m)->title);
    TEST_ASSERT_EQUAL_STRING("", DS_TM_MEDIA(&s_m)->art_url);
}

/* --- events ------------------------------------------------------------- */

static void test_events(void)
{
    load_active();

    TEST_ASSERT_EQUAL_INT(DS_MSG_EVENT, apply_sample("event_new_item.json"));
    TEST_ASSERT_EQUAL_HEX64(0, s_changed);
    TEST_ASSERT_EQUAL_INT(DS_EV_NEW_ITEM, s_ev.kind);
    TEST_ASSERT_EQUAL_STRING("jira", s_ev.topic);
    TEST_ASSERT_EQUAL_STRING("DEMO-413", s_ev.id);
    TEST_ASSERT_EQUAL_STRING("Nowy b\xc5\x82\xc4\x85" "d w eksporcie faktur", s_ev.title);
    TEST_ASSERT_EQUAL_INT32(1, s_ev.count);

    TEST_ASSERT_EQUAL_INT(DS_MSG_EVENT, apply_sample("event_new_item_count.json"));
    TEST_ASSERT_EQUAL_INT(DS_EV_NEW_ITEM, s_ev.kind);
    TEST_ASSERT_EQUAL_STRING("mail", s_ev.topic);
    TEST_ASSERT_EQUAL_STRING("", s_ev.id);
    TEST_ASSERT_EQUAL_STRING("", s_ev.title);
    TEST_ASSERT_EQUAL_INT32(7, s_ev.count);

    TEST_ASSERT_EQUAL_INT(DS_MSG_EVENT, apply_sample("event_meeting_soon.json"));
    TEST_ASSERT_EQUAL_INT(DS_EV_MEETING_SOON, s_ev.kind);
    TEST_ASSERT_EQUAL_STRING("ev-002", s_ev.event_id);
    TEST_ASSERT_EQUAL_STRING("Przegl\xc4\x85" "d architektury", s_ev.title);
    TEST_ASSERT_EQUAL_INT32(300, s_ev.starts_in_s);

    TEST_ASSERT_EQUAL_INT(DS_MSG_EVENT, apply_sample("event_claude_finished.json"));
    TEST_ASSERT_EQUAL_INT(DS_EV_CLAUDE_FINISHED, s_ev.kind);
    TEST_ASSERT_EQUAL_STRING("sess-a1", s_ev.id);
    TEST_ASSERT_EQUAL_STRING("demo-api", s_ev.project);

    TEST_ASSERT_EQUAL_INT(DS_MSG_EVENT, apply_sample("event_claude_needs_input.json"));
    TEST_ASSERT_EQUAL_INT(DS_EV_CLAUDE_NEEDS_INPUT, s_ev.kind);
    TEST_ASSERT_EQUAL_STRING("sess-b2", s_ev.id);
    TEST_ASSERT_EQUAL_STRING("demo-ui", s_ev.project);

    TEST_ASSERT_EQUAL_INT(DS_MSG_EVENT, apply_sample("event_macro_finished.json"));
    TEST_ASSERT_EQUAL_INT(DS_EV_MACRO_FINISHED, s_ev.kind);
    TEST_ASSERT_EQUAL_STRING("startup", s_ev.macro_id);
    TEST_ASSERT_TRUE(s_ev.ok);

    TEST_ASSERT_EQUAL_INT(DS_MSG_EVENT, apply_sample("event_macro_finished_locked.json"));
    TEST_ASSERT_EQUAL_INT(DS_EV_MACRO_FINISHED, s_ev.kind);
    TEST_ASSERT_EQUAL_STRING("startup", s_ev.macro_id);
    TEST_ASSERT_TRUE(s_ev.ok);

    TEST_ASSERT_EQUAL_INT(DS_MSG_EVENT, apply_sample("event_meet_autojoin_failed.json"));
    TEST_ASSERT_EQUAL_INT(DS_EV_MEET_AUTOJOIN_FAILED, s_ev.kind);
    TEST_ASSERT_EQUAL_STRING("ev-001", s_ev.event_id);
    TEST_ASSERT_EQUAL_STRING("no_result", s_ev.reason);

    TEST_ASSERT_EQUAL_INT(DS_MSG_EVENT,
                          apply("{\"v\":1,\"type\":\"event\",\"kind\":\"future.kind\",\"data\":{}}"));
    TEST_ASSERT_EQUAL_INT(DS_EV_OTHER, s_ev.kind);
    TEST_ASSERT_EQUAL_INT(DS_MSG_EVENT, apply("{\"v\":1,\"type\":\"event\",\"kind\":\"new_item\"}"));
    TEST_ASSERT_EQUAL_INT(DS_EV_NEW_ITEM, s_ev.kind);
    TEST_ASSERT_EQUAL_STRING("", s_ev.topic);

    TEST_ASSERT_EQUAL_INT(DS_MSG_EVENT, apply_sample("event_session_changed.json"));
    TEST_ASSERT_EQUAL_INT(DS_EV_SESSION_CHANGED, s_ev.kind);
    TEST_ASSERT_EQUAL_STRING("locked", s_ev.state);
}

static void test_events_locked_lose_content(void)
{
    TEST_ASSERT_EQUAL_INT(DS_MSG_SNAPSHOT, apply_sample("snapshot_locked.json"));

    TEST_ASSERT_EQUAL_INT(DS_MSG_EVENT, apply_sample("event_new_item.json"));
    TEST_ASSERT_EQUAL_STRING("jira", s_ev.topic);
    TEST_ASSERT_EQUAL_STRING("", s_ev.id);
    TEST_ASSERT_EQUAL_STRING("", s_ev.title);
    TEST_ASSERT_EQUAL_INT32(1, s_ev.count);

    TEST_ASSERT_EQUAL_INT(DS_MSG_EVENT, apply_sample("event_meeting_soon.json"));
    TEST_ASSERT_EQUAL_STRING("", s_ev.event_id);
    TEST_ASSERT_EQUAL_STRING("", s_ev.title);
    TEST_ASSERT_EQUAL_INT32(300, s_ev.starts_in_s);

    TEST_ASSERT_EQUAL_INT(DS_MSG_EVENT, apply_sample("event_meeting_soon_locked.json"));
    TEST_ASSERT_EQUAL_INT(DS_EV_MEETING_SOON, s_ev.kind);
    TEST_ASSERT_EQUAL_INT32(300, s_ev.starts_in_s);

    TEST_ASSERT_EQUAL_INT(DS_MSG_EVENT, apply_sample("event_claude_finished.json"));
    TEST_ASSERT_EQUAL_STRING("", s_ev.id);
    TEST_ASSERT_EQUAL_STRING("", s_ev.project);

    TEST_ASSERT_EQUAL_INT(DS_MSG_EVENT, apply_sample("event_meet_autojoin_failed.json"));
    TEST_ASSERT_EQUAL_STRING("", s_ev.event_id);
    TEST_ASSERT_EQUAL_STRING("", s_ev.reason);

    TEST_ASSERT_EQUAL_INT(DS_MSG_EVENT, apply_sample("event_macro_finished.json"));
    TEST_ASSERT_EQUAL_STRING("startup", s_ev.macro_id);
    TEST_ASSERT_TRUE(s_ev.ok);
}

/* --- lock --------------------------------------------------------------- */

static const char *k_session_locked_topic =
    "{\"v\":1,\"type\":\"topic\",\"name\":\"session\",\"state\":{\"status\":\"ok\","
    "\"updated_at\":\"2026-10-06T09:41:20+02:00\",\"error\":null,"
    "\"data\":{\"state\":\"locked\",\"since\":\"2026-10-06T09:41:20+02:00\"}}}";

static void test_lock_clears_content(void)
{
    load_active();
    TEST_ASSERT_EQUAL_INT(DS_MSG_EVENT, apply_sample("event_session_changed.json"));
    TEST_ASSERT_FALSE(ds_model_active(&s_m));
    TEST_ASSERT_EQUAL_HEX64(ds_model_content_mask(&s_m) | DS_TM_BIT(&s_m, DS_T_SESSION), s_changed);
    assert_content_cleared();

    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply(k_session_locked_topic));
    TEST_ASSERT_FALSE(ds_model_active(&s_m));
    TEST_ASSERT_EQUAL_STRING("locked", DS_TM_SESSION(&s_m)->state);
    assert_content_cleared();
    for (int t = 0; t < DS_T__COUNT; t++) {
        if (t != DS_T_CLOCK && t != DS_T_SESSION && t != DS_T_WEATHER) {
            TEST_ASSERT_EQUAL_INT(DS_ST_NONE, ds_tm_meta(&s_m, ds_topic_name((ds_topic_t)t))->status);
        }
    }
    TEST_ASSERT_EQUAL_STRING("09:41", DS_TM_CLOCK(&s_m)->time);
}

static void test_session_topic_alone_clears_content(void)
{
    load_active();
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply(k_session_locked_topic));
    TEST_ASSERT_EQUAL_HEX64(ds_model_content_mask(&s_m) | DS_TM_BIT(&s_m, DS_T_SESSION), s_changed);
    assert_content_cleared();
}

static void test_session_stale_or_unknown_clears_content(void)
{
    load_active();
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC,
                          apply("{\"v\":1,\"type\":\"topic\",\"name\":\"session\",\"state\":{"
                                "\"status\":\"stale\",\"data\":{\"state\":\"active\"}}}"));
    TEST_ASSERT_FALSE(ds_model_active(&s_m));
    assert_content_cleared();

    load_active();
    TEST_ASSERT_EQUAL_INT(DS_MSG_SNAPSHOT,
                          apply("{\"v\":1,\"type\":\"snapshot\",\"topics\":{\"session\":{"
                                "\"status\":\"ok\",\"data\":{\"state\":\"unknown\"}}}}"));
    assert_content_cleared();
}

static void test_content_while_locked_is_not_stored(void)
{
    /* Fail-closed: topic content on lock (daemon error) does not reach the model. */
    TEST_ASSERT_EQUAL_INT(DS_MSG_SNAPSHOT, apply_sample("snapshot_locked.json"));
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_sample("topic_mail_ok.json"));
    TEST_ASSERT_EQUAL_INT(DS_ST_REDACTED, ds_tm_meta(&s_m, "mail")->status);
    TEST_ASSERT_EQUAL_INT32(-1, ds_tm_meta(&s_m, "mail")->redacted_count);
    assert_content_cleared();

    /* The same active snapshot without a session, on lock: content does not reach it either. */
    char *json = ds_samples_load("snapshot_active.json");
    TEST_ASSERT_NOT_NULL(json);
    char *session = strstr(json, "\"session\"");
    TEST_ASSERT_NOT_NULL(session);
    memcpy(session, "\"sessioX\"", 9);
    TEST_ASSERT_EQUAL_INT(DS_MSG_SNAPSHOT, apply(json));
    free(json);
    TEST_ASSERT_FALSE(ds_model_active(&s_m));
    assert_content_cleared();
    TEST_ASSERT_EQUAL_INT(DS_ST_OK, ds_tm_meta(&s_m, "health")->status);
}

/* --- hello, error, action_result ---------------------------------------- */

static void test_hello_and_error(void)
{
    TEST_ASSERT_EQUAL_INT(DS_MSG_HELLO, apply_sample("hello.json"));
    TEST_ASSERT_EQUAL_HEX64(0, s_changed);
    TEST_ASSERT_EQUAL_INT(DS_MSG_ERROR, apply_sample("error.json"));
    TEST_ASSERT_EQUAL_HEX64(0, s_changed);
}

static void test_action_results(void)
{
    load_active();

    TEST_ASSERT_EQUAL_INT(DS_MSG_ACTION_RESULT, apply_sample("action_result_ok.json"));
    TEST_ASSERT_EQUAL_HEX64(0, s_changed);
    TEST_ASSERT_EQUAL_STRING("a-100", s_res.id);
    TEST_ASSERT_TRUE(s_res.ok);
    TEST_ASSERT_EQUAL_STRING("", s_res.error_code);
    TEST_ASSERT_NOT_NULL(s_res.result_json);
    cJSON *result = cJSON_Parse(s_res.result_json);
    TEST_ASSERT_NOT_NULL(result);
    TEST_ASSERT_EQUAL_INT(3, cJSON_GetArraySize(cJSON_GetObjectItemCaseSensitive(result, "transitions")));
    cJSON_Delete(result);

    TEST_ASSERT_EQUAL_INT(DS_MSG_ACTION_RESULT, apply_sample("action_result_error.json"));
    TEST_ASSERT_EQUAL_STRING("a-102", s_res.id);
    TEST_ASSERT_FALSE(s_res.ok);
    TEST_ASSERT_EQUAL_STRING("locked", s_res.error_code);
    TEST_ASSERT_EQUAL_STRING("Komputer jest zablokowany", s_res.error_message);
    TEST_ASSERT_NULL(s_res.result_json);

    TEST_ASSERT_EQUAL_INT(DS_MSG_ACTION_RESULT, apply_sample("action_result_standup.json"));
    TEST_ASSERT_TRUE(s_res.ok);
    TEST_ASSERT_NOT_NULL(strstr(s_res.result_json, "\"text\":\"Standup"));

    /* A result without an id cannot be matched: ignored. */
    TEST_ASSERT_EQUAL_INT(DS_MSG_IGNORED,
                          apply("{\"v\":1,\"type\":\"action_result\",\"ok\":true,\"result\":{}}"));
    TEST_ASSERT_NULL(s_res.result_json);
    /* ok other than true is an error; result on error is not returned. */
    TEST_ASSERT_EQUAL_INT(DS_MSG_ACTION_RESULT,
                          apply("{\"v\":1,\"type\":\"action_result\",\"id\":\"a1\",\"ok\":1,"
                                "\"result\":{\"x\":1},\"error\":5}"));
    TEST_ASSERT_FALSE(s_res.ok);
    TEST_ASSERT_NULL(s_res.result_json);
    TEST_ASSERT_EQUAL_STRING("", s_res.error_code);

    /* NULL outputs are allowed. */
    ds_model_t *m = &s_m;
    char *json = ds_samples_load("action_result_ok.json");
    TEST_ASSERT_EQUAL_INT(DS_MSG_ACTION_RESULT, ds_proto_apply(m, json, strlen(json), NULL, NULL, NULL));
    const char *empty = "{\"v\":1,\"type\":\"snapshot\",\"topics\":{}}";
    TEST_ASSERT_EQUAL_INT(DS_MSG_SNAPSHOT, ds_proto_apply(m, empty, strlen(empty), NULL, NULL, NULL));
    free(json);
}

/* --- robustness (Review Focus 1) ----------------------------------------- */

static void expect_ignored_len(const char *json, size_t len)
{
    ds_model_deinit(&s_before);
    TEST_ASSERT_TRUE(ds_model_copy(&s_before, &s_m));
    TEST_ASSERT_EQUAL_INT(DS_MSG_IGNORED, apply_len(json, len));
    TEST_ASSERT_EQUAL_HEX64(0, s_changed);
    TEST_ASSERT_NULL(s_res.result_json);
    TEST_ASSERT_TRUE(ds_model_equal(&s_before, &s_m));
}

static void expect_ignored(const char *json)
{
    expect_ignored_len(json, strlen(json));
}

static void test_bad_envelopes_ignored(void)
{
    load_active();
    expect_ignored_len(NULL, 0);
    expect_ignored_len(NULL, 10);
    expect_ignored("");
    expect_ignored("[]");
    expect_ignored("{}");
    expect_ignored("null");
    expect_ignored("42");
    expect_ignored("\"snapshot\"");
    expect_ignored("{\"v\":1,");
    expect_ignored("{\"v\":2,\"type\":\"topic\",\"name\":\"mail\",\"state\":{\"status\":\"error\"}}");
    expect_ignored("{\"v\":\"1\",\"type\":\"topic\",\"name\":\"mail\",\"state\":{\"status\":\"error\"}}");
    expect_ignored("{\"v\":1.5,\"type\":\"hello\"}");
    expect_ignored("{\"type\":\"topic\",\"name\":\"mail\",\"state\":{\"status\":\"error\"}}");
    expect_ignored("{\"v\":1,\"name\":\"mail\",\"state\":{\"status\":\"error\"}}");
    expect_ignored("{\"v\":1,\"type\":5}");
    expect_ignored("{\"v\":1,\"type\":\"surprise\"}");
    expect_ignored("{\"v\":1,\"type\":\"action\",\"id\":\"x\",\"name\":\"mail.open\"}");
    expect_ignored("{\"v\":1,\"type\":\"topic\",\"name\":\"weather2\",\"state\":{\"status\":\"error\"}}");
    expect_ignored("{\"v\":1,\"type\":\"topic\",\"name\":7,\"state\":{\"status\":\"error\"}}");
    expect_ignored("{\"v\":1,\"type\":\"topic\",\"name\":\"mail\"}");
    expect_ignored("{\"v\":1,\"type\":\"topic\",\"name\":\"mail\",\"state\":[]}");
    expect_ignored("{\"v\":1,\"type\":\"topic\",\"name\":\"mail\",\"state\":{\"status\":\"weird\"}}");
    expect_ignored("{\"v\":1,\"type\":\"topic\",\"name\":\"mail\",\"state\":{\"status\":null}}");
    expect_ignored("{\"v\":1,\"type\":\"snapshot\",\"topics\":[]}");
    expect_ignored("{\"v\":1,\"type\":\"snapshot\"}");
    expect_ignored("{\"v\":1,\"type\":\"event\",\"data\":{}}");
    expect_ignored("{\"v\":1,\"type\":\"event\",\"kind\":null}");
    /* Length shorter than the string: a truncated frame. */
    expect_ignored_len("{\"v\":1,\"type\":\"topic\",\"name\":\"mail\",\"state\":{\"status\":\"error\"}}", 40);
    TEST_ASSERT_TRUE(ds_model_active(&s_m));
}

static void test_frame_without_nul_terminator(void)
{
    /* Buffer without a NUL at the end (like a WS frame): the parser does not read past len (ASan). */
    const char *src = "{\"v\":1,\"type\":\"topic\",\"name\":\"mic\",\"state\":{\"status\":\"ok\","
                      "\"data\":{\"muted\":true,\"source\":\"abc\"}}}";
    size_t len = strlen(src);
    char *buf = malloc(len);
    TEST_ASSERT_NOT_NULL(buf);
    memcpy(buf, src, len);
    load_active();
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_len(buf, len));
    TEST_ASSERT_TRUE(DS_TM_MIC(&s_m)->muted);
    TEST_ASSERT_EQUAL_STRING("abc", DS_TM_MIC(&s_m)->source);
    free(buf);
}

static void test_unknown_topic_in_snapshot_skipped(void)
{
    load_active();
    TEST_ASSERT_EQUAL_INT(DS_MSG_SNAPSHOT,
                          apply("{\"v\":1,\"type\":\"snapshot\",\"extra\":1,\"topics\":{"
                                "\"nope\":{\"status\":\"ok\"},\"mail\":[],\"chat\":{\"status\":\"x\"},"
                                "\"mic\":{\"status\":\"ok\",\"data\":{\"muted\":true},\"more\":1}}}"));
    TEST_ASSERT_EQUAL_HEX64(DS_TM_BIT(&s_m, DS_T_MIC), s_changed);
    TEST_ASSERT_TRUE(DS_TM_MIC(&s_m)->muted);
    TEST_ASSERT_EQUAL_UINT8(20, DS_TM_MAIL(&s_m)->n_messages);
    TEST_ASSERT_EQUAL_INT32(6, DS_TM_CHAT(&s_m)->unread_total);
}

static void test_wrong_field_types_give_zero(void)
{
    load_active();
    TEST_ASSERT_EQUAL_INT(
        DS_MSG_TOPIC,
        apply("{\"v\":1,\"type\":\"topic\",\"name\":\"mail\",\"state\":{\"status\":\"ok\",\"data\":{"
              "\"unread_total\":4,\"accounts\":{\"id\":\"x\"},\"unknown\":[1,2],"
              "\"messages\":[{\"id\":\"m1\",\"from\":123,\"subject\":null,\"account_id\":[\"a\"],"
              "\"received_at\":17},\"text\",null,[],{\"id\":{\"x\":1},\"subject\":\"S\","
              "\"received_at\":\"jutro\"}]}}}"));
    TEST_ASSERT_EQUAL_INT(DS_ST_OK, ds_tm_meta(&s_m, "mail")->status);
    TEST_ASSERT_EQUAL_INT32(4, DS_TM_MAIL(&s_m)->unread_total);
    TEST_ASSERT_EQUAL_UINT8(0, DS_TM_MAIL(&s_m)->n_accounts);
    TEST_ASSERT_EQUAL_UINT8(2, DS_TM_MAIL(&s_m)->n_messages);
    TEST_ASSERT_EQUAL_STRING("m1", DS_TM_MAIL(&s_m)->messages[0].id);
    TEST_ASSERT_EQUAL_STRING("", DS_TM_MAIL(&s_m)->messages[0].from);
    TEST_ASSERT_EQUAL_STRING("", DS_TM_MAIL(&s_m)->messages[0].subject);
    TEST_ASSERT_EQUAL_STRING("", DS_TM_MAIL(&s_m)->messages[0].account_id);
    TEST_ASSERT_EQUAL_INT64(0, DS_TM_MAIL(&s_m)->messages[0].received_at);
    TEST_ASSERT_EQUAL_STRING("", DS_TM_MAIL(&s_m)->messages[1].id);
    TEST_ASSERT_EQUAL_STRING("S", DS_TM_MAIL(&s_m)->messages[1].subject);
    TEST_ASSERT_EQUAL_INT64(0, DS_TM_MAIL(&s_m)->messages[1].received_at);
    TEST_ASSERT_EQUAL_INT32(4, ds_model_count(&s_m, "mail"));

    /* Bad numbers: text, fraction, out of range, negative counter. */
    TEST_ASSERT_EQUAL_INT(
        DS_MSG_TOPIC,
        apply("{\"v\":1,\"type\":\"topic\",\"name\":\"weather\",\"state\":{\"status\":\"ok\",\"data\":{"
              "\"temp_c\":\"13\",\"apparent_c\":1e999,\"weather_code\":2.5,\"is_day\":1,"
              "\"wind_kmh\":-1e308,\"today\":[],\"hours\":[{\"time\":5,\"weather_code\":1e300,"
              "\"precip_prob_pct\":-2147483649,\"temp_c\":true}]}}}"));
    TEST_ASSERT_TRUE(DS_TM_WEATHER(&s_m)->temp_c == 0.0);
    TEST_ASSERT_TRUE(DS_TM_WEATHER(&s_m)->apparent_c == 0.0);
    TEST_ASSERT_EQUAL_INT32(0, DS_TM_WEATHER(&s_m)->weather_code);
    TEST_ASSERT_FALSE(DS_TM_WEATHER(&s_m)->is_day);
    TEST_ASSERT_TRUE(DS_TM_WEATHER(&s_m)->wind_kmh == -1e308);
    TEST_ASSERT_EQUAL_UINT8(1, DS_TM_WEATHER(&s_m)->n_hours);
    TEST_ASSERT_EQUAL_INT32(0, DS_TM_WEATHER(&s_m)->hours[0].weather_code);
    TEST_ASSERT_EQUAL_INT32(0, DS_TM_WEATHER(&s_m)->hours[0].precip_prob_pct);

    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC,
                          apply("{\"v\":1,\"type\":\"topic\",\"name\":\"mail\",\"state\":{\"status\":"
                                "\"ok\",\"data\":{\"unread_total\":-3}}}"));
    TEST_ASSERT_EQUAL_INT32(-1, ds_model_count(&s_m, "mail"));
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC,
                          apply("{\"v\":1,\"type\":\"topic\",\"name\":\"mail\",\"state\":{\"status\":"
                                "\"ok\",\"data\":{\"unread_total\":\"27\"}}}"));
    TEST_ASSERT_EQUAL_INT32(-1, ds_model_count(&s_m, "mail"));
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC,
                          apply("{\"v\":1,\"type\":\"topic\",\"name\":\"jira\",\"state\":{\"status\":"
                                "\"ok\",\"data\":{\"issues\":[],\"counts\":{\"A\":1,\"B\":\"2\"}}}}"));
    TEST_ASSERT_EQUAL_INT32(-1, ds_model_count(&s_m, "jira"));
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC,
                          apply("{\"v\":1,\"type\":\"topic\",\"name\":\"jira\",\"state\":{\"status\":"
                                "\"ok\",\"data\":{\"counts\":{\"A\":2147483647,\"B\":1}}}}"));
    TEST_ASSERT_EQUAL_INT32(-1, ds_model_count(&s_m, "jira"));
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC,
                          apply("{\"v\":1,\"type\":\"topic\",\"name\":\"messengers\",\"state\":{"
                                "\"status\":\"ok\",\"data\":{\"messenger\":{\"unread\":2}}}}"));
    TEST_ASSERT_EQUAL_INT32(-1, ds_model_count(&s_m, "messengers"));
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC,
                          apply("{\"v\":1,\"type\":\"topic\",\"name\":\"bitbucket\",\"state\":{"
                                "\"status\":\"ok\",\"data\":{\"reviews\":{}}}}"));
    TEST_ASSERT_EQUAL_INT32(-1, ds_model_count(&s_m, "bitbucket"));

    /* data: null with ok: topic without data, counter unknown. */
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC,
                          apply("{\"v\":1,\"type\":\"topic\",\"name\":\"chat\",\"state\":{\"status\":"
                                "\"ok\",\"data\":null}}"));
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "chat"), "chat");
    TEST_ASSERT_EQUAL_INT32(-1, ds_model_count(&s_m, "chat"));
}

static void test_redacted_counts(void)
{
    TEST_ASSERT_EQUAL_INT(DS_MSG_SNAPSHOT, apply_sample("snapshot_locked.json"));
    static const char *bad[] = {"-3", "\"5\"", "1.5", "null", "1e20", "[]", "true"};
    for (size_t i = 0; i < sizeof(bad) / sizeof(bad[0]); i++) {
        char json[256];
        snprintf(json, sizeof(json),
                 "{\"v\":1,\"type\":\"topic\",\"name\":\"mail\",\"state\":{\"status\":\"redacted\","
                 "\"data\":{\"count\":%s}}}",
                 bad[i]);
        TEST_ASSERT_EQUAL_INT_MESSAGE(DS_MSG_TOPIC, apply(json), bad[i]);
        TEST_ASSERT_EQUAL_INT32_MESSAGE(-1, ds_tm_meta(&s_m, "mail")->redacted_count, bad[i]);
        TEST_ASSERT_EQUAL_INT32(-1, ds_model_count(&s_m, "mail"));
    }
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC,
                          apply("{\"v\":1,\"type\":\"topic\",\"name\":\"mail\",\"state\":{\"status\":"
                                "\"redacted\",\"data\":{\"count\":0}}}"));
    TEST_ASSERT_EQUAL_INT32(0, ds_model_count(&s_m, "mail"));
    /* redacted with content next to the counter: content does not reach the model. */
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC,
                          apply("{\"v\":1,\"type\":\"topic\",\"name\":\"mail\",\"state\":{\"status\":"
                                "\"redacted\",\"data\":{\"count\":2,\"unread_total\":2,\"messages\":"
                                "[{\"subject\":\"tajne\"}]}}}"));
    TEST_ASSERT_EQUAL_INT32(2, ds_model_count(&s_m, "mail"));
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "mail"), "mail");
}

/* Frame with a "pad" field of a given text length: {"v":1,"type":"topic",...,"pad":"aaa…"}. */
static char *frame_with_pad(const char *prefix, size_t pad, const char *suffix, size_t *len)
{
    size_t lp = strlen(prefix), ls = strlen(suffix);
    char *buf = malloc(lp + pad + ls + 1);
    TEST_ASSERT_NOT_NULL(buf);
    memcpy(buf, prefix, lp);
    memset(buf + lp, 'a', pad);
    memcpy(buf + lp + pad, suffix, ls + 1);
    *len = lp + pad + ls;
    return buf;
}

static void test_large_frames(void)
{
    load_active();
    const char *prefix = "{\"v\":1,\"type\":\"topic\",\"name\":\"mic\",\"state\":{\"status\":\"ok\","
                         "\"data\":{\"muted\":true,\"source\":\"";
    const char *suffix = "\"}}}";
    size_t len;

    /* A 300 KB frame: ignored without parsing. */
    char *json = frame_with_pad(prefix, 300 * 1024, suffix, &len);
    expect_ignored_len(json, len);
    free(json);

    /* A 1 MB string in a field: frame too large, ignored. */
    json = frame_with_pad(prefix, 1024 * 1024, suffix, &len);
    expect_ignored_len(json, len);
    free(json);

    /* A frame of exactly 256 KB: loaded, string trimmed to the buffer. */
    json = frame_with_pad(prefix, DS_PROTO_MAX_FRAME - strlen(prefix) - strlen(suffix), suffix, &len);
    TEST_ASSERT_EQUAL_size_t(DS_PROTO_MAX_FRAME, len);
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_len(json, len));
    free(json);
    TEST_ASSERT_TRUE(DS_TM_MIC(&s_m)->muted);
    TEST_ASSERT_EQUAL_size_t(DS_STR_TEXT - 1, strlen(DS_TM_MIC(&s_m)->source));
    TEST_ASSERT_EQUAL_STRING(ELLIPSIS, DS_TM_MIC(&s_m)->source + DS_STR_TEXT - 4);

    /* One frame over the limit: ignored. */
    json = frame_with_pad(prefix, DS_PROTO_MAX_FRAME + 1 - strlen(prefix) - strlen(suffix), suffix, &len);
    expect_ignored_len(json, len);
    free(json);
}

static void test_long_list_trimmed(void)
{
    load_active();
    const char *prefix = "{\"v\":1,\"type\":\"topic\",\"name\":\"bitbucket\",\"state\":{\"status\":"
                         "\"ok\",\"data\":{\"reviews\":[";
    const char *item = "{\"id\":\"r#1\"},";
    size_t n = 10000;
    size_t lp = strlen(prefix), li = strlen(item);
    char *json = malloc(lp + n * li + 16);
    TEST_ASSERT_NOT_NULL(json);
    memcpy(json, prefix, lp);
    for (size_t i = 0; i < n; i++) {
        memcpy(json + lp + i * li, item, li);
    }
    strcpy(json + lp + n * li - 1, "]}}}");
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply(json));
    free(json);
    TEST_ASSERT_EQUAL_UINT8(DS_MAX_ITEMS, DS_TM_BITBUCKET(&s_m)->n_reviews);
    TEST_ASSERT_EQUAL_STRING("r#1", DS_TM_BITBUCKET(&s_m)->reviews[DS_MAX_ITEMS - 1].id);
    /* Counter as in the daemon: length of the list from the protocol, not the trimmed one. */
    TEST_ASSERT_EQUAL_INT32(10000, ds_model_count(&s_m, "bitbucket"));

    /* Lists with other limits. */
    char buf[4096];
    size_t pos = (size_t)snprintf(buf, sizeof(buf),
                                  "{\"v\":1,\"type\":\"topic\",\"name\":\"macros\",\"state\":{"
                                  "\"status\":\"ok\",\"data\":{\"macros\":[");
    for (int i = 0; i < 40; i++) {
        pos += (size_t)snprintf(buf + pos, sizeof(buf) - pos, "%s{\"id\":\"m%d\"}", i ? "," : "", i);
    }
    snprintf(buf + pos, sizeof(buf) - pos, "]}}}");
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply(buf));
    TEST_ASSERT_EQUAL_UINT8(DS_MAX_MACROS, DS_TM_MACROS(&s_m)->n_macros);
    TEST_ASSERT_EQUAL_UINT8(24, DS_TM_MACROS(&s_m)->n_macros);
    TEST_ASSERT_EQUAL_STRING("m23", DS_TM_MACROS(&s_m)->macros[DS_MAX_MACROS - 1].id);
}

static void test_deep_nesting(void)
{
    load_active();
    const char *prefix = "{\"v\":1,\"type\":\"topic\",\"name\":\"mic\",\"state\":{\"status\":\"ok\","
                         "\"data\":{\"muted\":true,\"x\":";
    const char *suffix = "}}}";
    size_t depth = 2000;
    size_t lp = strlen(prefix), ls = strlen(suffix);
    char *json = malloc(lp + 2 * depth + ls + 1);
    TEST_ASSERT_NOT_NULL(json);
    memcpy(json, prefix, lp);
    memset(json + lp, '[', depth);
    memset(json + lp + depth, ']', depth);
    memcpy(json + lp + 2 * depth, suffix, ls + 1);
    expect_ignored(json);

    /* Nesting at the parser's limit, in an unknown field: the topic loads. */
    depth = 500;
    memcpy(json, prefix, lp);
    memset(json + lp, '[', depth);
    memset(json + lp + depth, ']', depth);
    memcpy(json + lp + 2 * depth, suffix, ls + 1);
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply(json));
    TEST_ASSERT_TRUE(DS_TM_MIC(&s_m)->muted);
    free(json);
}

static void test_invalid_utf8_and_long_ids(void)
{
    load_active();
    char json[2048];
    char long_url[DS_STR_ART_URL + 16];
    memset(long_url, 'u', sizeof(long_url) - 1);
    long_url[sizeof(long_url) - 1] = '\0';
    snprintf(json, sizeof(json),
             "{\"v\":1,\"type\":\"topic\",\"name\":\"media\",\"state\":{\"status\":\"ok\",\"data\":{"
             "\"available\":true,\"title\":\"a\xff\xc5\"}}}");
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply(json));
    TEST_ASSERT_EQUAL_STRING("a??", DS_TM_MEDIA(&s_m)->title);

    char *big = malloc(sizeof(long_url) + 256);
    TEST_ASSERT_NOT_NULL(big);
    snprintf(big, sizeof(long_url) + 256,
             "{\"v\":1,\"type\":\"topic\",\"name\":\"media\",\"state\":{\"status\":\"ok\",\"data\":{"
             "\"art_url\":\"%s\"}}}",
             long_url);
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply(big));
    /* A cover art address longer than the buffer is not trimmed, only skipped. */
    TEST_ASSERT_EQUAL_STRING("", DS_TM_MEDIA(&s_m)->art_url);
    long_url[DS_STR_ART_URL - 1] = '\0';
    snprintf(big, sizeof(long_url) + 256,
             "{\"v\":1,\"type\":\"topic\",\"name\":\"media\",\"state\":{\"status\":\"ok\",\"data\":{"
             "\"art_url\":\"%s\"}}}",
             long_url);
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply(big));
    TEST_ASSERT_EQUAL_size_t(DS_STR_ART_URL - 1, strlen(DS_TM_MEDIA(&s_m)->art_url));
    free(big);

    /* \u0000 escape and surrogates in JSON do not break the buffer. */
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC,
                          apply("{\"v\":1,\"type\":\"topic\",\"name\":\"mic\",\"state\":{\"status\":"
                                "\"ok\",\"data\":{\"source\":\"ab\\u0000cd\\ud83d\\ude00\"}}}"));
    TEST_ASSERT_EQUAL_STRING("ab", DS_TM_MIC(&s_m)->source);
}


/* --- review fixes -------------------------------------------------------- */

static const char *k_mail_state =
    "{\"status\":\"ok\",\"error\":null,\"data\":{\"unread_total\":2,\"messages\":"
    "[{\"id\":\"m1\",\"subject\":\"Tajne\"}]}}";

static void test_snapshot_bad_session_fails_closed(void)
{
    static const char *k_sessions[] = {
        "\"session\":null",
        "\"session\":[]",
        "\"session\":{\"status\":\"weird\",\"data\":{\"state\":\"active\"}}",
        "\"session\":{}",
        "\"session\":{\"data\":{\"state\":\"active\"}}",
        "\"session\":{\"status\":\"ok\",\"data\":{\"state\":\"active\"}},"
        "\"session\":{\"status\":\"ok\",\"data\":{\"state\":\"active\"}}",
    };
    for (size_t i = 0; i < sizeof(k_sessions) / sizeof(k_sessions[0]); i++) {
        load_active();
        char json[1024];
        snprintf(json, sizeof(json), "{\"v\":1,\"type\":\"snapshot\",\"topics\":{%s,\"mail\":%s}}",
                 k_sessions[i], k_mail_state);
        TEST_ASSERT_EQUAL_INT_MESSAGE(DS_MSG_SNAPSHOT, apply(json), k_sessions[i]);
        TEST_ASSERT_FALSE_MESSAGE(ds_model_active(&s_m), k_sessions[i]);
        TEST_ASSERT_EQUAL_INT_MESSAGE(DS_ST_NONE, ds_tm_meta(&s_m, "session")->status, k_sessions[i]);
        TEST_ASSERT_EQUAL_STRING("", DS_TM_SESSION(&s_m)->state);
        TEST_ASSERT_BITS_HIGH(DS_TM_BIT(&s_m, DS_T_SESSION) | ds_model_content_mask(&s_m), s_changed);
        TEST_ASSERT_EQUAL_INT(DS_ST_REDACTED, ds_tm_meta(&s_m, "mail")->status);
        TEST_ASSERT_EQUAL_INT32(-1, ds_tm_meta(&s_m, "mail")->redacted_count);
        assert_content_cleared();
        TEST_ASSERT_FALSE(model_contains("Tajne"));
    }
}

static void test_inactive_topics_always_redacted(void)
{
    TEST_ASSERT_EQUAL_INT(DS_MSG_SNAPSHOT, apply_sample("snapshot_locked.json"));
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_sample("topic_chat_error.json"));
    TEST_ASSERT_EQUAL_INT(DS_ST_REDACTED, ds_tm_meta(&s_m, "chat")->status);
    TEST_ASSERT_EQUAL_STRING("", ds_tm_meta(&s_m, "chat")->error);
    TEST_ASSERT_EQUAL_INT32(-1, ds_model_count(&s_m, "chat"));
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_sample("topic_tasks_disabled.json"));
    TEST_ASSERT_EQUAL_INT(DS_ST_REDACTED, ds_tm_meta(&s_m, "tasks")->status);
    TEST_ASSERT_EQUAL_STRING("", ds_tm_meta(&s_m, "tasks")->error);
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_sample("topic_mail_stale.json"));
    TEST_ASSERT_EQUAL_INT(DS_ST_REDACTED, ds_tm_meta(&s_m, "mail")->status);
    TEST_ASSERT_EQUAL_STRING("", ds_tm_meta(&s_m, "mail")->error);
    /* redacted with an error message: the counter stays, the message does not. */
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC,
                          apply("{\"v\":1,\"type\":\"topic\",\"name\":\"jira\",\"state\":{\"status\":"
                                "\"redacted\",\"error\":{\"message\":\"x\"},\"data\":{\"count\":4}}}"));
    TEST_ASSERT_EQUAL_INT32(4, ds_model_count(&s_m, "jira"));
    TEST_ASSERT_EQUAL_STRING("", ds_tm_meta(&s_m, "jira")->error);
    /* Visible topics keep status and message. */
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC,
                          apply("{\"v\":1,\"type\":\"topic\",\"name\":\"weather\",\"state\":{\"status\":"
                                "\"error\",\"error\":{\"message\":\"Open-Meteo: HTTP 500\"}}}"));
    TEST_ASSERT_EQUAL_INT(DS_ST_ERROR, ds_tm_meta(&s_m, "weather")->status);
    TEST_ASSERT_EQUAL_STRING("Open-Meteo: HTTP 500", ds_tm_meta(&s_m, "weather")->error);
    assert_content_cleared();
}

static void test_action_result_while_locked(void)
{
    TEST_ASSERT_EQUAL_INT(DS_MSG_SNAPSHOT, apply_sample("snapshot_locked.json"));
    TEST_ASSERT_EQUAL_INT(DS_MSG_ACTION_RESULT, apply_sample("action_result_ok.json"));
    TEST_ASSERT_EQUAL_STRING("a-100", s_res.id);
    TEST_ASSERT_TRUE(s_res.ok);
    TEST_ASSERT_NULL(s_res.result_json);
    TEST_ASSERT_EQUAL_INT(DS_MSG_ACTION_RESULT, apply_sample("action_result_error.json"));
    TEST_ASSERT_EQUAL_STRING("a-102", s_res.id);
    TEST_ASSERT_FALSE(s_res.ok);
    TEST_ASSERT_EQUAL_STRING("locked", s_res.error_code);
    TEST_ASSERT_EQUAL_STRING("", s_res.error_message);
}

static void test_null_and_zero_distinguishable(void)
{
    load_active();
    TEST_ASSERT_EQUAL_INT(
        DS_MSG_TOPIC,
        apply("{\"v\":1,\"type\":\"topic\",\"name\":\"claude_usage\",\"state\":{\"status\":\"ok\","
              "\"data\":{\"session_5h\":{\"used_pct\":null,\"resets_at\":null},"
              "\"weekly\":{\"used_pct\":0},\"stats\":null}}}"));
    TEST_ASSERT_TRUE(DS_TM_CLAUDE_USAGE(&s_m)->five_hour.present);
    TEST_ASSERT_FALSE(DS_TM_CLAUDE_USAGE(&s_m)->five_hour.has_used_pct);
    TEST_ASSERT_TRUE(DS_TM_CLAUDE_USAGE(&s_m)->weekly.has_used_pct);
    TEST_ASSERT_TRUE(DS_TM_CLAUDE_USAGE(&s_m)->weekly.used_pct == 0.0);
    TEST_ASSERT_FALSE(DS_TM_CLAUDE_USAGE(&s_m)->stats.present);

    TEST_ASSERT_EQUAL_INT(
        DS_MSG_TOPIC,
        apply("{\"v\":1,\"type\":\"topic\",\"name\":\"weather\",\"state\":{\"status\":\"ok\","
              "\"data\":{\"today\":{\"precip_prob_pct\":null},\"hours\":[{\"precip_prob_pct\":0},"
              "{\"precip_prob_pct\":null},{\"precip_prob_pct\":\"5\"}]}}}"));
    TEST_ASSERT_FALSE(DS_TM_WEATHER(&s_m)->today.has_precip_prob_pct);
    TEST_ASSERT_TRUE(DS_TM_WEATHER(&s_m)->hours[0].has_precip_prob_pct);
    TEST_ASSERT_FALSE(DS_TM_WEATHER(&s_m)->hours[1].has_precip_prob_pct);
    TEST_ASSERT_FALSE(DS_TM_WEATHER(&s_m)->hours[2].has_precip_prob_pct);
}

/* String of n characters c (static buffer, n < 2000). */
static const char *repeat(char c, size_t n)
{
    static char buf[2000];
    memset(buf, c, n);
    buf[n] = '\0';
    return buf;
}

static void test_long_ids_empty_not_truncated(void)
{
    load_active();
    char json[8192];

    /* Message id: the daemon's mail.open limit is 1063 characters kept whole, 1064 empty. */
    snprintf(json, sizeof(json),
             "{\"v\":1,\"type\":\"topic\",\"name\":\"mail\",\"state\":{\"status\":\"ok\",\"data\":{"
             "\"messages\":[{\"id\":\"%s\",\"account_id\":\"\xff\",\"subject\":\"S\"},",
             repeat('m', 1064));
    size_t pos = strlen(json);
    snprintf(json + pos, sizeof(json) - pos, "{\"id\":\"%s\",", repeat('n', 1063));
    pos = strlen(json);
    snprintf(json + pos, sizeof(json) - pos, "\"account_id\":\"%s\"}]}}}", repeat('a', DS_STR_ID));
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply(json));
    TEST_ASSERT_EQUAL_STRING("", DS_TM_MAIL(&s_m)->messages[0].id);
    TEST_ASSERT_EQUAL_STRING("", DS_TM_MAIL(&s_m)->messages[0].account_id);
    TEST_ASSERT_EQUAL_STRING("S", DS_TM_MAIL(&s_m)->messages[0].subject);
    TEST_ASSERT_EQUAL_size_t(1063, strlen(DS_TM_MAIL(&s_m)->messages[1].id));
    TEST_ASSERT_EQUAL_STRING("", DS_TM_MAIL(&s_m)->messages[1].account_id);

    /* Task id: the tasks.* limit is 401 whole, 402 empty. */
    snprintf(json, sizeof(json),
             "{\"v\":1,\"type\":\"topic\",\"name\":\"tasks\",\"state\":{\"status\":\"ok\",\"data\":{"
             "\"tasks\":[{\"id\":\"%s\",\"title\":\"T\"},",
             repeat('t', 402));
    pos = strlen(json);
    snprintf(json + pos, sizeof(json) - pos, "{\"id\":\"%s\"}]}}}", repeat('u', 401));
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply(json));
    TEST_ASSERT_EQUAL_STRING("", DS_TM_TASKS(&s_m)->tasks[0].id);
    TEST_ASSERT_EQUAL_STRING("T", DS_TM_TASKS(&s_m)->tasks[0].title);
    TEST_ASSERT_EQUAL_size_t(401, strlen(DS_TM_TASKS(&s_m)->tasks[1].id));

    /* Event id (meet.join): limit 1024 whole, 1025 empty; the same for next_id. */
    snprintf(json, sizeof(json),
             "{\"v\":1,\"type\":\"topic\",\"name\":\"calendar\",\"state\":{\"status\":\"ok\","
             "\"data\":{\"events\":[{\"id\":\"%s\"}],",
             repeat('e', 1024));
    pos = strlen(json);
    snprintf(json + pos, sizeof(json) - pos, "\"next_id\":\"%s\"}}}", repeat('f', 1024));
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply(json));
    TEST_ASSERT_EQUAL_size_t(1024, strlen(DS_TM_CALENDAR(&s_m)->events[0].id));
    TEST_ASSERT_EQUAL_size_t(1024, strlen(DS_TM_CALENDAR(&s_m)->next_id));

    snprintf(json, sizeof(json),
             "{\"v\":1,\"type\":\"event\",\"kind\":\"meeting.soon\",\"data\":{\"event_id\":\"%s\","
             "\"title\":\"M\",\"starts_in_s\":60}}",
             repeat('e', 1024));
    TEST_ASSERT_EQUAL_INT(DS_MSG_EVENT, apply(json));
    TEST_ASSERT_EQUAL_size_t(1024, strlen(s_ev.event_id));
    snprintf(json, sizeof(json),
             "{\"v\":1,\"type\":\"event\",\"kind\":\"meeting.soon\",\"data\":{\"event_id\":\"%s\","
             "\"title\":\"M\",\"starts_in_s\":60}}",
             repeat('e', 1025));
    TEST_ASSERT_EQUAL_INT(DS_MSG_EVENT, apply(json));
    TEST_ASSERT_EQUAL_STRING("", s_ev.event_id);
    TEST_ASSERT_EQUAL_STRING("M", s_ev.title);

    /* new_item with a mail message id: 1063 whole, 1064 empty. */
    snprintf(json, sizeof(json),
             "{\"v\":1,\"type\":\"event\",\"kind\":\"new_item\",\"data\":{\"topic\":\"mail\","
             "\"id\":\"%s\",\"title\":\"T\"}}",
             repeat('i', 1063));
    TEST_ASSERT_EQUAL_INT(DS_MSG_EVENT, apply(json));
    TEST_ASSERT_EQUAL_size_t(1063, strlen(s_ev.id));

    snprintf(json, sizeof(json),
             "{\"v\":1,\"type\":\"topic\",\"name\":\"jira\",\"state\":{\"status\":\"ok\",\"data\":{"
             "\"issues\":[{\"key\":\"%s\",\"summary\":\"x\"}]}}}",
             repeat('K', 1000));
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply(json));
    TEST_ASSERT_EQUAL_STRING("", DS_TM_JIRA(&s_m)->issues[0].key);
    TEST_ASSERT_EQUAL_STRING("x", DS_TM_JIRA(&s_m)->issues[0].summary);

    snprintf(json, sizeof(json),
             "{\"v\":1,\"type\":\"topic\",\"name\":\"calendar\",\"state\":{\"status\":\"ok\",\"data\":{"
             "\"events\":[{\"id\":\"%s\",\"meet_url\":\"\"},{\"id\":\"e\",\"meet_url\":null}],"
             "\"next_id\":\"%s\"}}}",
             repeat('e', 1025), repeat('e', 1025));
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply(json));
    TEST_ASSERT_EQUAL_STRING("", DS_TM_CALENDAR(&s_m)->events[0].id);
    TEST_ASSERT_EQUAL_STRING("", DS_TM_CALENDAR(&s_m)->next_id);
    TEST_ASSERT_FALSE(DS_TM_CALENDAR(&s_m)->events[0].has_meet);
    TEST_ASSERT_FALSE(DS_TM_CALENDAR(&s_m)->events[1].has_meet);

    snprintf(json, sizeof(json),
             "{\"v\":1,\"type\":\"topic\",\"name\":\"macros\",\"state\":{\"status\":\"ok\",\"data\":{"
             "\"macros\":[{\"id\":\"%s\",\"label\":\"L\"}]}}}",
             repeat('a', DS_STR_MACRO_ID));
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply(json));
    TEST_ASSERT_EQUAL_STRING("", DS_TM_MACROS(&s_m)->macros[0].id);
    TEST_ASSERT_EQUAL_STRING("L", DS_TM_MACROS(&s_m)->macros[0].label);

    snprintf(json, sizeof(json),
             "{\"v\":1,\"type\":\"event\",\"kind\":\"new_item\",\"data\":{\"topic\":\"jira\","
             "\"id\":\"%s\",\"title\":\"T\"}}",
             repeat('i', 1064));
    TEST_ASSERT_EQUAL_INT(DS_MSG_EVENT, apply(json));
    TEST_ASSERT_EQUAL_STRING("", s_ev.id);
    TEST_ASSERT_EQUAL_STRING("T", s_ev.title);

    snprintf(json, sizeof(json),
             "{\"v\":1,\"type\":\"action_result\",\"id\":\"%s\",\"ok\":true,\"result\":{}}",
             repeat('a', sizeof(s_res.id)));
    TEST_ASSERT_EQUAL_INT(DS_MSG_ACTION_RESULT, apply(json));
    TEST_ASSERT_EQUAL_STRING("", s_res.id);
    snprintf(json, sizeof(json),
             "{\"v\":1,\"type\":\"action_result\",\"id\":\"%s\",\"ok\":true,\"result\":{}}",
             repeat('a', sizeof(s_res.id) - 1));
    TEST_ASSERT_EQUAL_INT(DS_MSG_ACTION_RESULT, apply(json));
    TEST_ASSERT_EQUAL_size_t(sizeof(s_res.id) - 1, strlen(s_res.id));
}

static void test_lone_surrogate_ignored(void)
{
    load_active();
    expect_ignored("{\"v\":1,\"type\":\"topic\",\"name\":\"mic\",\"state\":{\"status\":\"ok\","
                   "\"data\":{\"source\":\"\\ud800\"}}}");
    expect_ignored("{\"v\":1,\"type\":\"topic\",\"name\":\"mic\",\"state\":{\"status\":\"ok\","
                   "\"data\":{\"source\":\"a\\ud800\\u0041\"}}}");
}

/* Privacy invariant: outside active no topic with content has data. */
static void assert_no_content_when_inactive(void)
{
    if (ds_model_active(&s_m)) {
        return;
    }
    for (int t = 0; t < DS_T__COUNT; t++) {
        if ((ds_model_content_mask(&s_m) & DS_TM_BIT(&s_m, t)) != 0 && t != DS_T_HEALTH) {
            TEST_ASSERT_NOT_EQUAL_INT(DS_ST_OK, ds_tm_meta(&s_m, ds_topic_name((ds_topic_t)t))->status);
            TEST_ASSERT_NOT_EQUAL_INT(DS_ST_STALE, ds_tm_meta(&s_m, ds_topic_name((ds_topic_t)t))->status);
        }
    }
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "mail"), "mail");
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "chat"), "chat");
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "jira"), "jira");
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "media"), "media");
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "calendar"), "calendar");
}

/* A macros topic with JSON text; result in DS_TM_MACROS(&s_m)-> */
static void apply_macros(const char *data_json)
{
    static char big[8192];
    snprintf(big, sizeof(big),
             "{\"v\":1,\"type\":\"topic\",\"name\":\"macros\",\"state\":{\"status\":\"ok\",\"data\":%s}}",
             data_json);
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply(big));
}

static void test_macros_topic_sample(void)
{
    load_active();
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_sample("topic_macros_ok.json"));
    TEST_ASSERT_EQUAL_HEX64(DS_TM_BIT(&s_m, DS_T_MACROS), s_changed);
    check_macros_sample();
}

static void test_macros_favorites_edge_cases(void)
{
    load_active();

    /* Older daemon: without icon, color and favorites. */
    apply_macros("{\"macros\":[{\"id\":\"a\",\"label\":\"A\"}]}");
    TEST_ASSERT_EQUAL_UINT8(1, DS_TM_MACROS(&s_m)->n_macros);
    TEST_ASSERT_EQUAL_STRING("", DS_TM_MACROS(&s_m)->macros[0].icon);
    TEST_ASSERT_EQUAL_STRING("", DS_TM_MACROS(&s_m)->macros[0].color);
    TEST_ASSERT_FALSE(DS_TM_MACROS(&s_m)->favorites_present);
    TEST_ASSERT_EQUAL_UINT8(0, DS_TM_MACROS(&s_m)->n_favorites);

    /* Explicit empty list. */
    apply_macros("{\"macros\":[{\"id\":\"a\"}],\"favorites\":[]}");
    TEST_ASSERT_TRUE(DS_TM_MACROS(&s_m)->favorites_present);
    TEST_ASSERT_EQUAL_UINT8(0, DS_TM_MACROS(&s_m)->n_favorites);

    /* Not an array: like a missing field. */
    apply_macros("{\"macros\":[{\"id\":\"a\"}],\"favorites\":\"a\"}");
    TEST_ASSERT_FALSE(DS_TM_MACROS(&s_m)->favorites_present);
    TEST_ASSERT_EQUAL_UINT8(0, DS_TM_MACROS(&s_m)->n_favorites);
    apply_macros("{\"macros\":[{\"id\":\"a\"}],\"favorites\":null}");
    TEST_ASSERT_FALSE(DS_TM_MACROS(&s_m)->favorites_present);

    /* Five elements and a number in the middle: the first three texts. */
    apply_macros("{\"macros\":[{\"id\":\"a\"}],"
                 "\"favorites\":[\"a\",\"b\",7,\"c\",\"d\",\"e\"]}");
    TEST_ASSERT_TRUE(DS_TM_MACROS(&s_m)->favorites_present);
    TEST_ASSERT_EQUAL_UINT8(3, DS_TM_MACROS(&s_m)->n_favorites);
    TEST_ASSERT_EQUAL_STRING("a", DS_TM_MACROS(&s_m)->favorites[0]);
    TEST_ASSERT_EQUAL_STRING("b", DS_TM_MACROS(&s_m)->favorites[1]);
    TEST_ASSERT_EQUAL_STRING("c", DS_TM_MACROS(&s_m)->favorites[2]);

    /* An id too long for the buffer does not pass in trimmed form (like a macro id). */
    char json[512];
    snprintf(json, sizeof(json),
             "{\"macros\":[],\"favorites\":[\"%s\",\"ok\"]}", repeat('f', DS_STR_MACRO_ID));
    apply_macros(json);
    TEST_ASSERT_TRUE(DS_TM_MACROS(&s_m)->favorites_present);
    TEST_ASSERT_EQUAL_UINT8(2, DS_TM_MACROS(&s_m)->n_favorites);
    TEST_ASSERT_EQUAL_STRING("", DS_TM_MACROS(&s_m)->favorites[0]);
    TEST_ASSERT_EQUAL_STRING("ok", DS_TM_MACROS(&s_m)->favorites[1]);
}

static void test_macros_icon_and_color_types_and_truncation(void)
{
    load_active();
    apply_macros("{\"macros\":[{\"id\":\"a\",\"icon\":5,\"color\":true},"
                 "{\"id\":\"b\",\"icon\":[\"x\"],\"color\":{}}]}");
    TEST_ASSERT_EQUAL_UINT8(2, DS_TM_MACROS(&s_m)->n_macros);
    for (int i = 0; i < 2; i++) {
        TEST_ASSERT_EQUAL_STRING("", DS_TM_MACROS(&s_m)->macros[i].icon);
        TEST_ASSERT_EQUAL_STRING("", DS_TM_MACROS(&s_m)->macros[i].color);
    }

    /* A name that is too long is trimmed to the field and always ends with NUL. */
    char icon[200], color[200], json[600];
    memset(icon, 'i', sizeof(icon) - 1);
    icon[sizeof(icon) - 1] = '\0';
    memset(color, 'c', sizeof(color) - 1);
    color[sizeof(color) - 1] = '\0';
    snprintf(json, sizeof(json), "{\"macros\":[{\"id\":\"a\",\"icon\":\"%s\",\"color\":\"%s\"}]}", icon, color);
    apply_macros(json);
    TEST_ASSERT_EQUAL_UINT(DS_STR_MACRO_LOOK - 1, strlen(DS_TM_MACROS(&s_m)->macros[0].icon));
    TEST_ASSERT_EQUAL_UINT(DS_STR_MACRO_LOOK - 1, strlen(DS_TM_MACROS(&s_m)->macros[0].color));
}

static void test_macros_thirty_trimmed_to_max(void)
{
    load_active();
    char buf[4096];
    size_t pos = (size_t)snprintf(buf, sizeof(buf), "{\"macros\":[");
    for (int i = 0; i < 30; i++) {
        pos += (size_t)snprintf(buf + pos, sizeof(buf) - pos, "%s{\"id\":\"m%d\"}", i ? "," : "", i);
    }
    snprintf(buf + pos, sizeof(buf) - pos, "],\"favorites\":[\"m0\"]}");
    apply_macros(buf);
    TEST_ASSERT_EQUAL_UINT8(24, DS_TM_MACROS(&s_m)->n_macros);
    TEST_ASSERT_EQUAL_STRING("m23", DS_TM_MACROS(&s_m)->macros[23].id);
    TEST_ASSERT_EQUAL_UINT8(1, DS_TM_MACROS(&s_m)->n_favorites);
}

/* --- system topic ------------------------------------------------------------ */

/* D2 sample (snapshot_active.json and topic_system_ok.json are consistent). */
static void check_system_sample(void)
{
    const ds_system_t *x = &(*DS_TM_SYSTEM(&s_m));
    TEST_ASSERT_EQUAL_INT32(23, x->cpu_pct);
    TEST_ASSERT_EQUAL_UINT8(60, x->cpu_history.n);
    TEST_ASSERT_EQUAL_INT32(11, x->cpu_history.v[0]);
    TEST_ASSERT_EQUAL_INT32(23, x->cpu_history.v[59]);

    TEST_ASSERT_EQUAL_INT32(47, x->mem_pct);
    TEST_ASSERT_EQUAL_UINT64(16106127360ull, x->mem_used);
    TEST_ASSERT_EQUAL_UINT64(34359738368ull, x->mem_total);
    TEST_ASSERT_EQUAL_UINT64(268435456ull, x->swap_used);
    TEST_ASSERT_EQUAL_UINT64(8589934592ull, x->swap_total);
    TEST_ASSERT_EQUAL_UINT8(60, x->mem_history.n);

    TEST_ASSERT_TRUE(x->temp_present);
    TEST_ASSERT_EQUAL_INT32(55, x->temp_c);
    TEST_ASSERT_EQUAL_UINT8(60, x->temp_history.n);

    TEST_ASSERT_EQUAL_INT32(34816, x->net_down);
    TEST_ASSERT_EQUAL_INT32(12288, x->net_up);
    TEST_ASSERT_EQUAL_UINT8(60, x->net_down_history.n);
    TEST_ASSERT_EQUAL_UINT8(60, x->net_up_history.n);
    int32_t top = 0;
    for (int i = 0; i < x->net_down_history.n; i++) {
        top = x->net_down_history.v[i] > top ? x->net_down_history.v[i] : top;
    }
    TEST_ASSERT_EQUAL_INT32(4855959, top);

    TEST_ASSERT_TRUE(x->disk_present);
    TEST_ASSERT_EQUAL_STRING("/", x->disk_path);
    TEST_ASSERT_EQUAL_INT32(61, x->disk_pct);
    TEST_ASSERT_EQUAL_UINT64(134217728000ull, x->disk_used);
    TEST_ASSERT_EQUAL_UINT64(230854492160ull, x->disk_total);

    TEST_ASSERT_EQUAL_UINT8(3, x->n_top_cpu);
    TEST_ASSERT_EQUAL_STRING("chrome", x->top_cpu[0].name);
    TEST_ASSERT_EQUAL_INT32(9, x->top_cpu[0].cpu_pct);
    TEST_ASSERT_EQUAL_STRING("gnome-shell", x->top_cpu[1].name);
    TEST_ASSERT_EQUAL_INT32(4, x->top_cpu[1].cpu_pct);
    TEST_ASSERT_EQUAL_STRING("code", x->top_cpu[2].name);
    TEST_ASSERT_EQUAL_INT32(3, x->top_cpu[2].cpu_pct);
    TEST_ASSERT_EQUAL_UINT8(3, x->n_top_mem);
    TEST_ASSERT_EQUAL_STRING("chrome", x->top_mem[0].name);
    TEST_ASSERT_EQUAL_UINT64(3435973837ull, x->top_mem[0].memory_bytes);
    TEST_ASSERT_EQUAL_STRING("java", x->top_mem[1].name);
    TEST_ASSERT_EQUAL_UINT64(2254857830ull, x->top_mem[1].memory_bytes);
    TEST_ASSERT_EQUAL_STRING("code", x->top_mem[2].name);
    TEST_ASSERT_EQUAL_UINT64(1503238554ull, x->top_mem[2].memory_bytes);
}

static void test_system_sample_in_snapshot_and_topic(void)
{
    load_active();
    TEST_ASSERT_EQUAL_INT32(-1, (*ds_tm_count(&s_m, "system")));
    check_system_sample();

    ds_model_deinit(&s_m);

    ds_tm_model_init_all(&s_m);
    load_active();
    memset(&(*DS_TM_SYSTEM(&s_m)), 0x5a, sizeof((*DS_TM_SYSTEM(&s_m))));
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_sample("topic_system_ok.json"));
    TEST_ASSERT_EQUAL_HEX64(DS_TM_BIT(&s_m, DS_T_SYSTEM), s_changed);
    check_system_sample();
}

/* A system topic from JSON in the test (active model); data_json is the value of "data". */
static void apply_system(const char *data_json)
{
    static char big[16384];
    load_active();
    int n = snprintf(big, sizeof(big),
                     "{\"v\":1,\"type\":\"topic\",\"name\":\"system\",\"state\":{\"status\":\"ok\","
                     "\"data\":%s}}",
                     data_json);
    TEST_ASSERT_TRUE(n > 0 && (size_t)n < sizeof(big));
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply(big));
    TEST_ASSERT_EQUAL_INT(DS_ST_OK, ds_tm_meta(&s_m, "system")->status);
}

static void test_system_first_reading_has_no_values(void)
{
    apply_system("{\"cpu\":{\"pct\":null,\"history\":[null]},"
                 "\"memory\":{\"pct\":47,\"used_bytes\":100,\"total_bytes\":200,"
                 "\"swap_used_bytes\":0,\"swap_total_bytes\":0,\"history\":[47]},"
                 "\"temperature\":null,"
                 "\"network\":{\"down_bytes_per_s\":null,\"up_bytes_per_s\":null,"
                 "\"down_history\":[null],\"up_history\":[null]},"
                 "\"disk\":null,"
                 "\"processes\":{\"top_cpu\":[],\"top_memory\":[]}}");
    const ds_system_t *x = &(*DS_TM_SYSTEM(&s_m));
    TEST_ASSERT_EQUAL_INT32(DS_SYSTEM_NONE, x->cpu_pct);
    TEST_ASSERT_EQUAL_UINT8(1, x->cpu_history.n);
    TEST_ASSERT_EQUAL_INT32(DS_SYSTEM_NONE, x->cpu_history.v[0]);
    TEST_ASSERT_EQUAL_UINT8(0, x->n_top_cpu);
    TEST_ASSERT_EQUAL_UINT8(0, x->n_top_mem);
    TEST_ASSERT_FALSE(x->temp_present);
    TEST_ASSERT_EQUAL_INT32(DS_SYSTEM_NONE, x->temp_c);
    TEST_ASSERT_EQUAL_UINT8(0, x->temp_history.n);
    TEST_ASSERT_FALSE(x->disk_present);
    TEST_ASSERT_EQUAL_STRING("", x->disk_path);
    TEST_ASSERT_EQUAL_INT32(DS_SYSTEM_NONE, x->net_down);
    TEST_ASSERT_EQUAL_INT32(DS_SYSTEM_NONE, x->net_up);
    TEST_ASSERT_EQUAL_INT32(DS_SYSTEM_NONE, x->net_down_history.v[0]);
    TEST_ASSERT_EQUAL_INT32(47, x->mem_pct);
}

static void test_system_value_rules(void)
{
    apply_system("{\"cpu\":{\"pct\":150,\"history\":[150,-5,23.5,\"x\",null,50,true]},"
                 "\"memory\":{\"pct\":-5,\"used_bytes\":-1,\"total_bytes\":1152921504606846976,"
                 "\"swap_used_bytes\":9007199254740992,\"swap_total_bytes\":1.5,\"history\":[]},"
                 "\"temperature\":{\"celsius\":200,\"history\":[200,-51,-50,150,36.6,70]},"
                 "\"network\":{\"down_bytes_per_s\":3000000000,\"up_bytes_per_s\":-1,"
                 "\"down_history\":[3000000000,-1,0.5,\"1\",2147483647,12],"
                 "\"up_history\":{\"a\":1}},"
                 "\"disk\":{\"path\":\"/\",\"pct\":23.5,\"used_bytes\":null,\"total_bytes\":\"1\"},"
                 "\"processes\":{}}");
    const ds_system_t *x = &(*DS_TM_SYSTEM(&s_m));
    TEST_ASSERT_EQUAL_INT32(100, x->cpu_pct);
    TEST_ASSERT_EQUAL_UINT8(7, x->cpu_history.n);
    TEST_ASSERT_EQUAL_INT32(100, x->cpu_history.v[0]);
    TEST_ASSERT_EQUAL_INT32(0, x->cpu_history.v[1]);
    TEST_ASSERT_EQUAL_INT32(DS_SYSTEM_NONE, x->cpu_history.v[2]);
    TEST_ASSERT_EQUAL_INT32(DS_SYSTEM_NONE, x->cpu_history.v[3]);
    TEST_ASSERT_EQUAL_INT32(DS_SYSTEM_NONE, x->cpu_history.v[4]);
    TEST_ASSERT_EQUAL_INT32(50, x->cpu_history.v[5]);
    TEST_ASSERT_EQUAL_INT32(DS_SYSTEM_NONE, x->cpu_history.v[6]);

    TEST_ASSERT_EQUAL_INT32(0, x->mem_pct);
    TEST_ASSERT_EQUAL_UINT64(0, x->mem_used);
    TEST_ASSERT_EQUAL_UINT64(0, x->mem_total);
    TEST_ASSERT_EQUAL_UINT64(9007199254740992ull, x->swap_used);
    TEST_ASSERT_EQUAL_UINT64(0, x->swap_total);
    TEST_ASSERT_EQUAL_UINT8(0, x->mem_history.n);

    TEST_ASSERT_TRUE(x->temp_present);
    TEST_ASSERT_EQUAL_INT32(DS_SYSTEM_NONE, x->temp_c);
    TEST_ASSERT_EQUAL_UINT8(6, x->temp_history.n);
    TEST_ASSERT_EQUAL_INT32(DS_SYSTEM_NONE, x->temp_history.v[0]);
    TEST_ASSERT_EQUAL_INT32(DS_SYSTEM_NONE, x->temp_history.v[1]);
    TEST_ASSERT_EQUAL_INT32(-50, x->temp_history.v[2]);
    TEST_ASSERT_EQUAL_INT32(150, x->temp_history.v[3]);
    TEST_ASSERT_EQUAL_INT32(DS_SYSTEM_NONE, x->temp_history.v[4]);
    TEST_ASSERT_EQUAL_INT32(70, x->temp_history.v[5]);

    TEST_ASSERT_EQUAL_INT32(INT32_MAX, x->net_down);
    TEST_ASSERT_EQUAL_INT32(DS_SYSTEM_NONE, x->net_up);
    TEST_ASSERT_EQUAL_UINT8(6, x->net_down_history.n);
    TEST_ASSERT_EQUAL_INT32(INT32_MAX, x->net_down_history.v[0]);
    TEST_ASSERT_EQUAL_INT32(DS_SYSTEM_NONE, x->net_down_history.v[1]);
    TEST_ASSERT_EQUAL_INT32(DS_SYSTEM_NONE, x->net_down_history.v[2]);
    TEST_ASSERT_EQUAL_INT32(DS_SYSTEM_NONE, x->net_down_history.v[3]);
    TEST_ASSERT_EQUAL_INT32(INT32_MAX, x->net_down_history.v[4]);
    TEST_ASSERT_EQUAL_INT32(12, x->net_down_history.v[5]);
    TEST_ASSERT_EQUAL_UINT8(0, x->net_up_history.n); /* not an array */

    TEST_ASSERT_TRUE(x->disk_present);
    TEST_ASSERT_EQUAL_STRING("/", x->disk_path);
    TEST_ASSERT_EQUAL_INT32(DS_SYSTEM_NONE, x->disk_pct);
    TEST_ASSERT_EQUAL_UINT64(0, x->disk_used);
    TEST_ASSERT_EQUAL_UINT64(0, x->disk_total);
    TEST_ASSERT_EQUAL_UINT8(0, x->n_top_cpu);
    TEST_ASSERT_EQUAL_UINT8(0, x->n_top_mem);
}

static void test_system_history_keeps_last_sixty(void)
{
    char data[2048];
    char hist[1024];
    size_t len = 0;
    hist[0] = '\0';
    for (int i = 0; i < 75; i++) {
        len += (size_t)snprintf(hist + len, sizeof(hist) - len, "%s%d", i == 0 ? "" : ",", i);
    }
    snprintf(data, sizeof(data), "{\"cpu\":{\"pct\":1,\"history\":[%s]}}", hist);
    apply_system(data);
    TEST_ASSERT_EQUAL_UINT8(DS_SYSTEM_POINTS, DS_TM_SYSTEM(&s_m)->cpu_history.n);
    TEST_ASSERT_EQUAL_INT32(15, DS_TM_SYSTEM(&s_m)->cpu_history.v[0]);
    /* Values 15..74 fit in the 0-100 range, so trimming does not change them. */
    TEST_ASSERT_EQUAL_INT32(74, DS_TM_SYSTEM(&s_m)->cpu_history.v[59]);
}

static void test_system_top_lists_skip_bad_elements(void)
{
    apply_system("{\"processes\":{\"top_cpu\":[{\"cpu_pct\":9},{\"name\":\"\",\"cpu_pct\":8},"
                 "7,{\"name\":\"a\",\"cpu_pct\":150},{\"name\":\"b\",\"cpu_pct\":2.5},"
                 "{\"name\":\"c\",\"cpu_pct\":3},{\"name\":\"d\",\"cpu_pct\":4}],"
                 "\"top_memory\":[null,{\"name\":\"m\",\"memory_bytes\":-1},"
                 "{\"name\":\"n\",\"memory_bytes\":5},{\"name\":5,\"memory_bytes\":9},"
                 "{\"name\":\"o\",\"memory_bytes\":6},{\"name\":\"p\",\"memory_bytes\":7},"
                 "{\"name\":\"q\",\"memory_bytes\":8}]}}");
    const ds_system_t *x = &(*DS_TM_SYSTEM(&s_m));
    TEST_ASSERT_EQUAL_UINT8(DS_SYSTEM_TOP, x->n_top_cpu);
    TEST_ASSERT_EQUAL_STRING("a", x->top_cpu[0].name);
    TEST_ASSERT_EQUAL_INT32(100, x->top_cpu[0].cpu_pct);
    TEST_ASSERT_EQUAL_STRING("b", x->top_cpu[1].name);
    TEST_ASSERT_EQUAL_INT32(0, x->top_cpu[1].cpu_pct);
    TEST_ASSERT_EQUAL_STRING("c", x->top_cpu[2].name);
    TEST_ASSERT_EQUAL_INT32(3, x->top_cpu[2].cpu_pct);
    TEST_ASSERT_EQUAL_UINT8(DS_SYSTEM_TOP, x->n_top_mem);
    TEST_ASSERT_EQUAL_STRING("m", x->top_mem[0].name);
    TEST_ASSERT_EQUAL_UINT64(0, x->top_mem[0].memory_bytes);
    TEST_ASSERT_EQUAL_STRING("n", x->top_mem[1].name);
    TEST_ASSERT_EQUAL_UINT64(5, x->top_mem[1].memory_bytes);
    TEST_ASSERT_EQUAL_STRING("o", x->top_mem[2].name);
}

static void test_system_long_names_truncated(void)
{
    char data[512];
    char name[200];
    memset(name, 'z', sizeof(name) - 1);
    name[sizeof(name) - 1] = '\0';
    snprintf(data, sizeof(data),
             "{\"disk\":{\"path\":\"%s\"},\"processes\":{\"top_cpu\":[{\"name\":\"%s\",\"cpu_pct\":1}]}}",
             name, name);
    apply_system(data);
    TEST_ASSERT_TRUE(DS_TM_SYSTEM(&s_m)->disk_present);
    TEST_ASSERT_EQUAL_UINT(DS_STR_SHORT - 1, strlen(DS_TM_SYSTEM(&s_m)->disk_path));
    TEST_ASSERT_EQUAL_UINT8(1, DS_TM_SYSTEM(&s_m)->n_top_cpu);
    TEST_ASSERT_EQUAL_UINT(DS_STR_SHORT - 1, strlen(DS_TM_SYSTEM(&s_m)->top_cpu[0].name));
}

static void test_system_missing_objects_leave_no_residue(void)
{
    load_active();
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_sample("topic_system_ok.json"));
    TEST_ASSERT_EQUAL_UINT8(3, DS_TM_SYSTEM(&s_m)->n_top_cpu);
    apply("{\"v\":1,\"type\":\"topic\",\"name\":\"system\",\"state\":{\"status\":\"ok\","
          "\"data\":{\"disk\":{\"path\":\"/\"}}}}");
    const ds_system_t *x = &(*DS_TM_SYSTEM(&s_m));
    TEST_ASSERT_EQUAL_INT32(DS_SYSTEM_NONE, x->cpu_pct);
    TEST_ASSERT_EQUAL_UINT8(0, x->cpu_history.n);
    TEST_ASSERT_EQUAL_INT32(DS_SYSTEM_NONE, x->mem_pct);
    TEST_ASSERT_EQUAL_UINT64(0, x->mem_total);
    TEST_ASSERT_EQUAL_UINT8(0, x->mem_history.n);
    TEST_ASSERT_FALSE(x->temp_present);
    TEST_ASSERT_EQUAL_INT32(DS_SYSTEM_NONE, x->temp_c);
    TEST_ASSERT_EQUAL_INT32(DS_SYSTEM_NONE, x->net_down);
    TEST_ASSERT_EQUAL_INT32(DS_SYSTEM_NONE, x->net_up);
    TEST_ASSERT_EQUAL_UINT8(0, x->net_down_history.n);
    TEST_ASSERT_EQUAL_UINT8(0, x->net_up_history.n);
    TEST_ASSERT_TRUE(x->disk_present);
    TEST_ASSERT_EQUAL_INT32(DS_SYSTEM_NONE, x->disk_pct);
    TEST_ASSERT_EQUAL_UINT8(0, x->n_top_cpu);
    TEST_ASSERT_EQUAL_UINT8(0, x->n_top_mem);
    TEST_ASSERT_EQUAL_STRING("", x->top_cpu[0].name);

    /* Stale state and non-object data: no garbage. */
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_sample("topic_system_ok.json"));
    apply("{\"v\":1,\"type\":\"topic\",\"name\":\"system\",\"state\":{\"status\":\"stale\","
          "\"data\":null}}");
    TEST_ASSERT_EQUAL_INT(DS_ST_STALE, ds_tm_meta(&s_m, "system")->status);
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "system"), "system");
}

static void test_system_hidden_while_locked(void)
{
    TEST_ASSERT_EQUAL_INT(DS_MSG_SNAPSHOT, apply_sample("snapshot_locked.json"));
    TEST_ASSERT_EQUAL_INT(DS_ST_REDACTED, ds_tm_meta(&s_m, "system")->status);
    TEST_ASSERT_EQUAL_INT32(-1, ds_tm_meta(&s_m, "system")->redacted_count);
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_sample("topic_system_ok.json"));
    TEST_ASSERT_EQUAL_INT(DS_ST_REDACTED, ds_tm_meta(&s_m, "system")->status);
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "system"), "system");
    TEST_ASSERT_FALSE(model_contains("gnome-shell"));
}

/* --- discord ------------------------------------------------------------------ */

/* D2 sample (snapshot_active.json and topic_discord_ok.json are consistent). */
static void check_discord_sample(void)
{
    const ds_discord_t *d = &(*DS_TM_DISCORD(&s_m));
    TEST_ASSERT_TRUE(d->running);
    TEST_ASSERT_EQUAL_INT32(5, d->unread);
    TEST_ASSERT_EQUAL_UINT8(3, d->n_conversations);
    TEST_ASSERT_EQUAL_STRING("efef2f90929703ff", d->conversations[0].id);
    TEST_ASSERT_EQUAL_STRING("Marta Wi\xc5\x9bniewska", d->conversations[0].name);
    TEST_ASSERT_EQUAL_STRING("dm", d->conversations[0].kind);
    TEST_ASSERT_EQUAL_INT32(1, d->conversations[0].unread);
    TEST_ASSERT_TRUE(d->conversations[0].last.present);
    TEST_ASSERT_EQUAL_STRING("Marta Wi\xc5\x9bniewska", d->conversations[0].last.sender);
    TEST_ASSERT_EQUAL_STRING("Wrzucisz zrzut ekranu z b\xc5\x82\xc4\x99" "dem?",
                             d->conversations[0].last.text);
    TEST_ASSERT_EQUAL_INT64(iso("2026-10-06T09:38:10+02:00"), d->conversations[0].last.at);
    TEST_ASSERT_EQUAL_STRING("Pawe\xc5\x82, Ola, Kuba", d->conversations[1].name);
    TEST_ASSERT_EQUAL_STRING("group", d->conversations[1].kind);
    TEST_ASSERT_EQUAL_INT32(2, d->conversations[1].unread);
    TEST_ASSERT_EQUAL_STRING("Ola", d->conversations[1].last.sender);
    TEST_ASSERT_EQUAL_STRING("Ekipa z serwera", d->conversations[2].name);
    TEST_ASSERT_EQUAL_INT32(5, (*ds_tm_count(&s_m, "discord")));
    TEST_ASSERT_EQUAL_INT32(5, ds_model_count(&s_m, "discord"));
}

static void test_discord_sample_in_snapshot_and_topic(void)
{
    load_active();
    TEST_ASSERT_EQUAL_INT(DS_ST_OK, ds_tm_meta(&s_m, "discord")->status);
    check_discord_sample();

    ds_model_deinit(&s_m);

    ds_tm_model_init_all(&s_m);
    load_active();
    memset(&(*DS_TM_DISCORD(&s_m)), 0x5a, sizeof((*DS_TM_DISCORD(&s_m))));
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_sample("topic_discord_ok.json"));
    TEST_ASSERT_EQUAL_HEX64(DS_TM_BIT(&s_m, DS_T_DISCORD), s_changed);
    check_discord_sample();
}

/* A discord topic from JSON in the test (active model); data_json is the value of "data". */
static void apply_discord(const char *data_json)
{
    static char big[16384];
    int n = snprintf(big, sizeof(big),
                     "{\"v\":1,\"type\":\"topic\",\"name\":\"discord\",\"state\":{\"status\":\"ok\","
                     "\"data\":%s}}",
                     data_json);
    TEST_ASSERT_TRUE(n > 0 && (size_t)n < sizeof(big));
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply(big));
    TEST_ASSERT_EQUAL_INT(DS_ST_OK, ds_tm_meta(&s_m, "discord")->status);
}

static void test_discord_running_only_true(void)
{
    load_active();
    apply_discord("{\"running\":false,\"unread\":3,\"conversations\":[]}");
    TEST_ASSERT_FALSE(DS_TM_DISCORD(&s_m)->running);
    TEST_ASSERT_EQUAL_INT32(3, DS_TM_DISCORD(&s_m)->unread);
    TEST_ASSERT_EQUAL_INT32(3, (*ds_tm_count(&s_m, "discord")));
    apply_discord("{\"running\":true}");
    TEST_ASSERT_TRUE(DS_TM_DISCORD(&s_m)->running);
    apply_discord("{\"unread\":3}");
    TEST_ASSERT_FALSE(DS_TM_DISCORD(&s_m)->running);
    apply_discord("{\"running\":1,\"unread\":3}");
    TEST_ASSERT_FALSE(DS_TM_DISCORD(&s_m)->running);
    apply_discord("{\"running\":\"true\",\"unread\":3}");
    TEST_ASSERT_FALSE(DS_TM_DISCORD(&s_m)->running);
}

static void test_discord_twenty_five_trimmed_to_max(void)
{
    char buf[8192];
    size_t pos = (size_t)snprintf(buf, sizeof(buf), "{\"running\":true,\"unread\":25,\"conversations\":[");
    for (int i = 0; i < 25; i++) {
        pos += (size_t)snprintf(buf + pos, sizeof(buf) - pos,
                                "%s{\"id\":\"c%d\",\"name\":\"R%d\",\"kind\":\"dm\",\"unread\":1}",
                                i ? "," : "", i, i);
    }
    snprintf(buf + pos, sizeof(buf) - pos, "]}");
    load_active();
    apply_discord(buf);
    TEST_ASSERT_EQUAL_UINT8(DS_MAX_ITEMS, DS_TM_DISCORD(&s_m)->n_conversations);
    TEST_ASSERT_EQUAL_UINT8(20, DS_TM_DISCORD(&s_m)->n_conversations);
    TEST_ASSERT_EQUAL_STRING("c19", DS_TM_DISCORD(&s_m)->conversations[19].id);
    TEST_ASSERT_EQUAL_INT32(25, ds_model_count(&s_m, "discord"));
}

static void test_discord_odd_elements(void)
{
    load_active();
    apply_discord("{\"running\":true,\"unread\":2,\"conversations\":["
                  "{\"id\":\"a\",\"name\":\"A\",\"kind\":\"dm\",\"unread\":1},"
                  "7,\"x\",null,[],"
                  "{\"id\":\"b\",\"name\":\"#og\xc3\xb3lny, Serwer\",\"kind\":\"channel\",\"unread\":1,"
                  "\"last\":{\"sender\":\"Ola\",\"text\":\"hej\",\"at\":\"2026-10-06T09:00:00+02:00\"}},"
                  "{\"id\":\"c\",\"name\":\"C\",\"kind\":\"dm\",\"unread\":\"9\",\"last\":null}]}");
    const ds_discord_t *d = &(*DS_TM_DISCORD(&s_m));
    /* A number and other non-objects in the list are skipped. */
    TEST_ASSERT_EQUAL_UINT8(3, d->n_conversations);
    /* Conversation without last. */
    TEST_ASSERT_EQUAL_STRING("a", d->conversations[0].id);
    TEST_ASSERT_FALSE(d->conversations[0].last.present);
    TEST_ASSERT_EQUAL_STRING("", d->conversations[0].last.sender);
    TEST_ASSERT_EQUAL_INT64(0, d->conversations[0].last.at);
    /* kind copied as text. */
    TEST_ASSERT_EQUAL_STRING("b", d->conversations[1].id);
    TEST_ASSERT_EQUAL_STRING("channel", d->conversations[1].kind);
    TEST_ASSERT_TRUE(d->conversations[1].last.present);
    TEST_ASSERT_EQUAL_STRING("hej", d->conversations[1].last.text);
    TEST_ASSERT_EQUAL_INT64(iso("2026-10-06T09:00:00+02:00"), d->conversations[1].last.at);
    /* last: null and unread of the wrong type. */
    TEST_ASSERT_FALSE(d->conversations[2].last.present);
    TEST_ASSERT_EQUAL_INT32(0, d->conversations[2].unread);

    /* unread of the wrong type: counter -1, field 0. */
    apply_discord("{\"running\":true,\"unread\":-2}");
    TEST_ASSERT_EQUAL_INT32(-2, DS_TM_DISCORD(&s_m)->unread);
    TEST_ASSERT_EQUAL_INT32(-1, ds_model_count(&s_m, "discord"));
    apply_discord("{\"running\":true,\"unread\":1.5,\"conversations\":{}}");
    TEST_ASSERT_EQUAL_INT32(0, DS_TM_DISCORD(&s_m)->unread);
    TEST_ASSERT_EQUAL_INT32(-1, ds_model_count(&s_m, "discord"));
    TEST_ASSERT_EQUAL_UINT8(0, DS_TM_DISCORD(&s_m)->n_conversations);
}

static void test_discord_no_residue(void)
{
    load_active();
    TEST_ASSERT_EQUAL_UINT8(3, DS_TM_DISCORD(&s_m)->n_conversations);
    apply_discord("{\"running\":true,\"unread\":0}");
    TEST_ASSERT_EQUAL_UINT8(0, DS_TM_DISCORD(&s_m)->n_conversations);
    TEST_ASSERT_EQUAL_INT32(0, DS_TM_DISCORD(&s_m)->unread);
    TEST_ASSERT_FALSE(model_contains("Wi\xc5\x9bniewska"));
    TEST_ASSERT_FALSE(model_contains("Gramy dzi\xc5\x9b"));
}

static void test_discord_hidden_while_locked(void)
{
    TEST_ASSERT_EQUAL_INT(DS_MSG_SNAPSHOT, apply_sample("snapshot_locked.json"));
    TEST_ASSERT_EQUAL_INT(DS_ST_REDACTED, ds_tm_meta(&s_m, "discord")->status);
    TEST_ASSERT_EQUAL_INT32(5, ds_tm_meta(&s_m, "discord")->redacted_count);
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_sample("topic_discord_ok.json"));
    TEST_ASSERT_EQUAL_INT(DS_ST_REDACTED, ds_tm_meta(&s_m, "discord")->status);
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "discord"), "discord");
    TEST_ASSERT_FALSE(model_contains("Wi\xc5\x9bniewska"));
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_sample("topic_discord_redacted.json"));
    TEST_ASSERT_EQUAL_INT32(5, ds_model_count(&s_m, "discord"));
}

/* --- codex ------------------------------------------------------------- */

/* Codex sessions from the samples (snapshot_active.json and topic_codex_sessions_ok.json agree). */
static void check_codex_sessions_sample(void)
{
    const ds_agent_sessions_t *cs = &(*DS_TM_CODEX_SESSIONS(&s_m));
    TEST_ASSERT_EQUAL_UINT8(3, cs->n_sessions);
    TEST_ASSERT_EQUAL_STRING("019a7c3e-5b21-7d40-9c1e-2f6a8b0d4e11", cs->sessions[0].id);
    TEST_ASSERT_EQUAL_STRING("demo-cli", cs->sessions[0].project);
    TEST_ASSERT_EQUAL_STRING("waiting_input", cs->sessions[0].state);
    TEST_ASSERT_EQUAL_INT64(iso("2026-10-06T09:40:50+02:00"), cs->sessions[0].since);
    /* Codex items have no cwd: the field stays empty. */
    TEST_ASSERT_EQUAL_STRING("", cs->sessions[0].cwd);
    TEST_ASSERT_EQUAL_STRING("019a7c1d-0f42-7a88-b3d5-6e9c1a2b7f02", cs->sessions[1].id);
    TEST_ASSERT_EQUAL_STRING("demo-api", cs->sessions[1].project);
    TEST_ASSERT_EQUAL_STRING("done", cs->sessions[1].state);
    TEST_ASSERT_EQUAL_INT64(iso("2026-10-06T09:36:15+02:00"), cs->sessions[1].since);
    TEST_ASSERT_EQUAL_STRING("za\xc5\xbc\xc3\xb3\xc5\x82\xc4\x87", cs->sessions[2].project); /* zażółć */
    TEST_ASSERT_EQUAL_STRING("working", cs->sessions[2].state);
    TEST_ASSERT_EQUAL_STRING("", cs->sessions[2].cwd);
    TEST_ASSERT_EQUAL_INT32(3, ds_model_count(&s_m, "codex_sessions"));
}

static void check_codex_weekly(void)
{
    const ds_agent_usage_t *u = &(*DS_TM_CODEX_USAGE(&s_m));
    TEST_ASSERT_TRUE(u->weekly.present);
    TEST_ASSERT_TRUE(u->weekly.has_used_pct);
    TEST_ASSERT_TRUE(u->weekly.used_pct == 40.0);
    TEST_ASSERT_EQUAL_INT64(iso("2026-10-09T10:00:00+02:00"), u->weekly.resets_at);
    /* Codex has no stats. */
    TEST_ASSERT_FALSE(u->stats.present);
    TEST_ASSERT_FALSE(u->stats.today.present);
    TEST_ASSERT_FALSE(u->stats.month.present);
    TEST_ASSERT_EQUAL_INT32(-1, ds_model_count(&s_m, "codex_usage"));
}

static void test_codex_sessions_sample(void)
{
    load_active();
    TEST_ASSERT_EQUAL_INT(DS_ST_OK, ds_tm_meta(&s_m, "codex_sessions")->status);
    check_codex_sessions_sample();

    ds_model_deinit(&s_m);

    ds_tm_model_init_all(&s_m);
    load_active();
    memset(&(*DS_TM_CODEX_SESSIONS(&s_m)), 0x5a, sizeof((*DS_TM_CODEX_SESSIONS(&s_m))));
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_sample("topic_codex_sessions_ok.json"));
    TEST_ASSERT_EQUAL_HEX64(DS_TM_BIT(&s_m, DS_T_CODEX_SESSIONS), s_changed);
    check_codex_sessions_sample();
    /* Claude's sessions are untouched. */
    TEST_ASSERT_EQUAL_STRING("sess-a1", DS_TM_CLAUDE_SESSIONS(&s_m)->sessions[0].id);
}

static void test_codex_usage_sample(void)
{
    load_active();
    TEST_ASSERT_EQUAL_INT(DS_ST_OK, ds_tm_meta(&s_m, "codex_usage")->status);
    memset(&(*DS_TM_CODEX_USAGE(&s_m)), 0x5a, sizeof((*DS_TM_CODEX_USAGE(&s_m))));
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_sample("topic_codex_usage_ok.json"));
    TEST_ASSERT_EQUAL_HEX64(DS_TM_BIT(&s_m, DS_T_CODEX_USAGE), s_changed);
    const ds_agent_usage_t *u = &(*DS_TM_CODEX_USAGE(&s_m));
    TEST_ASSERT_TRUE(u->five_hour.present);
    TEST_ASSERT_TRUE(u->five_hour.has_used_pct);
    TEST_ASSERT_TRUE(u->five_hour.used_pct == 12.0);
    TEST_ASSERT_EQUAL_INT64(iso("2026-10-06T13:20:00+02:00"), u->five_hour.resets_at);
    check_codex_weekly();
    /* Claude's usage is untouched. */
    TEST_ASSERT_TRUE(DS_TM_CLAUDE_USAGE(&s_m)->five_hour.used_pct == 100.0);
}

static void test_codex_usage_weekly_only_sample(void)
{
    load_active();
    TEST_ASSERT_TRUE(DS_TM_CODEX_USAGE(&s_m)->five_hour.present);
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_sample("topic_codex_usage_weekly_only.json"));
    TEST_ASSERT_FALSE(DS_TM_CODEX_USAGE(&s_m)->five_hour.present);
    TEST_ASSERT_FALSE(DS_TM_CODEX_USAGE(&s_m)->five_hour.has_used_pct);
    TEST_ASSERT_TRUE(DS_TM_CODEX_USAGE(&s_m)->five_hour.used_pct == 0.0);
    TEST_ASSERT_EQUAL_INT64(0, DS_TM_CODEX_USAGE(&s_m)->five_hour.resets_at);
    check_codex_weekly();
}

static void test_codex_sessions_locked_counter(void)
{
    TEST_ASSERT_EQUAL_INT(DS_MSG_SNAPSHOT, apply_sample("snapshot_locked.json"));
    TEST_ASSERT_EQUAL_INT(DS_ST_REDACTED, ds_tm_meta(&s_m, "codex_sessions")->status);
    TEST_ASSERT_EQUAL_INT32(3, ds_tm_meta(&s_m, "codex_sessions")->redacted_count);
    TEST_ASSERT_EQUAL_INT32(3, ds_model_count(&s_m, "codex_sessions"));
    /* codex_usage is hidden: redacted without a counter. */
    TEST_ASSERT_EQUAL_INT(DS_ST_REDACTED, ds_tm_meta(&s_m, "codex_usage")->status);
    TEST_ASSERT_EQUAL_INT32(-1, ds_tm_meta(&s_m, "codex_usage")->redacted_count);
    TEST_ASSERT_EQUAL_INT32(-1, ds_model_count(&s_m, "codex_usage"));

    /* Content arriving while locked does not reach the model. */
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_sample("topic_codex_sessions_ok.json"));
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_sample("topic_codex_usage_ok.json"));
    TEST_ASSERT_EQUAL_INT(DS_ST_REDACTED, ds_tm_meta(&s_m, "codex_sessions")->status);
    TEST_ASSERT_EQUAL_INT(DS_ST_REDACTED, ds_tm_meta(&s_m, "codex_usage")->status);
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "codex_sessions"), "codex_sessions");
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "codex_usage"), "codex_usage");
    TEST_ASSERT_FALSE(model_contains("demo-cli"));

    /* Lock after an active snapshot clears both Codex topics. */
    load_active();
    TEST_ASSERT_EQUAL_UINT8(3, DS_TM_CODEX_SESSIONS(&s_m)->n_sessions);
    TEST_ASSERT_EQUAL_INT(DS_MSG_SNAPSHOT, apply_sample("snapshot_locked.json"));
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "codex_sessions"), "codex_sessions");
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "codex_usage"), "codex_usage");
}

static void test_codex_wrong_field_types(void)
{
    load_active();
    TEST_ASSERT_EQUAL_INT(
        DS_MSG_TOPIC,
        apply("{\"v\":1,\"type\":\"topic\",\"name\":\"codex_sessions\",\"state\":{\"status\":\"ok\","
              "\"data\":{\"sessions\":[{\"id\":7,\"project\":null,\"state\":[\"working\"],"
              "\"since\":\"wczoraj\"},\"x\",null,3,[],{\"id\":\"s2\",\"project\":\"p\","
              "\"cwd\":\"/tmp/p\",\"state\":\"idle\",\"since\":17}]}}}"));
    const ds_agent_sessions_t *cs = &(*DS_TM_CODEX_SESSIONS(&s_m));
    TEST_ASSERT_EQUAL_UINT8(2, cs->n_sessions);
    TEST_ASSERT_EQUAL_STRING("", cs->sessions[0].id);
    TEST_ASSERT_EQUAL_STRING("", cs->sessions[0].project);
    TEST_ASSERT_EQUAL_STRING("", cs->sessions[0].state);
    TEST_ASSERT_EQUAL_INT64(0, cs->sessions[0].since);
    TEST_ASSERT_EQUAL_STRING("s2", cs->sessions[1].id);
    /* An unexpected cwd is read like Claude's (one parser for both topics). */
    TEST_ASSERT_EQUAL_STRING("/tmp/p", cs->sessions[1].cwd);
    TEST_ASSERT_EQUAL_INT64(0, cs->sessions[1].since);
    TEST_ASSERT_EQUAL_INT32(6, ds_model_count(&s_m, "codex_sessions"));

    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC,
                          apply("{\"v\":1,\"type\":\"topic\",\"name\":\"codex_sessions\",\"state\":{"
                                "\"status\":\"ok\",\"data\":{\"sessions\":{\"id\":\"x\"}}}}"));
    TEST_ASSERT_EQUAL_UINT8(0, DS_TM_CODEX_SESSIONS(&s_m)->n_sessions);
    TEST_ASSERT_EQUAL_INT32(-1, ds_model_count(&s_m, "codex_sessions"));

    /* Usage: a window of the wrong type is missing, numbers and times of the wrong type are none. */
    TEST_ASSERT_EQUAL_INT(
        DS_MSG_TOPIC,
        apply("{\"v\":1,\"type\":\"topic\",\"name\":\"codex_usage\",\"state\":{\"status\":\"ok\","
              "\"data\":{\"five_hour\":[12],\"weekly\":{\"used_pct\":\"40\",\"resets_at\":40},"
              "\"session_5h\":{\"used_pct\":5.0,\"resets_at\":\"2026-10-06T13:20:00+02:00\"},"
              "\"stats\":{\"today\":{\"tokens\":1,\"cost_usd\":1.0}}}}}"));
    const ds_agent_usage_t *u = &(*DS_TM_CODEX_USAGE(&s_m));
    /* Codex reads five_hour, never Claude's session_5h, and has no stats. */
    TEST_ASSERT_FALSE(u->five_hour.present);
    TEST_ASSERT_FALSE(u->five_hour.has_used_pct);
    TEST_ASSERT_EQUAL_INT64(0, u->five_hour.resets_at);
    TEST_ASSERT_TRUE(u->weekly.present);
    TEST_ASSERT_FALSE(u->weekly.has_used_pct);
    TEST_ASSERT_TRUE(u->weekly.used_pct == 0.0);
    TEST_ASSERT_EQUAL_INT64(0, u->weekly.resets_at);
    TEST_ASSERT_FALSE(u->stats.present);
    TEST_ASSERT_FALSE(u->stats.today.present);
    TEST_ASSERT_EQUAL_INT64(0, u->stats.today.tokens);

    /* data: null with ok: no residue from the previous state. */
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC,
                          apply("{\"v\":1,\"type\":\"topic\",\"name\":\"codex_usage\",\"state\":{"
                                "\"status\":\"ok\",\"data\":null}}"));
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "codex_usage"), "codex_usage");
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC,
                          apply("{\"v\":1,\"type\":\"topic\",\"name\":\"codex_sessions\",\"state\":{"
                                "\"status\":\"ok\",\"data\":null}}"));
    TEST_ASSERT_TRUE_MESSAGE(ds_tm_is_zero(&s_m, "codex_sessions"), "codex_sessions");
    TEST_ASSERT_EQUAL_INT32(-1, ds_model_count(&s_m, "codex_sessions"));
}

static void test_codex_events(void)
{
    load_active();
    TEST_ASSERT_EQUAL_INT(DS_MSG_EVENT, apply_sample("event_codex_finished.json"));
    TEST_ASSERT_EQUAL_HEX64(0, s_changed);
    TEST_ASSERT_EQUAL_INT(DS_EV_CODEX_FINISHED, s_ev.kind);
    TEST_ASSERT_EQUAL_STRING("019a7c1d-0f42-7a88-b3d5-6e9c1a2b7f02", s_ev.id);
    TEST_ASSERT_EQUAL_STRING("demo-api", s_ev.project);

    TEST_ASSERT_EQUAL_INT(DS_MSG_EVENT, apply_sample("event_codex_needs_input.json"));
    TEST_ASSERT_EQUAL_INT(DS_EV_CODEX_NEEDS_INPUT, s_ev.kind);
    TEST_ASSERT_EQUAL_STRING("019a7c3e-5b21-7d40-9c1e-2f6a8b0d4e11", s_ev.id);
    TEST_ASSERT_EQUAL_STRING("demo-cli", s_ev.project);

    /* Locked: no locked fields, so nothing but the kind remains. */
    TEST_ASSERT_EQUAL_INT(DS_MSG_SNAPSHOT, apply_sample("snapshot_locked.json"));
    TEST_ASSERT_EQUAL_INT(DS_MSG_EVENT, apply_sample("event_codex_finished.json"));
    TEST_ASSERT_EQUAL_INT(DS_EV_CODEX_FINISHED, s_ev.kind);
    TEST_ASSERT_EQUAL_STRING("", s_ev.id);
    TEST_ASSERT_EQUAL_STRING("", s_ev.project);
    TEST_ASSERT_EQUAL_INT(DS_MSG_EVENT, apply_sample("event_codex_needs_input.json"));
    TEST_ASSERT_EQUAL_INT(DS_EV_CODEX_NEEDS_INPUT, s_ev.kind);
    TEST_ASSERT_EQUAL_STRING("", s_ev.id);
    TEST_ASSERT_EQUAL_STRING("", s_ev.project);
}

static void test_claude_usage_still_reads_session_5h(void)
{
    load_active();
    TEST_ASSERT_TRUE(DS_TM_CLAUDE_USAGE(&s_m)->five_hour.present);
    TEST_ASSERT_TRUE(DS_TM_CLAUDE_USAGE(&s_m)->five_hour.used_pct == 100.0);
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, apply_sample("topic_claude_usage_ok.json"));
    TEST_ASSERT_TRUE(DS_TM_CLAUDE_USAGE(&s_m)->five_hour.present);
    TEST_ASSERT_TRUE(DS_TM_CLAUDE_USAGE(&s_m)->five_hour.has_used_pct);
    TEST_ASSERT_TRUE(DS_TM_CLAUDE_USAGE(&s_m)->stats.present);

    /* Claude reads session_5h, never Codex's five_hour. */
    TEST_ASSERT_EQUAL_INT(
        DS_MSG_TOPIC,
        apply("{\"v\":1,\"type\":\"topic\",\"name\":\"claude_usage\",\"state\":{\"status\":\"ok\","
              "\"data\":{\"five_hour\":{\"used_pct\":5.0,\"resets_at\":null},"
              "\"weekly\":{\"used_pct\":7.0,\"resets_at\":null}}}}"));
    TEST_ASSERT_FALSE(DS_TM_CLAUDE_USAGE(&s_m)->five_hour.present);
    TEST_ASSERT_FALSE(DS_TM_CLAUDE_USAGE(&s_m)->five_hour.has_used_pct);
    TEST_ASSERT_TRUE(DS_TM_CLAUDE_USAGE(&s_m)->weekly.used_pct == 7.0);
    TEST_ASSERT_FALSE(DS_TM_CLAUDE_USAGE(&s_m)->stats.present);

    TEST_ASSERT_EQUAL_INT(
        DS_MSG_TOPIC,
        apply("{\"v\":1,\"type\":\"topic\",\"name\":\"claude_usage\",\"state\":{\"status\":\"ok\","
              "\"data\":{\"session_5h\":{\"used_pct\":5.0,\"resets_at\":null}}}}"));
    TEST_ASSERT_TRUE(DS_TM_CLAUDE_USAGE(&s_m)->five_hour.present);
    TEST_ASSERT_TRUE(DS_TM_CLAUDE_USAGE(&s_m)->five_hour.used_pct == 5.0);
    TEST_ASSERT_FALSE(DS_TM_CLAUDE_USAGE(&s_m)->weekly.present);
}

static void test_mutated_samples(void)
{
    /* Deterministic sample mutations (replacement, insertion, truncating bytes): no ASan/UBSan errors. */
    static const char *k_files[] = {
        "snapshot_active.json", "snapshot_locked.json", "topic_mail_ok.json",
        "topic_health_ok.json", "topic_weather_ok.json", "topic_macros_ok.json",
        "topic_calendar_ok.json", "topic_chat_ok.json", "event_new_item.json",
        "event_session_changed.json", "action_result_ok.json", "topic_session_ok.json",
        "topic_system_ok.json", "topic_discord_ok.json", "topic_discord_redacted.json",
        "event_new_item_discord.json",
    };
    static const char k_bytes[] = "{}[]\":,0-9.eE\\ntfu\xff\xc5\x80 ";
    uint32_t seed = 12345u;
    for (size_t f = 0; f < sizeof(k_files) / sizeof(k_files[0]); f++) {
        char *orig = ds_samples_load(k_files[f]);
        TEST_ASSERT_NOT_NULL(orig);
        size_t len = strlen(orig);
        char *buf = malloc(len + 1);
        TEST_ASSERT_NOT_NULL(buf);
        for (int round = 0; round < 150; round++) {
            memcpy(buf, orig, len + 1);
            size_t n = len;
            for (int k = 0; k < 1 + round % 4; k++) {
                seed = seed * 1103515245u + 12345u;
                size_t pos = (seed >> 8) % n;
                char b = k_bytes[(seed >> 4) % (sizeof(k_bytes) - 1)];
                switch ((seed >> 20) % 3) {
                case 0:
                    buf[pos] = b;
                    break;
                case 1:
                    n = pos + 1; /* truncation */
                    break;
                default:
                    memmove(buf + pos, buf + pos + 1, n - pos - 1); /* byte removal */
                    n--;
                    break;
                }
                if (n == 0) {
                    n = 1;
                }
            }
    /* Once with an active model, once locked. */
            if (round % 2 == 0) {
                load_active();
            } else {
                TEST_ASSERT_EQUAL_INT(DS_MSG_SNAPSHOT, apply_sample("snapshot_locked.json"));
            }
            apply_len(buf, n);
            assert_no_content_when_inactive();
        }
        free(buf);
        free(orig);
    }
}

int main(void)
{
    UNITY_BEGIN();
    RUN_TEST(test_snapshot_active_all_topics_ok);
    RUN_TEST(test_snapshot_active_values);
    RUN_TEST(test_counts_like_daemon_gate);
    RUN_TEST(test_snapshot_locked_from_empty);
    RUN_TEST(test_snapshot_locked_after_active);
    RUN_TEST(test_snapshot_keeps_missing_topics);
    RUN_TEST(test_topic_statuses);
    RUN_TEST(test_topic_ok_samples);
    RUN_TEST(test_events);
    RUN_TEST(test_events_locked_lose_content);
    RUN_TEST(test_lock_clears_content);
    RUN_TEST(test_session_topic_alone_clears_content);
    RUN_TEST(test_session_stale_or_unknown_clears_content);
    RUN_TEST(test_content_while_locked_is_not_stored);
    RUN_TEST(test_hello_and_error);
    RUN_TEST(test_action_results);
    RUN_TEST(test_bad_envelopes_ignored);
    RUN_TEST(test_frame_without_nul_terminator);
    RUN_TEST(test_unknown_topic_in_snapshot_skipped);
    RUN_TEST(test_wrong_field_types_give_zero);
    RUN_TEST(test_redacted_counts);
    RUN_TEST(test_large_frames);
    RUN_TEST(test_long_list_trimmed);
    RUN_TEST(test_deep_nesting);
    RUN_TEST(test_invalid_utf8_and_long_ids);
    RUN_TEST(test_macros_topic_sample);
    RUN_TEST(test_macros_favorites_edge_cases);
    RUN_TEST(test_macros_icon_and_color_types_and_truncation);
    RUN_TEST(test_macros_thirty_trimmed_to_max);
    RUN_TEST(test_system_sample_in_snapshot_and_topic);
    RUN_TEST(test_system_first_reading_has_no_values);
    RUN_TEST(test_system_value_rules);
    RUN_TEST(test_system_history_keeps_last_sixty);
    RUN_TEST(test_system_top_lists_skip_bad_elements);
    RUN_TEST(test_system_long_names_truncated);
    RUN_TEST(test_system_missing_objects_leave_no_residue);
    RUN_TEST(test_system_hidden_while_locked);
    RUN_TEST(test_discord_sample_in_snapshot_and_topic);
    RUN_TEST(test_discord_running_only_true);
    RUN_TEST(test_discord_twenty_five_trimmed_to_max);
    RUN_TEST(test_discord_odd_elements);
    RUN_TEST(test_discord_no_residue);
    RUN_TEST(test_discord_hidden_while_locked);
    RUN_TEST(test_codex_sessions_sample);
    RUN_TEST(test_codex_usage_sample);
    RUN_TEST(test_codex_usage_weekly_only_sample);
    RUN_TEST(test_codex_sessions_locked_counter);
    RUN_TEST(test_codex_wrong_field_types);
    RUN_TEST(test_codex_events);
    RUN_TEST(test_claude_usage_still_reads_session_5h);
    RUN_TEST(test_mutated_samples);
    RUN_TEST(test_snapshot_bad_session_fails_closed);
    RUN_TEST(test_inactive_topics_always_redacted);
    RUN_TEST(test_action_result_while_locked);
    RUN_TEST(test_null_and_zero_distinguishable);
    RUN_TEST(test_long_ids_empty_not_truncated);
    RUN_TEST(test_lone_surrogate_ignored);
    return UNITY_END();
}
