/*
 * Shared parts of the widgets, moved from the former screens' tests: local time and dates
 * of scr_util, ds_fmt (zone offset, plurals), badges and cover art decoding (ds_art).
 */
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "ds_platform.h"
#include "ds_test_display.h"
#include "ds_test_model.h"
#include "model/ds_model.h"
#include "model/ds_text.h"
#include "src/libs/lodepng/lodepng.h"
#include "ui/ds_art.h"
#include "ui/ds_fmt.h"
#include "ui/ds_theme.h"
#include "ui/ds_widgets.h"
#include "ui/scr_util.h"
#include "unity.h"

#define EPOCH_0941 1791272460 /* 2026-10-06 09:41 in Warsaw */
#define ART_SIZE 240          /* the player's cover */

static ds_model_t s_model;

void setUp(void)
{
    ds_platform_host_set_ms(0);
    ds_platform_host_set_epoch(EPOCH_0941);
    ds_tm_model_init_all(&s_model);
    lv_display_t *disp = ds_test_display_create();
    TEST_ASSERT_NOT_NULL(disp);
    ds_theme_init(disp);
}

void tearDown(void)
{
    lv_obj_invalidate(lv_screen_active());
    lv_refr_now(NULL);
    lv_deinit();
    ds_model_deinit(&s_model);
}

