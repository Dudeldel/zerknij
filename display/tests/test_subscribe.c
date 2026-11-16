/*
 * Subscription (layouts plan E2): after a hello listing `layout` ds_app subscribes to the
 * four topics it always has, after a layout that changed the topic set to those plus
 * layout.topics, once per change. A hello without `layout` (an older daemon): no
 * subscription and the "Brak układu" layer.
 */
#define _POSIX_C_SOURCE 200809L

#include <stdbool.h>
#include <stdlib.h>
#include <string.h>

#include "app/ds_app.h"
#include "cJSON.h"
#include "ds_fake_net.h"
#include "ds_platform.h"
#include "ds_samples.h"
#include "ds_test_display.h"
#include "main/ds_main.h"
#include "model/ds_layout.h"
#include "ui/ds_bar.h"
#include "ui/ds_locked.h"
#include "ui/ds_ui.h"
#include "unity.h"

#define CORE_SUBSCRIBE "{\"v\":1,\"type\":\"subscribe\",\"topics\":[\"session\",\"clock\",\"health\",\"layout\"]}"
#define FULL_SUBSCRIBE                                                                             \
    "{\"v\":1,\"type\":\"subscribe\",\"topics\":[\"session\",\"clock\",\"health\",\"layout\","      \
    "\"bitbucket\",\"calendar\",\"chat\",\"claude_sessions\",\"claude_usage\",\"codex_sessions\","  \
    "\"codex_usage\",\"discord\",\"jira\",\"macros\",\"mail\",\"media\",\"messengers\",\"mic\","     \
    "\"system\",\"tasks\",\"weather\"]}"
#define SMALL_SUBSCRIBE                                                                            \
    "{\"v\":1,\"type\":\"subscribe\",\"topics\":[\"session\",\"clock\",\"health\",\"layout\","      \
    "\"bitbucket\",\"mic\",\"weather\"]}"
/* hello.json without `layout` (an older daemon). */
#define OLD_HELLO                                                                                  \
    "{\"v\":1,\"type\":\"hello\",\"protocol\":1,\"daemon\":\"0.0.9\",\"topics\":[\"session\","      \
    "\"clock\",\"weather\",\"mail\",\"health\"]}"

static lv_display_t *s_disp;

static int s_no_layout_calls;
static bool s_no_layout_last;

static void on_no_layout(bool no_layout)
{
    s_no_layout_calls++;
    s_no_layout_last = no_layout;
}

static const ds_app_listener_t s_listener = {.on_no_layout = on_no_layout};

void setUp(void)
{
    ds_platform_host_set_ms(0);
    ds_platform_host_set_token(NULL);
    ds_app_set_listener(NULL);
    ds_app_init();
    ds_fake_net_reset();
    s_no_layout_calls = 0;
    s_no_layout_last = false;
    s_disp = ds_test_display_create();
    TEST_ASSERT_NOT_NULL(s_disp);
}

void tearDown(void)
{
    lv_obj_invalidate(lv_screen_active());
    lv_refr_now(NULL);
    lv_deinit();
    ds_app_set_listener(NULL);
    ds_app_init();
    ds_fake_net_reset();
}

static void start_app(void)
{
    ds_app_init();
    ds_app_set_listener(&s_listener);
}

static void send_sample(const char *name)
{
    char *json = ds_samples_load(name);
    TEST_ASSERT_NOT_NULL_MESSAGE(json, name);
    ds_fake_net_message(json);
    free(json);
}

static void test_subscribe_after_hello(void)
{
    start_app();
    ds_fake_net_open();
    TEST_ASSERT_EQUAL_INT(0, ds_fake_net_sent_count());
    send_sample("hello.json");
    TEST_ASSERT_EQUAL_INT(1, ds_fake_net_sent_count());
    TEST_ASSERT_EQUAL_STRING(CORE_SUBSCRIBE, ds_fake_net_sent(0));
    TEST_ASSERT_EQUAL_INT(1, s_no_layout_calls);
    TEST_ASSERT_FALSE(s_no_layout_last);
}

