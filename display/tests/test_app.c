/*
 * ds_app: connection, retrying, model clearing, actions with limits
 * and cover art (Review Focus 2 and 3). Network from the ds_fake_net fake, time
 * from ds_platform_host_set_ms, token from the platform fake ("test").
 */
#define _POSIX_C_SOURCE 200809L

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "app/ds_app.h"
#include "cJSON.h"
#include "ds_fake_net.h"
#include "ds_platform.h"
#include "ds_samples.h"
#include "ds_test_model.h"
#include "unity.h"

#define WS_URL "ws://127.0.0.1:8765/api/v1/ws?token=test"
#define ART_URL "http://127.0.0.1:8765/api/v1/media/art?token=test"

/* --- listener ---------------------------------------------------------------- */

static int s_model_calls;
static uint32_t s_model_masks; /* OR of bits from all calls */
static ds_slot_mask_t s_model_last;
static int s_event_calls;
static ds_event_t s_event;
static int s_conn_calls;
static bool s_conn_last;

static void on_model(ds_slot_mask_t changed)
{
    s_model_calls++;
    s_model_masks |= changed;
    s_model_last = changed;
}

static void on_event(const ds_event_t *ev)
{
    s_event_calls++;
    s_event = *ev;
}

static void on_connection(bool connected)
{
    s_conn_calls++;
    s_conn_last = connected;
}

static const ds_app_listener_t s_listener = {on_model, on_event, on_connection, NULL};

/* --- action results -------------------------------------------------------- */

typedef struct {
    int calls;
    bool ok;
    char id[40];
    char code[32];
    char message[DS_STR_TEXT];
    char *result_json;
} rec_t;

static rec_t s_rec[DS_PENDING_MAX + 2];

static void record(void *user, const ds_action_result_t *res)
{
    rec_t *r = user;
    r->calls++;
    r->ok = res->ok;
    snprintf(r->id, sizeof(r->id), "%s", res->id);
    snprintf(r->code, sizeof(r->code), "%s", res->error_code);
    snprintf(r->message, sizeof(r->message), "%s", res->error_message);
    free(r->result_json);
    r->result_json = res->result_json != NULL ? strdup(res->result_json) : NULL;
}

/* --- cover art --------------------------------------------------------------- */

static int s_art_calls;
static int s_art_status;
static size_t s_art_len;
static char s_art_type[32];

static void on_art(void *user, int status, const uint8_t *data, size_t len,
                   const char *content_type)
{
    (void)user;
    (void)data;
    s_art_calls++;
    s_art_status = status;
    s_art_len = len;
    snprintf(s_art_type, sizeof(s_art_type), "%s", content_type);
}

/* --- helpers ----------------------------------------------------------------- */

void setUp(void)
{
    /* Restart closes the previous test's actions before counters are zeroed. */
    ds_platform_host_set_ms(0);
    ds_app_init();
    ds_fake_net_reset();
    s_model_calls = 0;
    s_model_masks = 0;
    s_model_last = 0;
    s_event_calls = 0;
    memset(&s_event, 0, sizeof(s_event));
    s_conn_calls = 0;
    s_conn_last = false;
    s_art_calls = 0;
    s_art_status = -1;
    s_art_len = 0;
    s_art_type[0] = '\0';
    memset(s_rec, 0, sizeof(s_rec));
    ds_app_init();
    ds_app_set_listener(&s_listener);
}

void tearDown(void)
{
    for (size_t i = 0; i < sizeof(s_rec) / sizeof(s_rec[0]); i++) {
        free(s_rec[i].result_json);
        s_rec[i].result_json = NULL;
    }
    ds_fake_net_reset();
    ds_platform_host_set_token(NULL);
}

static void at(uint32_t ms)
{
    ds_platform_host_set_ms(ms);
    ds_app_tick();
}

static void send_sample(const char *name)
{
    char *json = ds_samples_load(name);
    TEST_ASSERT_NOT_NULL_MESSAGE(json, name);
    ds_fake_net_message(json);
    free(json);
}

/* action_result sample with a replaced id. */
static void send_result_sample(const char *name, const char *id)
{
    char *json = ds_samples_load(name);
    TEST_ASSERT_NOT_NULL_MESSAGE(json, name);
    cJSON *root = cJSON_Parse(json);
    free(json);
    TEST_ASSERT_NOT_NULL(root);
    TEST_ASSERT_TRUE(cJSON_ReplaceItemInObject(root, "id", cJSON_CreateString(id)));
    char *text = cJSON_PrintUnformatted(root);
    cJSON_Delete(root);
    TEST_ASSERT_NOT_NULL(text);
    ds_fake_net_message(text);
    cJSON_free(text);
}

/* Connection with an active session; the subscriptions it sent are forgotten (test_subscribe). */
static void open_active(void)
{
    ds_fake_net_open();
    send_sample("hello.json");
    send_sample("snapshot_active.json");
    TEST_ASSERT_TRUE(ds_model_active(ds_app_model()));
    TEST_ASSERT_EQUAL_INT(2, ds_fake_net_sent_count());
    ds_fake_net_clear_sent();
}

