/*
 * System topic (E1): icons, byte and throughput formats, network chart scale
 * and chart points. The topic parser is in test_proto.c.
 */
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "assets/ds_fonts.h"
#include "assets/ds_icons.h"
#include "ds_samples.h"
#include "ds_test_display.h"
#include "model/ds_proto.h"
#include "ui/ds_fmt.h"
#include "ui/ds_system_view.h"
#include "ds_test_model.h"
#include "unity.h"

#define MIB 1048576

static ds_model_t s_m;

void setUp(void)
{
    TEST_ASSERT_NOT_NULL(ds_test_display_create());
    ds_model_deinit(&s_m);
    ds_tm_model_init_all(&s_m);
}

void tearDown(void)
{
    lv_deinit();
}

/* --- ds_fmt_bytes --------------------------------------------------------- */

static void expect_bytes(uint64_t bytes, const char *want)
{
    char out[32];
    ds_fmt_bytes(bytes, out, sizeof(out));
    TEST_ASSERT_EQUAL_STRING(want, out);
}

static void test_fmt_bytes(void)
{
    expect_bytes(0, "0 B");
    expect_bytes(1023, "1023 B");
    expect_bytes(1024, "1,0 kB");
    expect_bytes(1536, "1,5 kB");
    expect_bytes(102349, "100 kB"); /* 99.95 kB rounded to 100.0 */
    expect_bytes(102400, "100 kB");
    expect_bytes(3435973837ull, "3,2 GB");
    expect_bytes(34359738368ull, "32,0 GB");
    expect_bytes(134217728000ull, "125 GB");
    expect_bytes(1099511627776ull, "1,0 TB");
    expect_bytes(9007199254740992ull, "8192 TB");
    /* Halves round up: 0.05 kB is still 0.0, and 1.25 kB already 1.3. */
    expect_bytes(1024 + 256, "1,3 kB");
    expect_bytes(1024 + 102, "1,1 kB");
    /* Unit boundaries. */
    expect_bytes(1048575, "1024 kB");
    expect_bytes(1048576, "1,0 MB");
    /* The largest values do not overflow. */
    expect_bytes(UINT64_MAX, "16777216 TB");
}

static void test_fmt_bytes_truncates_and_handles_bad_buffers(void)
{
    char out[8];
    memset(out, 'x', sizeof(out));
    ds_fmt_bytes(34359738368ull, out, 5);
    TEST_ASSERT_EQUAL_STRING("32,0", out);
    TEST_ASSERT_EQUAL_CHAR('x', out[5]);
    memset(out, 'x', sizeof(out));
    ds_fmt_bytes(1, out, 1);
    TEST_ASSERT_EQUAL_STRING("", out);
    memset(out, 'x', sizeof(out));
    ds_fmt_bytes(1, out, 0);
    TEST_ASSERT_EQUAL_CHAR('x', out[0]);
    ds_fmt_bytes(1, NULL, 8);
}

/* --- ds_fmt_bytes_pair ---------------------------------------------------- */

static void expect_pair(uint64_t used, uint64_t total, const char *want)
{
    char out[48];
    ds_fmt_bytes_pair(used, total, out, sizeof(out));
    TEST_ASSERT_EQUAL_STRING(want, out);
}

static void test_fmt_bytes_pair(void)
{
    expect_pair(16106127360ull, 34359738368ull, "15,0 / 32,0 GB");
    expect_pair(134217728000ull, 230854492160ull, "125 / 215 GB");
    expect_pair(268435456ull, 8589934592ull, "0,3 / 8,0 GB");
    expect_pair(512, 1000, "512 / 1000 B");
    expect_pair(0, 0, "0 / 0 B");
    char out[6];
    ds_fmt_bytes_pair(1, 2, out, sizeof(out));
    TEST_ASSERT_EQUAL_STRING("1 / 2", out);
}

/* --- ds_fmt_rate ----------------------------------------------------------- */

static void expect_rate(int32_t rate, const char *want)
{
    char out[32];
    ds_fmt_rate(rate, out, sizeof(out));
    TEST_ASSERT_EQUAL_STRING(want, out);
}

static void test_fmt_rate(void)
{
    expect_rate(0, "0 B/s");
    expect_rate(1023, "1023 B/s");
    expect_rate(1024, "1,0 kB/s");
    expect_rate(10189, "10 kB/s");
    expect_rate(34816, "34 kB/s");
    expect_rate(4718592, "4,5 MB/s");
    expect_rate(5242880, "5,0 MB/s");
    expect_rate(2097152000, "2,0 GB/s");
    expect_rate(INT32_MAX, "2,0 GB/s");
    expect_rate(-1, "\xe2\x80\x94");
    expect_rate(DS_SYSTEM_NONE, "\xe2\x80\x94");
    expect_rate(INT32_MIN + 1, "\xe2\x80\x94");
    expect_rate(1048575, "1024 kB/s");
}

