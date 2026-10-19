/* Resources, theme and shared widgets: weather icons, badges, action buttons and the reference snapshot. */
#include <stdbool.h>
#include <stdint.h>

#include "assets/ds_fonts.h"
#include "assets/ds_icons.h"
#include "assets/ds_weather_icons.h"
#include "assets/weather/ds_weather_images.h"
#include "ds_platform.h"
#include "ds_test_display.h"
#include "ui/ds_theme.h"
#include "ui/ds_widgets.h"
#include "unity.h"

void setUp(void)
{
    ds_platform_host_set_ms(0);
    ds_platform_host_set_epoch(1791272460); /* 2026-10-06 09:41 in Warsaw */
    lv_display_t *disp = ds_test_display_create();
    TEST_ASSERT_NOT_NULL(disp);
    ds_theme_init(disp);
}

void tearDown(void)
{
    lv_deinit();
}

/* --- Weather icons -------------------------------------------------------- */

static void test_weather_icon_groups_and_sizes(void)
{
    TEST_ASSERT_EQUAL_PTR(&ds_wi_clear_day_64, ds_weather_icon(0, true, false));
    TEST_ASSERT_EQUAL_PTR(&ds_wi_clear_night_64, ds_weather_icon(0, false, false));
    TEST_ASSERT_EQUAL_PTR(&ds_wi_partly_cloudy_day_64, ds_weather_icon(1, true, false));
    TEST_ASSERT_EQUAL_PTR(&ds_wi_overcast_64, ds_weather_icon(3, true, false));
    TEST_ASSERT_EQUAL_PTR(&ds_wi_fog_64, ds_weather_icon(48, false, false));
    TEST_ASSERT_EQUAL_PTR(&ds_wi_drizzle_64, ds_weather_icon(57, true, false));
    TEST_ASSERT_EQUAL_PTR(&ds_wi_rain_64, ds_weather_icon(61, true, false));
    TEST_ASSERT_EQUAL_PTR(&ds_wi_rain_64, ds_weather_icon(82, true, false));
    TEST_ASSERT_EQUAL_PTR(&ds_wi_snow_64, ds_weather_icon(71, true, false));
    TEST_ASSERT_EQUAL_PTR(&ds_wi_snow_64, ds_weather_icon(86, true, false));
    TEST_ASSERT_EQUAL_PTR(&ds_wi_thunderstorms_rain_64, ds_weather_icon(95, true, false));
    TEST_ASSERT_EQUAL_PTR(&ds_wi_thunderstorms_rain_64, ds_weather_icon(99, true, false));
}

static void test_weather_icon_code_2_at_night_is_night_variant(void)
{
    TEST_ASSERT_EQUAL_PTR(&ds_wi_partly_cloudy_night_64, ds_weather_icon(2, false, false));
}

static void test_weather_icon_unknown_code_is_not_available(void)
{
    TEST_ASSERT_EQUAL_PTR(&ds_wi_not_available_64, ds_weather_icon(1000, true, false));
    TEST_ASSERT_EQUAL_PTR(&ds_wi_not_available_64, ds_weather_icon(-1, true, false));
    TEST_ASSERT_EQUAL_PTR(&ds_wi_not_available_128, ds_weather_icon(4, false, true));
    /* Codes outside the groups, but between them: 50, 58, 68, 79, 83, 87. */
    TEST_ASSERT_EQUAL_PTR(&ds_wi_not_available_64, ds_weather_icon(50, true, false));
    TEST_ASSERT_EQUAL_PTR(&ds_wi_not_available_64, ds_weather_icon(83, true, false));
}

static void test_weather_icon_large_is_128px(void)
{
    const lv_image_dsc_t *small = ds_weather_icon(0, true, false);
    const lv_image_dsc_t *large = ds_weather_icon(0, true, true);
    TEST_ASSERT_EQUAL_UINT32(64, small->header.w);
    TEST_ASSERT_EQUAL_UINT32(64, small->header.h);
    TEST_ASSERT_EQUAL_UINT32(128, large->header.w);
    TEST_ASSERT_EQUAL_UINT32(128, large->header.h);
    TEST_ASSERT_EQUAL_PTR(&ds_wi_clear_day_128, large);
}

