/*
 * Pictures of single widgets for the settings panel's layout editor (layout editor plan, W1).
 *
 *     ds_widget_shots <jobs.json> <out dir>
 *
 * jobs.json is a list of jobs written by daemon/tools/widget_images.py:
 * {"type", "options": {name: value}, "size": [w, h], "topics": [...], "file": "<stem>.jpg"}.
 * Each job writes <out dir>/<stem>.png: exactly the pixels the display draws in the widget's
 * cell rect (ds_widget_rect) on the layout screen, with the widget alone on a one-screen layout
 * at 0,0, an active session, sample data and a fixed clock, as the widget snapshot tests
 * (tests/w_e7_support.h) draw it. No bar, no tabs.
 *
 * Data: hello.json and snapshot_active.json, then the one-widget layout, then topic_clock_ok.json
 * and every topic's own sample (topic_<topic>_ok.json; the generic widgets' views use the samples
 * of the display's tests), then the cover art fixture for every art request. Every job runs on
 * a fresh LVGL (lv_init to lv_deinit), so jobs do not affect each other.
 */
#define _POSIX_C_SOURCE 200809L

#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "cJSON.h"
#include "ds_platform.h"
#include "ds_samples.h"
#include "ds_test_display.h"
#include "model/ds_model.h"
#include "model/ds_proto.h"
#include "src/libs/lodepng/lodepng.h"
#include "ui/ds_theme.h"
#include "ui/ds_ui.h"
#include "ui/ds_widget.h"
#include "ui/ds_widgets_all.h"
#include "ui/scr_layout.h"

#define EPOCH_0941 1791272460 /* 2026-10-06 09:41 in Warsaw, as in the widget tests */
#define MAX_ART 8

static ds_model_t s_model;

/* --- Dependency fakes: actions never answer, cover art comes from the test fixture ------ */

static uint32_t s_next_action;

static struct {
    ds_ui_http_cb_t cb;
    void *user;
} s_art[MAX_ART];
static int s_n_art;

static uint32_t fake_action(const char *name, const char *params_json, ds_ui_action_cb_t cb,
                            void *user)
{
    (void)name;
    (void)params_json;
    (void)cb;
    (void)user;
    return ++s_next_action;
}

static void fake_cancel(uint32_t id)
{
    (void)id;
}

static bool fake_fetch_art(ds_ui_http_cb_t cb, void *user)
{
    if (s_n_art >= MAX_ART) {
        return false;
    }
    s_art[s_n_art].cb = cb;
    s_art[s_n_art].user = user;
    s_n_art++;
    return true;
}

static const ds_ui_deps_t s_deps = {fake_action, fake_cancel, fake_fetch_art};

/* --- Files ------------------------------------------------------------------------------- */

static unsigned char *read_file(const char *path, size_t *len)
{
    FILE *f = fopen(path, "rb");
    if (f == NULL) {
        return NULL;
    }
    unsigned char *data = NULL;
    long n = -1;
    if (fseek(f, 0, SEEK_END) == 0) {
        n = ftell(f);
    }
    if (n >= 0 && fseek(f, 0, SEEK_SET) == 0) {
        data = malloc((size_t)n + 1);
        if (data != NULL && fread(data, 1, (size_t)n, f) != (size_t)n) {
            free(data);
            data = NULL;
        }
    }
    fclose(f);
    if (data != NULL) {
        data[n] = '\0';
        *len = (size_t)n;
    }
    return data;
}

/* --- Messages ------------------------------------------------------------------------------ */

static bool apply_json(const char *json)
{
    ds_slot_mask_t changed = 0;
    ds_event_t ev;
    ds_action_result_t res;
    ds_msg_kind_t kind = ds_proto_apply(&s_model, json, strlen(json), &changed, &ev, &res);
    if (kind == DS_MSG_ACTION_RESULT) {
        free(res.result_json);
    }
    if (changed != 0) {
        ds_ui_model_changed(&s_model, changed);
    }
    if (kind == DS_MSG_EVENT) {
        ds_ui_event(&ev);
    }
    ds_model_release_retired(&s_model);
    return kind != DS_MSG_IGNORED && kind != DS_MSG_ERROR;
}

