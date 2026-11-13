/*
 * The default layout on the full UI (layouts plan E10): ds_main_start with ds_app and the
 * network fake, topic_layout_ok.json and the sample topics; the seven screens as
 * layout_default_* snapshots, lock, disconnect and a reconnect with a changed layout, late
 * action results.
 */
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "app/ds_app.h"
#include "cJSON.h"
#include "ds_fake_net.h"
#include "ds_platform.h"
#include "ds_samples.h"
#include "ds_test_display.h"
#include "main/ds_main.h"
#include "model/ds_model.h"
#include "ui/ds_bar.h"
#include "ui/ds_carousel.h"
#include "ui/ds_locked.h"
#include "ui/ds_modal.h"
#include "ui/ds_toast.h"
#include "ui/ds_ui.h"
#include "ui/scr_layout.h"
#include "unity.h"

#define EPOCH_0941 1791272460 /* 2026-10-06 09:41 in Warsaw */

/* Screens of topic_layout_ok.json. */
enum { SCR_START, SCR_COMM, SCR_WORK, SCR_AGENTS, SCR_SYSTEM, SCR_MUSIC, SCR_MACROS, SCR_COUNT };

/* The sample topics after the layout (topic_<name>_ok.json). */
static const char *const k_topics[] = {
    "clock",      "weather",         "calendar",     "mail",          "chat",
    "discord",    "messengers",      "jira",         "bitbucket",     "tasks",
    "claude_usage", "claude_sessions", "codex_usage", "codex_sessions", "system",
    "media",      "mic",             "macros",       "health",
};

/* Texts of the samples that must never stay on the screen while locked or disconnected. */
static const char *const k_private_text[] = {
    "Pod wiatr",          "Zofia Żółkiewska", "Faktura do akceptacji", "Błąd zaokrąglenia",
    "Przegląd architektury",
};

static lv_indev_t *s_indev;
static lv_point_t s_touch_point;
static lv_indev_state_t s_touch_state;
static uint32_t s_ms;

static void touch_read(lv_indev_t *indev, lv_indev_data_t *data)
{
    (void)indev;
    data->point = s_touch_point;
    data->state = s_touch_state;
}