static void test_subscribe_after_layout(void)
{
    start_app();
    ds_fake_net_open();
    send_sample("hello.json");
    /* The first snapshot (every topic) carries the layout. */
    send_sample("snapshot_active.json");
    TEST_ASSERT_EQUAL_INT(2, ds_fake_net_sent_count());
    TEST_ASSERT_EQUAL_STRING(FULL_SUBSCRIBE, ds_fake_net_sent(1));
    TEST_ASSERT_EQUAL_INT(DS_ST_OK, ds_model_status(ds_app_model(), "mail"));

    /* The snapshots answering each subscribe and the same layout again: nothing more. */
    send_sample("snapshot_active.json");
    send_sample("snapshot_active.json");
    send_sample("topic_layout_ok.json");
    TEST_ASSERT_EQUAL_INT(2, ds_fake_net_sent_count());

    /* A layout with another topic set: one subscribe with it. */
    send_sample("topic_layout_unavailable.json");
    TEST_ASSERT_EQUAL_INT(3, ds_fake_net_sent_count());
    TEST_ASSERT_EQUAL_STRING(SMALL_SUBSCRIBE, ds_fake_net_sent(2));
    send_sample("topic_layout_unavailable.json");
    TEST_ASSERT_EQUAL_INT(3, ds_fake_net_sent_count());
}

/* A reconnect starts over: the four topics after hello, then the layout's set again. */
static void test_subscribe_again_after_reconnect(void)
{
    start_app();
    ds_fake_net_open();
    send_sample("hello.json");
    send_sample("snapshot_active.json");
    TEST_ASSERT_EQUAL_INT(2, ds_fake_net_sent_count());

    ds_fake_net_closed(1006);
    TEST_ASSERT_NOT_NULL(ds_model_layout(ds_app_model())); /* the layout survives a disconnect */
    ds_platform_host_set_ms(1000);
    ds_app_tick();
    TEST_ASSERT_EQUAL_INT(2, ds_fake_net_connect_count());
    ds_fake_net_open();
    send_sample("hello.json");
    TEST_ASSERT_EQUAL_INT(3, ds_fake_net_sent_count());
    TEST_ASSERT_EQUAL_STRING(CORE_SUBSCRIBE, ds_fake_net_sent(2));
    /* The daemon now has a smaller layout: slots follow it, one subscribe. */
    send_sample("topic_layout_unavailable.json");
    TEST_ASSERT_EQUAL_INT(4, ds_fake_net_sent_count());
    TEST_ASSERT_EQUAL_STRING(SMALL_SUBSCRIBE, ds_fake_net_sent(3));
    TEST_ASSERT_EQUAL_INT(-1, ds_model_slot(ds_app_model(), "mail"));
}

/*
 * I1: a layout kept from the previous connection while the new connection's layout is
 * rejected: this connection still subscribes to the kept layout's topics after its snapshot.
 */
static void test_subscribe_after_rejected_layout_on_reconnect(void)
{
    start_app();
    ds_fake_net_open();
    send_sample("hello.json");
    send_sample("snapshot_active.json");
    TEST_ASSERT_EQUAL_INT(2, ds_fake_net_sent_count());

    ds_fake_net_closed(1006);
    ds_platform_host_set_ms(1000);
    ds_app_tick();
    ds_fake_net_open();
    send_sample("hello.json");
    TEST_ASSERT_EQUAL_INT(3, ds_fake_net_sent_count());
    /* The snapshot's layout has a version this display does not know: rejected. */
    char *json = ds_samples_load("snapshot_active.json");
    TEST_ASSERT_NOT_NULL(json);
    cJSON *root = cJSON_Parse(json);
    free(json);
    cJSON *layout = cJSON_GetObjectItemCaseSensitive(cJSON_GetObjectItemCaseSensitive(root, "topics"), "layout");
    cJSON_ReplaceItemInObjectCaseSensitive(cJSON_GetObjectItemCaseSensitive(layout, "data"), "version",
                                           cJSON_CreateNumber(2));
    char *text = cJSON_PrintUnformatted(root);
    cJSON_Delete(root);
    ds_fake_net_message(text);
    cJSON_free(text);
    TEST_ASSERT_NOT_NULL(ds_model_layout(ds_app_model()));
    TEST_ASSERT_EQUAL_INT(4, ds_fake_net_sent_count());
    TEST_ASSERT_EQUAL_STRING(FULL_SUBSCRIBE, ds_fake_net_sent(3));
    /* The answer to it: nothing more. */
    send_sample("snapshot_active.json");
    TEST_ASSERT_EQUAL_INT(4, ds_fake_net_sent_count());
}

