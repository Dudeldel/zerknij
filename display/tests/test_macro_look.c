/*
 * Macro look (E1): icon and color names from the daemon's protocol/macro_icons.json,
 * fallback for an unknown or missing name (daemon and display version compatibility).
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "assets/ds_icons.h"
#include "cJSON.h"
#include "model/ds_topics.h"
#include "ui/ds_macro_look.h"
#include "ui/ds_theme.h"
#include "unity.h"

static cJSON *s_root;

void setUp(void)
{
    char path[1024];
    snprintf(path, sizeof(path), "%s/macro_icons.json", DS_PROTOCOL_DIR);
    FILE *f = fopen(path, "rb");
    TEST_ASSERT_NOT_NULL_MESSAGE(f, path);
    char *buf = malloc(65536);
    TEST_ASSERT_NOT_NULL(buf);
    size_t n = fread(buf, 1, 65535, f);
    fclose(f);
    buf[n] = '\0';
    s_root = cJSON_Parse(buf);
    free(buf);
    TEST_ASSERT_NOT_NULL(s_root);
}

void tearDown(void)
{
    cJSON_Delete(s_root);
    s_root = NULL;
}

static const cJSON *list(const char *key)
{
    const cJSON *arr = cJSON_GetObjectItemCaseSensitive(s_root, key);
    TEST_ASSERT_TRUE_MESSAGE(cJSON_IsArray(arr), key);
    return arr;
}

static void test_every_icon_has_glyph(void)
{
    const char *bolt = ds_macro_icon_glyph("bolt");
    TEST_ASSERT_NOT_NULL(bolt);
    TEST_ASSERT_EQUAL_STRING(DS_ICON_BOLT, bolt);

    int count = 0;
    const cJSON *it;
    cJSON_ArrayForEach(it, list("icons"))
    {
        TEST_ASSERT_TRUE(cJSON_IsString(it));
        const char *glyph = ds_macro_icon_glyph(it->valuestring);
        TEST_ASSERT_NOT_NULL_MESSAGE(glyph, it->valuestring);
        TEST_ASSERT_TRUE_MESSAGE(glyph[0] != '\0', it->valuestring);
        if (strcmp(it->valuestring, "bolt") != 0) {
            TEST_ASSERT_TRUE_MESSAGE(strcmp(glyph, bolt) != 0, it->valuestring);
        }
        count++;
    }
    TEST_ASSERT_EQUAL_INT(54, count);
}

static void test_icon_glyphs_are_distinct(void)
{
    const cJSON *a;
    cJSON_ArrayForEach(a, list("icons"))
    {
        const cJSON *b;
        for (b = a->next; b != NULL; b = b->next) {
            TEST_ASSERT_TRUE_MESSAGE(strcmp(ds_macro_icon_glyph(a->valuestring),
                                            ds_macro_icon_glyph(b->valuestring)) != 0,
                                     b->valuestring);
        }
    }
}

static void test_known_glyphs(void)
{
    TEST_ASSERT_EQUAL_STRING(DS_ICON_LOCK, ds_macro_icon_glyph("lock"));
    TEST_ASSERT_EQUAL_STRING(DS_ICON_ROCKET, ds_macro_icon_glyph("rocket_launch"));
    TEST_ASSERT_EQUAL_STRING(DS_ICON_CALENDAR_MONTH, ds_macro_icon_glyph("calendar_month"));
    TEST_ASSERT_EQUAL_STRING(DS_ICON_CART, ds_macro_icon_glyph("shopping_cart"));
    TEST_ASSERT_EQUAL_STRING(DS_ICON_CAMERA, ds_macro_icon_glyph("photo_camera"));
    TEST_ASSERT_EQUAL_STRING(DS_ICON_BANK, ds_macro_icon_glyph("account_balance"));
    TEST_ASSERT_EQUAL_STRING(DS_ICON_RECEIPT, ds_macro_icon_glyph("receipt_long"));
}

static void test_unknown_icon_names(void)
{
    TEST_ASSERT_NULL(ds_macro_icon_glyph(NULL));
    TEST_ASSERT_NULL(ds_macro_icon_glyph(""));
    TEST_ASSERT_NULL(ds_macro_icon_glyph("nieznana"));
    TEST_ASSERT_NULL(ds_macro_icon_glyph("LOCK"));
    TEST_ASSERT_NULL(ds_macro_icon_glyph("lock "));
}

static const struct {
    const char *name;
    uint32_t hex;
} PALETTE[] = {
    {"grey", 0x6d645c},
    {"blue", 0x2f6fde},
    {"red", 0xd93b3b},
    {"yellow", 0xd4a017},
    {"green", 0x2f9e6e},
    {"pink", 0xd64a7a},
    {"purple", 0x8e5bd6},
    {"cyan", 0x1aa3b8},
    {"orange", 0xe0662b},
};

static void test_every_color_from_palette(void)
{
    int count = 0;
    const cJSON *it;
    cJSON_ArrayForEach(it, list("colors"))
    {
        uint32_t out = 0xdeadbeef;
        TEST_ASSERT_TRUE_MESSAGE(ds_macro_color_hex(it->valuestring, &out), it->valuestring);
        bool found = false;
        for (size_t i = 0; i < sizeof(PALETTE) / sizeof(PALETTE[0]); i++) {
            if (strcmp(PALETTE[i].name, it->valuestring) == 0) {
                TEST_ASSERT_EQUAL_HEX32_MESSAGE(PALETTE[i].hex, out, it->valuestring);
                found = true;
            }
        }
        TEST_ASSERT_TRUE_MESSAGE(found, it->valuestring);
        count++;
    }
    TEST_ASSERT_EQUAL_INT(9, count);
    TEST_ASSERT_EQUAL_HEX32(0xd4a017, DS_C_YELLOW);
    TEST_ASSERT_EQUAL_HEX32(0x1aa3b8, DS_C_CYAN);
}

static void test_unknown_color_names(void)
{
    uint32_t out = 0xdeadbeef;
    TEST_ASSERT_FALSE(ds_macro_color_hex(NULL, &out));
    TEST_ASSERT_FALSE(ds_macro_color_hex("", &out));
    TEST_ASSERT_FALSE(ds_macro_color_hex("magenta", &out));
    TEST_ASSERT_FALSE(ds_macro_color_hex("Blue", &out));
    TEST_ASSERT_EQUAL_HEX32(0xdeadbeef, out);
}

static void test_look_fallbacks_and_known(void)
{
    const char *glyph = NULL;
    uint32_t color = 0;

    ds_macro_t empty;
    memset(&empty, 0, sizeof(empty));
    ds_macro_look(&empty, &glyph, &color);
    TEST_ASSERT_EQUAL_STRING(DS_ICON_BOLT, glyph);
    TEST_ASSERT_EQUAL_HEX32(DS_C_MACROS, color);

    ds_macro_t unknown;
    memset(&unknown, 0, sizeof(unknown));
    strcpy(unknown.icon, "nieznana");
    strcpy(unknown.color, "magenta");
    ds_macro_look(&unknown, &glyph, &color);
    TEST_ASSERT_EQUAL_STRING(DS_ICON_BOLT, glyph);
    TEST_ASSERT_EQUAL_HEX32(DS_C_MACROS, color);

    ds_macro_t known;
    memset(&known, 0, sizeof(known));
    strcpy(known.icon, "lock");
    strcpy(known.color, "blue");
    ds_macro_look(&known, &glyph, &color);
    TEST_ASSERT_EQUAL_STRING(DS_ICON_LOCK, glyph);
    TEST_ASSERT_EQUAL_HEX32(0x2f6fde, color);

    /* Icon and color are independent: a known icon with an unknown color and vice versa. */
    ds_macro_t mixed;
    memset(&mixed, 0, sizeof(mixed));
    strcpy(mixed.icon, "lock");
    strcpy(mixed.color, "magenta");
    ds_macro_look(&mixed, &glyph, &color);
    TEST_ASSERT_EQUAL_STRING(DS_ICON_LOCK, glyph);
    TEST_ASSERT_EQUAL_HEX32(DS_C_MACROS, color);
    strcpy(mixed.icon, "nieznana");
    strcpy(mixed.color, "red");
    ds_macro_look(&mixed, &glyph, &color);
    TEST_ASSERT_EQUAL_STRING(DS_ICON_BOLT, glyph);
    TEST_ASSERT_EQUAL_HEX32(0xd93b3b, color);
}

int main(void)
{
    UNITY_BEGIN();
    RUN_TEST(test_every_icon_has_glyph);
    RUN_TEST(test_icon_glyphs_are_distinct);
    RUN_TEST(test_known_glyphs);
    RUN_TEST(test_unknown_icon_names);
    RUN_TEST(test_every_color_from_palette);
    RUN_TEST(test_unknown_color_names);
    RUN_TEST(test_look_fallbacks_and_known);
    return UNITY_END();
}