static bool model_contains(const char *needle)
{
    return ds_tm_contains(ds_app_model(), needle);
}

static char s_id_buf[DS_ACTION_ID_CAP];

static const char *action_id(uint32_t n)
{
    snprintf(s_id_buf, sizeof(s_id_buf), "a%u", (unsigned)n);
    return s_id_buf;
}

/* --- connection ------------------------------------------------------------- */

static void test_connects_on_start_with_token(void)
{
    TEST_ASSERT_EQUAL_INT(1, ds_fake_net_connect_count());
    TEST_ASSERT_EQUAL_STRING(WS_URL, ds_fake_net_last_url());
    TEST_ASSERT_FALSE(ds_app_connected());
    TEST_ASSERT_EQUAL_INT(0, s_conn_calls);
}

static void test_hello_and_snapshot_give_model_mask(void)
{
    ds_fake_net_open();
    TEST_ASSERT_TRUE(ds_app_connected());
    TEST_ASSERT_TRUE(ds_app_model()->connected);
    TEST_ASSERT_EQUAL_INT(1, s_conn_calls);
    TEST_ASSERT_TRUE(s_conn_last);

    send_sample("hello.json");
    TEST_ASSERT_EQUAL_INT(0, s_model_calls);

    send_sample("snapshot_active.json");
    TEST_ASSERT_EQUAL_INT(20, DS_T__COUNT);
    TEST_ASSERT_EQUAL_INT(DS_T_CODEX_USAGE + 1, DS_T__COUNT);
    TEST_ASSERT_EQUAL_INT(1, s_model_calls);
    /* The first layout brought the topics' slots: a full refresh. */
    TEST_ASSERT_EQUAL_HEX64(DS_SLOT_MASK_ALL, s_model_last);
    TEST_ASSERT_TRUE(model_contains("DEMO-412"));

    /* The next snapshot (same layout): the topics' slots and the layout's. */
    send_sample("snapshot_active.json");
    TEST_ASSERT_EQUAL_HEX64(ds_tm_known_mask(ds_app_model()) | ds_model_mask(ds_app_model(), "layout"),
                            s_model_last);
}

static void test_close_4001_clears_and_fails_pending(void)
{
    open_active();
    TEST_ASSERT_NOT_EQUAL(0, ds_app_action("mail.open", "{\"id\":\"x\"}", record, &s_rec[0]));
    s_model_calls = 0;

    ds_fake_net_closed(4001);

    TEST_ASSERT_FALSE(ds_app_connected());
    TEST_ASSERT_FALSE(ds_app_model()->connected);
    TEST_ASSERT_EQUAL_INT(2, s_conn_calls);
    TEST_ASSERT_FALSE(s_conn_last);
    /* Content removed from the model memory; the UI gets a mask of cleared topics. */
    TEST_ASSERT_FALSE(model_contains("DEMO-412"));
    TEST_ASSERT_FALSE(model_contains("Faktura do akceptacji"));
    TEST_ASSERT_FALSE(model_contains("Pod wiatr"));
    TEST_ASSERT_EQUAL_INT(DS_ST_NONE, ds_model_status(ds_app_model(), "jira"));
    TEST_ASSERT_EQUAL_INT(1, s_model_calls);
    TEST_ASSERT_EQUAL_HEX64(ds_model_content_mask(ds_app_model()) | DS_TM_BIT(ds_app_model(), DS_T_SESSION), s_model_last);
    /* A pending action gets unavailable. */
    TEST_ASSERT_EQUAL_INT(1, s_rec[0].calls);
    TEST_ASSERT_FALSE(s_rec[0].ok);
    TEST_ASSERT_EQUAL_STRING("unavailable", s_rec[0].code);
    TEST_ASSERT_EQUAL_STRING("Brak połączenia z daemonem", s_rec[0].message);

    /* Fail-closed: session unknown until the snapshot of the new connection. */
    TEST_ASSERT_FALSE(ds_model_active(ds_app_model()));
    TEST_ASSERT_EQUAL_INT(DS_ST_NONE, ds_model_status(ds_app_model(), "session"));
    at(1000);
    ds_fake_net_open();
    TEST_ASSERT_TRUE(ds_app_connected());
    TEST_ASSERT_FALSE(ds_model_active(ds_app_model()));
    TEST_ASSERT_FALSE(ds_app_fetch_art(on_art, NULL));
    send_sample("hello.json");
    TEST_ASSERT_FALSE(ds_model_active(ds_app_model()));
    send_sample("snapshot_active.json");
    TEST_ASSERT_TRUE(ds_model_active(ds_app_model()));
}