/* Probe 6: a hello without layout resets the layout and the slots to the fixed six. */
static void test_old_hello_resets_layout(void)
{
    start_app();
    ds_fake_net_open();
    send_sample("hello.json");
    send_sample("snapshot_active.json");
    TEST_ASSERT_TRUE(ds_model_slot(ds_app_model(), "mail") >= 0);

    ds_fake_net_closed(1006);
    ds_platform_host_set_ms(1000);
    ds_app_tick();
    ds_fake_net_open();
    ds_fake_net_message(OLD_HELLO);
    const ds_model_t *m = ds_app_model();
    TEST_ASSERT_NULL(ds_model_layout(m));
    int slots = 0;
    for (int i = 0; i < DS_MAX_SLOTS; i++) {
        slots += m->slots[i].meta != NULL;
    }
    TEST_ASSERT_EQUAL_INT(6, slots);
    TEST_ASSERT_EQUAL_INT(-1, ds_model_slot(m, "mail"));
    TEST_ASSERT_TRUE(ds_model_slot(m, "weather") >= 0);
    TEST_ASSERT_TRUE(ds_model_slot(m, "mic") >= 0);
    TEST_ASSERT_TRUE(s_no_layout_last);
}

static void test_no_subscribe_without_layout_topic(void)
{
    start_app();
    ds_fake_net_open();
    ds_fake_net_message(OLD_HELLO);
    TEST_ASSERT_EQUAL_INT(0, ds_fake_net_sent_count());
    TEST_ASSERT_EQUAL_INT(1, s_no_layout_calls);
    TEST_ASSERT_TRUE(s_no_layout_last);
    /* An older daemon's snapshot has no layout: still nothing sent, slots stay fixed. */
    ds_fake_net_message("{\"v\":1,\"type\":\"snapshot\",\"topics\":{}}");
    TEST_ASSERT_EQUAL_INT(0, ds_fake_net_sent_count());
    TEST_ASSERT_EQUAL_INT(-1, ds_model_slot(ds_app_model(), "mail"));
}

static void test_no_layout_layer(void)
{
    ds_platform_host_set_token("test");
    ds_platform_host_set_epoch(1791272460);
    ds_main_start(s_disp, NULL);
    ds_fake_net_open();
    ds_fake_net_message(OLD_HELLO);
    send_sample("snapshot_active.json");
    ds_test_render();
    TEST_ASSERT_EQUAL_INT(DS_LOCKED_NO_LAYOUT, ds_locked_mode());
    TEST_ASSERT_TRUE(ds_test_snapshot_check(lv_screen_active(), "no_layout"));

    /* Locked: the session layer (clock only) wins. */
    send_sample("event_session_changed.json");
    TEST_ASSERT_EQUAL_INT(DS_LOCKED_SESSION, ds_locked_mode());

    /* The next connection with a layout clears the layer. */
    ds_fake_net_closed(1006);
    TEST_ASSERT_EQUAL_INT(DS_LOCKED_DISCONNECTED, ds_locked_mode());
    ds_platform_host_set_ms(1000);
    ds_app_tick();
    ds_fake_net_open();
    send_sample("hello.json");
    send_sample("snapshot_active.json");
    ds_test_render();
    TEST_ASSERT_EQUAL_INT(DS_LOCKED_HIDDEN, ds_locked_mode());
    ds_platform_host_set_token(NULL);
}

/*
 * Reconnect to a daemon with another layout: the slots are replaced and the UI is rebuilt
 * from the new layout (the bar's counters too), with a full refresh. ASan checks that
 * nothing reads a freed slot or a deleted counter.
 */
static void test_layout_change_refreshes_ui(void)
{
    ds_platform_host_set_epoch(1791272460);
    ds_main_start(s_disp, NULL);
    ds_fake_net_open();
    send_sample("hello.json");
    send_sample("snapshot_active.json");
    ds_test_render();
    TEST_ASSERT_EQUAL_INT(7, ds_ui_screen_count());
    lv_obj_t *mail = ds_bar_counter_badge(0);
    TEST_ASSERT_FALSE(lv_obj_is_hidden(mail));
    TEST_ASSERT_EQUAL_STRING("27", lv_label_get_text(mail));

    ds_fake_net_closed(1006);
    ds_platform_host_set_ms(1000);
    ds_app_tick();
    ds_fake_net_open();
    send_sample("hello.json");
    send_sample("snapshot_active.json");
    send_sample("topic_layout_unavailable.json");
    ds_test_render();
    TEST_ASSERT_EQUAL_INT(-1, ds_model_slot(ds_app_model(), "mail"));
    TEST_ASSERT_EQUAL_INT(DS_LOCKED_HIDDEN, ds_locked_mode());
    /* The unavailable sample's layout: one screen, one counter (bitbucket, "4"). */
    TEST_ASSERT_EQUAL_INT(1, ds_ui_screen_count());
    TEST_ASSERT_EQUAL_INT(1, ds_bar_counter_count());
    TEST_ASSERT_EQUAL_STRING("4", lv_label_get_text(ds_bar_counter_badge(0)));

    /* Back to the default layout: the slot returns and fills from the next snapshot. */
    send_sample("snapshot_active.json");
    ds_test_render();
    TEST_ASSERT_EQUAL_INT(7, ds_ui_screen_count());
    mail = ds_bar_counter_badge(0);
    TEST_ASSERT_FALSE(lv_obj_is_hidden(mail));
    TEST_ASSERT_EQUAL_STRING("27", lv_label_get_text(mail));
}

