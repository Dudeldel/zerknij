/*
 * Merging the chat and discord lists (ds_chats_build) and the Chat counter on the
 * bar (ds_chats_count): state rules of the "Czaty" tile (decisions 10 and 11 of the plan).
 * The discord topic parser is in test_proto.c.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "ds_samples.h"
#include "model/ds_proto.h"
#include "model/ds_time.h"
#include "ui/ds_chats_view.h"
#include "ds_test_model.h"
#include "unity.h"

/* Model and result are hundreds of KB: static only. */
static ds_model_t s_m;
static ds_chats_t s_out;

void setUp(void)
{
    ds_model_deinit(&s_m);
    ds_tm_model_init_all(&s_m);
    memset(&s_out, 0x5a, sizeof(s_out));
}

void tearDown(void) {}

static void apply_json(const char *json)
{
    TEST_ASSERT_NOT_EQUAL(DS_MSG_IGNORED, ds_proto_apply(&s_m, json, strlen(json), NULL, NULL, NULL));
}

static void apply_sample(const char *name)
{
    char *json = ds_samples_load(name);
    TEST_ASSERT_NOT_NULL_MESSAGE(json, name);
    apply_json(json);
    free(json);
}

static void load_active(void)
{
    apply_sample("snapshot_active.json");
    TEST_ASSERT_TRUE(ds_model_active(&s_m));
}

/* A discord topic from JSON in the test (active model); data_json is the value of "data". */
static void apply_discord(const char *data_json)
{
    char buf[2048];
    int n = snprintf(buf, sizeof(buf),
                     "{\"v\":1,\"type\":\"topic\",\"name\":\"discord\",\"state\":{\"status\":\"ok\","
                     "\"data\":%s}}",
                     data_json);
    TEST_ASSERT_TRUE(n > 0 && (size_t)n < sizeof(buf));
    apply_json(buf);
    TEST_ASSERT_EQUAL_INT(DS_ST_OK, ds_tm_meta(&s_m, "discord")->status);
}

static int64_t iso(const char *s)
{
    int64_t out = 0;
    TEST_ASSERT_TRUE(ds_iso8601_to_epoch(s, &out));
    return out;
}

static void expect_row(uint8_t i, ds_chats_source_t source, uint8_t index, int64_t at)
{
    char what[32];
    snprintf(what, sizeof(what), "row %u", (unsigned)i);
    TEST_ASSERT_TRUE_MESSAGE(i < s_out.n_rows, what);
    TEST_ASSERT_EQUAL_INT_MESSAGE(source, s_out.rows[i].source, what);
    TEST_ASSERT_EQUAL_UINT8_MESSAGE(index, s_out.rows[i].index, what);
    TEST_ASSERT_EQUAL_INT64_MESSAGE(at, s_out.rows[i].at, what);
}

/* --- ds_chats_build on samples -------------------------------------------- */

static void expect_sample_rows(void)
{
    expect_row(0, DS_CHATS_DISCORD, 0, iso("2026-10-06T09:38:10+02:00"));
    expect_row(1, DS_CHATS_CHAT, 0, iso("2026-10-06T09:36:00+02:00"));
    expect_row(2, DS_CHATS_DISCORD, 1, iso("2026-10-06T09:20:05+02:00"));
    expect_row(3, DS_CHATS_CHAT, 1, iso("2026-10-06T09:12:00+02:00"));
    expect_row(4, DS_CHATS_DISCORD, 2, iso("2026-10-06T08:55:40+02:00"));
    expect_row(5, DS_CHATS_CHAT, 2, iso("2026-10-06T08:50:00+02:00"));
    /* Indices point to the right topic entries. */
    TEST_ASSERT_EQUAL_STRING("Marta Wi\xc5\x9bniewska", DS_TM_DISCORD(&s_m)->conversations[s_out.rows[0].index].name);
    TEST_ASSERT_EQUAL_STRING("Pawe\xc5\x82, Ola, Kuba", DS_TM_DISCORD(&s_m)->conversations[s_out.rows[2].index].name);
    TEST_ASSERT_EQUAL_STRING("Ekipa z serwera", DS_TM_DISCORD(&s_m)->conversations[s_out.rows[4].index].name);
    TEST_ASSERT_EQUAL_STRING("Zesp\xc3\xb3\xc5\x82 p\xc5\x82" "atno\xc5\x9b" "ci",
                             DS_TM_CHAT(&s_m)->spaces[s_out.rows[3].index].name);
    TEST_ASSERT_EQUAL_STRING("Og\xc5\x82oszenia", DS_TM_CHAT(&s_m)->spaces[s_out.rows[5].index].name);
}