static void test_retry_schedule(void)
{
    ds_fake_net_open();
    ds_fake_net_closed(4001); /* ms 0 */
    TEST_ASSERT_EQUAL_INT(1, ds_fake_net_connect_count());

    const uint32_t retries[] = {1000, 3000, 8000, 18000, 28000, 38000};
    for (size_t i = 0; i < sizeof(retries) / sizeof(retries[0]); i++) {
        at(retries[i] - 1);
        TEST_ASSERT_EQUAL_INT_MESSAGE((int)i + 1, ds_fake_net_connect_count(), "too early");
        at(retries[i]);
        TEST_ASSERT_EQUAL_INT_MESSAGE((int)i + 2, ds_fake_net_connect_count(), "no retry");
        TEST_ASSERT_EQUAL_STRING(WS_URL, ds_fake_net_last_url());
        ds_fake_net_closed(1006); /* failed open */
    }
    /* Failed opens do not change the connection state for the UI. */
    TEST_ASSERT_EQUAL_INT(2, s_conn_calls);

    /* A successful open resets the counter: the next close gives 1 s again. */
    at(48000);
    TEST_ASSERT_EQUAL_INT(8, ds_fake_net_connect_count());
    ds_fake_net_open();
    at(50000);
    ds_fake_net_closed(1001);
    at(50999);
    TEST_ASSERT_EQUAL_INT(8, ds_fake_net_connect_count());
    at(51000);
    TEST_ASSERT_EQUAL_INT(9, ds_fake_net_connect_count());
}

static void test_connect_failing_synchronously_is_retried(void)
{
    ds_fake_net_open();
    ds_fake_net_set_connect_fails(true);
    ds_fake_net_closed(1006);
    at(1000);
    TEST_ASSERT_EQUAL_INT(2, ds_fake_net_connect_count());
    at(2999);
    TEST_ASSERT_EQUAL_INT(2, ds_fake_net_connect_count());
    at(3000);
    TEST_ASSERT_EQUAL_INT(3, ds_fake_net_connect_count());
    ds_fake_net_set_connect_fails(false);
    at(8000);
    TEST_ASSERT_EQUAL_INT(4, ds_fake_net_connect_count());
    ds_fake_net_open();
    TEST_ASSERT_TRUE(ds_app_connected());
}

/* Daemon unavailable from the start: one on_connection(false) within 20 s. */
static void test_unavailable_from_start_reports_once(void)
{
    /* Connections rejected immediately (synchronously). */
    ds_fake_net_reset();
    ds_fake_net_set_connect_fails(true);
    s_conn_calls = 0;
    ds_app_init();
    for (uint32_t ms = 0; ms <= 20000; ms += 100) {
        at(ms);
    }
    TEST_ASSERT_EQUAL_INT(1, s_conn_calls);
    TEST_ASSERT_FALSE(s_conn_last);
    TEST_ASSERT_EQUAL_INT(5, ds_fake_net_connect_count()); /* 0, 1, 3, 8, 18 s */

    /* Connections closed by the browser (asynchronously). */
    ds_fake_net_reset();
    s_conn_calls = 0;
    ds_platform_host_set_ms(0);
    ds_app_init();
    for (uint32_t ms = 0; ms <= 20000; ms += 100) {
        at(ms);
        ds_fake_net_closed(1006);
    }
    TEST_ASSERT_EQUAL_INT(1, s_conn_calls);
    TEST_ASSERT_FALSE(s_conn_last);
    TEST_ASSERT_EQUAL_INT(5, ds_fake_net_connect_count());
}

/* Empty token: no connecting and no retries, one on_connection(false). */
static void test_empty_token_never_connects(void)
{
    ds_fake_net_reset();
    s_conn_calls = 0;
    ds_platform_host_set_token("");
    ds_app_init();
    TEST_ASSERT_EQUAL_INT(1, s_conn_calls);
    TEST_ASSERT_FALSE(s_conn_last);
    for (uint32_t ms = 0; ms <= 60000; ms += 500) {
        at(ms);
    }
    TEST_ASSERT_EQUAL_INT(0, ds_fake_net_connect_count());
    TEST_ASSERT_EQUAL_INT(1, s_conn_calls);
    TEST_ASSERT_FALSE(ds_app_connected());
    TEST_ASSERT_EQUAL_UINT32(0, ds_app_action("media.next", NULL, record, &s_rec[0]));
    TEST_ASSERT_EQUAL_STRING("unavailable", s_rec[0].code);
    TEST_ASSERT_FALSE(ds_app_fetch_art(on_art, NULL));
}

/* --- late and duplicate network events ---------------------------------------- */

static void raw_sample(const char *name)
{
    char *json = ds_samples_load(name);
    TEST_ASSERT_NOT_NULL_MESSAGE(json, name);
    ds_fake_net_raw_message(json);
    free(json);
}

static void test_double_close_ignored(void)
{
    open_active();
    TEST_ASSERT_NOT_EQUAL(0, ds_app_action("mail.open", "{\"id\":\"x\"}", record, &s_rec[0]));
    ds_fake_net_closed(1006);
    ds_fake_net_raw_close(1006); /* on_close in WAIT */
    TEST_ASSERT_EQUAL_INT(2, s_conn_calls);
    TEST_ASSERT_EQUAL_INT(1, s_rec[0].calls);
    /* Schedule unchanged: retry after 1 s, not after 2 s. */
    at(999);
    TEST_ASSERT_EQUAL_INT(1, ds_fake_net_connect_count());
    at(1000);
    TEST_ASSERT_EQUAL_INT(2, ds_fake_net_connect_count());
}

