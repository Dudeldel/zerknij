/*
 * ds_action_build and the pending action queue (Review Focus 3).
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "app/ds_actions.h"
#include "unity.h"

static ds_pending_t s_q;

typedef struct {
    int calls;
    bool ok;
    char id[40];
    char code[32];
    char message[DS_STR_TEXT];
} rec_t;

static rec_t s_rec[DS_PENDING_MAX + 1];

void setUp(void)
{
    ds_pending_init(&s_q);
    memset(s_rec, 0, sizeof(s_rec));
}

void tearDown(void)
{
}

static void record(void *user, const ds_action_result_t *res)
{
    rec_t *r = user;
    r->calls++;
    r->ok = res->ok;
    strcpy(r->id, res->id);
    strcpy(r->code, res->error_code);
    strcpy(r->message, res->error_message);
}

static ds_action_result_t ok_result(const char *id)
{
    ds_action_result_t res;
    memset(&res, 0, sizeof(res));
    strcpy(res.id, id);
    res.ok = true;
    return res;
}

/* --- ds_action_build ------------------------------------------------------ */

static void test_build_exact(void)
{
    char buf[256];
    const char *want = "{\"v\":1,\"type\":\"action\",\"id\":\"a7\",\"name\":\"mail.open\","
                       "\"params\":{\"id\":\"x\"}}";
    int n = ds_action_build(buf, sizeof(buf), "a7", "mail.open", "{\"id\":\"x\"}");
    TEST_ASSERT_EQUAL_STRING(want, buf);
    TEST_ASSERT_EQUAL_INT((int)strlen(want), n);
}

static void test_build_null_params_is_empty_object(void)
{
    char buf[256];
    TEST_ASSERT_GREATER_THAN(0, ds_action_build(buf, sizeof(buf), "a1", "media.next", NULL));
    TEST_ASSERT_EQUAL_STRING(
        "{\"v\":1,\"type\":\"action\",\"id\":\"a1\",\"name\":\"media.next\",\"params\":{}}", buf);
}

static void test_build_buffer_too_small(void)
{
    const char *want = "{\"v\":1,\"type\":\"action\",\"id\":\"a7\",\"name\":\"mail.open\","
                       "\"params\":{\"id\":\"x\"}}";
    char buf[256];
    size_t exact = strlen(want) + 1;
    TEST_ASSERT_EQUAL_INT(-1, ds_action_build(buf, exact - 1, "a7", "mail.open", "{\"id\":\"x\"}"));
    TEST_ASSERT_EQUAL_STRING("", buf);
    TEST_ASSERT_EQUAL_INT((int)exact - 1,
                          ds_action_build(buf, exact, "a7", "mail.open", "{\"id\":\"x\"}"));
    TEST_ASSERT_EQUAL_INT(-1, ds_action_build(buf, 0, "a7", "mail.open", NULL));
}

static void test_build_rejects_bad_input(void)
{
    char buf[256];
    /* params must be a JSON object. */
    TEST_ASSERT_EQUAL_INT(-1, ds_action_build(buf, sizeof(buf), "a1", "x", "[1]"));
    TEST_ASSERT_EQUAL_INT(-1, ds_action_build(buf, sizeof(buf), "a1", "x", "{\"a\":"));
    TEST_ASSERT_EQUAL_INT(-1, ds_action_build(buf, sizeof(buf), "a1", "x", "{} {}"));
    TEST_ASSERT_EQUAL_INT(-1, ds_action_build(buf, sizeof(buf), "a1", "x", ""));
    /* id and name without characters that need escaping. */
    TEST_ASSERT_EQUAL_INT(-1, ds_action_build(buf, sizeof(buf), "a\"1", "x", NULL));
    TEST_ASSERT_EQUAL_INT(-1, ds_action_build(buf, sizeof(buf), "a1", "x\\y", NULL));
    TEST_ASSERT_EQUAL_INT(-1, ds_action_build(buf, sizeof(buf), "", "x", NULL));
    TEST_ASSERT_EQUAL_INT(-1, ds_action_build(buf, sizeof(buf), "a1", "", NULL));
    TEST_ASSERT_EQUAL_INT(-1, ds_action_build(buf, sizeof(buf), NULL, "x", NULL));
    TEST_ASSERT_EQUAL_INT(-1, ds_action_build(NULL, 10, "a1", "x", NULL));
}

/* --- pending queue --------------------------------------------------------- */

