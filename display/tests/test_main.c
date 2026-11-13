/* Shared display start (ds_main_start): seven screens, bar counter, model hook. */
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#include "app/ds_app.h"
#include "ds_fake_net.h"
#include "ds_platform.h"
#include "ds_samples.h"
#include "ds_test_display.h"
#include "main/ds_main.h"
#include "model/ds_model.h"
#include "ui/ds_bar.h"
#include "ui/ds_carousel.h"
#include "ui/ds_theme.h"
#include "ui/ds_ui.h"
#include "ui/scr_agents.h"
#include "ui/scr_layout.h"
#include "ds_test_model.h"
#include "unity.h"

#define EPOCH_0941 1791272460 /* 2026-10-06 09:41 in Warsaw */

static lv_display_t *s_disp;

static int s_hook_calls;
static ds_slot_mask_t s_hook_mask;
static const ds_model_t *s_hook_model;
static int s_hook_before_ui; /* hook calls when the shell did not yet have this model */

static void hook(const ds_model_t *m, ds_slot_mask_t changed)
{
    s_hook_calls++;
    s_hook_mask |= changed;
    s_hook_model = m;
    /* Hook after ds_ui_model_changed: the shell already has this model. */
    if (ds_ui_model() != m) {
        s_hook_before_ui++;
    }
}

void setUp(void)
{
    s_hook_calls = 0;
    s_hook_mask = 0;
    s_hook_model = NULL;
    s_hook_before_ui = 0;
    ds_platform_host_set_ms(0);
    ds_platform_host_set_epoch(EPOCH_0941);
    ds_platform_host_set_token(NULL);
    ds_fake_net_reset();
    s_disp = ds_test_display_create();
    TEST_ASSERT_NOT_NULL(s_disp);
    /* The screen registry survives lv_deinit: without it the test cannot tell this registration from the previous one. */
    for (int s = 0; s < DS_SCR__COUNT; s++) {
        ds_ui_register_screen((ds_screen_t)s, NULL);
    }
}

void tearDown(void)
{
    /* LVGL snapshot and rounding masks: one full refresh before lv_deinit (CLAUDE.md). */
    lv_obj_invalidate(lv_screen_active());
    lv_refr_now(NULL);
    lv_deinit();
    ds_fake_net_reset();
    ds_platform_host_set_token(NULL);
}

static void send_sample(const char *name)
{
    char *json = ds_samples_load(name);
    TEST_ASSERT_NOT_NULL_MESSAGE(json, name);
    ds_fake_net_message(json);
    free(json);
}

static void open_active(void)
{
    ds_fake_net_open();
    send_sample("hello.json");
    send_sample("snapshot_active.json");
    ds_test_render();
}

/* First text under the object (depth-first), NULL if none. */
static const char *first_label_text(lv_obj_t *obj)
{
    if (lv_obj_check_type(obj, &lv_label_class)) {
        return lv_label_get_text(obj);
    }
    uint32_t cnt = lv_obj_get_child_count(obj);
    for (uint32_t i = 0; i < cnt; i++) {
        const char *t = first_label_text(lv_obj_get_child(obj, (int32_t)i));
        if (t != NULL) {
            return t;
        }
    }
    return NULL;
}

/* Number of labels with text equal to text under the object (regardless of visibility). */
static int count_labels(lv_obj_t *obj, const char *text)
{
    int n = 0;
    if (lv_obj_check_type(obj, &lv_label_class) && strcmp(lv_label_get_text(obj), text) == 0) {
        n++;
    }
    uint32_t cnt = lv_obj_get_child_count(obj);
    for (uint32_t i = 0; i < cnt; i++) {
        n += count_labels(lv_obj_get_child(obj, (int32_t)i), text);
    }
    return n;
}

/* A tile with a placeholder tile has a label with the screen name; a registered screen has its own content. */
static int registered_screens(void)
{
    int n = 0;
    for (int s = 0; s < DS_SCR__COUNT; s++) {
        if (count_labels(ds_carousel_tile((ds_screen_t)s), ds_ui_screen_name((ds_screen_t)s)) == 0) {
            n++;
        }
    }
    return n;
}

static void test_registers_seven_screens(void)
{
    ds_main_start(s_disp, NULL);
    ds_test_render();
    TEST_ASSERT_TRUE(ds_ui_alive());
    TEST_ASSERT_EQUAL_INT(7, registered_screens());
}

/* The Agents screen is the agents' ops: both agents from the snapshot give the grid. */
static void test_agents_screen_registered(void)
{
    ds_main_start(s_disp, NULL);
    open_active();
    TEST_ASSERT_EQUAL(DS_AGENTS_GRID, ds_scr_agents_layout());
    lv_obj_t *t = ds_carousel_tile(DS_SCR_AGENTS);
    TEST_ASSERT_EQUAL_INT(1, count_labels(t, "Limity Claude"));
    TEST_ASSERT_EQUAL_INT(1, count_labels(t, "Sesje Codex"));
    TEST_ASSERT_NOT_NULL(ds_scr_agents_arc(DS_AGENT_CODEX, DS_SCR_AGENTS_WEEKLY));
}

static void test_bar_counters_after_hello_and_snapshot(void)
{
    ds_main_start(s_disp, NULL);
    TEST_ASSERT_EQUAL_INT(1, ds_fake_net_connect_count());
    open_active();
    TEST_ASSERT_TRUE(ds_model_active(ds_app_model()));
    /* Counters as in the shell_start_tile snapshot: 27, 11 (Chat 6 and Discord 5), 3, 9, 4. */
    static const char *const expected[DS_BAR__COUNT] = {"27", "11", "3", "9", "4"};
    for (int c = 0; c < DS_BAR__COUNT; c++) {
        const char *text = first_label_text(ds_bar_counter_badge((ds_bar_counter_t)c));
        TEST_ASSERT_NOT_NULL(text);
        TEST_ASSERT_EQUAL_STRING(expected[c], text);
    }
}