static void test_build_samples_unread_only(void)
{
    load_active();
    ds_chats_build(&s_m, true, &s_out);
    TEST_ASSERT_EQUAL_INT(DS_VIEW_DATA, s_out.view);
    TEST_ASSERT_EQUAL_INT(DS_T_CHAT, s_out.card_topic);
    TEST_ASSERT_EQUAL_INT32(11, s_out.unread);
    TEST_ASSERT_EQUAL_UINT8(6, s_out.n_rows);
    expect_sample_rows();
}

static void test_build_samples_all(void)
{
    load_active();
    ds_chats_build(&s_m, false, &s_out);
    TEST_ASSERT_EQUAL_INT(DS_VIEW_DATA, s_out.view);
    TEST_ASSERT_EQUAL_INT32(11, s_out.unread);
    TEST_ASSERT_EQUAL_UINT8(7, s_out.n_rows);
    expect_sample_rows();
    /* Coffee and breakfasts: without last, at the end. */
    expect_row(6, DS_CHATS_CHAT, 3, 0);
}

static void test_build_tie_chat_first_then_topic_order(void)
{
    load_active();
    /* A Discord conversation with the same at as the first Chat space (09:36). */
    apply_discord("{\"running\":true,\"unread\":2,\"conversations\":["
                  "{\"id\":\"a\",\"name\":\"A\",\"kind\":\"dm\",\"unread\":1,"
                  "\"last\":{\"sender\":\"A\",\"text\":\"x\",\"at\":\"2026-10-06T09:36:00+02:00\"}},"
                  "{\"id\":\"b\",\"name\":\"B\",\"kind\":\"dm\",\"unread\":1,"
                  "\"last\":{\"sender\":\"B\",\"text\":\"y\",\"at\":\"2026-10-06T09:50:00+02:00\"}},"
                  "{\"id\":\"c\",\"name\":\"C\",\"kind\":\"dm\",\"unread\":1,"
                  "\"last\":{\"sender\":\"C\",\"text\":\"z\",\"at\":\"2026-10-06T09:50:00+02:00\"}}]}");
    ds_chats_build(&s_m, true, &s_out);
    TEST_ASSERT_EQUAL_UINT8(6, s_out.n_rows);
    /* Two Discord conversations with the same at: order from the topic. */
    expect_row(0, DS_CHATS_DISCORD, 1, iso("2026-10-06T09:50:00+02:00"));
    expect_row(1, DS_CHATS_DISCORD, 2, iso("2026-10-06T09:50:00+02:00"));
    /* Chat and Discord with the same at: Chat first. */
    expect_row(2, DS_CHATS_CHAT, 0, iso("2026-10-06T09:36:00+02:00"));
    expect_row(3, DS_CHATS_DISCORD, 0, iso("2026-10-06T09:36:00+02:00"));
    expect_row(4, DS_CHATS_CHAT, 1, iso("2026-10-06T09:12:00+02:00"));
    expect_row(5, DS_CHATS_CHAT, 2, iso("2026-10-06T08:50:00+02:00"));
}

static void test_build_discord_not_running(void)
{
    load_active();
    apply_discord("{\"running\":false,\"unread\":3,\"conversations\":["
                  "{\"id\":\"a\",\"name\":\"A\",\"kind\":\"dm\",\"unread\":3,"
                  "\"last\":{\"sender\":\"A\",\"text\":\"x\",\"at\":\"2026-10-06T09:39:00+02:00\"}}]}");
    for (int unread_only = 0; unread_only < 2; unread_only++) {
        ds_chats_build(&s_m, unread_only != 0, &s_out);
        TEST_ASSERT_EQUAL_INT(DS_VIEW_DATA, s_out.view);
        TEST_ASSERT_EQUAL_INT32(DS_TM_CHAT(&s_m)->unread_total, s_out.unread);
        TEST_ASSERT_EQUAL_INT32(6, s_out.unread);
        /* Chat spaces only: 4 total, 3 with unread. */
        TEST_ASSERT_EQUAL_UINT8(unread_only ? 3 : 4, s_out.n_rows);
        for (uint8_t i = 0; i < s_out.n_rows; i++) {
            TEST_ASSERT_EQUAL_INT(DS_CHATS_CHAT, s_out.rows[i].source);
        }
    }
}