static void test_resolve_calls_cb_once(void)
{
    TEST_ASSERT_TRUE(ds_pending_add(&s_q, "a1", "mail.open", 1000, record, &s_rec[0]));
    TEST_ASSERT_EQUAL_size_t(1, ds_pending_count(&s_q));
    ds_action_result_t res = ok_result("a1");
    TEST_ASSERT_TRUE(ds_pending_resolve(&s_q, &res));
    TEST_ASSERT_EQUAL_INT(1, s_rec[0].calls);
    TEST_ASSERT_TRUE(s_rec[0].ok);
    TEST_ASSERT_EQUAL_size_t(0, ds_pending_count(&s_q));
    /* Second result with the same id: ignored. */
    TEST_ASSERT_FALSE(ds_pending_resolve(&s_q, &res));
    TEST_ASSERT_EQUAL_INT(1, s_rec[0].calls);
}

static void test_resolve_unknown_id_ignored(void)
{
    TEST_ASSERT_TRUE(ds_pending_add(&s_q, "a1", "x", 1000, record, &s_rec[0]));
    ds_action_result_t res = ok_result("a2");
    TEST_ASSERT_FALSE(ds_pending_resolve(&s_q, &res));
    res = ok_result("");
    TEST_ASSERT_FALSE(ds_pending_resolve(&s_q, &res));
    TEST_ASSERT_EQUAL_INT(0, s_rec[0].calls);
    TEST_ASSERT_EQUAL_size_t(1, ds_pending_count(&s_q));
}

static void test_add_rejects_duplicate_and_bad_id(void)
{
    TEST_ASSERT_TRUE(ds_pending_add(&s_q, "a1", "x", 1000, record, &s_rec[0]));
    TEST_ASSERT_FALSE(ds_pending_add(&s_q, "a1", "x", 1000, record, &s_rec[1]));
    TEST_ASSERT_FALSE(ds_pending_add(&s_q, "", "x", 1000, record, &s_rec[1]));
    TEST_ASSERT_FALSE(ds_pending_add(&s_q, "a123456789012345678", "x", 1000, record, &s_rec[1]));
    TEST_ASSERT_EQUAL_size_t(1, ds_pending_count(&s_q));
}

static void test_cancel_removes_without_cb(void)
{
    TEST_ASSERT_TRUE(ds_pending_add(&s_q, "a1", "x", 1000, record, &s_rec[0]));
    TEST_ASSERT_TRUE(ds_pending_cancel(&s_q, "a1"));
    TEST_ASSERT_FALSE(ds_pending_cancel(&s_q, "a1"));
    ds_action_result_t res = ok_result("a1");
    TEST_ASSERT_FALSE(ds_pending_resolve(&s_q, &res));
    TEST_ASSERT_EQUAL_size_t(0, ds_pending_expire(&s_q, 5000));
    ds_pending_fail_all(&s_q, "unavailable", "Brak połączenia z daemonem");
    TEST_ASSERT_EQUAL_INT(0, s_rec[0].calls);
}

static void test_expire_after_deadline(void)
{
    TEST_ASSERT_TRUE(ds_pending_add(&s_q, "a1", "x", 35000, record, &s_rec[0]));
    TEST_ASSERT_TRUE(ds_pending_add(&s_q, "a2", "macro.run", 600000, record, &s_rec[1]));
    TEST_ASSERT_EQUAL_size_t(0, ds_pending_expire(&s_q, 35000));
    TEST_ASSERT_EQUAL_size_t(1, ds_pending_expire(&s_q, 35001));
    TEST_ASSERT_EQUAL_INT(1, s_rec[0].calls);
    TEST_ASSERT_FALSE(s_rec[0].ok);
    TEST_ASSERT_EQUAL_STRING("a1", s_rec[0].id);
    TEST_ASSERT_EQUAL_STRING("timeout", s_rec[0].code);
    TEST_ASSERT_EQUAL_STRING("Brak odpowiedzi daemona", s_rec[0].message);
    TEST_ASSERT_EQUAL_INT(0, s_rec[1].calls);
    TEST_ASSERT_EQUAL_size_t(0, ds_pending_expire(&s_q, 600000));
    TEST_ASSERT_EQUAL_size_t(1, ds_pending_expire(&s_q, 600001));
    TEST_ASSERT_EQUAL_INT(1, s_rec[1].calls);
    /* After the limit, the daemon's result no longer reaches cb. */
    ds_action_result_t res = ok_result("a1");
    TEST_ASSERT_FALSE(ds_pending_resolve(&s_q, &res));
    TEST_ASSERT_EQUAL_INT(1, s_rec[0].calls);
}