static void test_double_close_while_connecting(void)
{
    ds_fake_net_raw_close(1006);
    ds_fake_net_raw_close(1006);
    TEST_ASSERT_EQUAL_INT(1, s_conn_calls);
    at(1000);
    TEST_ASSERT_EQUAL_INT(2, ds_fake_net_connect_count());
}

static void test_message_outside_open_ignored(void)
{
    /* CONNECTING: przed on_open. */
    raw_sample("snapshot_active.json");
    TEST_ASSERT_FALSE(model_contains("DEMO-412"));
    TEST_ASSERT_FALSE(ds_model_active(ds_app_model()));
    TEST_ASSERT_EQUAL_INT(0, s_model_calls);
    /* WAIT: after close. */
    ds_fake_net_open();
    ds_fake_net_closed(1006);
    s_model_calls = 0;
    raw_sample("snapshot_active.json");
    raw_sample("event_new_item.json");
    TEST_ASSERT_FALSE(model_contains("DEMO-412"));
    TEST_ASSERT_FALSE(ds_model_active(ds_app_model()));
    TEST_ASSERT_EQUAL_INT(0, s_model_calls);
    TEST_ASSERT_EQUAL_INT(0, s_event_calls);
}

static void test_late_open_in_wait_ignored(void)
{
    ds_fake_net_open();
    ds_fake_net_closed(1006);
    ds_fake_net_raw_open();
    TEST_ASSERT_FALSE(ds_app_connected());
    TEST_ASSERT_EQUAL_INT(2, s_conn_calls);
    TEST_ASSERT_FALSE(s_conn_last);
    at(1000);
    TEST_ASSERT_EQUAL_INT(2, ds_fake_net_connect_count());
}

static void test_no_retry_while_connecting_or_open(void)
{
    at(60000);
    TEST_ASSERT_EQUAL_INT(1, ds_fake_net_connect_count());
    ds_fake_net_open();
    at(120000);
    TEST_ASSERT_EQUAL_INT(1, ds_fake_net_connect_count());
}

/* --- messages ---------------------------------------------------------------- */

static void test_event_goes_to_listener(void)
{
    open_active();
    send_sample("event_new_item.json");
    TEST_ASSERT_EQUAL_INT(1, s_event_calls);
    TEST_ASSERT_EQUAL_INT(DS_EV_NEW_ITEM, s_event.kind);
    TEST_ASSERT_EQUAL_STRING("jira", s_event.topic);
    TEST_ASSERT_EQUAL_STRING("DEMO-413", s_event.id);
    TEST_ASSERT_EQUAL_STRING("Nowy błąd w eksporcie faktur", s_event.title);
}

static void test_topic_message_gives_mask(void)
{
    open_active();
    s_model_calls = 0;
    send_sample("topic_mail_ok.json");
    TEST_ASSERT_EQUAL_INT(1, s_model_calls);
    TEST_ASSERT_EQUAL_HEX64(DS_TM_BIT(ds_app_model(), DS_T_MAIL), s_model_last);
}

static void test_error_and_garbage_ignored(void)
{
    open_active();
    s_model_calls = 0;
    send_sample("error.json");
    ds_fake_net_message("nie JSON");
    ds_fake_net_message("{\"v\":1,\"type\":\"action_result\",\"id\":\"a1\",\"ok\":true}");
    TEST_ASSERT_EQUAL_INT(0, s_model_calls);
    TEST_ASSERT_EQUAL_INT(0, s_event_calls);
    TEST_ASSERT_TRUE(ds_app_connected());
}

static void test_no_listener_is_safe(void)
{
    ds_app_set_listener(NULL);
    open_active();
    send_sample("event_new_item.json");
    ds_fake_net_closed(4001);
    TEST_ASSERT_EQUAL_INT(0, s_model_calls + s_event_calls + s_conn_calls);
}

/* --- actions ------------------------------------------------------------------- */

static void test_action_sends_frame_and_gets_result(void)
{
    open_active();
    uint32_t id = ds_app_action("jira.transitions", "{\"key\":\"DEMO-412\"}", record, &s_rec[0]);
    TEST_ASSERT_EQUAL_UINT32(1, id);
    TEST_ASSERT_EQUAL_INT(1, ds_fake_net_sent_count());
    TEST_ASSERT_EQUAL_STRING("{\"v\":1,\"type\":\"action\",\"id\":\"a1\",\"name\":\"jira.transitions\","
                             "\"params\":{\"key\":\"DEMO-412\"}}",
                             ds_fake_net_sent(0));

    send_result_sample("action_result_ok.json", "a1");
    TEST_ASSERT_EQUAL_INT(1, s_rec[0].calls);
    TEST_ASSERT_TRUE(s_rec[0].ok);
    TEST_ASSERT_EQUAL_STRING("a1", s_rec[0].id);
    TEST_ASSERT_NOT_NULL(s_rec[0].result_json);
    TEST_ASSERT_NOT_NULL(strstr(s_rec[0].result_json, "\"key\":\"DEMO-412\""));
    TEST_ASSERT_NOT_NULL(strstr(s_rec[0].result_json, "\"transitions\""));

    /* Second result with the same id: ignored. */
    send_result_sample("action_result_ok.json", "a1");
    TEST_ASSERT_EQUAL_INT(1, s_rec[0].calls);
}

