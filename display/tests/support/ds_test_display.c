/*
 * In-memory test display and screenshots.
 *
 * The snapshot (lv_snapshot_take, ARGB8888) is converted to RGBA and compared pixel
 * by pixel with the PNG reference. Files are read and written via stdio, and the PNG
 * is encoded in memory by lodepng from LVGL (without lv_fs).
 */
#define _POSIX_C_SOURCE 200809L

#include "ds_test_display.h"

#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>

#include "ds_platform.h"
#include "src/libs/lodepng/lodepng.h"

#define DS_TEST_BUF_SIZE ((size_t)DS_TEST_HOR_RES * DS_TEST_VER_RES * 4)

/* Display buffer; contents are irrelevant, since tests compare object snapshots. */
static _Alignas(64) uint8_t s_disp_buf[DS_TEST_BUF_SIZE];

static void flush_cb(lv_display_t *disp, const lv_area_t *area, uint8_t *px_map)
{
    (void)area;
    (void)px_map;
    lv_display_flush_ready(disp);
}

lv_display_t *ds_test_display_create(void)
{
    if (!lv_is_initialized()) {
        lv_init();
    }
    lv_tick_set_cb(ds_platform_ms);

    lv_display_t *disp = lv_display_create(DS_TEST_HOR_RES, DS_TEST_VER_RES);
    if (disp == NULL) {
        return NULL;
    }
    lv_display_set_color_format(disp, LV_COLOR_FORMAT_XRGB8888);
    lv_display_set_buffers(disp, s_disp_buf, NULL, (uint32_t)DS_TEST_BUF_SIZE,
                           LV_DISPLAY_RENDER_MODE_FULL);
    lv_display_set_flush_cb(disp, flush_cb);
    return disp;
}

void ds_test_render(void)
{
    lv_refr_now(NULL);
    lv_timer_handler();
}

static bool update_mode(void)
{
    const char *v = getenv("DS_UPDATE_SNAPSHOTS");
    return v != NULL && strcmp(v, "1") == 0;
}

static bool read_file(const char *path, unsigned char **out, size_t *size)
{
    FILE *f = fopen(path, "rb");
    if (f == NULL) {
        return false;
    }
    bool ok = false;
    unsigned char *data = NULL;
    if (fseek(f, 0, SEEK_END) == 0) {
        long len = ftell(f);
        if (len > 0 && fseek(f, 0, SEEK_SET) == 0) {
            data = malloc((size_t)len);
            if (data != NULL && fread(data, 1, (size_t)len, f) == (size_t)len) {
                *out = data;
                *size = (size_t)len;
                data = NULL;
                ok = true;
            }
        }
    }
    free(data);
    fclose(f);
    return ok;
}

static bool write_png(const char *path, const unsigned char *rgba, unsigned w, unsigned h)
{
    unsigned char *png = NULL;
    size_t png_size = 0;
    if (lodepng_encode32(&png, &png_size, rgba, w, h) != 0) {
        lv_free(png);
        return false;
    }
    bool ok = false;
    FILE *f = fopen(path, "wb");
    if (f != NULL) {
        ok = fwrite(png, 1, png_size, f) == png_size;
        ok = (fclose(f) == 0) && ok;
    }
    lv_free(png);
    return ok;
}

static bool ensure_dir(const char *path)
{
    return mkdir(path, 0755) == 0 || errno == EEXIST;
}

/* Object snapshot as RGBA without row padding (malloc, freed by the caller). */
static unsigned char *snapshot_rgba(lv_obj_t *obj, unsigned *w, unsigned *h)
{
    lv_draw_buf_t *snap = lv_snapshot_take(obj, LV_COLOR_FORMAT_ARGB8888);
    if (snap == NULL) {
        return NULL;
    }
    *w = snap->header.w;
    *h = snap->header.h;
    unsigned char *rgba = malloc((size_t)(*w) * (*h) * 4);
    if (rgba != NULL) {
        for (unsigned y = 0; y < *h; y++) {
            const uint8_t *row = snap->data + (size_t)y * snap->header.stride;
            unsigned char *dst = rgba + (size_t)y * (*w) * 4;
            for (unsigned x = 0; x < *w; x++) {
                /* ARGB8888 in memory: B, G, R, A. */
                dst[x * 4 + 0] = row[x * 4 + 2];
                dst[x * 4 + 1] = row[x * 4 + 1];
                dst[x * 4 + 2] = row[x * 4 + 0];
                dst[x * 4 + 3] = row[x * 4 + 3];
            }
        }
    }
    lv_draw_buf_destroy(snap);
    return rgba;
}

bool ds_test_snapshot_check(lv_obj_t *obj, const char *name)
{
    char expected_path[512];
    char actual_path[512];
    snprintf(expected_path, sizeof expected_path, "%s/%s.png", DS_SNAPSHOT_DIR, name);
    snprintf(actual_path, sizeof actual_path, "%s/%s.png", DS_SNAPSHOT_ACTUAL_DIR, name);

    unsigned w = 0;
    unsigned h = 0;
    unsigned char *actual = snapshot_rgba(obj, &w, &h);
    if (actual == NULL) {
        printf("snapshot %s: lv_snapshot_take failed\n", name);
        return false;
    }

    if (update_mode()) {
        bool ok = write_png(expected_path, actual, w, h);
        printf("snapshot %s: %s reference %s\n", name, ok ? "written" : "NOT written",
               expected_path);
        free(actual);
        return ok;
    }

    bool same = false;
    unsigned char *png = NULL;
    size_t png_size = 0;
    if (read_file(expected_path, &png, &png_size)) {
        /* lodepng in LVGL decodes to lv_draw_buf_t (RGBA, own stride), not to an array. */
        unsigned char *decoded = NULL;
        unsigned ew = 0;
        unsigned eh = 0;
        if (lodepng_decode32(&decoded, &ew, &eh, png, png_size) == 0 && decoded != NULL) {
            const lv_draw_buf_t *expected = (const lv_draw_buf_t *)decoded;
            same = ew == w && eh == h;
            for (unsigned y = 0; same && y < h; y++) {
                same = memcmp(expected->data + (size_t)y * expected->header.stride,
                              actual + (size_t)y * w * 4, (size_t)w * 4) == 0;
            }
        }
        lv_draw_buf_destroy((lv_draw_buf_t *)decoded);
        free(png);
    } else {
        printf("snapshot %s: missing reference %s (DS_UPDATE_SNAPSHOTS=1 will create it)\n", name,
               expected_path);
    }

    if (!same) {
        bool saved = ensure_dir(DS_SNAPSHOT_ACTUAL_DIR) && write_png(actual_path, actual, w, h);
        printf("snapshot %s: differs from the reference, result %s %s\n", name,
               saved ? "written to" : "NOT written to", actual_path);
    }
    free(actual);
    return same;
}