static void set_clock(const char *iso, const char *date)
{
    ds_text_copy(DS_TM_CLOCK(&s_model)->iso, sizeof(DS_TM_CLOCK(&s_model)->iso), iso);
    ds_text_copy(DS_TM_CLOCK(&s_model)->date, sizeof(DS_TM_CLOCK(&s_model)->date), date);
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

static int32_t offset_of(const char *iso)
{
    snprintf(DS_TM_CLOCK(&s_model)->iso, sizeof(DS_TM_CLOCK(&s_model)->iso), "%s", iso);
    return ds_fmt_offset_s(&s_model);
}

static void assert_art_pixel(const lv_image_dsc_t *art, uint32_t x, uint32_t y, uint8_t r,
                             uint8_t g, uint8_t b, int tol)
{
    const uint8_t *p = art->data + (size_t)y * art->header.stride + (size_t)x * 3u;
    TEST_ASSERT_INT_WITHIN(tol, b, p[0]);
    TEST_ASSERT_INT_WITHIN(tol, g, p[1]);
    TEST_ASSERT_INT_WITHIN(tol, r, p[2]);
}

static void test_scr_hhmm_zones_and_midnight(void)
{
    char out[6];
    set_clock("2026-10-06T09:41:00+02:00", "2026-10-06");
    ds_scr_hhmm(&s_model, EPOCH_0941, out);
    TEST_ASSERT_EQUAL_STRING("09:41", out);
    /* 22:00Z is midnight in Warsaw: a new local day. */
    int64_t midnight = EPOCH_0941 + 51540;
    ds_scr_hhmm(&s_model, midnight, out);
    TEST_ASSERT_EQUAL_STRING("00:00", out);
    TEST_ASSERT_EQUAL(20733, ds_scr_local_day(&s_model, midnight));
    TEST_ASSERT_EQUAL(20732, ds_scr_local_day(&s_model, midnight - 1));
    set_clock("2026-10-06T02:41:00-05:00", "2026-10-06");
    ds_scr_hhmm(&s_model, EPOCH_0941, out);
    TEST_ASSERT_EQUAL_STRING("02:41", out);
    set_clock("2026-10-06T07:41:00Z", "2026-10-06");
    ds_scr_hhmm(&s_model, EPOCH_0941, out);
    TEST_ASSERT_EQUAL_STRING("07:41", out);
    /* Without a zone: UTC; time before 1970: correct hour. */
    set_clock("", "");
    ds_scr_hhmm(&s_model, -60, out);
    TEST_ASSERT_EQUAL_STRING("23:59", out);
    TEST_ASSERT_EQUAL(-1, ds_scr_local_day(&s_model, -60));
}

static void test_scr_date_days(void)
{
    int32_t d = -5;
    TEST_ASSERT_TRUE(ds_scr_date_days("1970-01-01", &d));
    TEST_ASSERT_EQUAL(0, d);
    TEST_ASSERT_TRUE(ds_scr_date_days("2000-03-01", &d));
    TEST_ASSERT_EQUAL(11017, d);
    TEST_ASSERT_TRUE(ds_scr_date_days("2024-02-29", &d));
    TEST_ASSERT_EQUAL(19782, d);
    TEST_ASSERT_TRUE(ds_scr_date_days("2026-10-06", &d));
    TEST_ASSERT_EQUAL(20732, d);
    const char *bad[] = {"2026-13-01", "2026-00-10", "2026-10-32", "2026-1-01", "", "2026/10/06",
                         "2026-10-06T"};
    for (size_t i = 0; i < sizeof(bad) / sizeof(bad[0]); i++) {
        d = 7;
        TEST_ASSERT_FALSE_MESSAGE(ds_scr_date_days(bad[i], &d), bad[i]);
        TEST_ASSERT_EQUAL(7, d);
    }
    TEST_ASSERT_FALSE(ds_scr_date_days(NULL, &d));
}

static void test_scr_due_text(void)
{
    char out[48];
    uint32_t color = 0;
    set_clock("2026-10-06T09:41:00+02:00", "2026-10-06");
    ds_scr_due_text(&s_model, "2026-10-05", out, sizeof(out), &color);
    TEST_ASSERT_EQUAL_STRING("Po terminie", out);
    TEST_ASSERT_EQUAL_HEX32(DS_C_DANGER, color);
    ds_scr_due_text(&s_model, "2026-10-06", out, sizeof(out), &color);
    TEST_ASSERT_EQUAL_STRING("Dziś", out);
    TEST_ASSERT_EQUAL_HEX32(DS_C_ACCENT_DARK, color);
    ds_scr_due_text(&s_model, "2026-10-07", out, sizeof(out), &color);
    TEST_ASSERT_EQUAL_STRING("Jutro", out);
    TEST_ASSERT_EQUAL_HEX32(DS_C_MUTED, color);
    ds_scr_due_text(&s_model, "2026-10-09", out, sizeof(out), &color);
    TEST_ASSERT_EQUAL_STRING("9 października", out);
    ds_scr_due_text(&s_model, "", out, sizeof(out), &color);
    TEST_ASSERT_EQUAL_STRING("", out);
    /* Year boundary. */
    set_clock("2026-12-31T23:59:00+01:00", "2026-12-31");
    ds_scr_due_text(&s_model, "2027-01-01", out, sizeof(out), &color);
    TEST_ASSERT_EQUAL_STRING("Jutro", out);
    ds_scr_due_text(&s_model, "2026-12-30", out, sizeof(out), &color);
    TEST_ASSERT_EQUAL_STRING("Po terminie", out);
}

static void test_scr_temp_and_round_clamp(void)
{
    char out[16];
    ds_scr_temp(out, sizeof(out), 13.4);
    TEST_ASSERT_EQUAL_STRING("13°", out);
    ds_scr_temp(out, sizeof(out), -2.5);
    TEST_ASSERT_EQUAL_STRING("-3°", out);
    ds_scr_temp(out, sizeof(out), -0.4);
    TEST_ASSERT_EQUAL_STRING("0°", out);
    ds_scr_temp(out, sizeof(out), 1e300);
    TEST_ASSERT_EQUAL_STRING("999°", out);
    ds_scr_temp(out, sizeof(out), -1e300);
    TEST_ASSERT_EQUAL_STRING("-999°", out);
    volatile double zero = 0.0;
    ds_scr_temp(out, sizeof(out), zero / zero);
    TEST_ASSERT_EQUAL_STRING("0°", out);
    TEST_ASSERT_EQUAL(999, ds_scr_round(5e12, 0, 999));
    TEST_ASSERT_EQUAL(0, ds_scr_round(-3.0, 0, 999));
    TEST_ASSERT_EQUAL(15, ds_scr_round(14.6, 0, 999));
}

static void test_fmt_offset_from_clock_iso(void)
{
    TEST_ASSERT_EQUAL_INT32(7200, offset_of("2026-10-06T09:41:00+02:00"));
    TEST_ASSERT_EQUAL_INT32(0, offset_of("2026-10-06T07:41:00Z"));
    TEST_ASSERT_EQUAL_INT32(-12600, offset_of("2026-10-06T04:11:00-03:30"));
    /* +13 and +14 without wrapping to -11 and -10. */
    TEST_ASSERT_EQUAL_INT32(13 * 3600, offset_of("2026-10-06T20:41:00+13:00"));
    TEST_ASSERT_EQUAL_INT32(14 * 3600, offset_of("2026-10-06T21:41:00+14:00"));
    /* Empty or invalid clock.iso: UTC. */
    TEST_ASSERT_EQUAL_INT32(0, offset_of(""));
    TEST_ASSERT_EQUAL_INT32(0, offset_of("wtorek"));
    TEST_ASSERT_EQUAL_INT32(0, offset_of("2026-10-06T09:41:00+2:00"));
    TEST_ASSERT_EQUAL_INT32(0, offset_of("2026-10-06T09:41:00+02:00x"));
    TEST_ASSERT_EQUAL_INT32(0, ds_fmt_offset_s(NULL));

    char out[40];
    /* 2026-10-06 09:41 UTC+2 (EPOCH_0941): reset 13:20 today, in the +14 zone already tomorrow 01:20. */
    int64_t reset = EPOCH_0941 + (13 * 60 + 20 - (9 * 60 + 41)) * 60;
    ds_fmt_day_hhmm(reset, 7200, out, sizeof(out));
    TEST_ASSERT_EQUAL_STRING("dziś 13:20", out);
    ds_fmt_day_hhmm(reset, 14 * 3600, out, sizeof(out));
    TEST_ASSERT_EQUAL_STRING("jutro 01:20", out);
    ds_fmt_day_hhmm(reset, 0, out, sizeof(out));
    TEST_ASSERT_EQUAL_STRING("dziś 11:20", out);
    ds_fmt_when(EPOCH_0941 - 86400, 7200, out, sizeof(out));
    TEST_ASSERT_EQUAL_STRING("05.10 09:41", out);
    char hhmm[8];
    ds_fmt_hhmm(0, 7200, hhmm);
    TEST_ASSERT_EQUAL_STRING("—", hhmm);
}

static void test_fmt_plural(void)
{
    static const struct {
        uint32_t n;
        const char *want;
    } cases[] = {
        {0, "makr"},    {1, "makro"},   {2, "makra"},   {3, "makra"},   {4, "makra"},
        {5, "makr"},    {11, "makr"},   {12, "makr"},   {13, "makr"},   {14, "makr"},
        {15, "makr"},   {21, "makr"},   {22, "makra"},  {23, "makra"},  {24, "makra"},
        {25, "makr"},   {101, "makr"},  {112, "makr"},  {113, "makr"},  {114, "makr"},
        {122, "makra"}, {124, "makra"}, {1002, "makra"},
    };
    for (size_t i = 0; i < sizeof(cases) / sizeof(cases[0]); i++) {
        char msg[16];
        snprintf(msg, sizeof(msg), "%u", (unsigned)cases[i].n);
        TEST_ASSERT_EQUAL_STRING_MESSAGE(cases[i].want,
                                         ds_fmt_plural(cases[i].n, "makro", "makra", "makr"), msg);
    }
    for (uint32_t n = 5; n <= 21; n++) {
        TEST_ASSERT_EQUAL_STRING("makr", ds_fmt_plural(n, "makro", "makra", "makr"));
    }
}

static void test_art_jpg_pixels_in_lvgl_order(void)
{
    uint8_t *jpg = NULL;
    size_t len = 0;
    TEST_ASSERT_TRUE(read_fixture("art_baseline.jpg", &jpg, &len));
    lv_image_dsc_t *art = ds_art_decode(jpg, len, ART_SIZE);
    free(jpg);
    TEST_ASSERT_NOT_NULL(art);
    TEST_ASSERT_EQUAL(LV_COLOR_FORMAT_RGB888, art->header.cf);
    TEST_ASSERT_EQUAL(ART_SIZE, art->header.w);
    TEST_ASSERT_EQUAL(ART_SIZE, art->header.h);
    /* Yellow circle (250, 214, 120), dark center (40, 34, 30), gradient corner (38, 52, 120). */
    assert_art_pixel(art, 80, 120, 250, 214, 120, 12);
    assert_art_pixel(art, 120, 120, 40, 34, 30, 12);
    assert_art_pixel(art, 2, 236, 135, 81, 92, 16);
    ds_art_free(art);
}

static void test_art_png_pixels_in_lvgl_order(void)
{
    uint8_t rgba[16 * 8 * 4];
    for (size_t i = 0; i < 16 * 8; i++) {
        bool left = i % 16 < 8;
        rgba[i * 4 + 0] = left ? 0x1d : 0xe0;
        rgba[i * 4 + 1] = left ? 0xb9 : 0x66;
        rgba[i * 4 + 2] = left ? 0x54 : 0x2b;
        rgba[i * 4 + 3] = 0xff;
    }
    unsigned char *png = NULL;
    size_t png_len = 0;
    TEST_ASSERT_EQUAL(0, lodepng_encode32(&png, &png_len, rgba, 16, 8));
    lv_image_dsc_t *art = ds_art_decode(png, png_len, 240);
    lv_free(png);
    TEST_ASSERT_NOT_NULL(art);
    assert_art_pixel(art, 10, 100, 0x1d, 0xb9, 0x54, 0);
    assert_art_pixel(art, 230, 100, 0xe0, 0x66, 0x2b, 0);
    ds_art_free(art);
}

static void test_art_size_limits(void)
{
    uint8_t *jpg = NULL;
    size_t len = 0;
    TEST_ASSERT_TRUE(read_fixture("art_baseline.jpg", &jpg, &len));
    TEST_ASSERT_NULL(ds_art_decode(jpg, len, 0));
    TEST_ASSERT_NULL(ds_art_decode(jpg, len, DS_ART_MAX_SIZE + 1));
    lv_image_dsc_t *art = ds_art_decode(jpg, len, 1);
    TEST_ASSERT_NOT_NULL(art);
    ds_art_free(art);
    free(jpg);
}

static void test_art_damaged_jpg(void)
{
    uint8_t *jpg = NULL;
    size_t len = 0;
    TEST_ASSERT_TRUE(read_fixture("art_baseline.jpg", &jpg, &len));
    /* Truncations: half and without the last 100 bytes (headers whole, error in jd_decomp). */
    TEST_ASSERT_NULL(ds_art_decode(jpg, len / 2, 240));
    TEST_ASSERT_NULL(ds_art_decode(jpg, len - 100, 240));
    /* A marker in the middle of the image data (0xFF 0xD9, end of image): error in jd_decomp. */
    uint8_t *bad = malloc(len);
    memcpy(bad, jpg, len);
    for (size_t k = len / 2; k + 1 < len / 2 + 64; k += 2) {
        bad[k] = 0xff;
        bad[k + 1] = 0xd9;
    }
    TEST_ASSERT_NULL(ds_art_decode(bad, len, 240));
    free(bad);
    free(jpg);
}

/* A badge with zero is hidden and empty (no count left in the tree). */
static void test_hidden_badge_has_no_text(void)
{
    lv_obj_t *badge = ds_badge_create(lv_screen_active());
    ds_badge_set(badge, 5);
    TEST_ASSERT_FALSE(lv_obj_is_hidden(badge));
    TEST_ASSERT_EQUAL_STRING("5", lv_label_get_text(badge));
    ds_badge_set(badge, 0);
    TEST_ASSERT_TRUE(lv_obj_is_hidden(badge));
    TEST_ASSERT_EQUAL_STRING("", lv_label_get_text(badge));
}

int main(void)
{
    UNITY_BEGIN();
    RUN_TEST(test_scr_hhmm_zones_and_midnight);
    RUN_TEST(test_scr_date_days);
    RUN_TEST(test_scr_due_text);
    RUN_TEST(test_scr_temp_and_round_clamp);
    RUN_TEST(test_fmt_offset_from_clock_iso);
    RUN_TEST(test_fmt_plural);
    RUN_TEST(test_hidden_badge_has_no_text);
    RUN_TEST(test_art_jpg_pixels_in_lvgl_order);
    RUN_TEST(test_art_png_pixels_in_lvgl_order);
    RUN_TEST(test_art_size_limits);
    RUN_TEST(test_art_damaged_jpg);
    return UNITY_END();
}