static bool apply_sample(const char *name)
{
    char *json = ds_samples_load(name);
    if (json == NULL) {
        fprintf(stderr, "ds_widget_shots: no sample %s\n", name);
        return false;
    }
    bool ok = apply_json(json);
    free(json);
    if (!ok) {
        fprintf(stderr, "ds_widget_shots: sample %s not applied\n", name);
    }
    return ok;
}

/* The sample with a topic's data: the generic widgets' views use the display tests' samples. */
static void sample_of(const char *topic, char *out, size_t size)
{
    static const struct {
        const char *topic;
        const char *sample;
    } k_views[] = {
        {"view.example.list", "topic_view_list_ok.json"},
        {"view.example.counter", "topic_view_counter_ok.json"},
    };
    for (size_t i = 0; i < sizeof(k_views) / sizeof(k_views[0]); i++) {
        if (strcmp(topic, k_views[i].topic) == 0) {
            snprintf(out, size, "%s", k_views[i].sample);
            return;
        }
    }
    snprintf(out, size, "topic_%s_ok.json", topic);
}

/* The layout topic: one screen with the job's widget at 0,0, available. */
static char *layout_message(const cJSON *job)
{
    cJSON *msg = cJSON_CreateObject();
    cJSON_AddNumberToObject(msg, "v", 1);
    cJSON_AddStringToObject(msg, "type", "topic");
    cJSON_AddStringToObject(msg, "name", "layout");
    cJSON *state = cJSON_AddObjectToObject(msg, "state");
    cJSON_AddStringToObject(state, "status", "ok");
    cJSON_AddStringToObject(state, "updated_at", "2026-10-06T09:41:00+02:00");
    cJSON_AddNullToObject(state, "error");
    cJSON *data = cJSON_AddObjectToObject(state, "data");
    cJSON_AddNumberToObject(data, "version", 1);
    cJSON *grid = cJSON_AddObjectToObject(data, "grid");
    cJSON_AddNumberToObject(grid, "cols", 6);
    cJSON_AddNumberToObject(grid, "rows", 4);
    cJSON_AddArrayToObject(data, "bar");
    cJSON_AddNullToObject(data, "macros_screen");
    cJSON *screens = cJSON_AddArrayToObject(data, "screens");
    cJSON *screen = cJSON_CreateObject();
    cJSON_AddItemToArray(screens, screen);
    cJSON_AddStringToObject(screen, "name", "A");
    cJSON_AddStringToObject(screen, "icon", "home");
    cJSON_AddStringToObject(screen, "color", "green");
    cJSON *widgets = cJSON_AddArrayToObject(screen, "widgets");
    cJSON *w = cJSON_CreateObject();
    cJSON_AddItemToArray(widgets, w);
    cJSON_AddStringToObject(w, "type", cJSON_GetObjectItem(job, "type")->valuestring);
    const int at[2] = {0, 0};
    cJSON_AddItemToObject(w, "at", cJSON_CreateIntArray(at, 2));
    cJSON_AddItemToObject(w, "size", cJSON_Duplicate(cJSON_GetObjectItem(job, "size"), true));
    cJSON_AddItemToObject(w, "options",
                          cJSON_Duplicate(cJSON_GetObjectItem(job, "options"), true));
    cJSON_AddItemToObject(w, "topics", cJSON_Duplicate(cJSON_GetObjectItem(job, "topics"), true));
    cJSON_AddBoolToObject(w, "available", true);
    cJSON_AddNullToObject(w, "reason");
    cJSON_AddItemToObject(data, "topics",
                          cJSON_Duplicate(cJSON_GetObjectItem(job, "topics"), true));
    char *text = cJSON_PrintUnformatted(msg);
    cJSON_Delete(msg);
    return text;
}

/* --- Validation of a job ------------------------------------------------------------------- */

static bool is_string_array(const cJSON *a)
{
    if (!cJSON_IsArray(a)) {
        return false;
    }
    const cJSON *e = NULL;
    cJSON_ArrayForEach(e, a)
    {
        if (!cJSON_IsString(e)) {
            return false;
        }
    }
    return true;
}