static void test_weather_icon_decodes_from_png(void)
{
    /* PNG from memory via LodePNG: dimensions from the PNG header. */
    lv_image_header_t header;
    TEST_ASSERT_EQUAL(LV_RESULT_OK,
                      lv_image_decoder_get_info(ds_weather_icon(95, true, true), &header));
    TEST_ASSERT_EQUAL_UINT32(128, header.w);
    TEST_ASSERT_EQUAL_UINT32(128, header.h);
}

/* --- Fonts ---------------------------------------------------------------- */

static bool has_glyph(const lv_font_t *font, uint32_t letter, const lv_font_t **resolved)
{
    lv_font_glyph_dsc_t dsc;
    bool ok = lv_font_get_glyph_dsc(font, &dsc, letter, 0);
    if (resolved != NULL) {
        *resolved = ok ? dsc.resolved_font : NULL;
    }
    return ok;
}

static void test_fonts_cover_extra_characters(void)
{
    /* ’ — • € é ß ñ in the text; minus, en dash and degree in the clock. */
    const uint32_t text[] = {0x2019, 0x2014, 0x2022, 0x20AC, 0xE9, 0xDF, 0xF1, 0x201C};
    const lv_font_t *fonts[] = {&ds_font_16, &ds_font_20, &ds_font_28};
    for (size_t f = 0; f < sizeof(fonts) / sizeof(fonts[0]); f++) {
        for (size_t i = 0; i < sizeof(text) / sizeof(text[0]); i++) {
            TEST_ASSERT_TRUE(has_glyph(fonts[f], text[i], NULL));
        }
    }
    TEST_ASSERT_TRUE(has_glyph(&ds_font_72, '-', NULL));
    TEST_ASSERT_TRUE(has_glyph(&ds_font_72, 0x2013, NULL));
    TEST_ASSERT_TRUE(has_glyph(&ds_font_72, 0xB0, NULL));
}

static void test_text_fonts_fall_back_to_icons(void)
{
    const uint32_t mail = 0xE159; /* DS_ICON_MAIL */
    const lv_font_t *resolved = NULL;
    TEST_ASSERT_TRUE(has_glyph(&ds_font_20, mail, &resolved));
    TEST_ASSERT_EQUAL_PTR(&ds_icons_24, resolved);
    TEST_ASSERT_TRUE(has_glyph(&ds_font_28, mail, &resolved));
    TEST_ASSERT_EQUAL_PTR(&ds_icons_32, resolved);
    TEST_ASSERT_FALSE(has_glyph(&ds_font_16, mail, NULL));
}

static void test_openai_glyph_in_icon_fonts(void)
{
    const uint32_t openai = 0x10FF08; /* DS_ICON_OPENAI */
    TEST_ASSERT_EQUAL_STRING("\xf4\x8f\xbc\x88", DS_ICON_OPENAI);
    const lv_font_t *fonts[] = {&ds_icons_24, &ds_icons_32};
    for (size_t f = 0; f < sizeof(fonts) / sizeof(fonts[0]); f++) {
        lv_font_glyph_dsc_t dsc;
        TEST_ASSERT_TRUE(lv_font_get_glyph_dsc(fonts[f], &dsc, openai, 0));
        TEST_ASSERT_EQUAL_PTR(fonts[f], dsc.resolved_font);
        TEST_ASSERT_GREATER_THAN_UINT16(0, dsc.box_w);
        TEST_ASSERT_GREATER_THAN_UINT16(0, dsc.box_h);
    }
}

/* --- Badges --------------------------------------------------------------- */