static void test_action_ids_increase(void)
{
    open_active();
    TEST_ASSERT_EQUAL_UINT32(1, ds_app_action("media.next", NULL, record, &s_rec[0]));
    TEST_ASSERT_EQUAL_UINT32(2, ds_app_action("media.next", NULL, record, &s_rec[1]));
    TEST_ASSERT_NOT_NULL(strstr(ds_fake_net_sent(1), "\"id\":\"a2\""));
    TEST_ASSERT_NOT_NULL(strstr(ds_fake_net_sent(1), "\"params\":{}"));
}

static void test_action_error_result(void)
{
    open_active();
    uint32_t id = ds_app_action("macro.run", "{\"id\":\"startup\"}", record, &s_rec[0]);
    send_result_sample("action_result_error.json", action_id(id));
    TEST_ASSERT_EQUAL_INT(1, s_rec[0].calls);
    TEST_ASSERT_FALSE(s_rec[0].ok);
    TEST_ASSERT_EQUAL_STRING("locked", s_rec[0].code);
    TEST_ASSERT_EQUAL_STRING("Komputer jest zablokowany", s_rec[0].message);
    TEST_ASSERT_NULL(s_rec[0].result_json);
}

static void test_action_timeout(void)
{
    open_active();
    TEST_ASSERT_NOT_EQUAL(0, ds_app_action("mail.open", "{\"id\":\"x\"}", record, &s_rec[0]));
    at(35000);
    TEST_ASSERT_EQUAL_INT(0, s_rec[0].calls);
    at(35001);
    TEST_ASSERT_EQUAL_INT(1, s_rec[0].calls);
    TEST_ASSERT_EQUAL_STRING("timeout", s_rec[0].code);
    TEST_ASSERT_EQUAL_STRING("Brak odpowiedzi daemona", s_rec[0].message);
    /* Late result does not reach cb. */
    send_result_sample("action_result_ok.json", "a1");
    TEST_ASSERT_EQUAL_INT(1, s_rec[0].calls);
}

static void test_macro_run_timeout_600s(void)
{
    open_active();
    at(1000);
    TEST_ASSERT_NOT_EQUAL(0, ds_app_action("macro.run", "{\"id\":\"startup\"}", record, &s_rec[0]));
    at(36001);
    TEST_ASSERT_EQUAL_INT(0, s_rec[0].calls);
    at(601000);
    TEST_ASSERT_EQUAL_INT(0, s_rec[0].calls);
    at(601001);
    TEST_ASSERT_EQUAL_INT(1, s_rec[0].calls);
    TEST_ASSERT_EQUAL_STRING("timeout", s_rec[0].code);
}

static void test_cancel_before_result(void)
{
    open_active();
    uint32_t id = ds_app_action("mail.open", "{\"id\":\"x\"}", record, &s_rec[0]);
    ds_app_cancel(id);
    send_result_sample("action_result_ok.json", action_id(id));
    at(40000);
    ds_fake_net_closed(1006);
    TEST_ASSERT_EQUAL_INT(0, s_rec[0].calls);
    ds_app_cancel(id); /* second time has no effect */
    ds_app_cancel(0);
}

static void test_unknown_result_ignored(void)
{
    open_active();
    TEST_ASSERT_NOT_EQUAL(0, ds_app_action("mail.open", "{\"id\":\"x\"}", record, &s_rec[0]));
    send_result_sample("action_result_ok.json", "a999");
    send_result_sample("action_result_ok.json", "a-100");
    TEST_ASSERT_EQUAL_INT(0, s_rec[0].calls);
    send_result_sample("action_result_ok.json", "a1");
    TEST_ASSERT_EQUAL_INT(1, s_rec[0].calls);
}

static void test_action_without_connection(void)
{
    /* Connecting is in progress, so there is no connection yet. */
    TEST_ASSERT_EQUAL_UINT32(0, ds_app_action("media.next", NULL, record, &s_rec[0]));
    TEST_ASSERT_EQUAL_INT(1, s_rec[0].calls);
    TEST_ASSERT_EQUAL_STRING("unavailable", s_rec[0].code);
    TEST_ASSERT_EQUAL_STRING("Brak połączenia z daemonem", s_rec[0].message);
    TEST_ASSERT_EQUAL_INT(0, ds_fake_net_sent_count());

    ds_fake_net_open();
    ds_fake_net_closed(1006);
    TEST_ASSERT_EQUAL_UINT32(0, ds_app_action("media.next", NULL, record, &s_rec[1]));
    TEST_ASSERT_EQUAL_INT(1, s_rec[1].calls);
    TEST_ASSERT_EQUAL_STRING("unavailable", s_rec[1].code);
    /* NULL as cb is allowed. */
    TEST_ASSERT_EQUAL_UINT32(0, ds_app_action("media.next", NULL, NULL, NULL));
}