static void test_expire_handles_wraparound(void)
{
    uint32_t start = UINT32_MAX - 1000u;
    uint32_t deadline = start + 35000u; /* wrapped */
    TEST_ASSERT_TRUE(ds_pending_add(&s_q, "a1", "x", deadline, record, &s_rec[0]));
    TEST_ASSERT_EQUAL_size_t(0, ds_pending_expire(&s_q, start + 10u));
    TEST_ASSERT_EQUAL_size_t(0, ds_pending_expire(&s_q, deadline));
    TEST_ASSERT_EQUAL_size_t(1, ds_pending_expire(&s_q, deadline + 1u));
}

static void test_fail_all(void)
{
    TEST_ASSERT_TRUE(ds_pending_add(&s_q, "a1", "x", 1000, record, &s_rec[0]));
    TEST_ASSERT_TRUE(ds_pending_add(&s_q, "a2", "y", 1000, record, &s_rec[1]));
    ds_pending_fail_all(&s_q, "unavailable", "Brak połączenia z daemonem");
    for (int i = 0; i < 2; i++) {
        TEST_ASSERT_EQUAL_INT(1, s_rec[i].calls);
        TEST_ASSERT_EQUAL_STRING("unavailable", s_rec[i].code);
        TEST_ASSERT_EQUAL_STRING("Brak połączenia z daemonem", s_rec[i].message);
    }
    TEST_ASSERT_EQUAL_size_t(0, ds_pending_count(&s_q));
}

static void test_capacity(void)
{
    char id[DS_ACTION_ID_CAP];
    for (int i = 0; i < DS_PENDING_MAX; i++) {
        snprintf(id, sizeof(id), "a%d", i + 1);
        TEST_ASSERT_TRUE(ds_pending_add(&s_q, id, "x", 1000, record, &s_rec[i]));
    }
    TEST_ASSERT_FALSE(ds_pending_add(&s_q, "a99", "x", 1000, record, &s_rec[DS_PENDING_MAX]));
    TEST_ASSERT_TRUE(ds_pending_cancel(&s_q, "a5"));
    TEST_ASSERT_TRUE(ds_pending_add(&s_q, "a99", "x", 1000, record, &s_rec[DS_PENDING_MAX]));
}

/* cb may add a new action during fail_all and expire (e.g. a retry). */
static int s_reentrant_adds;

static void readd(void *user, const ds_action_result_t *res)
{
    (void)res;
    ds_pending_t *q = user;
    if (s_reentrant_adds++ == 0) {
        TEST_ASSERT_TRUE(ds_pending_add(q, "a50", "x", 999999, NULL, NULL));
    }
}

static void test_callbacks_may_reenter(void)
{
    s_reentrant_adds = 0;
    TEST_ASSERT_TRUE(ds_pending_add(&s_q, "a1", "x", 1000, readd, &s_q));
    TEST_ASSERT_EQUAL_size_t(1, ds_pending_expire(&s_q, 2000));
    TEST_ASSERT_EQUAL_size_t(1, ds_pending_count(&s_q));
    TEST_ASSERT_TRUE(ds_pending_cancel(&s_q, "a50"));

    s_reentrant_adds = 0;
    TEST_ASSERT_TRUE(ds_pending_add(&s_q, "a1", "x", 1000, readd, &s_q));
    ds_pending_fail_all(&s_q, "unavailable", "Brak połączenia z daemonem");
    /* An action added during fail_all stays (does not receive someone else's error). */
    TEST_ASSERT_EQUAL_size_t(1, ds_pending_count(&s_q));
}

int main(void)
{
    UNITY_BEGIN();
    RUN_TEST(test_build_exact);
    RUN_TEST(test_build_null_params_is_empty_object);
    RUN_TEST(test_build_buffer_too_small);
    RUN_TEST(test_build_rejects_bad_input);
    RUN_TEST(test_resolve_calls_cb_once);
    RUN_TEST(test_resolve_unknown_id_ignored);
    RUN_TEST(test_add_rejects_duplicate_and_bad_id);
    RUN_TEST(test_cancel_removes_without_cb);
    RUN_TEST(test_expire_after_deadline);
    RUN_TEST(test_expire_handles_wraparound);
    RUN_TEST(test_fail_all);
    RUN_TEST(test_capacity);
    RUN_TEST(test_callbacks_may_reenter);
    return UNITY_END();
}