static void test_badge_zero_hides(void)
{
    lv_obj_t *badge = ds_badge_create(lv_screen_active());
    ds_badge_set(badge, 5);
    TEST_ASSERT_FALSE(lv_obj_is_hidden(badge));
    TEST_ASSERT_EQUAL_STRING("5", lv_label_get_text(badge));

    ds_badge_set(badge, 0);
    TEST_ASSERT_TRUE(lv_obj_is_hidden(badge));
}

static void test_badge_over_99(void)
{
    lv_obj_t *badge = ds_badge_create(lv_screen_active());
    ds_badge_set(badge, 99);
    TEST_ASSERT_EQUAL_STRING("99", lv_label_get_text(badge));
    ds_badge_set(badge, 100);
    TEST_ASSERT_EQUAL_STRING("99+", lv_label_get_text(badge));
    TEST_ASSERT_FALSE(lv_obj_is_hidden(badge));
}

/* --- Action button -------------------------------------------------------- */

static void test_action_button_busy_toggles_disabled(void)
{
    lv_obj_t *btn = ds_action_button_create(lv_screen_active(), DS_ICON_REFRESH, "Odśwież");
    TEST_ASSERT_FALSE(lv_obj_has_state(btn, LV_STATE_DISABLED));

    ds_action_button_set_busy(btn, true);
    TEST_ASSERT_TRUE(lv_obj_has_state(btn, LV_STATE_DISABLED));
    ds_test_render();

    ds_action_button_set_busy(btn, false);
    TEST_ASSERT_FALSE(lv_obj_has_state(btn, LV_STATE_DISABLED));

    /* Repetitions do not break the state. */
    ds_action_button_set_busy(btn, false);
    ds_action_button_set_busy(btn, true);
    ds_action_button_set_busy(btn, true);
    TEST_ASSERT_TRUE(lv_obj_has_state(btn, LV_STATE_DISABLED));
    ds_test_render();
}

/* --- Reference snapshot --------------------------------------------------- */

static lv_obj_t *add_label(lv_obj_t *parent, const lv_font_t *font, const char *text)
{
    lv_obj_t *label = lv_label_create(parent);
    lv_obj_set_style_text_font(label, font, 0);
    lv_label_set_text(label, text);
    return label;
}