static void test_too_many_actions(void)
{
    open_active();
    for (int i = 0; i < DS_PENDING_MAX; i++) {
        TEST_ASSERT_NOT_EQUAL(0, ds_app_action("media.next", NULL, record, &s_rec[i]));
    }
    TEST_ASSERT_EQUAL_UINT32(0, ds_app_action("media.next", NULL, record, &s_rec[DS_PENDING_MAX]));
    TEST_ASSERT_EQUAL_INT(1, s_rec[DS_PENDING_MAX].calls);
    TEST_ASSERT_EQUAL_STRING("busy", s_rec[DS_PENDING_MAX].code);
    TEST_ASSERT_EQUAL_STRING("Za dużo akcji naraz", s_rec[DS_PENDING_MAX].message);
    TEST_ASSERT_EQUAL_INT(DS_PENDING_MAX, ds_fake_net_sent_count());
    for (int i = 0; i < DS_PENDING_MAX; i++) {
        TEST_ASSERT_EQUAL_INT(0, s_rec[i].calls);
    }
}

static void test_action_bad_params(void)
{
    open_active();
    TEST_ASSERT_EQUAL_UINT32(0, ds_app_action("mail.open", "[1]", record, &s_rec[0]));
    TEST_ASSERT_EQUAL_INT(1, s_rec[0].calls);
    TEST_ASSERT_EQUAL_STRING("invalid_params", s_rec[0].code);
    TEST_ASSERT_EQUAL_INT(0, ds_fake_net_sent_count());
    /* A failed action does not take a slot in the queue. */
    for (int i = 0; i < DS_PENDING_MAX; i++) {
        TEST_ASSERT_NOT_EQUAL(0, ds_app_action("media.next", NULL, NULL, NULL));
    }
}

static void test_action_sent_when_locked(void)
{
    ds_fake_net_open();
    send_sample("snapshot_locked.json");
    TEST_ASSERT_FALSE(ds_model_active(ds_app_model()));
    uint32_t id = ds_app_action("media.next", NULL, record, &s_rec[0]);
    TEST_ASSERT_NOT_EQUAL(0, id);
    TEST_ASSERT_EQUAL_INT(1, ds_fake_net_sent_count());
    send_result_sample("action_result_error.json", action_id(id));
    TEST_ASSERT_EQUAL_INT(1, s_rec[0].calls);
    TEST_ASSERT_EQUAL_STRING("locked", s_rec[0].code);
    /* Outside active the error message does not go through the parser. */
    TEST_ASSERT_EQUAL_STRING("", s_rec[0].message);
}

/* An action's result may immediately send the next action. */
static uint32_t s_chained;

static void chain(void *user, const ds_action_result_t *res)
{
    record(user, res);
    s_chained = ds_app_action("media.next", NULL, record, &s_rec[1]);
}

static void test_callback_may_start_next_action(void)
{
    open_active();
    s_chained = 0;
    uint32_t id = ds_app_action("media.previous", NULL, chain, &s_rec[0]);
    send_result_sample("action_result_ok.json", action_id(id));
    TEST_ASSERT_EQUAL_INT(1, s_rec[0].calls);
    TEST_ASSERT_EQUAL_UINT32(id + 1, s_chained);
    TEST_ASSERT_EQUAL_INT(2, ds_fake_net_sent_count());

    /* After disconnect cb gets unavailable, and an immediate retry too. */
    s_rec[0].calls = 0;
    s_rec[1].calls = 0;
    id = ds_app_action("media.previous", NULL, chain, &s_rec[0]);
    ds_fake_net_closed(1006);
    TEST_ASSERT_EQUAL_INT(1, s_rec[0].calls);
    TEST_ASSERT_EQUAL_UINT32(0, s_chained);
    TEST_ASSERT_EQUAL_INT(2, s_rec[1].calls); /* first action of the chain and the retry */
}

/* --- cover art --------------------------------------------------------------- */

static void test_fetch_art(void)
{
    TEST_ASSERT_FALSE(ds_app_fetch_art(on_art, NULL)); /* without a connection */
    open_active();
    TEST_ASSERT_TRUE(ds_app_fetch_art(on_art, NULL));
    TEST_ASSERT_EQUAL_INT(1, ds_fake_net_http_count());
    TEST_ASSERT_EQUAL_STRING(ART_URL, ds_fake_net_http_url(0));
    static const uint8_t jpeg[4] = {0xff, 0xd8, 0xff, 0xe0};
    ds_fake_net_http_respond(200, jpeg, sizeof(jpeg), "image/jpeg");
    TEST_ASSERT_EQUAL_INT(1, s_art_calls);
    TEST_ASSERT_EQUAL_INT(200, s_art_status);
    TEST_ASSERT_EQUAL_size_t(4, s_art_len);
    TEST_ASSERT_EQUAL_STRING("image/jpeg", s_art_type);
}

static void test_fetch_art_error_status_passed(void)
{
    open_active();
    TEST_ASSERT_TRUE(ds_app_fetch_art(on_art, NULL));
    ds_fake_net_http_respond(404, NULL, 0, "application/json");
    TEST_ASSERT_EQUAL_INT(1, s_art_calls);
    TEST_ASSERT_EQUAL_INT(404, s_art_status);
}