void setUp(void)
{
    s_ms = 0;
    ds_platform_host_set_ms(0);
    ds_platform_host_set_epoch(EPOCH_0941);
    ds_platform_host_set_token(NULL);
    ds_fake_net_reset();
    lv_display_t *disp = ds_test_display_create();
    TEST_ASSERT_NOT_NULL(disp);
    ds_main_start(disp, NULL);
    s_indev = lv_indev_create();
    lv_indev_set_type(s_indev, LV_INDEV_TYPE_POINTER);
    lv_indev_set_read_cb(s_indev, touch_read);
    s_touch_state = LV_INDEV_STATE_RELEASED;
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

/* --- Helpers ------------------------------------------------------------------------------ */

static void at_ms(uint32_t ms)
{
    s_ms = ms;
    ds_platform_host_set_ms(ms);
    ds_app_tick();
    ds_test_render();
}

static void send_sample(const char *name)
{
    char *json = ds_samples_load(name);
    TEST_ASSERT_NOT_NULL_MESSAGE(json, name);
    ds_fake_net_message(json);
    free(json);
}

static void send_topic_sample(const char *topic)
{
    char name[64];
    snprintf(name, sizeof(name), "topic_%s_ok.json", topic);
    send_sample(name);
}

static bool read_fixture(const char *name, uint8_t **out, size_t *len)
{
    char path[512];
    snprintf(path, sizeof(path), "%s/%s", DS_FIXTURE_DIR, name);
    FILE *f = fopen(path, "rb");
    if (f == NULL) {
        return false;
    }
    fseek(f, 0, SEEK_END);
    long n = ftell(f);
    fseek(f, 0, SEEK_SET);
    *out = malloc((size_t)n);
    *len = (size_t)n;
    bool ok = *out != NULL && fread(*out, 1, (size_t)n, f) == (size_t)n;
    fclose(f);
    return ok;
}

/* Answers the player's cover request with the test cover. */
static void deliver_art(void)
{
    TEST_ASSERT_EQUAL_INT(1, ds_fake_net_http_count());
    uint8_t *jpg = NULL;
    size_t len = 0;
    TEST_ASSERT_TRUE(read_fixture("art_baseline.jpg", &jpg, &len));
    ds_fake_net_http_respond(200, jpg, len, "image/jpeg");
    free(jpg);
}

/* Connected: hello, an active session, the default layout, then every sample topic. */
static void open_default(void)
{
    ds_fake_net_open();
    send_sample("hello.json");
    send_sample("topic_session_ok.json");
    send_sample("topic_layout_ok.json");
    for (size_t i = 0; i < sizeof(k_topics) / sizeof(k_topics[0]); i++) {
        send_topic_sample(k_topics[i]);
    }
    deliver_art();
    at_ms(100);
}

static void show(int screen)
{
    ds_ui_show_screen(screen, false);
    at_ms(s_ms + 100);
}

static lv_point_t center_of(lv_obj_t *obj)
{
    lv_area_t a;
    lv_obj_get_coords(obj, &a);
    lv_point_t p = {(a.x1 + a.x2) / 2, (a.y1 + a.y2) / 2};
    return p;
}

static void tap(lv_obj_t *obj)
{
    TEST_ASSERT_NOT_NULL(obj);
    s_touch_point = center_of(obj);
    s_touch_state = LV_INDEV_STATE_PRESSED;
    lv_indev_read(s_indev);
    s_touch_state = LV_INDEV_STATE_RELEASED;
    lv_indev_read(s_indev);
}

static bool tree_visible(lv_obj_t *obj)
{
    for (lv_obj_t *o = obj; o != NULL; o = lv_obj_get_parent(o)) {
        if (lv_obj_is_hidden(o) || lv_obj_get_style_opa(o, LV_PART_MAIN) == LV_OPA_TRANSP) {
            return false;
        }
    }
    return true;
}

/* First visible label under root with the text (exact) or containing it. */
static lv_obj_t *find_label(lv_obj_t *root, const char *needle, bool exact)
{
    if (lv_obj_check_type(root, &lv_label_class) && tree_visible(root)) {
        const char *text = lv_label_get_text(root);
        if (text != NULL && (exact ? strcmp(text, needle) == 0 : strstr(text, needle) != NULL)) {
            return root;
        }
    }
    uint32_t cnt = lv_obj_get_child_count(root);
    for (uint32_t i = 0; i < cnt; i++) {
        lv_obj_t *found = find_label(lv_obj_get_child(root, (int32_t)i), needle, exact);
        if (found != NULL) {
            return found;
        }
    }
    return NULL;
}

static lv_obj_t *must_find(lv_obj_t *root, const char *needle, bool exact)
{
    lv_obj_t *l = find_label(root, needle, exact);
    TEST_ASSERT_NOT_NULL_MESSAGE(l, needle);
    return l;
}

static lv_obj_t *clickable_of(lv_obj_t *obj)
{
    for (lv_obj_t *o = obj; o != NULL; o = lv_obj_get_parent(o)) {
        if (lv_obj_is_clickable(o)) {
            return o;
        }
    }
    return NULL;
}

/* Labels under root containing needle, visible or not. */
static int count_any(lv_obj_t *root, const char *needle)
{
    int n = 0;
    if (lv_obj_check_type(root, &lv_label_class) && strstr(lv_label_get_text(root), needle) != NULL) {
        n++;
    }
    uint32_t cnt = lv_obj_get_child_count(root);
    for (uint32_t i = 0; i < cnt; i++) {
        n += count_any(lv_obj_get_child(root, (int32_t)i), needle);
    }
    return n;
}

/* No sample content anywhere in the tree (the widgets removed it, not only hid it). */
static void assert_no_private_text(void)
{
    for (size_t i = 0; i < sizeof(k_private_text) / sizeof(k_private_text[0]); i++) {
        TEST_ASSERT_EQUAL_MESSAGE(0, count_any(lv_screen_active(), k_private_text[i]),
                                  k_private_text[i]);
    }
}

static bool toast_has(const char *needle)
{
    lv_obj_t *t = ds_toast_current();
    return t != NULL && find_label(t, needle, false) != NULL;
}

static void last_action_id(char *out, size_t cap)
{
    TEST_ASSERT_TRUE(ds_fake_net_sent_count() > 0);
    const char *frame = ds_fake_net_sent(ds_fake_net_sent_count() - 1);
    const char *p = strstr(frame, "\"id\":\"");
    TEST_ASSERT_NOT_NULL(p);
    p += 6;
    size_t n = 0;
    while (p[n] != '"' && n + 1 < cap) {
        out[n] = p[n];
        n++;
    }
    out[n] = '\0';
}

/* snapshot_active.json with its layout replaced by the state of the layout sample. */
static void send_snapshot_with_layout(const char *layout_sample)
{
    char *snap = ds_samples_load("snapshot_active.json");
    char *lay = ds_samples_load(layout_sample);
    TEST_ASSERT_NOT_NULL(snap);
    TEST_ASSERT_NOT_NULL(lay);
    cJSON *s = cJSON_Parse(snap);
    cJSON *l = cJSON_Parse(lay);
    free(snap);
    free(lay);
    TEST_ASSERT_NOT_NULL(s);
    TEST_ASSERT_NOT_NULL(l);
    cJSON *topics = cJSON_GetObjectItemCaseSensitive(s, "topics");
    cJSON *state = cJSON_DetachItemFromObjectCaseSensitive(l, "state");
    TEST_ASSERT_NOT_NULL(state);
    TEST_ASSERT_TRUE(cJSON_ReplaceItemInObjectCaseSensitive(topics, "layout", state));
    char *json = cJSON_PrintUnformatted(s);
    cJSON_Delete(s);
    cJSON_Delete(l);
    ds_fake_net_message(json);
    cJSON_free(json);
}

static void reconnect(void)
{
    ds_fake_net_closed(1006);
    at_ms(s_ms + 2000);
    ds_fake_net_open();
    send_sample("hello.json");
}

/* --- Default screens ------------------------------------------------------------------------ */

static void test_default_layout_screens(void)
{
    open_default();
    TEST_ASSERT_EQUAL_INT(DS_LOCKED_HIDDEN, ds_locked_mode());
    TEST_ASSERT_EQUAL_INT(SCR_COUNT, ds_ui_screen_count());
    static const char *const names[SCR_COUNT] = {"start", "comm",  "work",  "agents",
                                                 "system", "music", "macros"};
    for (int s = 0; s < SCR_COUNT; s++) {
        show(s);
        char snap[48];
        snprintf(snap, sizeof(snap), "layout_default_%s", names[s]);
        TEST_ASSERT_TRUE_MESSAGE(ds_test_snapshot_check(lv_screen_active(), snap), snap);
    }
}

/* --- Lock, disconnect and a reconnect with another layout -------------------------------- */

static void test_lock_with_open_window_clears_everything(void)
{
    open_default();
    show(SCR_COMM);
    tap(must_find(ds_carousel_tile(SCR_COMM), "Poczta", true));
    TEST_ASSERT_TRUE(ds_modal_is_open());
    send_sample("snapshot_locked.json");
    at_ms(s_ms + 400);
    TEST_ASSERT_FALSE(ds_modal_is_open());
    TEST_ASSERT_EQUAL_INT(DS_LOCKED_SESSION, ds_locked_mode());
    assert_no_private_text();
    /* The layout frame stays: seven screens, the bar's counters. */
    TEST_ASSERT_EQUAL_INT(SCR_COUNT, ds_ui_screen_count());
    TEST_ASSERT_EQUAL_INT(5, ds_bar_counter_count());

    /* Unlock: the daemon's snapshot fills the widgets again. */
    send_sample("snapshot_active.json");
    at_ms(s_ms + 100);
    TEST_ASSERT_EQUAL_INT(DS_LOCKED_HIDDEN, ds_locked_mode());
    TEST_ASSERT_NOT_NULL(find_label(ds_carousel_tile(SCR_COMM), "Faktura do akceptacji", false));
}

static void test_disconnect_and_reconnect_with_changed_layout(void)
{
    open_default();
    show(SCR_MUSIC);
    ds_fake_net_closed(1006);
    at_ms(s_ms + 100);
    TEST_ASSERT_EQUAL_INT(DS_LOCKED_DISCONNECTED, ds_locked_mode());
    assert_no_private_text();
    /* The layout is kept while disconnected. */
    TEST_ASSERT_EQUAL_INT(SCR_COUNT, ds_ui_screen_count());

    /* The daemon comes back with another layout: one screen with a widget per reason. */
    at_ms(s_ms + 2000);
    ds_fake_net_open();
    send_sample("hello.json");
    send_snapshot_with_layout("topic_layout_unavailable.json");
    at_ms(s_ms + 100);
    TEST_ASSERT_EQUAL_INT(DS_LOCKED_HIDDEN, ds_locked_mode());
    TEST_ASSERT_EQUAL_INT(1, ds_ui_screen_count());
    TEST_ASSERT_EQUAL_INT(0, ds_ui_current_screen());
    TEST_ASSERT_EQUAL_STRING("Praca", ds_ui_screen_name(0));
    TEST_ASSERT_NOT_NULL(find_label(ds_scr_layout_box(0, 0), "Moduł wyłączony", true));
    TEST_ASSERT_NOT_NULL(find_label(ds_scr_layout_box(0, 2), "Nieznany widget", true));
    TEST_ASSERT_NULL(ds_scr_layout_box(1, 0));
    TEST_ASSERT_EQUAL_INT(1, ds_bar_counter_count());
    TEST_ASSERT_EQUAL_INT(-1, ds_model_slot(ds_app_model(), "mail"));
    TEST_ASSERT_EQUAL_INT(0, count_any(lv_screen_active(), "Faktura do akceptacji"));
    TEST_ASSERT_EQUAL_INT(0, ds_fake_net_http_count());

    /* Locked on that layout, then a reconnect with the default one again. */
    send_sample("event_session_changed.json");
    at_ms(s_ms + 100);
    TEST_ASSERT_EQUAL_INT(DS_LOCKED_SESSION, ds_locked_mode());
    reconnect();
    send_sample("snapshot_active.json");
    deliver_art();
    at_ms(s_ms + 100);
    TEST_ASSERT_EQUAL_INT(DS_LOCKED_HIDDEN, ds_locked_mode());
    TEST_ASSERT_EQUAL_INT(SCR_COUNT, ds_ui_screen_count());
    TEST_ASSERT_EQUAL_INT(5, ds_bar_counter_count());
    TEST_ASSERT_NOT_NULL(find_label(ds_carousel_tile(SCR_COMM), "Faktura do akceptacji", false));
    TEST_ASSERT_NOT_NULL(find_label(ds_carousel_tile(SCR_MUSIC), "Pod wiatr", false));
}

/* --- Late action results (the real app with the widgets) ---------------------------------- */

static void test_late_results_are_ignored(void)
{
    open_default();

    /* A mail row with an action removed by a new list: a late error without a tile. */
    show(SCR_COMM);
    tap(clickable_of(must_find(ds_carousel_tile(SCR_COMM), "Faktura do akceptacji", true)));
    TEST_ASSERT_NOT_NULL(strstr(ds_fake_net_sent(ds_fake_net_sent_count() - 1), "mail.open"));
    char id[16];
    last_action_id(id, sizeof(id));
    send_sample("topic_mail_ok.json");
    char frame[256];
    snprintf(frame, sizeof(frame),
             "{\"v\":1,\"type\":\"action_result\",\"id\":\"%s\",\"ok\":false,\"result\":null,"
             "\"error\":{\"code\":\"failed\",\"message\":\"Spóźniony błąd\"}}",
             id);
    ds_fake_net_message(frame);
    at_ms(s_ms + 300);
    TEST_ASSERT_FALSE(toast_has("Spóźniony błąd"));

    /* jira.transitions after the window closes: the result does not open the transitions list. */
    show(SCR_WORK);
    tap(clickable_of(must_find(ds_carousel_tile(SCR_WORK), "Błąd zaokrąglenia", false)));
    ds_test_render();
    tap(clickable_of(must_find(lv_screen_active(), "Zmień status", true)));
    TEST_ASSERT_NOT_NULL(strstr(ds_fake_net_sent(ds_fake_net_sent_count() - 1), "jira.transitions"));
    last_action_id(id, sizeof(id));
    ds_modal_close();
    ds_test_render();
    char *ok = ds_samples_load("action_result_ok.json");
    TEST_ASSERT_NOT_NULL(ok);
    char *pos = strstr(ok, "\"a-100\"");
    TEST_ASSERT_NOT_NULL(pos);
    char result[2048];
    snprintf(result, sizeof(result), "%.*s\"%s\"%s", (int)(pos - ok), ok, id, pos + 7);
    free(ok);
    ds_fake_net_message(result);
    at_ms(s_ms + 300);
    TEST_ASSERT_FALSE(ds_modal_is_open());
    TEST_ASSERT_NULL(find_label(lv_screen_active(), "Rozpocznij pracę", true));
}

int main(void)
{
    UNITY_BEGIN();
    RUN_TEST(test_default_layout_screens);
    RUN_TEST(test_lock_with_open_window_clears_everything);
    RUN_TEST(test_disconnect_and_reconnect_with_changed_layout);
    RUN_TEST(test_late_results_are_ignored);
    return UNITY_END();
}
