/* Computer screen (system topic): layout, charts, in-place update, states. */
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "assets/ds_icons.h"
#include "cJSON.h"
#include "ds_platform.h"
#include "ds_samples.h"
#include "ds_test_display.h"
#include "model/ds_model.h"
#include "model/ds_proto.h"
#include "ui/ds_carousel.h"
#include "ui/ds_system_view.h"
#include "ui/ds_theme.h"
#include "ui/ds_ui.h"
#include "ui/scr_system.h"
#include "ds_test_model.h"
#include "unity.h"

#define EPOCH_0941 1791272460 /* 2026-10-06 09:41 in Warsaw */

/* The model is about 270 KB: static only. */
static ds_model_t s_model;

/* --- Helpers ----------------------------------------------------------------- */

static void at_ms(uint32_t ms)
{
    ds_platform_host_set_ms(ms);
    ds_test_render();
}

static void apply_json(const char *json)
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
    ds_test_render();
}

static void apply_sample(const char *name)
{
    char *json = ds_samples_load(name);
    TEST_ASSERT_NOT_NULL_MESSAGE(json, name);
    apply_json(json);
    free(json);
}

static void start_active(void)
{
    ds_ui_connection(true);
    apply_sample("hello.json");
    apply_sample("snapshot_active.json");
}

static void show_system(void)
{
    ds_ui_show_screen(DS_SCR_SYSTEM, false);
    at_ms(1000);
}

static lv_obj_t *tile(void)
{
    return ds_carousel_tile(DS_SCR_SYSTEM);
}

/* The system topic from the D2 sample (topic_system_ok.json) to be modified via cJSON. */
static cJSON *system_doc(void)
{
    char *json = ds_samples_load("topic_system_ok.json");
    TEST_ASSERT_NOT_NULL(json);
    cJSON *root = cJSON_Parse(json);
    free(json);
    TEST_ASSERT_NOT_NULL(root);
    return root;
}

static cJSON *doc_state(cJSON *root)
{
    cJSON *state = cJSON_GetObjectItem(root, "state");
    TEST_ASSERT_NOT_NULL(state);
    return state;
}

static cJSON *doc_data(cJSON *root)
{
    cJSON *data = cJSON_GetObjectItem(doc_state(root), "data");
    TEST_ASSERT_TRUE(cJSON_IsObject(data));
    return data;
}

static cJSON *doc_obj(cJSON *root, const char *name)
{
    cJSON *o = cJSON_GetObjectItem(doc_data(root), name);
    TEST_ASSERT_NOT_NULL_MESSAGE(o, name);
    return o;
}

static void doc_set(cJSON *obj, const char *key, cJSON *value)
{
    TEST_ASSERT_TRUE(cJSON_ReplaceItemInObject(obj, key, value));
}

static void doc_set_data(cJSON *root, const char *key, cJSON *value)
{
    doc_set(doc_data(root), key, value);
}

/* Array of numbers (cJSON) of n values; DS_SYSTEM_NONE gives null. */
static cJSON *int_array(const int32_t *v, int n)
{
    cJSON *a = cJSON_CreateArray();
    for (int i = 0; i < n; i++) {
        cJSON_AddItemToArray(a, v[i] == DS_SYSTEM_NONE ? cJSON_CreateNull()
                                                       : cJSON_CreateNumber(v[i]));
    }
    return a;
}

static void apply_doc(cJSON *root)
{
    char *json = cJSON_PrintUnformatted(root);
    TEST_ASSERT_NOT_NULL(json);
    apply_json(json);
    cJSON_free(json);
}

