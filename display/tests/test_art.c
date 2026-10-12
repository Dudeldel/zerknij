/*
 * Cover art (task E3): JPEG scaling result byte-for-byte identical to the version
 * with a full image buffer (CRC-32 sums computed on the code before the change),
 * peak of ds_art's own allocations and the PNG pixel limit.
 *
 * This test compiles its own copy of ds_art.c with DS_ART_MAX_PNG_PIXELS = 64×64
 * (CMakeLists.txt), the rest of ds_core unchanged.
 */
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "lvgl.h"
#include "src/libs/lodepng/lodepng.h"
#include "ui/ds_art.h"
#include "unity.h"

void setUp(void)
{
    lv_init();
}

void tearDown(void)
{
    lv_deinit();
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
    if (n == -1) {
        fclose(f);
        return false;
    }
    fseek(f, 0, SEEK_SET);
    *out = malloc((size_t)n);
    *len = (size_t)n;
    bool ok = *out != NULL && fread(*out, 1, (size_t)n, f) == (size_t)n;
    fclose(f);
    return ok;
}

/* CRC-32 (IEEE 802.3, like zlib), bitwise: slow, but enough for tests. */
static uint32_t crc32(const uint8_t *p, size_t n)
{
    uint32_t c = 0xffffffffu;
    for (size_t i = 0; i < n; i++) {
        c ^= p[i];
        for (int k = 0; k < 8; k++) {
            c = (c >> 1) ^ (0xedb88320u & (0u - (c & 1u)));
        }
    }
    return c ^ 0xffffffffu;
}

/*
 * CRC-32 sums of the result pixels (RGB888 in LVGL order), computed on the code
 * from before task E3 (full BGR image from TJpgDec, then area average).
 * Files from tools/gen_art_fixture.py. Target sizes: shrinking on both axes
 * (240, 97, 1), enlarging (1024) and mixed (400×120, 100×330 to 240).
 */
typedef struct {
    const char *file;
    uint32_t size;
    uint32_t crc;
} art_crc_t;

static const art_crc_t k_crcs[] = {
    {"art_baseline.jpg", 240, 0xf6f16055u},
    {"art_baseline.jpg", 97, 0x6358dd0eu},
    {"art_baseline.jpg", 1, 0x36c73fe1u},
    {"art_baseline.jpg", 1024, 0xb134ebdfu},
    {"art_241x240.jpg", 240, 0xf3e91df9u},
    {"art_241x240.jpg", 97, 0xa3072de4u},
    {"art_241x240.jpg", 1, 0x1ecbd1ffu},
    {"art_241x240.jpg", 1024, 0x1a1fd525u},
    {"art_640x427.jpg", 240, 0x529fcf28u},
    {"art_640x427.jpg", 97, 0x7733b0d0u},
    {"art_640x427.jpg", 1, 0x466cce18u},
    {"art_640x427.jpg", 1024, 0x945e50b0u},
    {"art_1024x1024.jpg", 240, 0x67c16059u},
    {"art_1024x1024.jpg", 97, 0x537da359u},
    {"art_1024x1024.jpg", 1, 0xf448cc61u},
    {"art_1024x1024.jpg", 1024, 0xcc2c73b9u},
    {"art_200x200.jpg", 240, 0x95265ff4u},
    {"art_200x200.jpg", 97, 0x4c09489au},
    {"art_200x200.jpg", 1, 0x976ffd2fu},
    {"art_400x120.jpg", 240, 0xa66a4c86u},
    {"art_400x120.jpg", 97, 0x649b9dfbu},
    {"art_100x330.jpg", 240, 0xc31efe8bu},
    {"art_100x330.jpg", 97, 0xb1835122u},
};

static void test_jpg_pixels_identical_to_full_buffer_version(void)
{
    for (size_t i = 0; i < sizeof(k_crcs) / sizeof(k_crcs[0]); i++) {
        const art_crc_t *c = &k_crcs[i];
        uint8_t *jpg = NULL;
        size_t len = 0;
        TEST_ASSERT_TRUE_MESSAGE(read_fixture(c->file, &jpg, &len), c->file);
        lv_image_dsc_t *art = ds_art_decode(jpg, len, c->size);
        free(jpg);
        TEST_ASSERT_NOT_NULL_MESSAGE(art, c->file);
        TEST_ASSERT_EQUAL_UINT32(c->size, art->header.w);
        TEST_ASSERT_EQUAL_UINT32(c->size, art->header.h);
        TEST_ASSERT_EQUAL_UINT32((uint32_t)c->size * c->size * 3u, art->data_size);
        uint32_t crc = crc32(art->data, art->data_size);
        char msg[96];
        snprintf(msg, sizeof(msg), "%s size %u: crc 0x%08xu", c->file, (unsigned)c->size,
                 (unsigned)crc);
        TEST_ASSERT_EQUAL_HEX32_MESSAGE(c->crc, crc, msg);
        ds_art_free(art);
    }
}