static void test_build_negative_counts_as_zero(void)
{
    load_active();
    DS_TM_CHAT(&s_m)->unread_total = -4;
    DS_TM_DISCORD(&s_m)->unread = -7;
    ds_chats_build(&s_m, true, &s_out);
    TEST_ASSERT_EQUAL_INT32(0, s_out.unread);
    DS_TM_DISCORD(&s_m)->unread = 5;
    ds_chats_build(&s_m, true, &s_out);
    TEST_ASSERT_EQUAL_INT32(5, s_out.unread);
}

static void test_build_unread_only_skips_zero_and_negative(void)
{
    load_active();
    DS_TM_DISCORD(&s_m)->conversations[1].unread = 0;
    DS_TM_DISCORD(&s_m)->conversations[2].unread = -1;
    DS_TM_CHAT(&s_m)->spaces[1].unread = -2;
    ds_chats_build(&s_m, true, &s_out);
    TEST_ASSERT_EQUAL_UINT8(3, s_out.n_rows);
    expect_row(0, DS_CHATS_DISCORD, 0, iso("2026-10-06T09:38:10+02:00"));
    expect_row(1, DS_CHATS_CHAT, 0, iso("2026-10-06T09:36:00+02:00"));
    expect_row(2, DS_CHATS_CHAT, 2, iso("2026-10-06T08:50:00+02:00"));
}

/* --- State table ------------------------------------------------------------- */

/* S_OK_CLOSED and S_STALE_CLOSED: data from running: false (discord only). */
typedef enum {
    S_OK,
    S_STALE,
    S_ERROR,
    S_DISABLED,
    S_NONE,
    S_REDACTED,
    S_OK_CLOSED,
    S_STALE_CLOSED
} state_t;

static const char *const k_state_names[] = {"ok",       "stale", "error",       "disabled",
                                            "brak",     "redacted", "ok bez running",
                                            "stale bez running"};

/* Topic state as after a message from the daemon: on error and when disabled, without data. */
static void set_state(ds_topic_t t, state_t st)
{
    switch (st) {
    case S_OK:
        ds_tm_meta(&s_m, ds_topic_name((ds_topic_t)t))->status = DS_ST_OK;
        break;
    case S_STALE:
        ds_tm_meta(&s_m, ds_topic_name((ds_topic_t)t))->status = DS_ST_STALE;
        strcpy(ds_tm_meta(&s_m, ds_topic_name((ds_topic_t)t))->error, "stary");
        break;
    case S_ERROR:
        ds_model_reset_topic(&s_m, ds_topic_name((ds_topic_t)t));
        ds_tm_meta(&s_m, ds_topic_name((ds_topic_t)t))->status = DS_ST_ERROR;
        strcpy(ds_tm_meta(&s_m, ds_topic_name((ds_topic_t)t))->error, "b\xc5\x82\xc4\x85" "d");
        break;
    case S_DISABLED:
        ds_model_reset_topic(&s_m, ds_topic_name((ds_topic_t)t));
        ds_tm_meta(&s_m, ds_topic_name((ds_topic_t)t))->status = DS_ST_DISABLED;
        break;
    case S_NONE:
        ds_model_reset_topic(&s_m, ds_topic_name((ds_topic_t)t));
        break;
    case S_REDACTED:
        ds_model_reset_topic(&s_m, ds_topic_name((ds_topic_t)t));
        ds_tm_meta(&s_m, ds_topic_name((ds_topic_t)t))->status = DS_ST_REDACTED;
        ds_tm_meta(&s_m, ds_topic_name((ds_topic_t)t))->redacted_count = t == DS_T_CHAT ? 6 : 5;
        break;
    case S_OK_CLOSED:
    case S_STALE_CLOSED:
        set_state(t, st == S_OK_CLOSED ? S_OK : S_STALE);
        DS_TM_DISCORD(&s_m)->running = false;
        break;
    }
}

typedef enum { R_BOTH, R_CHAT, R_DISCORD, R_NONE } rows_t;