static void apply_doc_free(cJSON *root)
{
    apply_doc(root);
    cJSON_Delete(root);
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

/* Number of visible labels under root with text equal to text. */
static int count_visible(lv_obj_t *root, const char *text)
{
    int n = 0;
    if (lv_obj_check_type(root, &lv_label_class) && tree_visible(root) &&
        strcmp(lv_label_get_text(root), text) == 0) {
        n++;
    }
    uint32_t cnt = lv_obj_get_child_count(root);
    for (uint32_t i = 0; i < cnt; i++) {
        n += count_visible(lv_obj_get_child(root, (int32_t)i), text);
    }
    return n;
}

/* Number of labels under root with text equal to text (hidden ones too). */
static int count_all(lv_obj_t *root, const char *text)
{
    int n = 0;
    if (lv_obj_check_type(root, &lv_label_class) && strcmp(lv_label_get_text(root), text) == 0) {
        n++;
    }
    uint32_t cnt = lv_obj_get_child_count(root);
    for (uint32_t i = 0; i < cnt; i++) {
        n += count_all(lv_obj_get_child(root, (int32_t)i), text);
    }
    return n;
}

/* First label under root whose text starts with prefix (NULL if none; the ellipsis of
 * LV_LABEL_LONG_MODE_DOTS replaces the end of the label text). */
static lv_obj_t *find_label(lv_obj_t *root, const char *prefix)
{
    if (lv_obj_check_type(root, &lv_label_class) &&
        strncmp(lv_label_get_text(root), prefix, strlen(prefix)) == 0) {
        return root;
    }
    uint32_t cnt = lv_obj_get_child_count(root);
    for (uint32_t i = 0; i < cnt; i++) {
        lv_obj_t *f = find_label(lv_obj_get_child(root, (int32_t)i), prefix);
        if (f != NULL) {
            return f;
        }
    }
    return NULL;
}

/* First object of class cls under root (NULL if none). */
static lv_obj_t *find_class(lv_obj_t *root, const lv_obj_class_t *cls)
{
    if (lv_obj_check_type(root, cls)) {
        return root;
    }
    uint32_t cnt = lv_obj_get_child_count(root);
    for (uint32_t i = 0; i < cnt; i++) {
        lv_obj_t *f = find_class(lv_obj_get_child(root, (int32_t)i), cls);
        if (f != NULL) {
            return f;
        }
    }
    return NULL;
}

/* Number of objects in the tree (including root). */
static int count_objects(lv_obj_t *root)
{
    int n = 1;
    uint32_t cnt = lv_obj_get_child_count(root);
    for (uint32_t i = 0; i < cnt; i++) {
        n += count_objects(lv_obj_get_child(root, (int32_t)i));
    }
    return n;
}

static int count_series(lv_obj_t *chart)
{
    int n = 0;
    for (lv_chart_series_t *s = lv_chart_get_series_next(chart, NULL); s != NULL;
         s = lv_chart_get_series_next(chart, s)) {
        n++;
    }
    return n;
}

/* Points of the first chart series equal to ds_system_points(series, lo, hi). */
static void assert_series(ds_scr_system_chart_t which, const ds_series_t *series, int32_t lo,
                          int32_t hi)
{
    lv_obj_t *chart = ds_scr_system_chart(which);
    TEST_ASSERT_NOT_NULL(chart);
    TEST_ASSERT_EQUAL_UINT32(DS_SYSTEM_POINTS, lv_chart_get_point_count(chart));
    lv_chart_series_t *ser = lv_chart_get_series_next(chart, NULL);
    TEST_ASSERT_NOT_NULL(ser);
    int32_t want[DS_SYSTEM_POINTS];
    ds_system_points(series, lo, hi, want);
    TEST_ASSERT_EQUAL_INT32_ARRAY(want, lv_chart_get_series_y_array(chart, ser), DS_SYSTEM_POINTS);
}

static void assert_no_charts(void)
{
    for (int c = DS_SCR_SYSTEM_CPU; c <= DS_SCR_SYSTEM_NET; c++) {
        TEST_ASSERT_NULL(ds_scr_system_chart((ds_scr_system_chart_t)c));
        TEST_ASSERT_NULL(ds_scr_system_chart_image((ds_scr_system_chart_t)c));
    }
}

static void assert_all_charts(void)
{
    for (int c = DS_SCR_SYSTEM_CPU; c <= DS_SCR_SYSTEM_NET; c++) {
        TEST_ASSERT_NOT_NULL(ds_scr_system_chart((ds_scr_system_chart_t)c));
        TEST_ASSERT_NOT_NULL(ds_scr_system_chart_image((ds_scr_system_chart_t)c));
    }
}

/* Pixels of a chart's image (its draw buffer). */
static const lv_draw_buf_t *image_buf(ds_scr_system_chart_t which)
{
    lv_obj_t *img = ds_scr_system_chart_image(which);
    TEST_ASSERT_NOT_NULL(img);
    const lv_draw_buf_t *buf = (const lv_draw_buf_t *)lv_image_get_src(img);
    TEST_ASSERT_NOT_NULL(buf);
    return buf;
}

/* FNV-1a of an image's pixel rows (without stride padding). */
static uint32_t image_hash(ds_scr_system_chart_t which)
{
    const lv_draw_buf_t *buf = image_buf(which);
    uint32_t row = buf->header.w * lv_color_format_get_size(buf->header.cf);
    uint32_t h = 2166136261u;
    for (uint32_t y = 0; y < buf->header.h; y++) {
        const uint8_t *p = buf->data + (size_t)y * buf->header.stride;
        for (uint32_t i = 0; i < row; i++) {
            h = (h ^ p[i]) * 16777619u;
        }
    }
    return h;
}

/* The image shows, pixel for pixel, what the (hidden) chart draws for its current points. */
static bool image_matches_chart(ds_scr_system_chart_t which)
{
    const lv_draw_buf_t *buf = image_buf(which);
    lv_draw_buf_t *now = lv_snapshot_take(ds_scr_system_chart(which), buf->header.cf);
    TEST_ASSERT_NOT_NULL(now);
    bool same = now->header.w == buf->header.w && now->header.h == buf->header.h;
    uint32_t row = buf->header.w * lv_color_format_get_size(buf->header.cf);
    for (uint32_t y = 0; same && y < buf->header.h; y++) {
        same = memcmp(now->data + (size_t)y * now->header.stride,
                      buf->data + (size_t)y * buf->header.stride, row) == 0;
    }
    lv_draw_buf_destroy(now);
    return same;
}

static void assert_images_current(void)
{
    for (int c = DS_SCR_SYSTEM_CPU; c <= DS_SCR_SYSTEM_NET; c++) {
        TEST_ASSERT_TRUE_MESSAGE(image_matches_chart((ds_scr_system_chart_t)c), "image");
    }
}

void setUp(void)
{
    ds_platform_host_set_ms(0);
    ds_platform_host_set_epoch(EPOCH_0941);
    ds_model_deinit(&s_model);
    ds_tm_model_init_all(&s_model);
    lv_display_t *disp = ds_test_display_create();
    TEST_ASSERT_NOT_NULL(disp);
    ds_theme_init(disp);
    ds_ui_register_screen(DS_SCR_SYSTEM, ds_scr_system_ops());
    ds_ui_init(disp, NULL);
}

void tearDown(void)
{
    /* Rounding mask cache: a full refresh before lv_deinit. */
    lv_obj_invalidate(lv_screen_active());
    lv_refr_now(NULL);
    lv_deinit();
}

/* --- Snapshots --------------------------------------------------------------- */

static void test_snapshot_system(void)
{
    start_active();
    show_system();
    TEST_ASSERT_TRUE(ds_test_snapshot_check(lv_screen_active(), "scr_system"));
}

/* First reading: CPU and network without values, histories with one point, top_cpu empty. */
static void test_snapshot_system_start(void)
{
    start_active();
    cJSON *doc = system_doc();
    cJSON *cpu = doc_obj(doc, "cpu");
    doc_set(cpu, "pct", cJSON_CreateNull());
    static const int32_t none1[1] = {DS_SYSTEM_NONE};
    doc_set(cpu, "history", int_array(none1, 1));
    static const int32_t mem1[1] = {47};
    doc_set(doc_obj(doc, "memory"), "history", int_array(mem1, 1));
    static const int32_t temp1[1] = {55};
    doc_set(doc_obj(doc, "temperature"), "history", int_array(temp1, 1));
    cJSON *net = doc_obj(doc, "network");
    doc_set(net, "down_bytes_per_s", cJSON_CreateNull());
    doc_set(net, "up_bytes_per_s", cJSON_CreateNull());
    doc_set(net, "down_history", int_array(none1, 1));
    doc_set(net, "up_history", int_array(none1, 1));
    doc_set(doc_obj(doc, "processes"), "top_cpu", cJSON_CreateArray());
    apply_doc_free(doc);
    show_system();
    /* CPU, download, upload and the first row of the empty CPU list. */
    TEST_ASSERT_EQUAL(4, count_visible(tile(), "—"));
    TEST_ASSERT_EQUAL(1, count_visible(tile(), "47%"));
    TEST_ASSERT_EQUAL(1, count_visible(tile(), "55 °C"));
    TEST_ASSERT_EQUAL(1, count_visible(tile(), "3,2 GB"));
    TEST_ASSERT_TRUE(ds_test_snapshot_check(lv_screen_active(), "scr_system_start"));
}

static void test_snapshot_system_no_sensor(void)
{
    start_active();
    cJSON *doc = system_doc();
    doc_set_data(doc, "temperature", cJSON_CreateNull());
    doc_set_data(doc, "disk", cJSON_CreateNull());
    doc_set(doc_obj(doc, "processes"), "top_cpu", cJSON_CreateArray());
    doc_set(doc_obj(doc, "memory"), "swap_total_bytes", cJSON_CreateNumber(0));
    apply_doc_free(doc);
    show_system();
    TEST_ASSERT_TRUE(ds_test_snapshot_check(lv_screen_active(), "scr_system_no_sensor"));
}

/* --- D2 sample --------------------------------------------------------------- */

static void test_texts_from_sample(void)
{
    start_active();
    show_system();
    static const char *const texts[] = {
        "Procesor", "Pamięć",       "Temperatura", "Sieć",     "Dysk",    "Procesy",
        "CPU",      "RAM",          "23%",         "47%",      "15,0 / 32,0 GB",
        "swap 0,3 / 8,0 GB",        "55 °C",       "34 kB/s",  "12 kB/s", "skala 5,0 MB/s",
        "61%",      "125 / 215 GB", "gnome-shell", "9%",       "4%",      "3%",
        "java",     "3,2 GB",       "2,1 GB",      "1,4 GB",
    };
    for (size_t i = 0; i < sizeof(texts) / sizeof(texts[0]); i++) {
        TEST_ASSERT_EQUAL_MESSAGE(1, count_visible(tile(), texts[i]), texts[i]);
    }
    /* chrome and code are on both lists. */
    TEST_ASSERT_EQUAL(2, count_visible(tile(), "chrome"));
    TEST_ASSERT_EQUAL(2, count_visible(tile(), "code"));
    /* No gaps in the full sample; the staleness marker is hidden when ok. */
    TEST_ASSERT_EQUAL(0, count_visible(tile(), "—"));
    TEST_ASSERT_EQUAL(0, count_visible(tile(), "Brak czujnika temperatury"));
    TEST_ASSERT_EQUAL(0, count_visible(tile(), DS_ICON_HISTORY));
    TEST_ASSERT_EQUAL(1, count_all(tile(), DS_ICON_HISTORY));
    /* Disk bar with a percentage. */
    lv_obj_t *bar = find_class(tile(), &lv_bar_class);
    TEST_ASSERT_NOT_NULL(bar);
    TEST_ASSERT_EQUAL_INT32(61, lv_bar_get_value(bar));
}

/* --- Charts ------------------------------------------------------------------ */

static void test_charts_from_sample(void)
{
    start_active();
    show_system();
    assert_all_charts();
    for (int c = DS_SCR_SYSTEM_CPU; c <= DS_SCR_SYSTEM_NET; c++) {
        lv_obj_t *chart = ds_scr_system_chart((ds_scr_system_chart_t)c);
        TEST_ASSERT_TRUE(lv_obj_check_type(chart, &lv_chart_class));
        TEST_ASSERT_TRUE(lv_obj_is_send_draw_task_events(chart));
        TEST_ASSERT_EQUAL(LV_CHART_TYPE_LINE, lv_chart_get_type(chart));
        TEST_ASSERT_EQUAL_INT32(220, lv_obj_get_width(chart));
        TEST_ASSERT_EQUAL_INT32(64, lv_obj_get_height(chart));
        /* The chart only draws into the image, which the screen shows in its place:
         * a swipe copies pixels instead of drawing the lines and fills each frame. */
        TEST_ASSERT_TRUE(lv_obj_is_hidden(chart));
        lv_obj_t *img = ds_scr_system_chart_image((ds_scr_system_chart_t)c);
        TEST_ASSERT_TRUE(lv_obj_check_type(img, &lv_image_class));
        TEST_ASSERT_FALSE(lv_obj_is_hidden(img));
        TEST_ASSERT_EQUAL_PTR(lv_obj_get_parent(chart), lv_obj_get_parent(img));
        TEST_ASSERT_EQUAL_INT32(lv_obj_get_x(chart), lv_obj_get_x(img));
        TEST_ASSERT_EQUAL_INT32(lv_obj_get_y(chart), lv_obj_get_y(img));
        TEST_ASSERT_EQUAL_INT32(220, lv_obj_get_width(img));
        TEST_ASSERT_EQUAL_INT32(64, lv_obj_get_height(img));
    }
    assert_images_current();
    const ds_system_t *s = &(*DS_TM_SYSTEM(&s_model));
    assert_series(DS_SCR_SYSTEM_CPU, &s->cpu_history, 0, 100);
    assert_series(DS_SCR_SYSTEM_RAM, &s->mem_history, 0, 100);
    assert_series(DS_SCR_SYSTEM_TEMP, &s->temp_history, 20, 100);
    TEST_ASSERT_EQUAL(1, count_series(ds_scr_system_chart(DS_SCR_SYSTEM_CPU)));
    TEST_ASSERT_EQUAL(2, count_series(ds_scr_system_chart(DS_SCR_SYSTEM_NET)));
}

/* --- In-place update ------------------------------------------------------------ */

/* Topic with CPU pct, CPU history (n points from start), download and the top_cpu list (n_top). */
static void apply_variant(const char *status, int32_t cpu_pct, int32_t cpu_start, int n,
                          int32_t down, int n_top)
{
    cJSON *doc = system_doc();
    doc_set(doc_state(doc), "status", cJSON_CreateString(status));
    cJSON *cpu = doc_obj(doc, "cpu");
    doc_set(cpu, "pct", cJSON_CreateNumber(cpu_pct));
    int32_t hist[DS_SYSTEM_POINTS];
    for (int i = 0; i < n; i++) {
        hist[i] = (cpu_start + i * 7) % 101;
    }
    doc_set(cpu, "history", int_array(hist, n));
    doc_set(doc_obj(doc, "memory"), "pct", cJSON_CreateNumber(cpu_pct / 2));
    cJSON *net = doc_obj(doc, "network");
    doc_set(net, "down_bytes_per_s", cJSON_CreateNumber(down));
    doc_set(net, "down_history", int_array(&down, 1));
    cJSON *top = cJSON_GetObjectItem(doc_obj(doc, "processes"), "top_cpu");
    while (cJSON_GetArraySize(top) > n_top) {
        cJSON_DeleteItemFromArray(top, cJSON_GetArraySize(top) - 1);
    }
    apply_doc_free(doc);
}

static void assert_cpu_texts(int32_t cpu_pct)
{
    char buf[16];
    snprintf(buf, sizeof(buf), "%d%%", (int)cpu_pct);
    TEST_ASSERT_EQUAL_MESSAGE(1, count_visible(tile(), buf), buf);
    assert_series(DS_SCR_SYSTEM_CPU, &DS_TM_SYSTEM(&s_model)->cpu_history, 0, 100);
    assert_series(DS_SCR_SYSTEM_RAM, &DS_TM_SYSTEM(&s_model)->mem_history, 0, 100);
    assert_images_current();
}

static void test_updates_in_place(void)
{
    start_active();
    show_system();
    lv_obj_t *charts[4];
    lv_obj_t *images[4];
    const lv_draw_buf_t *bufs[4];
    for (int c = 0; c < 4; c++) {
        charts[c] = ds_scr_system_chart((ds_scr_system_chart_t)c);
        TEST_ASSERT_NOT_NULL(charts[c]);
        images[c] = ds_scr_system_chart_image((ds_scr_system_chart_t)c);
        bufs[c] = image_buf((ds_scr_system_chart_t)c);
    }
    uint32_t cpu_hash = image_hash(DS_SCR_SYSTEM_CPU);
    int objects = count_objects(tile());

    /* 1: short history, more traffic (different network scale), one CPU process. */
    apply_variant("ok", 64, 3, 12, 30 * 1024 * 1024, 1);
    assert_cpu_texts(64);
    TEST_ASSERT_EQUAL(1, count_visible(tile(), "30 MB/s"));
    TEST_ASSERT_EQUAL(1, count_visible(tile(), "skala 50 MB/s"));
    TEST_ASSERT_EQUAL(0, count_visible(tile(), "gnome-shell"));
    TEST_ASSERT_EQUAL(0, count_visible(tile(), DS_ICON_HISTORY));

    /* 2: full history, no CPU processes. */
    apply_variant("ok", 91, 40, 60, 2048, 0);
    assert_cpu_texts(91);
    TEST_ASSERT_EQUAL(1, count_visible(tile(), "2,0 kB/s"));
    TEST_ASSERT_EQUAL(1, count_visible(tile(), "skala 1,0 MB/s"));
    TEST_ASSERT_EQUAL(1, count_visible(tile(), "—"));
    TEST_ASSERT_EQUAL(0, count_visible(tile(), "9%"));

    /* 3: three processes again. */
    apply_variant("ok", 5, 70, 30, 1000, 3);
    assert_cpu_texts(5);
    TEST_ASSERT_EQUAL(1, count_visible(tile(), "gnome-shell"));
    TEST_ASSERT_EQUAL(0, count_visible(tile(), "—"));

    /* 4: stale: marker visible, data still shown. */
    apply_variant("stale", 77, 10, 60, 1000, 2);
    assert_cpu_texts(77);
    TEST_ASSERT_EQUAL(1, count_visible(tile(), DS_ICON_HISTORY));

    /* The same objects and image buffers, drawn anew (no allocation every 2 s). */
    for (int c = 0; c < 4; c++) {
        TEST_ASSERT_EQUAL_PTR(charts[c], ds_scr_system_chart((ds_scr_system_chart_t)c));
        TEST_ASSERT_EQUAL_PTR(images[c], ds_scr_system_chart_image((ds_scr_system_chart_t)c));
        TEST_ASSERT_EQUAL_PTR(bufs[c], image_buf((ds_scr_system_chart_t)c));
    }
    TEST_ASSERT_NOT_EQUAL_UINT32(cpu_hash, image_hash(DS_SCR_SYSTEM_CPU));
    TEST_ASSERT_EQUAL(objects, count_objects(tile()));

    /* Returning to ok hides the marker. */
    apply_variant("ok", 12, 10, 60, 1000, 3);
    TEST_ASSERT_EQUAL(0, count_visible(tile(), DS_ICON_HISTORY));
    TEST_ASSERT_EQUAL(objects, count_objects(tile()));
}

/* --- Short history --------------------------------------------------------------- */

static void test_short_history(void)
{
    start_active();
    cJSON *doc = system_doc();
    static const int32_t cpu3[3] = {10, 20, 30};
    doc_set(doc_obj(doc, "cpu"), "history", int_array(cpu3, 3));
    static const int32_t temp2[2] = {10, 50};
    doc_set(doc_obj(doc, "temperature"), "history", int_array(temp2, 2));
    apply_doc_free(doc);
    show_system();

    lv_obj_t *chart = ds_scr_system_chart(DS_SCR_SYSTEM_CPU);
    TEST_ASSERT_NOT_NULL(chart);
    int32_t *y = lv_chart_get_series_y_array(chart, lv_chart_get_series_next(chart, NULL));
    for (int i = 0; i < 57; i++) {
        TEST_ASSERT_EQUAL_INT32(LV_CHART_POINT_NONE, y[i]);
    }
    TEST_ASSERT_EQUAL_INT32(10, y[57]);
    TEST_ASSERT_EQUAL_INT32(20, y[58]);
    TEST_ASSERT_EQUAL_INT32(30, y[59]);

    lv_obj_t *temp = ds_scr_system_chart(DS_SCR_SYSTEM_TEMP);
    int32_t *t = lv_chart_get_series_y_array(temp, lv_chart_get_series_next(temp, NULL));
    TEST_ASSERT_EQUAL_INT32(LV_CHART_POINT_NONE, t[57]);
    TEST_ASSERT_EQUAL_INT32(20, t[58]);
    TEST_ASSERT_EQUAL_INT32(50, t[59]);
}

/* --- No sensor --------------------------------------------------------------------- */

static void test_no_sensor_and_back(void)
{
    start_active();
    show_system();
    lv_obj_t *chart = ds_scr_system_chart(DS_SCR_SYSTEM_TEMP);
    TEST_ASSERT_NOT_NULL(chart);
    lv_obj_t *img = ds_scr_system_chart_image(DS_SCR_SYSTEM_TEMP);
    TEST_ASSERT_NOT_NULL(img);

    cJSON *doc = system_doc();
    doc_set_data(doc, "temperature", cJSON_CreateNull());
    apply_doc_free(doc);
    TEST_ASSERT_EQUAL_PTR(chart, ds_scr_system_chart(DS_SCR_SYSTEM_TEMP));
    TEST_ASSERT_EQUAL_PTR(img, ds_scr_system_chart_image(DS_SCR_SYSTEM_TEMP));
    TEST_ASSERT_TRUE(lv_obj_is_hidden(img));
    TEST_ASSERT_EQUAL(1, count_visible(tile(), "Brak czujnika temperatury"));
    TEST_ASSERT_EQUAL(1, count_visible(tile(), "—"));
    TEST_ASSERT_EQUAL(0, count_visible(tile(), "55 °C"));

    apply_sample("topic_system_ok.json");
    TEST_ASSERT_EQUAL_PTR(chart, ds_scr_system_chart(DS_SCR_SYSTEM_TEMP));
    TEST_ASSERT_EQUAL_PTR(img, ds_scr_system_chart_image(DS_SCR_SYSTEM_TEMP));
    TEST_ASSERT_FALSE(lv_obj_is_hidden(img));
    TEST_ASSERT_TRUE(image_matches_chart(DS_SCR_SYSTEM_TEMP));
    TEST_ASSERT_EQUAL(0, count_visible(tile(), "Brak czujnika temperatury"));
    TEST_ASSERT_EQUAL(1, count_visible(tile(), "55 °C"));
}

/* --- Images while the screen is out of view ------------------------------------------ */

/* The images are drawn only when the screen can be seen: data arriving on another screen
 * (every 2 s) costs nothing there and is drawn as soon as the screen scrolls into view. */
static void test_images_drawn_when_screen_scrolls_in(void)
{
    start_active(); /* the data arrives while the Start screen is shown */
    ds_test_render();
    assert_all_charts();
    TEST_ASSERT_FALSE(image_matches_chart(DS_SCR_SYSTEM_CPU));

    show_system();
    assert_images_current();

    ds_ui_show_screen(DS_SCR_MUSIC, false);
    at_ms(2000);
    uint32_t shown = image_hash(DS_SCR_SYSTEM_CPU);
    apply_variant("ok", 64, 3, 12, 2048, 1);
    assert_series(DS_SCR_SYSTEM_CPU, &DS_TM_SYSTEM(&s_model)->cpu_history, 0, 100);
    TEST_ASSERT_EQUAL_UINT32(shown, image_hash(DS_SCR_SYSTEM_CPU));

    /* A finger halfway between Music and Computer: drawn before any of it shows. */
    lv_obj_t *view = lv_obj_get_parent(tile());
    lv_obj_scroll_to_x(view, 4 * DS_UI_SCREEN_W + DS_UI_SCREEN_W / 2, LV_ANIM_OFF);
    assert_images_current();
    TEST_ASSERT_NOT_EQUAL_UINT32(shown, image_hash(DS_SCR_SYSTEM_CPU));
}

/* --- Remaining edge cases -------------------------------------------------------------- */

static void test_disk_null(void)
{
    start_active();
    cJSON *doc = system_doc();
    doc_set_data(doc, "disk", cJSON_CreateNull());
    apply_doc_free(doc);
    show_system();
    TEST_ASSERT_EQUAL(1, count_visible(tile(), "—"));
    TEST_ASSERT_EQUAL(1, count_visible(tile(), "brak danych"));
    TEST_ASSERT_EQUAL(0, count_visible(tile(), "61%"));
    lv_obj_t *bar = find_class(tile(), &lv_bar_class);
    TEST_ASSERT_NOT_NULL(bar);
    TEST_ASSERT_EQUAL_INT32(0, lv_bar_get_value(bar));
}

static void test_swap_zero(void)
{
    start_active();
    cJSON *doc = system_doc();
    doc_set(doc_obj(doc, "memory"), "swap_total_bytes", cJSON_CreateNumber(0));
    doc_set(doc_obj(doc, "memory"), "swap_used_bytes", cJSON_CreateNumber(0));
    apply_doc_free(doc);
    show_system();
    TEST_ASSERT_EQUAL(1, count_visible(tile(), "swap —"));
}

static void test_top_cpu_zero_and_empty(void)
{
    start_active();
    cJSON *doc = system_doc();
    cJSON *top = cJSON_GetObjectItem(doc_obj(doc, "processes"), "top_cpu");
    doc_set(cJSON_GetArrayItem(top, 0), "cpu_pct", cJSON_CreateNumber(0));
    apply_doc_free(doc);
    show_system();
    TEST_ASSERT_EQUAL(1, count_visible(tile(), "<1%"));
    TEST_ASSERT_EQUAL(0, count_visible(tile(), "9%"));

    doc = system_doc();
    doc_set(doc_obj(doc, "processes"), "top_cpu", cJSON_CreateArray());
    apply_doc_free(doc);
    TEST_ASSERT_EQUAL(1, count_visible(tile(), "—"));
    TEST_ASSERT_EQUAL(0, count_visible(tile(), "<1%"));
    TEST_ASSERT_EQUAL(0, count_visible(tile(), "gnome-shell"));
    TEST_ASSERT_EQUAL(0, count_visible(tile(), "4%"));
    TEST_ASSERT_EQUAL(0, count_visible(tile(), "3%"));
    /* RAM list unchanged. */
    TEST_ASSERT_EQUAL(1, count_visible(tile(), "chrome"));
    TEST_ASSERT_EQUAL(1, count_visible(tile(), "3,2 GB"));
}

static void test_long_process_name(void)
{
    static const char *name = "kworker/u16:3-events_unbound-flush-very-long-xy";
    TEST_ASSERT_EQUAL(47, strlen(name));
    start_active();
    cJSON *doc = system_doc();
    cJSON *top = cJSON_GetObjectItem(doc_obj(doc, "processes"), "top_cpu");
    doc_set(cJSON_GetArrayItem(top, 0), "name", cJSON_CreateString(name));
    apply_doc_free(doc);
    show_system();
    lv_obj_t *l = find_label(tile(), "kworker/u16:3");
    TEST_ASSERT_NOT_NULL(l);
    TEST_ASSERT_EQUAL(LV_LABEL_LONG_MODE_DOTS, lv_label_get_long_mode(l));
    TEST_ASSERT_EQUAL_INT32(148, lv_obj_get_width(l));
}

/* --- States ------------------------------------------------------------------------ */

static void test_error_then_data(void)
{
    start_active();
    show_system();
    apply_json("{\"v\":1,\"type\":\"topic\",\"name\":\"system\",\"state\":{\"status\":\"error\","
               "\"updated_at\":null,\"error\":{\"code\":\"failed\",\"message\":"
               "\"Brak odczytu /proc/stat\"},\"data\":null}}");
    TEST_ASSERT_EQUAL(1, count_visible(tile(), "Komputer"));
    TEST_ASSERT_EQUAL(1, count_visible(tile(), "Brak odczytu /proc/stat"));
    TEST_ASSERT_NULL(ds_scr_system_chart(DS_SCR_SYSTEM_CPU));
    assert_no_charts();
    TEST_ASSERT_EQUAL(0, count_visible(tile(), "23%"));

    apply_sample("topic_system_ok.json");
    assert_all_charts();
    TEST_ASSERT_EQUAL(0, count_visible(tile(), "Brak odczytu /proc/stat"));
    TEST_ASSERT_EQUAL(1, count_visible(tile(), "23%"));
    assert_series(DS_SCR_SYSTEM_CPU, &DS_TM_SYSTEM(&s_model)->cpu_history, 0, 100);
}

static void test_older_daemon_without_topic(void)
{
    ds_ui_connection(true);
    apply_sample("hello.json");
    char *json = ds_samples_load("snapshot_active.json");
    TEST_ASSERT_NOT_NULL(json);
    cJSON *root = cJSON_Parse(json);
    free(json);
    TEST_ASSERT_NOT_NULL(root);
    cJSON_DeleteItemFromObject(cJSON_GetObjectItem(root, "topics"), "system");
    apply_doc_free(root);
    show_system();
    TEST_ASSERT_TRUE(ds_model_active(&s_model));
    TEST_ASSERT_EQUAL(1, count_visible(tile(), "Brak danych o komputerze"));
    assert_no_charts();
}

/* --- Lock and disconnect ------------------------------------------------------------- */

static void test_lock_clears_and_unlock_restores(void)
{
    start_active();
    show_system();
    assert_all_charts();
    apply_sample("snapshot_locked.json");
    assert_no_charts();
    TEST_ASSERT_EQUAL(1, count_all(tile(), "Brak danych o komputerze"));
    TEST_ASSERT_EQUAL(0, count_all(tile(), "chrome"));
    TEST_ASSERT_EQUAL(0, count_all(tile(), "23%"));

    apply_sample("snapshot_active.json");
    assert_all_charts();
    TEST_ASSERT_EQUAL(1, count_visible(tile(), "23%"));
    TEST_ASSERT_EQUAL(0, count_all(tile(), "Brak danych o komputerze"));
}

static void test_disconnect_clears_and_reconnect_restores(void)
{
    start_active();
    show_system();
    assert_all_charts();
    /* Like ds_app: model cleared before the disconnect is reported. */
    ds_model_deinit(&s_model);
    ds_tm_model_init_all(&s_model);
    ds_ui_model_changed(&s_model, ds_tm_known_mask(&s_model));
    ds_ui_connection(false);
    ds_test_render();
    assert_no_charts();
    TEST_ASSERT_EQUAL(1, count_all(tile(), "Brak danych o komputerze"));
    TEST_ASSERT_EQUAL(0, count_all(tile(), "chrome"));

    start_active();
    assert_all_charts();
    TEST_ASSERT_EQUAL(1, count_visible(tile(), "23%"));
}

int main(void)
{
    UNITY_BEGIN();
    RUN_TEST(test_snapshot_system);
    RUN_TEST(test_snapshot_system_start);
    RUN_TEST(test_snapshot_system_no_sensor);
    RUN_TEST(test_texts_from_sample);
    RUN_TEST(test_charts_from_sample);
    RUN_TEST(test_updates_in_place);
    RUN_TEST(test_short_history);
    RUN_TEST(test_no_sensor_and_back);
    RUN_TEST(test_images_drawn_when_screen_scrolls_in);
    RUN_TEST(test_disk_null);
    RUN_TEST(test_swap_zero);
    RUN_TEST(test_top_cpu_zero_and_empty);
    RUN_TEST(test_long_process_name);
    RUN_TEST(test_error_then_data);
    RUN_TEST(test_older_daemon_without_topic);
    RUN_TEST(test_lock_clears_and_unlock_restores);
    RUN_TEST(test_disconnect_clears_and_reconnect_restores);
    return UNITY_END();
}