static void test_fmt_rate_small_buffer(void)
{
    char out[8];
    memset(out, 'x', sizeof(out));
    ds_fmt_rate(4718592, out, 4);
    TEST_ASSERT_EQUAL_STRING("4,5", out);
    TEST_ASSERT_EQUAL_CHAR('x', out[4]);
    memset(out, 'x', sizeof(out));
    ds_fmt_rate(-1, out, 3);
    TEST_ASSERT_EQUAL_UINT(2, strlen(out));
    TEST_ASSERT_EQUAL_CHAR('x', out[3]);
    ds_fmt_rate(5, out, 0);
    ds_fmt_rate(5, NULL, 8);
}

/* --- ds_system_net_scale --------------------------------------------------- */

static void apply_system_sample(void)
{
    char *json = ds_samples_load("topic_system_ok.json");
    TEST_ASSERT_NOT_NULL(json);
    /* A content topic requires an active session. */
    static const char *k_session =
        "{\"v\":1,\"type\":\"topic\",\"name\":\"session\",\"state\":{\"status\":\"ok\","
        "\"data\":{\"state\":\"active\"}}}";
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, ds_proto_apply(&s_m, k_session, strlen(k_session), NULL,
                                                       NULL, NULL));
    TEST_ASSERT_EQUAL_INT(DS_MSG_TOPIC, ds_proto_apply(&s_m, json, strlen(json), NULL, NULL, NULL));
    free(json);
    TEST_ASSERT_EQUAL_INT(DS_ST_OK, ds_tm_meta(&s_m, "system")->status);
}

static void test_net_scale(void)
{
    apply_system_sample();
    TEST_ASSERT_EQUAL_INT32(5 * MIB, ds_system_net_scale(&(*DS_TM_SYSTEM(&s_m))));

    ds_system_t empty;
    memset(&empty, 0, sizeof(empty));
    TEST_ASSERT_EQUAL_INT32(1 * MIB, ds_system_net_scale(&empty));
    empty.net_down = DS_SYSTEM_NONE;
    empty.net_up = DS_SYSTEM_NONE;
    TEST_ASSERT_EQUAL_INT32(1 * MIB, ds_system_net_scale(&empty));

    ds_system_t s;
    memset(&s, 0, sizeof(s));
    s.net_down = 1048576;
    s.net_up = DS_SYSTEM_NONE;
    TEST_ASSERT_EQUAL_INT32(1 * MIB, ds_system_net_scale(&s));
    s.net_down = 1048577;
    TEST_ASSERT_EQUAL_INT32(2 * MIB, ds_system_net_scale(&s));
    s.net_down = 2097153;
    TEST_ASSERT_EQUAL_INT32(5 * MIB, ds_system_net_scale(&s));
    s.net_down = INT32_MAX;
    TEST_ASSERT_EQUAL_INT32(2000 * MIB, ds_system_net_scale(&s));
}

static void test_net_scale_uses_histories_and_ignores_none(void)
{
    ds_system_t s;
    memset(&s, 0, sizeof(s));
    s.net_down = DS_SYSTEM_NONE;
    s.net_up = DS_SYSTEM_NONE;
    s.net_up_history.n = 3;
    s.net_up_history.v[0] = DS_SYSTEM_NONE;
    s.net_up_history.v[1] = 30 * MIB;
    s.net_up_history.v[2] = 7;
    TEST_ASSERT_EQUAL_INT32(50 * MIB, ds_system_net_scale(&s));
    /* Values beyond the sample count n are ignored. */
    s.net_down_history.v[5] = 400 * MIB;
    s.net_down_history.n = 2;
    TEST_ASSERT_EQUAL_INT32(50 * MIB, ds_system_net_scale(&s));
    s.net_down_history.n = 6;
    TEST_ASSERT_EQUAL_INT32(500 * MIB, ds_system_net_scale(&s));
    /* n larger than the buffer does not go outside the array. */
    s.net_down_history.n = 255;
    TEST_ASSERT_EQUAL_INT32(500 * MIB, ds_system_net_scale(&s));
    TEST_ASSERT_EQUAL_INT32(1 * MIB, ds_system_net_scale(NULL));
}

/* --- ds_system_points ------------------------------------------------------ */

static void test_points_right_aligned_and_none(void)
{
    ds_series_t s;
    memset(&s, 0, sizeof(s));
    s.n = 3;
    s.v[0] = 10;
    s.v[1] = DS_SYSTEM_NONE;
    s.v[2] = 30;
    int32_t out[DS_SYSTEM_POINTS];
    ds_system_points(&s, 0, 100, out);
    for (int i = 0; i < DS_SYSTEM_POINTS - 3; i++) {
        TEST_ASSERT_EQUAL_INT32(LV_CHART_POINT_NONE, out[i]);
    }
    TEST_ASSERT_EQUAL_INT32(10, out[57]);
    TEST_ASSERT_EQUAL_INT32(LV_CHART_POINT_NONE, out[58]);
    TEST_ASSERT_EQUAL_INT32(30, out[59]);
}