static bool job_valid(const cJSON *job, int *w, int *h)
{
    const cJSON *type = cJSON_GetObjectItem(job, "type");
    const cJSON *options = cJSON_GetObjectItem(job, "options");
    const cJSON *size = cJSON_GetObjectItem(job, "size");
    const cJSON *topics = cJSON_GetObjectItem(job, "topics");
    const cJSON *file = cJSON_GetObjectItem(job, "file");
    if (!cJSON_IsString(type) || !cJSON_IsObject(options) || !cJSON_IsArray(size) ||
        cJSON_GetArraySize(size) != 2 || !is_string_array(topics) || !cJSON_IsString(file)) {
        return false;
    }
    const cJSON *sw = cJSON_GetArrayItem(size, 0);
    const cJSON *sh = cJSON_GetArrayItem(size, 1);
    if (!cJSON_IsNumber(sw) || !cJSON_IsNumber(sh)) {
        return false;
    }
    *w = sw->valueint;
    *h = sh->valueint;
    const char *name = file->valuestring;
    size_t len = strlen(name);
    return *w >= 1 && *w <= 6 && *h >= 1 && *h <= 4 && len > 4 &&
           strcmp(name + len - 4, ".jpg") == 0 && strchr(name, '/') == NULL && name[0] != '.';
}

/* --- One picture --------------------------------------------------------------------------- */

static void at_ms(uint32_t ms)
{
    ds_platform_host_set_ms(ms);
    ds_test_render();
}

static bool deliver_art(void)
{
    if (s_n_art == 0) {
        return true;
    }
    char path[1024];
    snprintf(path, sizeof(path), "%s/art_baseline.jpg", DS_FIXTURE_DIR);
    size_t len = 0;
    unsigned char *jpg = read_file(path, &len);
    if (jpg == NULL) {
        fprintf(stderr, "ds_widget_shots: no cover art fixture %s\n", path);
        return false;
    }
    /* A callback may ask for art again (a new request); deliver only the ones made so far. */
    int n = s_n_art;
    for (int i = 0; i < n; i++) {
        ds_ui_http_cb_t cb = s_art[i].cb;
        s_art[i].cb = NULL;
        if (cb != NULL) {
            cb(s_art[i].user, 200, jpg, len, "image/jpeg");
        }
    }
    free(jpg);
    return true;
}

/* The area a of the active screen as a PNG file. */
static bool write_area_png(const lv_area_t *a, const char *path)
{
    lv_draw_buf_t *snap = lv_snapshot_take(lv_screen_active(), LV_COLOR_FORMAT_ARGB8888);
    if (snap == NULL) {
        return false;
    }
    unsigned w = (unsigned)lv_area_get_width(a);
    unsigned h = (unsigned)lv_area_get_height(a);
    bool ok = a->x1 >= 0 && a->y1 >= 0 && (uint32_t)a->x2 < snap->header.w &&
              (uint32_t)a->y2 < snap->header.h;
    unsigned char *rgba = ok ? malloc((size_t)w * h * 4) : NULL;
    if (rgba != NULL) {
        for (unsigned y = 0; y < h; y++) {
            const uint8_t *row =
                snap->data + (size_t)(a->y1 + (int32_t)y) * snap->header.stride + (size_t)a->x1 * 4;
            unsigned char *dst = rgba + (size_t)y * w * 4;
            for (unsigned x = 0; x < w; x++) {
                /* ARGB8888 in memory: B, G, R, A; the screen is opaque. */
                dst[x * 4 + 0] = row[x * 4 + 2];
                dst[x * 4 + 1] = row[x * 4 + 1];
                dst[x * 4 + 2] = row[x * 4 + 0];
                dst[x * 4 + 3] = 0xFF;
            }
        }
        unsigned char *png = NULL;
        size_t png_size = 0;
        ok = lodepng_encode32(&png, &png_size, rgba, w, h) == 0;
        if (ok) {
            FILE *f = fopen(path, "wb");
            ok = f != NULL && fwrite(png, 1, png_size, f) == png_size;
            if (f != NULL) {
                ok = (fclose(f) == 0) && ok;
            }
        }
        lv_free(png);
        free(rgba);
    } else {
        ok = false;
    }
    lv_draw_buf_destroy(snap);
    return ok;
}