/* Peak of ds_art's own allocations when decoding a file up to 240×240. */
static size_t peak_for(const char *file)
{
    uint8_t *jpg = NULL;
    size_t len = 0;
    TEST_ASSERT_TRUE_MESSAGE(read_fixture(file, &jpg, &len), file);
    ds_art_reset_peak();
    lv_image_dsc_t *art = ds_art_decode(jpg, len, 240);
    size_t peak = ds_art_peak_bytes();
    free(jpg);
    TEST_ASSERT_NOT_NULL_MESSAGE(art, file);
    ds_art_free(art);
    /* The result (about 169 KB) is at the peak. */
    TEST_ASSERT_GREATER_OR_EQUAL(240u * 240u * 3u, peak);
    return peak;
}

static void test_peak_jpg_640(void)
{
    size_t peak = peak_for("art_baseline.jpg");
    printf("peak 640x640: %zu B\n", peak);
    TEST_ASSERT_LESS_OR_EQUAL(262144u, peak);
}

static void test_peak_jpg_1024(void)
{
    size_t peak = peak_for("art_1024x1024.jpg");
    printf("peak 1024x1024: %zu B\n", peak);
    TEST_ASSERT_LESS_OR_EQUAL(262144u, peak);
}

static void test_peak_jpg_200(void)
{
    size_t peak = peak_for("art_200x200.jpg");
    printf("peak 200x200: %zu B\n", peak);
    TEST_ASSERT_LESS_OR_EQUAL(393216u, peak);
}

/* Peak after freeing everything and recounting without decoding: zero. */
static void test_peak_reset_after_free(void)
{
    peak_for("art_baseline.jpg");
    ds_art_reset_peak();
    TEST_ASSERT_EQUAL(0, ds_art_peak_bytes());
}

/* Corrupted middle of a JPEG: NULL, no leak (LeakSanitizer) and no persistent allocations. */
static void test_truncated_jpg(void)
{
    uint8_t *jpg = NULL;
    size_t len = 0;
    TEST_ASSERT_TRUE(read_fixture("art_640x427.jpg", &jpg, &len));
    TEST_ASSERT_NULL(ds_art_decode(jpg, len / 2, 240));
    free(jpg);
    ds_art_reset_peak();
    TEST_ASSERT_EQUAL(0, ds_art_peak_bytes());
}

static unsigned char *encode_png(unsigned w, unsigned h, size_t *len)
{
    uint8_t *rgba = calloc((size_t)w * h, 4);
    TEST_ASSERT_NOT_NULL(rgba);
    for (size_t i = 0; i < (size_t)w * h; i++) {
        rgba[i * 4 + 0] = (uint8_t)i;
        rgba[i * 4 + 3] = 0xff;
    }
    unsigned char *png = NULL;
    TEST_ASSERT_EQUAL(0, lodepng_encode32(&png, len, rgba, w, h));
    free(rgba);
    return png;
}

/* Limit in this test: 64×64 (CMakeLists.txt). */
static void test_png_over_limit_without_image_allocation(void)
{
    TEST_ASSERT_EQUAL_UINT32(64u * 64u, DS_ART_MAX_PNG_PIXELS);
    size_t len = 0;
    unsigned char *png = encode_png(65, 64, &len);
    ds_art_reset_peak();
    lv_image_dsc_t *art = ds_art_decode(png, len, 240);
    size_t peak = ds_art_peak_bytes();
    lv_free(png);
    ds_art_free(art);
    TEST_ASSERT_NULL(art);
    TEST_ASSERT_EQUAL(0, peak);

    png = encode_png(64, 64, &len);
    art = ds_art_decode(png, len, 240);
    lv_free(png);
    TEST_ASSERT_NOT_NULL(art);
    ds_art_free(art);
}

int main(void)
{
    UNITY_BEGIN();
    RUN_TEST(test_jpg_pixels_identical_to_full_buffer_version);
    RUN_TEST(test_peak_jpg_640);
    RUN_TEST(test_peak_jpg_1024);
    RUN_TEST(test_peak_jpg_200);
    RUN_TEST(test_peak_reset_after_free);
    RUN_TEST(test_truncated_jpg);
    RUN_TEST(test_png_over_limit_without_image_allocation);
    return UNITY_END();
}