static void test_hook_gets_clock_bit(void)
{
    ds_main_start(s_disp, hook);
    TEST_ASSERT_EQUAL_INT(0, s_hook_calls);
    open_active();
    TEST_ASSERT_TRUE(s_hook_calls > 0);
    TEST_ASSERT_TRUE((s_hook_mask & DS_TM_BIT(ds_app_model(), DS_T_CLOCK)) != 0);
    TEST_ASSERT_EQUAL_PTR(ds_app_model(), s_hook_model);
    TEST_ASSERT_EQUAL_INT(0, s_hook_before_ui);
}

static void test_null_hook_works(void)
{
    ds_main_start(s_disp, NULL);
    open_active();
    TEST_ASSERT_TRUE(ds_model_active(ds_app_model()));
    /* An earlier hook does not remain after the next start with NULL. */
    ds_main_start(s_disp, hook);
    ds_main_start(s_disp, NULL);
    s_hook_calls = 0;
    open_active();
    TEST_ASSERT_EQUAL_INT(0, s_hook_calls);
}

static void test_empty_token_shows_hint(void)
{
    ds_platform_host_set_token("");
    ds_main_start(s_disp, NULL);
    ds_test_render();
    TEST_ASSERT_EQUAL_INT(0, ds_fake_net_connect_count());
    TEST_ASSERT_EQUAL_INT(1, count_labels(lv_screen_active(), "Brak tokenu: otwórz przez zerknij ui"));
    TEST_ASSERT_EQUAL_INT(0, count_labels(lv_screen_active(), "Brak połączenia z daemonem"));
}

/* USB (ESP): without a token it connects normally, without a token hint. */
static void test_usb_without_token_no_hint(void)
{
    ds_platform_host_set_token("");
    ds_fake_net_set_needs_token(false);
    ds_main_start(s_disp, NULL);
    ds_test_render();
    TEST_ASSERT_EQUAL_INT(1, ds_fake_net_connect_count());
    TEST_ASSERT_EQUAL_STRING("usb", ds_fake_net_last_url());
    TEST_ASSERT_EQUAL_INT(0, count_labels(lv_screen_active(), "Brak tokenu: otwórz przez zerknij ui"));
}

/* Layout mode (layouts plan E3): screens, tabs, widget boxes and counters from the layout. */
static void test_start_layout_builds_from_snapshot(void)
{
    ds_main_start_layout(s_disp, hook);
    ds_test_render();
    TEST_ASSERT_TRUE(ds_ui_alive());
    TEST_ASSERT_EQUAL_INT(0, ds_ui_screen_count());
    TEST_ASSERT_EQUAL_INT(1, ds_fake_net_connect_count());
    open_active();
    TEST_ASSERT_NOT_NULL(ds_model_layout(ds_app_model()));
    TEST_ASSERT_EQUAL_INT(7, ds_ui_screen_count());
    TEST_ASSERT_EQUAL_STRING("Start", ds_ui_screen_name(0));
    TEST_ASSERT_EQUAL_STRING("Makra", ds_ui_screen_name(6));
    TEST_ASSERT_NOT_NULL(ds_carousel_tab(6));
    TEST_ASSERT_NULL(ds_carousel_tab(7));
    /* Every widget of the default layout has its box (drawn or as an unavailable card). */
    const ds_layout_t *l = ds_model_layout(ds_app_model());
    for (int s = 0; s < l->n_screens; s++) {
        for (int w = 0; w < l->screens[s].n_widgets; w++) {
            TEST_ASSERT_NOT_NULL(ds_scr_layout_box(s, w));
        }
    }
    /* The bar from layout.bar: the same five counters as the fixed start. */
    static const char *const expected[DS_BAR__COUNT] = {"27", "11", "3", "9", "4"};
    TEST_ASSERT_EQUAL_INT(DS_BAR__COUNT, ds_bar_counter_count());
    for (int c = 0; c < DS_BAR__COUNT; c++) {
        TEST_ASSERT_EQUAL_STRING(expected[c], first_label_text(ds_bar_counter_badge(c)));
    }
    /* A counter tap shows its screen (mail: Komunikacja). */
    lv_obj_send_event(ds_bar_counter(0), LV_EVENT_CLICKED, NULL);
    TEST_ASSERT_EQUAL_INT(1, ds_ui_current_screen());
    TEST_ASSERT_TRUE(s_hook_calls > 0);
    TEST_ASSERT_TRUE((s_hook_mask & ds_model_mask(ds_app_model(), "layout")) != 0);
    TEST_ASSERT_EQUAL_INT(0, s_hook_before_ui);
}

int main(void)
{
    UNITY_BEGIN();
    RUN_TEST(test_registers_seven_screens);
    RUN_TEST(test_agents_screen_registered);
    RUN_TEST(test_bar_counters_after_hello_and_snapshot);
    RUN_TEST(test_hook_gets_clock_bit);
    RUN_TEST(test_null_hook_works);
    RUN_TEST(test_empty_token_shows_hint);
    RUN_TEST(test_usb_without_token_no_hint);
    RUN_TEST(test_start_layout_builds_from_snapshot);
    return UNITY_END();
}