/*
 * A layout message with another layout on the same connection (no reconnect): the screens
 * and the bar are rebuilt and the new topic set is subscribed; the next snapshot fills
 * the new slots. ASan checks that nothing reads a freed slot.
 */
static void test_layout_topic_rebuilds_ui_without_reconnect(void)
{
    ds_platform_host_set_epoch(1791272460);
    ds_main_start(s_disp, NULL);
    ds_fake_net_open();
    send_sample("hello.json");
    send_sample("snapshot_active.json");
    ds_test_render();
    TEST_ASSERT_EQUAL_INT(2, ds_fake_net_sent_count());
    TEST_ASSERT_EQUAL_STRING(FULL_SUBSCRIBE, ds_fake_net_sent(1));
    TEST_ASSERT_EQUAL_INT(7, ds_ui_screen_count());
    lv_obj_t *mail = ds_bar_counter_badge(0);
    TEST_ASSERT_FALSE(lv_obj_is_hidden(mail));
    TEST_ASSERT_EQUAL_STRING("27", lv_label_get_text(mail));

    /* Another layout: one screen, one counter (bitbucket, "4"), a subscribe with its set. */
    send_sample("topic_layout_unavailable.json");
    ds_test_render();
    TEST_ASSERT_EQUAL_INT(3, ds_fake_net_sent_count());
    TEST_ASSERT_EQUAL_STRING(SMALL_SUBSCRIBE, ds_fake_net_sent(2));
    TEST_ASSERT_EQUAL_INT(-1, ds_model_slot(ds_app_model(), "mail"));
    TEST_ASSERT_EQUAL_INT(1, ds_ui_screen_count());
    TEST_ASSERT_EQUAL_INT(1, ds_bar_counter_count());
    TEST_ASSERT_EQUAL_STRING("4", lv_label_get_text(ds_bar_counter_badge(0)));

    /* The default layout again: seven screens and the full set. */
    send_sample("topic_layout_ok.json");
    ds_test_render();
    TEST_ASSERT_EQUAL_INT(4, ds_fake_net_sent_count());
    TEST_ASSERT_EQUAL_STRING(FULL_SUBSCRIBE, ds_fake_net_sent(3));
    TEST_ASSERT_EQUAL_INT(7, ds_ui_screen_count());

    /* The snapshot answering that subscribe fills the returned slots. */
    send_sample("snapshot_active.json");
    ds_test_render();
    TEST_ASSERT_EQUAL_INT(4, ds_fake_net_sent_count());
    TEST_ASSERT_EQUAL_INT(DS_ST_OK, ds_model_status(ds_app_model(), "mail"));
    mail = ds_bar_counter_badge(0);
    TEST_ASSERT_FALSE(lv_obj_is_hidden(mail));
    TEST_ASSERT_EQUAL_STRING("27", lv_label_get_text(mail));
}

/* ds_ui_set_no_layout directly: shown only with a connection and an active session. */
static void test_no_layout_layer_direct(void)
{
    ds_main_start(s_disp, NULL);
    ds_ui_set_no_layout(true);
    TEST_ASSERT_EQUAL_INT(DS_LOCKED_DISCONNECTED, ds_locked_mode());
    ds_ui_set_no_layout(false);
    TEST_ASSERT_EQUAL_INT(DS_LOCKED_DISCONNECTED, ds_locked_mode());
}

int main(void)
{
    UNITY_BEGIN();
    RUN_TEST(test_subscribe_after_hello);
    RUN_TEST(test_subscribe_after_layout);
    RUN_TEST(test_subscribe_again_after_reconnect);
    RUN_TEST(test_subscribe_after_rejected_layout_on_reconnect);
    RUN_TEST(test_old_hello_resets_layout);
    RUN_TEST(test_no_subscribe_without_layout_topic);
    RUN_TEST(test_no_layout_layer);
    RUN_TEST(test_no_layout_layer_direct);
    RUN_TEST(test_layout_change_refreshes_ui);
    RUN_TEST(test_layout_topic_rebuilds_ui_without_reconnect);
    return UNITY_END();
}