static const struct {
    state_t chat;
    state_t discord;
    ds_topic_view_t view;
    ds_topic_t card;
    rows_t rows;
} k_table[] = {
    {S_OK, S_OK, DS_VIEW_DATA, DS_T_CHAT, R_BOTH},
    {S_STALE, S_OK, DS_VIEW_STALE, DS_T_CHAT, R_BOTH},
    {S_ERROR, S_OK, DS_VIEW_STALE, DS_T_CHAT, R_DISCORD},
    {S_OK, S_STALE, DS_VIEW_STALE, DS_T_DISCORD, R_BOTH},
    {S_OK, S_ERROR, DS_VIEW_STALE, DS_T_DISCORD, R_CHAT},
    {S_STALE, S_ERROR, DS_VIEW_STALE, DS_T_CHAT, R_CHAT},
    {S_OK, S_DISABLED, DS_VIEW_DATA, DS_T_CHAT, R_CHAT},
    {S_DISABLED, S_OK, DS_VIEW_DATA, DS_T_CHAT, R_DISCORD},
    {S_NONE, S_OK, DS_VIEW_DATA, DS_T_CHAT, R_DISCORD},
    {S_ERROR, S_ERROR, DS_VIEW_UNAVAILABLE, DS_T_CHAT, R_NONE},
    {S_ERROR, S_NONE, DS_VIEW_UNAVAILABLE, DS_T_CHAT, R_NONE},
    {S_NONE, S_ERROR, DS_VIEW_UNAVAILABLE, DS_T_DISCORD, R_NONE},
    {S_DISABLED, S_ERROR, DS_VIEW_UNAVAILABLE, DS_T_DISCORD, R_NONE},
    {S_DISABLED, S_DISABLED, DS_VIEW_UNAVAILABLE, DS_T_CHAT, R_NONE},
    {S_DISABLED, S_NONE, DS_VIEW_UNAVAILABLE, DS_T_CHAT, R_NONE},
    {S_NONE, S_DISABLED, DS_VIEW_EMPTY, DS_T_CHAT, R_NONE},
    {S_NONE, S_NONE, DS_VIEW_EMPTY, DS_T_CHAT, R_NONE},
    {S_REDACTED, S_REDACTED, DS_VIEW_EMPTY, DS_T_CHAT, R_NONE},
    /* Discord without running does not count as a source with data (decision 2026-10-07). */
    {S_ERROR, S_OK_CLOSED, DS_VIEW_UNAVAILABLE, DS_T_CHAT, R_NONE},
    {S_ERROR, S_STALE_CLOSED, DS_VIEW_UNAVAILABLE, DS_T_CHAT, R_NONE},
    {S_DISABLED, S_OK_CLOSED, DS_VIEW_UNAVAILABLE, DS_T_CHAT, R_NONE},
    {S_NONE, S_OK_CLOSED, DS_VIEW_EMPTY, DS_T_CHAT, R_NONE},
    {S_OK, S_OK_CLOSED, DS_VIEW_DATA, DS_T_CHAT, R_CHAT},
    {S_STALE, S_OK_CLOSED, DS_VIEW_STALE, DS_T_CHAT, R_CHAT},
    {S_OK, S_STALE_CLOSED, DS_VIEW_STALE, DS_T_DISCORD, R_CHAT},
};

static void test_build_state_table(void)
{
    for (size_t i = 0; i < sizeof(k_table) / sizeof(k_table[0]); i++) {
        char what[64];
        snprintf(what, sizeof(what), "chat %s, discord %s", k_state_names[k_table[i].chat],
                 k_state_names[k_table[i].discord]);
        ds_model_deinit(&s_m);
        ds_tm_model_init_all(&s_m);
        load_active();
        set_state(DS_T_CHAT, k_table[i].chat);
        set_state(DS_T_DISCORD, k_table[i].discord);
        memset(&s_out, 0x5a, sizeof(s_out));
        ds_chats_build(&s_m, true, &s_out);

        TEST_ASSERT_EQUAL_INT_MESSAGE(k_table[i].view, s_out.view, what);
        TEST_ASSERT_EQUAL_INT_MESSAGE(k_table[i].card, s_out.card_topic, what);
        int n_chat = 0;
        int n_discord = 0;
        for (uint8_t r = 0; r < s_out.n_rows; r++) {
            if (s_out.rows[r].source == DS_CHATS_CHAT) {
                n_chat++;
            } else {
                n_discord++;
            }
        }
        bool want_chat = k_table[i].rows == R_BOTH || k_table[i].rows == R_CHAT;
        bool want_discord = k_table[i].rows == R_BOTH || k_table[i].rows == R_DISCORD;
        TEST_ASSERT_EQUAL_INT_MESSAGE(want_chat ? 3 : 0, n_chat, what);
        TEST_ASSERT_EQUAL_INT_MESSAGE(want_discord ? 3 : 0, n_discord, what);
        TEST_ASSERT_EQUAL_INT32_MESSAGE((want_chat ? 6 : 0) + (want_discord ? 5 : 0), s_out.unread,
                                        what);
    }
}