static void test_fetch_art_size_limit(void)
{
    open_active();
    uint8_t *big = calloc(DS_ART_MAX_BYTES + 1u, 1);
    TEST_ASSERT_NOT_NULL(big);
    TEST_ASSERT_TRUE(ds_app_fetch_art(on_art, NULL));
    ds_fake_net_http_respond(200, big, DS_ART_MAX_BYTES, "image/jpeg");
    TEST_ASSERT_EQUAL_INT(1, s_art_calls);
    TEST_ASSERT_EQUAL_INT(200, s_art_status);
    TEST_ASSERT_EQUAL_size_t(DS_ART_MAX_BYTES, s_art_len);

    TEST_ASSERT_TRUE(ds_app_fetch_art(on_art, NULL));
    ds_fake_net_http_respond(200, big, DS_ART_MAX_BYTES + 1u, "image/jpeg");
    TEST_ASSERT_EQUAL_INT(2, s_art_calls);
    TEST_ASSERT_EQUAL_INT(0, s_art_status);
    TEST_ASSERT_EQUAL_size_t(0, s_art_len);
    free(big);
}

static void test_fetch_art_only_when_active(void)
{
    ds_fake_net_open();
    send_sample("snapshot_locked.json");
    TEST_ASSERT_FALSE(ds_app_fetch_art(on_art, NULL));
    TEST_ASSERT_EQUAL_INT(0, ds_fake_net_http_count());
}

static void test_fetch_art_dropped_after_disconnect(void)
{
    open_active();
    TEST_ASSERT_TRUE(ds_app_fetch_art(on_art, NULL));
    ds_fake_net_closed(4001);
    /* Reconnecting before the response: the response still belongs to the old one. */
    at(1000);
    ds_fake_net_open();
    send_sample("snapshot_active.json");
    static const uint8_t jpeg[4] = {0xff, 0xd8, 0xff, 0xe0};
    ds_fake_net_http_respond(200, jpeg, sizeof(jpeg), "image/jpeg");
    TEST_ASSERT_EQUAL_INT(0, s_art_calls);
}

static void test_fetch_art_dropped_after_lock(void)
{
    open_active();
    TEST_ASSERT_TRUE(ds_app_fetch_art(on_art, NULL));
    send_sample("snapshot_locked.json");
    static const uint8_t jpeg[4] = {0xff, 0xd8, 0xff, 0xe0};
    ds_fake_net_http_respond(200, jpeg, sizeof(jpeg), "image/jpeg");
    TEST_ASSERT_EQUAL_INT(0, s_art_calls);

    /* Lock and unlock before the response: the response is rejected too. */
    TEST_ASSERT_FALSE(ds_app_fetch_art(on_art, NULL));
    send_sample("snapshot_active.json");
    TEST_ASSERT_TRUE(ds_app_fetch_art(on_art, NULL));
    send_sample("snapshot_locked.json");
    send_sample("snapshot_active.json");
    ds_fake_net_http_respond(200, jpeg, sizeof(jpeg), "image/jpeg");
    TEST_ASSERT_EQUAL_INT(0, s_art_calls);
}

/* --- restart ----------------------------------------------------------------- */

static void test_init_again_resets_state(void)
{
    open_active();
    TEST_ASSERT_NOT_EQUAL(0, ds_app_action("mail.open", "{\"id\":\"x\"}", record, &s_rec[0]));
    int closes = ds_fake_net_close_count();
    ds_app_init();
    TEST_ASSERT_EQUAL_INT(closes + 1, ds_fake_net_close_count());
    TEST_ASSERT_FALSE(ds_app_connected());
    TEST_ASSERT_FALSE(model_contains("DEMO-412"));
    TEST_ASSERT_EQUAL_INT(2, ds_fake_net_connect_count());
    /* Pending action got unavailable, id counter from scratch. */
    TEST_ASSERT_EQUAL_INT(1, s_rec[0].calls);
    TEST_ASSERT_EQUAL_STRING("unavailable", s_rec[0].code);
    ds_fake_net_open();
    TEST_ASSERT_EQUAL_UINT32(1, ds_app_action("media.next", NULL, NULL, NULL));
}

/* --- USB: connection without a token (task E2) -------------------------------- */

/* Start like on ESP: network fake without a token, empty platform token. */
static void start_usb(void)
{
    ds_platform_host_set_token("");
    ds_fake_net_reset();
    ds_fake_net_set_needs_token(false);
    s_conn_calls = 0;
    ds_app_init();
}

static void test_usb_empty_token_still_connects(void)
{
    start_usb();
    TEST_ASSERT_EQUAL_INT(1, ds_fake_net_connect_count());
    TEST_ASSERT_EQUAL_STRING("usb", ds_fake_net_last_url());
    TEST_ASSERT_EQUAL_INT(0, s_conn_calls);
    ds_fake_net_open();
    TEST_ASSERT_TRUE(ds_app_connected());
    /* Retry after close also without a token. */
    ds_fake_net_closed(4002);
    at(1000);
    TEST_ASSERT_EQUAL_INT(2, ds_fake_net_connect_count());
    TEST_ASSERT_EQUAL_STRING("usb", ds_fake_net_last_url());
}