static bool shoot(const cJSON *job, const char *out_dir)
{
    int w = 0;
    int h = 0;
    if (!job_valid(job, &w, &h)) {
        fprintf(stderr, "ds_widget_shots: malformed job\n");
        return false;
    }
    const char *type = cJSON_GetObjectItem(job, "type")->valuestring;
    const char *file = cJSON_GetObjectItem(job, "file")->valuestring;

    memset(s_art, 0, sizeof(s_art));
    s_n_art = 0;
    s_next_action = 0;
    ds_platform_host_set_ms(0);
    ds_platform_host_set_epoch(EPOCH_0941);
    ds_model_init(&s_model);
    lv_display_t *disp = ds_test_display_create();
    if (disp == NULL) {
        ds_model_deinit(&s_model);
        return false;
    }
    ds_theme_init(disp);
    ds_widget_registry_clear();
    ds_widget_register_all();
    ds_ui_init(disp, &s_deps);

    bool ok = true;
    const ds_widget_type_t *t = ds_widget_find(type);
    if (t == NULL || w < t->min_w || h < t->min_h) {
        fprintf(stderr, "ds_widget_shots: %s: type not registered or below its minimum\n", file);
        ok = false;
    }
    ds_ui_connection(true);
    ok = ok && apply_sample("hello.json") && apply_sample("snapshot_active.json");
    if (ok) {
        char *layout = layout_message(job);
        ok = layout != NULL && apply_json(layout);
        free(layout);
    }
    ok = ok && apply_sample("topic_clock_ok.json");
    const cJSON *topic = NULL;
    cJSON_ArrayForEach(topic, cJSON_GetObjectItem(job, "topics"))
    {
        char sample[256];
        sample_of(topic->valuestring, sample, sizeof(sample));
        ok = ok && apply_sample(sample);
    }
    if (ok) {
        ds_ui_show_screen(0, false);
        ds_test_render();
        ok = deliver_art();
    }
    if (ok) {
        at_ms(1000);
        lv_obj_update_layout(lv_screen_active());
        lv_obj_t *box = ds_scr_layout_box(0, 0);
        const uint8_t at[2] = {0, 0};
        const uint8_t size[2] = {(uint8_t)w, (uint8_t)h};
        lv_area_t rect = ds_widget_rect(6, 4, at, size);
        lv_area_t a;
        ok = box != NULL;
        if (ok) {
            lv_obj_get_coords(box, &a);
            /* The box is the cell rect on the tile, whatever the tile's place on the screen. */
            ok = lv_area_get_width(&a) == lv_area_get_width(&rect) &&
                 lv_area_get_height(&a) == lv_area_get_height(&rect);
        }
        if (!ok) {
            fprintf(stderr, "ds_widget_shots: %s: no widget box of the cell rect\n", file);
        } else {
            char path[1024];
            int n = snprintf(path, sizeof(path), "%s/%.*s.png", out_dir,
                             (int)(strlen(file) - 4), file);
            ok = n > 0 && (size_t)n < sizeof(path) && write_area_png(&a, path);
            if (!ok) {
                fprintf(stderr, "ds_widget_shots: %s: not written\n", file);
            }
        }
    }

    /* Rounding mask cache: a full refresh before lv_deinit (as in the snapshot tests). */
    lv_obj_invalidate(lv_screen_active());
    lv_refr_now(NULL);
    lv_deinit();
    ds_model_deinit(&s_model);
    return ok;
}

int main(int argc, char **argv)
{
    if (argc != 3) {
        fprintf(stderr, "usage: ds_widget_shots <jobs.json> <out dir>\n");
        return 2;
    }
    size_t len = 0;
    char *text = (char *)read_file(argv[1], &len);
    if (text == NULL) {
        fprintf(stderr, "ds_widget_shots: cannot read %s\n", argv[1]);
        return 2;
    }
    cJSON *jobs = cJSON_ParseWithLength(text, len);
    free(text);
    if (!cJSON_IsArray(jobs)) {
        fprintf(stderr, "ds_widget_shots: %s is not a list of jobs\n", argv[1]);
        cJSON_Delete(jobs);
        return 2;
    }
    int done = 0;
    bool ok = true;
    const cJSON *job = NULL;
    cJSON_ArrayForEach(job, jobs)
    {
        if (!shoot(job, argv[2])) {
            ok = false;
            break;
        }
        done++;
    }
    cJSON_Delete(jobs);
    printf("ds_widget_shots: %d pictures\n", done);
    return ok ? 0 : 1;
}