static lv_obj_t *add_column(lv_obj_t *parent, int32_t width)
{
    lv_obj_t *col = lv_obj_create(parent);
    lv_obj_remove_style_all(col);
    lv_obj_set_size(col, width, LV_SIZE_CONTENT);
    lv_obj_set_flex_flow(col, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_style_pad_row(col, 12, 0);
    return col;
}

static void build_showcase(lv_obj_t *scr)
{
    lv_obj_set_style_pad_all(scr, 16, 0);
    lv_obj_set_style_pad_row(scr, 12, 0);
    lv_obj_set_style_pad_column(scr, 12, 0);
    lv_obj_set_flex_flow(scr, LV_FLEX_FLOW_ROW_WRAP);

    /* Left column: sources with badges, buttons, unavailable card. */
    lv_obj_t *left = add_column(scr, 372);

    lv_obj_t *sources = ds_card_create(left);
    lv_obj_set_width(sources, LV_PCT(100));
    lv_obj_set_flex_flow(sources, LV_FLEX_FLOW_ROW);
    lv_obj_set_style_pad_column(sources, 22, 0);
    struct {
        const char *icon;
        uint32_t color;
        int32_t count;
    } const src[] = {
        {DS_ICON_MAIL, DS_C_MAIL, 0},
        {DS_ICON_CHAT, DS_C_CHAT, 7},
        {DS_ICON_SMS, DS_C_MESSENGER, 120},
        {DS_ICON_CLAUDE, DS_C_CLAUDE, 0},
    };
    for (size_t i = 0; i < sizeof(src) / sizeof(src[0]); i++) {
        lv_obj_t *icon = ds_source_icon_create(sources, src[i].icon, src[i].color, 56);
        lv_obj_t *badge = ds_badge_create(icon);
        lv_obj_align(badge, LV_ALIGN_TOP_RIGHT, 10, -10);
        ds_badge_set(badge, src[i].count);
    }

    lv_obj_t *buttons = ds_card_create(left);
    lv_obj_set_width(buttons, LV_PCT(100));
    lv_obj_set_flex_flow(buttons, LV_FLEX_FLOW_ROW);
    lv_obj_set_style_pad_column(buttons, 12, 0);
    lv_obj_set_flex_align(buttons, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER,
                          LV_FLEX_ALIGN_CENTER);
    lv_obj_t *idle = ds_action_button_create(buttons, DS_ICON_REFRESH, "Odśwież");
    (void)idle;
    lv_obj_t *busy = ds_action_button_create(buttons, DS_ICON_VIDEOCAM, "Dołącz");
    ds_action_button_set_busy(busy, true);
    ds_stale_mark_create(buttons);

    ds_unavailable_card_create(left, "Jira", "Brak połączenia z Jirą (HTTP 503)");

    /* Right column: text in all sizes and the clock. */
    lv_obj_t *right = add_column(scr, 372);
    lv_obj_t *texts = ds_card_create(right);
    lv_obj_set_width(texts, LV_PCT(100));
    lv_obj_set_flex_flow(texts, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_style_pad_row(texts, 4, 0);
    lv_obj_add_style(add_label(texts, &ds_font_28, "Zażółć gęślą jaźń"), &ds_style_title, 0);
    add_label(texts, &ds_font_20, DS_ICON_MAIL " Zażółć gęślą jaźń — €5 • “café”");
    lv_obj_add_style(add_label(texts, &ds_font_16, "Zażółć gęślą jaźń · 18° → 21°"),
                     &ds_style_muted, 0);
    lv_obj_t *clock = add_label(texts, &ds_font_72, "09:41 -3°");
    lv_obj_set_style_text_color(clock, lv_color_hex(DS_C_TEXT), 0);

    /* 128 px weather icons on a full-width card. */
    lv_obj_t *weather = ds_card_create(scr);
    lv_obj_set_size(weather, LV_PCT(100), LV_SIZE_CONTENT);
    lv_obj_set_style_pad_all(weather, 0, 0);
    lv_obj_set_flex_flow(weather, LV_FLEX_FLOW_ROW);
    lv_obj_set_flex_align(weather, LV_FLEX_ALIGN_SPACE_BETWEEN, LV_FLEX_ALIGN_CENTER,
                          LV_FLEX_ALIGN_CENTER);
    struct {
        int code;
        bool day;
    } const wx[] = {{0, true}, {0, false}, {3, true}, {61, true}, {71, true}, {95, true}};
    for (size_t i = 0; i < sizeof(wx) / sizeof(wx[0]); i++) {
        lv_obj_t *img = lv_image_create(weather);
        lv_image_set_src(img, ds_weather_icon(wx[i].code, wx[i].day, true));
    }
}

static void test_widgets_showcase_snapshot(void)
{
    lv_obj_t *scr = lv_screen_active();
    build_showcase(scr);
    ds_test_render();
    TEST_ASSERT_TRUE(ds_test_snapshot_check(scr, "widgets_showcase"));
}

int main(void)
{
    UNITY_BEGIN();
    RUN_TEST(test_weather_icon_groups_and_sizes);
    RUN_TEST(test_weather_icon_code_2_at_night_is_night_variant);
    RUN_TEST(test_weather_icon_unknown_code_is_not_available);
    RUN_TEST(test_weather_icon_large_is_128px);
    RUN_TEST(test_weather_icon_decodes_from_png);
    RUN_TEST(test_fonts_cover_extra_characters);
    RUN_TEST(test_text_fonts_fall_back_to_icons);
    RUN_TEST(test_openai_glyph_in_icon_fonts);
    RUN_TEST(test_badge_zero_hides);
    RUN_TEST(test_badge_over_99);
    RUN_TEST(test_action_button_busy_toggles_disabled);
    RUN_TEST(test_widgets_showcase_snapshot);
    return UNITY_END();
}