static void test_usb_fetch_art_uses_http_get(void)
{
    start_usb();
    open_active();
    TEST_ASSERT_TRUE(ds_app_fetch_art(on_art, NULL));
    TEST_ASSERT_EQUAL_INT(1, ds_fake_net_http_count());
    TEST_ASSERT_EQUAL_STRING("usb", ds_fake_net_http_url(0));
    static const uint8_t jpeg[4] = {0xff, 0xd8, 0xff, 0xe0};
    ds_fake_net_http_respond(200, jpeg, sizeof(jpeg), "image/jpeg");
    TEST_ASSERT_EQUAL_INT(1, s_art_calls);
    TEST_ASSERT_EQUAL_INT(200, s_art_status);
}

static void test_tick_polls_net(void)
{
    TEST_ASSERT_EQUAL_INT(0, ds_fake_net_poll_count());
    at(10);
    TEST_ASSERT_EQUAL_INT(1, ds_fake_net_poll_count());
    start_usb();
    at(20);
    at(30);
    TEST_ASSERT_EQUAL_INT(2, ds_fake_net_poll_count());
}

/* Every link close code (end, 1006, 1002, 1011) clears content and session. */
static void test_usb_close_clears_content_and_session(void)
{
    static const int codes[] = {1006, 1002, 1011, 4001};
    for (size_t i = 0; i < sizeof(codes) / sizeof(codes[0]); i++) {
        start_usb();
        open_active();
        TEST_ASSERT_TRUE(model_contains("DEMO-412"));
        ds_fake_net_closed(codes[i]);
        TEST_ASSERT_FALSE(ds_app_connected());
        TEST_ASSERT_FALSE(model_contains("DEMO-412"));
        TEST_ASSERT_FALSE(model_contains("Faktura do akceptacji"));
        TEST_ASSERT_FALSE(ds_model_active(ds_app_model()));
        TEST_ASSERT_EQUAL_INT(DS_ST_NONE, ds_model_status(ds_app_model(), "session"));
    }
}

/* Failed connecting (busy 4002, version 4003): no content, retry per schedule. */
static void test_usb_busy_and_version_retry(void)
{
    start_usb();
    ds_fake_net_closed(4002);
    TEST_ASSERT_FALSE(ds_app_connected());
    at(999);
    TEST_ASSERT_EQUAL_INT(1, ds_fake_net_connect_count());
    at(1000);
    TEST_ASSERT_EQUAL_INT(2, ds_fake_net_connect_count());
    ds_fake_net_closed(4003);
    at(3000);
    TEST_ASSERT_EQUAL_INT(3, ds_fake_net_connect_count());
}

int main(void)
{
    UNITY_BEGIN();
    RUN_TEST(test_connects_on_start_with_token);
    RUN_TEST(test_hello_and_snapshot_give_model_mask);
    RUN_TEST(test_close_4001_clears_and_fails_pending);
    RUN_TEST(test_retry_schedule);
    RUN_TEST(test_connect_failing_synchronously_is_retried);
    RUN_TEST(test_unavailable_from_start_reports_once);
    RUN_TEST(test_empty_token_never_connects);
    RUN_TEST(test_double_close_ignored);
    RUN_TEST(test_double_close_while_connecting);
    RUN_TEST(test_message_outside_open_ignored);
    RUN_TEST(test_late_open_in_wait_ignored);
    RUN_TEST(test_no_retry_while_connecting_or_open);
    RUN_TEST(test_event_goes_to_listener);
    RUN_TEST(test_topic_message_gives_mask);
    RUN_TEST(test_error_and_garbage_ignored);
    RUN_TEST(test_no_listener_is_safe);
    RUN_TEST(test_action_sends_frame_and_gets_result);
    RUN_TEST(test_action_ids_increase);
    RUN_TEST(test_action_error_result);
    RUN_TEST(test_action_timeout);
    RUN_TEST(test_macro_run_timeout_600s);
    RUN_TEST(test_cancel_before_result);
    RUN_TEST(test_unknown_result_ignored);
    RUN_TEST(test_action_without_connection);
    RUN_TEST(test_too_many_actions);
    RUN_TEST(test_action_bad_params);
    RUN_TEST(test_action_sent_when_locked);
    RUN_TEST(test_callback_may_start_next_action);
    RUN_TEST(test_fetch_art);
    RUN_TEST(test_fetch_art_error_status_passed);
    RUN_TEST(test_fetch_art_size_limit);
    RUN_TEST(test_fetch_art_only_when_active);
    RUN_TEST(test_fetch_art_dropped_after_disconnect);
    RUN_TEST(test_fetch_art_dropped_after_lock);
    RUN_TEST(test_init_again_resets_state);
    RUN_TEST(test_usb_empty_token_still_connects);
    RUN_TEST(test_usb_fetch_art_uses_http_get);
    RUN_TEST(test_tick_polls_net);
    RUN_TEST(test_usb_close_clears_content_and_session);
    RUN_TEST(test_usb_busy_and_version_retry);
    return UNITY_END();
}