static void test_points_clamped_to_range(void)
{
    ds_series_t s;
    memset(&s, 0, sizeof(s));
    s.n = 2;
    s.v[0] = 10;
    s.v[1] = 120;
    int32_t out[DS_SYSTEM_POINTS];
    ds_system_points(&s, 20, 100, out);
    TEST_ASSERT_EQUAL_INT32(20, out[58]);
    TEST_ASSERT_EQUAL_INT32(100, out[59]);
}

static void test_points_full_history_and_empty(void)
{
    ds_series_t s;
    memset(&s, 0, sizeof(s));
    s.n = DS_SYSTEM_POINTS;
    for (int i = 0; i < DS_SYSTEM_POINTS; i++) {
        s.v[i] = i;
    }
    int32_t out[DS_SYSTEM_POINTS];
    ds_system_points(&s, 0, 100, out);
    for (int i = 0; i < DS_SYSTEM_POINTS; i++) {
        TEST_ASSERT_EQUAL_INT32(i, out[i]);
    }
    /* History longer than the buffer (corrupted model) does not go outside the array. */
    s.n = 255;
    ds_system_points(&s, 0, 100, out);
    TEST_ASSERT_EQUAL_INT32(0, out[0]);
    TEST_ASSERT_EQUAL_INT32(59, out[59]);
    /* Empty history and no series: only empty points. */
    s.n = 0;
    ds_system_points(&s, 0, 100, out);
    for (int i = 0; i < DS_SYSTEM_POINTS; i++) {
        TEST_ASSERT_EQUAL_INT32(LV_CHART_POINT_NONE, out[i]);
    }
    ds_system_points(NULL, 0, 100, out);
    TEST_ASSERT_EQUAL_INT32(LV_CHART_POINT_NONE, out[30]);
}

/* --- icons ----------------------------------------------------------------- */

/* Code point from a UTF-8 string of one character (3 bytes: Material Symbols icons). */
static uint32_t codepoint(const char *s)
{
    const unsigned char *u = (const unsigned char *)s;
    TEST_ASSERT_EQUAL_UINT(3, strlen(s));
    TEST_ASSERT_EQUAL_HEX8(0xE0, u[0] & 0xF0);
    return ((uint32_t)(u[0] & 0x0F) << 12) | ((uint32_t)(u[1] & 0x3F) << 6) | (u[2] & 0x3F);
}

static void test_system_icons_have_glyphs(void)
{
    static const struct {
        const char *icon;
        uint32_t cp;
    } k[] = {
        {DS_ICON_CPU, 0xE322},  {DS_ICON_RAM, 0xF7A3},  {DS_ICON_TEMP, 0xE1FF},
        {DS_ICON_NETWORK, 0xEB2F}, {DS_ICON_DOWN, 0xE5DB}, {DS_ICON_UP, 0xE5D8},
        {DS_ICON_DISK, 0xF80E},  {DS_ICON_PROCESSES, 0xE0EE},
    };
    for (size_t i = 0; i < sizeof(k) / sizeof(k[0]); i++) {
        uint32_t cp = codepoint(k[i].icon);
        TEST_ASSERT_EQUAL_HEX32_MESSAGE(k[i].cp, cp, k[i].icon);
        lv_font_glyph_dsc_t dsc;
        TEST_ASSERT_TRUE_MESSAGE(lv_font_get_glyph_dsc(&ds_icons_24, &dsc, cp, 0), "ds_icons_24");
        TEST_ASSERT_TRUE_MESSAGE(lv_font_get_glyph_dsc(&ds_icons_32, &dsc, cp, 0), "ds_icons_32");
    }
}

int main(void)
{
    UNITY_BEGIN();
    RUN_TEST(test_fmt_bytes);
    RUN_TEST(test_fmt_bytes_truncates_and_handles_bad_buffers);
    RUN_TEST(test_fmt_bytes_pair);
    RUN_TEST(test_fmt_rate);
    RUN_TEST(test_fmt_rate_small_buffer);
    RUN_TEST(test_net_scale);
    RUN_TEST(test_net_scale_uses_histories_and_ignores_none);
    RUN_TEST(test_points_right_aligned_and_none);
    RUN_TEST(test_points_clamped_to_range);
    RUN_TEST(test_points_full_history_and_empty);
    RUN_TEST(test_system_icons_have_glyphs);
    return UNITY_END();
}
