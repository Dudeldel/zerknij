/* Smoke test: LVGL on the test display, screenshot and host platform time. */
#define _POSIX_C_SOURCE 200809L

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include "ds_platform.h"
#include "ds_test_display.h"
#include "unity.h"

static lv_obj_t *make_smoke_label(void)
{
    lv_obj_t *label = lv_label_create(lv_screen_active());
    lv_label_set_text(label, "Zerknij");
    lv_obj_center(label);
    return label;
}

void setUp(void)
{
    ds_platform_host_set_ms(0);
    ds_platform_host_set_epoch(0);
    TEST_ASSERT_NOT_NULL(ds_test_display_create());
}

void tearDown(void)
{
    lv_deinit();
}

static void test_display_is_800x480_32bit(void)
{
    lv_display_t *disp = lv_display_get_default();
    TEST_ASSERT_NOT_NULL(disp);
    TEST_ASSERT_EQUAL_INT32(DS_TEST_HOR_RES, lv_display_get_horizontal_resolution(disp));
    TEST_ASSERT_EQUAL_INT32(DS_TEST_VER_RES, lv_display_get_vertical_resolution(disp));
    TEST_ASSERT_EQUAL_UINT8(32, lv_color_format_get_bpp(lv_display_get_color_format(disp)));
}

static void test_smoke_label_matches_snapshot(void)
{
    make_smoke_label();
    ds_test_render();
    TEST_ASSERT_TRUE(ds_test_snapshot_check(lv_screen_active(), "smoke"));
}

static void test_one_pixel_change_fails_and_writes_actual(void)
{
    /* A deliberate difference on a copy of the reference (smoke_diff.png = smoke.png), so as not to
     * erase the result of a real smoke.png difference. */
    const char *actual = DS_SNAPSHOT_ACTUAL_DIR "/smoke_diff.png";
    remove(actual);

    lv_obj_t *label = make_smoke_label();
    ds_test_render();
    /* The copy must be current; with DS_UPDATE_SNAPSHOTS=1 this step writes it. */
    TEST_ASSERT_TRUE(ds_test_snapshot_check(lv_screen_active(), "smoke_diff"));

    /* In reference update mode the rest would overwrite the copy with the changed image. */
    const char *update = getenv("DS_UPDATE_SNAPSHOTS");
    if (update != NULL && strcmp(update, "1") == 0) {
        TEST_IGNORE_MESSAGE("difference skipped with DS_UPDATE_SNAPSHOTS=1");
    }

    lv_obj_align(label, LV_ALIGN_CENTER, 1, 0);
    ds_test_render();

    TEST_ASSERT_FALSE(ds_test_snapshot_check(lv_screen_active(), "smoke_diff"));
    TEST_ASSERT_EQUAL_INT(0, access(actual, R_OK));

    /* Cleanup only after the deliberate difference. */
    remove(actual);
}

static void test_host_time_is_settable(void)
{
    ds_platform_host_set_ms(12345);
    TEST_ASSERT_EQUAL_UINT32(12345, ds_platform_ms());
    TEST_ASSERT_EQUAL_UINT32(12345, lv_tick_get());

    ds_platform_host_set_epoch(1791272460);
    TEST_ASSERT_EQUAL_INT64(1791272460, ds_platform_epoch());
}

static void test_local_hhmm_in_warsaw(void)
{
    char hhmm[6];

    ds_platform_host_set_epoch(1791272460); /* 2026-10-06 07:41 UTC, CEST */
    ds_platform_local_hhmm(hhmm);
    TEST_ASSERT_EQUAL_STRING("09:41", hhmm);

    ds_platform_host_set_epoch(1797500000); /* 2026-12-17 09:33:20 UTC, CET */
    ds_platform_local_hhmm(hhmm);
    TEST_ASSERT_EQUAL_STRING("10:33", hhmm);
}

static void test_host_token_and_origin(void)
{
    TEST_ASSERT_EQUAL_STRING("test", ds_platform_token());
    TEST_ASSERT_EQUAL_STRING("127.0.0.1:8765", ds_platform_origin());
}

int main(void)
{
    UNITY_BEGIN();
    RUN_TEST(test_display_is_800x480_32bit);
    RUN_TEST(test_smoke_label_matches_snapshot);
    RUN_TEST(test_one_pixel_change_fails_and_writes_actual);
    RUN_TEST(test_host_time_is_settable);
    RUN_TEST(test_local_hhmm_in_warsaw);
    RUN_TEST(test_host_token_and_origin);
    return UNITY_END();
}