/* --- ds_chats_count ------------------------------------------------------------ */

static void test_count_samples(void)
{
    load_active();
    TEST_ASSERT_EQUAL_INT32(11, ds_chats_count(&s_m));
    apply_sample("snapshot_locked.json");
    TEST_ASSERT_FALSE(ds_model_active(&s_m));
    TEST_ASSERT_EQUAL_INT32(11, ds_chats_count(&s_m)); /* 6 + 5 redacted */
}

static void test_count_chat_disabled(void)
{
    load_active();
    set_state(DS_T_CHAT, S_DISABLED);
    TEST_ASSERT_EQUAL_INT32(5, ds_chats_count(&s_m));
}

static void test_count_discord_not_running(void)
{
    load_active();
    apply_discord("{\"running\":false,\"unread\":3,\"conversations\":[]}");
    TEST_ASSERT_EQUAL_INT32(6, ds_chats_count(&s_m));
    ds_tm_meta(&s_m, "discord")->status = DS_ST_STALE;
    TEST_ASSERT_EQUAL_INT32(6, ds_chats_count(&s_m));
    /* Discord alone without running has no data: -1, dimmed icon (decision 2026-10-07). */
    for (int st = 0; st < 2; st++) {
        ds_tm_meta(&s_m, "discord")->status = st == 0 ? DS_ST_OK : DS_ST_STALE;
        set_state(DS_T_CHAT, S_ERROR);
        TEST_ASSERT_EQUAL_INT32(-1, ds_chats_count(&s_m));
        set_state(DS_T_CHAT, S_NONE);
        TEST_ASSERT_EQUAL_INT32(-1, ds_chats_count(&s_m));
        set_state(DS_T_CHAT, S_DISABLED);
        TEST_ASSERT_EQUAL_INT32(-1, ds_chats_count(&s_m));
    }
}

static void test_count_without_data(void)
{
    load_active();
    set_state(DS_T_CHAT, S_ERROR);
    set_state(DS_T_DISCORD, S_ERROR);
    TEST_ASSERT_EQUAL_INT32(-1, ds_chats_count(&s_m));
    set_state(DS_T_CHAT, S_NONE);
    set_state(DS_T_DISCORD, S_NONE);
    TEST_ASSERT_EQUAL_INT32(-1, ds_chats_count(&s_m));
}

static void test_count_older_daemon_without_discord(void)
{
    load_active();
    ds_model_reset_topic(&s_m, "discord");
    TEST_ASSERT_EQUAL_INT32(6, ds_chats_count(&s_m));
}

static void test_count_no_overflow(void)
{
    load_active();
    (*ds_tm_count(&s_m, "chat")) = INT32_MAX;
    (*ds_tm_count(&s_m, "discord")) = INT32_MAX;
    TEST_ASSERT_EQUAL_INT32(INT32_MAX, ds_chats_count(&s_m));
    DS_TM_CHAT(&s_m)->unread_total = INT32_MAX;
    DS_TM_DISCORD(&s_m)->unread = INT32_MAX;
    ds_chats_build(&s_m, true, &s_out);
    TEST_ASSERT_EQUAL_INT32(INT32_MAX, s_out.unread);
}

int main(void)
{
    UNITY_BEGIN();
    RUN_TEST(test_build_samples_unread_only);
    RUN_TEST(test_build_samples_all);
    RUN_TEST(test_build_tie_chat_first_then_topic_order);
    RUN_TEST(test_build_discord_not_running);
    RUN_TEST(test_build_negative_counts_as_zero);
    RUN_TEST(test_build_unread_only_skips_zero_and_negative);
    RUN_TEST(test_build_state_table);
    RUN_TEST(test_count_samples);
    RUN_TEST(test_count_chat_disabled);
    RUN_TEST(test_count_discord_not_running);
    RUN_TEST(test_count_without_data);
    RUN_TEST(test_count_older_daemon_without_discord);
    RUN_TEST(test_count_no_overflow);
    return UNITY_END();
}
