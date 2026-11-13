/*
 * Computer widgets (layouts plan E8): cpu, memory, temperature, network, disk, processes,
 * all on the system topic. Ported from the former Computer screen's tests: texts, charts drawn into images
 * only while their tile can be seen, in-place updates, states, lock and disconnect.
 */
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
#include "ui/ds_modal.h"
#include "ui/ds_system_view.h"
#include "ui/ds_theme.h"
#include "ui/ds_ui.h"
#include "ui/ds_widget.h"
#include "ui/scr_layout.h"
#include "ui/w_cpu.h"
#include "ui/w_disk.h"
#include "ui/w_memory.h"
#include "ui/w_network.h"
#include "ui/w_processes.h"
#include "ui/w_temperature.h"
#include "unity.h"

#define EPOCH_0941 1791272460 /* 2026-10-06 09:41 in Warsaw */

/* The Komputer screen of the default layout (snapshot_active.json) and its widgets. */
#define SCR_SYSTEM 4
#define SCR_MUSIC 5
enum { W_CPU, W_MEM, W_TEMP, W_NET, W_DISK, W_PROC };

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
    /* As ds_app: a replaced layout block lives until the listener has run. */
    ds_model_release_retired(&s_model);
    ds_test_render();
}

static void apply_sample(const char *name)
{
    char *json = ds_samples_load(name);
    TEST_ASSERT_NOT_NULL_MESSAGE(json, name);
    apply_json(json);
    free(json);
}

static void apply_session(const char *state)
{
    char buf[256];
    snprintf(buf, sizeof(buf),
             "{\"v\":1,\"type\":\"topic\",\"name\":\"session\",\"state\":{\"status\":\"ok\","
             "\"updated_at\":\"2026-10-06T07:58:12+02:00\",\"error\":null,\"data\":{\"state\":"
             "\"%s\",\"since\":\"2026-10-06T07:58:12+02:00\"}}}",
             state);
    apply_json(buf);
}

/* A layout topic message with data written with ' for " (readability). */
static void apply_layout(const char *data)
{
    static char buf[8192];
    int n = snprintf(buf, sizeof(buf),
                     "{'v':1,'type':'topic','name':'layout','state':{'status':'ok',"
                     "'updated_at':'2026-10-06T09:41:00+02:00','error':null,'data':%s}}",
                     data);
    TEST_ASSERT_TRUE(n > 0 && (size_t)n < sizeof(buf));
    for (char *p = buf; *p != '\0'; p++) {
        if (*p == '\'') {
            *p = '"';
        }
    }
    apply_json(buf);
}

/* One screen with one widget of type at (0, 0), w×h cells, on the system topic. */
static void apply_one(const char *type, int w, int h)
{
    char buf[1024];
    snprintf(buf, sizeof(buf),
             "{'version':1,'grid':{'cols':6,'rows':4},'bar':[],'macros_screen':null,"
             "'screens':[{'name':'Komputer','icon':'memory','color':'blue','widgets':["
             "{'type':'%s','at':[0,0],'size':[%d,%d],'options':{},'topics':['system'],"
             "'available':true,'reason':null}]}],'topics':['system']}",
             type, w, h);
    apply_layout(buf);
}

/* The default layout with its data (Komputer is screen 4), shown. */
static void start_active(void)
{
    apply_sample("snapshot_active.json");
}

static void show_system(void)
{
    ds_ui_show_screen(SCR_SYSTEM, false);
    at_ms(1000);
}

static lv_obj_t *tile(void)
{
    return ds_carousel_tile(SCR_SYSTEM);
}

static lv_obj_t *box(int w)
{
    lv_obj_t *b = ds_scr_layout_box(SCR_SYSTEM, w);
    TEST_ASSERT_NOT_NULL(b);
    return b;
}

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

static cJSON *int_array(const int32_t *v, int n)
{
    cJSON *a = cJSON_CreateArray();
    for (int i = 0; i < n; i++) {
        cJSON_AddItemToArray(a, v[i] == DS_SYSTEM_NONE ? cJSON_CreateNull()
                                                       : cJSON_CreateNumber(v[i]));
    }
    return a;
}

static void apply_doc_free(cJSON *root)
{
    char *json = cJSON_PrintUnformatted(root);
    TEST_ASSERT_NOT_NULL(json);
    apply_json(json);
    cJSON_free(json);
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

/* The chart of a widget's box (NULL without one) and the image showing it. */
static lv_obj_t *chart_of(lv_obj_t *b)
{
    return find_class(b, &lv_chart_class);
}

static lv_obj_t *image_of(lv_obj_t *b)
{
    return find_class(b, &lv_image_class);
}

static void assert_series(lv_obj_t *b, const ds_series_t *series, int32_t lo, int32_t hi)
{
    lv_obj_t *chart = chart_of(b);
    TEST_ASSERT_NOT_NULL(chart);
    TEST_ASSERT_EQUAL_UINT32(DS_SYSTEM_POINTS, lv_chart_get_point_count(chart));
    lv_chart_series_t *ser = lv_chart_get_series_next(chart, NULL);
    TEST_ASSERT_NOT_NULL(ser);
    int32_t want[DS_SYSTEM_POINTS];
    ds_system_points(series, lo, hi, want);
    TEST_ASSERT_EQUAL_INT32_ARRAY(want, lv_chart_get_series_y_array(chart, ser), DS_SYSTEM_POINTS);
}

static const lv_draw_buf_t *image_buf(lv_obj_t *b)
{
    lv_obj_t *img = image_of(b);
    TEST_ASSERT_NOT_NULL(img);
    const lv_draw_buf_t *buf = (const lv_draw_buf_t *)lv_image_get_src(img);
    TEST_ASSERT_NOT_NULL(buf);
    return buf;
}

static uint32_t image_hash(lv_obj_t *b)
{
    const lv_draw_buf_t *buf = image_buf(b);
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
static bool image_matches_chart(lv_obj_t *b)
{
    const lv_draw_buf_t *buf = image_buf(b);
    lv_draw_buf_t *now = lv_snapshot_take(chart_of(b), buf->header.cf);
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

static void assert_no_charts(void)
{
    for (int w = W_CPU; w <= W_NET; w++) {
        TEST_ASSERT_NULL(chart_of(box(w)));
        TEST_ASSERT_NULL(image_of(box(w)));
    }
}

static void assert_all_charts(void)
{
    for (int w = W_CPU; w <= W_NET; w++) {
        TEST_ASSERT_NOT_NULL(chart_of(box(w)));
        TEST_ASSERT_NOT_NULL(image_of(box(w)));
    }
}

static void assert_images_current(void)
{
    for (int w = W_CPU; w <= W_NET; w++) {
        TEST_ASSERT_TRUE_MESSAGE(image_matches_chart(box(w)), "image");
    }
}

void setUp(void)
{
    ds_platform_host_set_ms(0);
    ds_platform_host_set_epoch(EPOCH_0941);
    ds_model_init(&s_model);
    lv_display_t *disp = ds_test_display_create();
    TEST_ASSERT_NOT_NULL(disp);
    ds_theme_init(disp);
    ds_widget_registry_clear();
    ds_widget_register(ds_w_cpu_type());
    ds_widget_register(ds_w_memory_type());
    ds_widget_register(ds_w_temperature_type());
    ds_widget_register(ds_w_network_type());
    ds_widget_register(ds_w_disk_type());
    ds_widget_register(ds_w_processes_type());
    ds_ui_init(disp, NULL);
    ds_ui_connection(true);
    apply_session("active");
}

void tearDown(void)
{
    /* Rounding mask cache: a full refresh before lv_deinit. */
    lv_obj_invalidate(lv_screen_active());
    lv_refr_now(NULL);
    lv_deinit();
    ds_model_deinit(&s_model);
}

/* --- Snapshots: the default Komputer screen ------------------------------------ */

static void test_snapshot_screen(void)
{
    start_active();
    show_system();
    TEST_ASSERT_TRUE(ds_test_snapshot_check(lv_screen_active(), "w_system_screen"));
}

/* First reading: CPU and network without values, histories with one point, top_cpu empty. */
static void test_snapshot_start(void)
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
    TEST_ASSERT_TRUE(ds_test_snapshot_check(lv_screen_active(), "w_system_start"));
}

static void test_snapshot_no_sensor(void)
{
    start_active();
    cJSON *doc = system_doc();
    doc_set_data(doc, "temperature", cJSON_CreateNull());
    doc_set_data(doc, "disk", cJSON_CreateNull());
    doc_set(doc_obj(doc, "processes"), "top_cpu", cJSON_CreateArray());
    doc_set(doc_obj(doc, "memory"), "swap_total_bytes", cJSON_CreateNumber(0));
    apply_doc_free(doc);
    show_system();
    TEST_ASSERT_TRUE(ds_test_snapshot_check(lv_screen_active(), "w_system_no_sensor"));
}

/* --- Snapshots: each type at its minimum (= its default-layout size) and maximum ---- */

static void snapshot_one(const char *type, int w, int h, const char *name)
{
    apply_one(type, w, h);
    apply_sample("topic_system_ok.json");
    ds_ui_show_screen(0, false);
    at_ms(1000);
    lv_obj_t *b = ds_scr_layout_box(0, 0);
    TEST_ASSERT_NOT_NULL(b);
    /* The content fills the box: the card has the box's rect. */
    lv_obj_t *card = lv_obj_get_child(b, 0);
    TEST_ASSERT_NOT_NULL(card);
    lv_area_t a, c;
    lv_obj_get_coords(b, &a);
    lv_obj_get_coords(card, &c);
    TEST_ASSERT_EQUAL_INT32(a.x1, c.x1);
    TEST_ASSERT_EQUAL_INT32(a.y1, c.y1);
    TEST_ASSERT_EQUAL_INT32(a.x2, c.x2);
    TEST_ASSERT_EQUAL_INT32(a.y2, c.y2);
    lv_obj_t *chart = chart_of(b);
    if (chart != NULL) {
        TEST_ASSERT_TRUE_MESSAGE(image_matches_chart(b), name);
    }
    TEST_ASSERT_TRUE_MESSAGE(ds_test_snapshot_check(b, name), name);
}

static void test_snapshot_cpu(void)
{
    snapshot_one("cpu", 2, 2, "w_cpu_min");
    snapshot_one("cpu", 6, 4, "w_cpu_max");
}

static void test_snapshot_memory(void)
{
    snapshot_one("memory", 2, 2, "w_memory_min");
    snapshot_one("memory", 6, 4, "w_memory_max");
}

static void test_snapshot_temperature(void)
{
    snapshot_one("temperature", 2, 2, "w_temperature_min");
    snapshot_one("temperature", 6, 4, "w_temperature_max");
}

static void test_snapshot_network(void)
{
    snapshot_one("network", 2, 2, "w_network_min");
    snapshot_one("network", 6, 4, "w_network_max");
}

static void test_snapshot_disk(void)
{
    snapshot_one("disk", 2, 1, "w_disk_min");
    snapshot_one("disk", 6, 1, "w_disk_max");
}

static void test_snapshot_processes(void)
{
    snapshot_one("processes", 2, 3, "w_processes_min");
    snapshot_one("processes", 3, 4, "w_processes_max");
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
    TEST_ASSERT_EQUAL(2, count_visible(tile(), "chrome"));
    TEST_ASSERT_EQUAL(2, count_visible(tile(), "code"));
    TEST_ASSERT_EQUAL(0, count_visible(tile(), "—"));
    TEST_ASSERT_EQUAL(0, count_visible(tile(), "Brak czujnika temperatury"));
    /* Each widget has its own staleness mark, hidden when ok. */
    TEST_ASSERT_EQUAL(0, count_visible(tile(), DS_ICON_HISTORY));
    TEST_ASSERT_EQUAL(6, count_all(tile(), DS_ICON_HISTORY));
    /* The texts of each widget are in its own box. */
    TEST_ASSERT_EQUAL(1, count_visible(box(W_CPU), "23%"));
    TEST_ASSERT_EQUAL(1, count_visible(box(W_MEM), "47%"));
    TEST_ASSERT_EQUAL(1, count_visible(box(W_TEMP), "55 °C"));
    TEST_ASSERT_EQUAL(1, count_visible(box(W_NET), "skala 5,0 MB/s"));
    TEST_ASSERT_EQUAL(1, count_visible(box(W_DISK), "125 / 215 GB"));
    TEST_ASSERT_EQUAL(1, count_visible(box(W_PROC), "java"));
    lv_obj_t *bar = find_class(box(W_DISK), &lv_bar_class);
    TEST_ASSERT_NOT_NULL(bar);
    TEST_ASSERT_EQUAL_INT32(61, lv_bar_get_value(bar));
    /* Disk and processes draw no chart. */
    TEST_ASSERT_NULL(chart_of(box(W_DISK)));
    TEST_ASSERT_NULL(chart_of(box(W_PROC)));
}

/* --- Charts ------------------------------------------------------------------ */

static void test_charts_from_sample(void)
{
    start_active();
    show_system();
    assert_all_charts();
    for (int w = W_CPU; w <= W_NET; w++) {
        lv_obj_t *chart = chart_of(box(w));
        TEST_ASSERT_TRUE(lv_obj_is_send_draw_task_events(chart));
        TEST_ASSERT_EQUAL(LV_CHART_TYPE_LINE, lv_chart_get_type(chart));
        TEST_ASSERT_EQUAL_INT32(220, lv_obj_get_width(chart));
        TEST_ASSERT_EQUAL_INT32(64, lv_obj_get_height(chart));
        /* The chart only draws into the image, shown in its place. */
        TEST_ASSERT_TRUE(lv_obj_is_hidden(chart));
        lv_obj_t *img = image_of(box(w));
        TEST_ASSERT_FALSE(lv_obj_is_hidden(img));
        TEST_ASSERT_EQUAL_PTR(lv_obj_get_parent(chart), lv_obj_get_parent(img));
        TEST_ASSERT_EQUAL_INT32(lv_obj_get_x(chart), lv_obj_get_x(img));
        TEST_ASSERT_EQUAL_INT32(lv_obj_get_y(chart), lv_obj_get_y(img));
        TEST_ASSERT_EQUAL_INT32(220, lv_obj_get_width(img));
        TEST_ASSERT_EQUAL_INT32(64, lv_obj_get_height(img));
    }
    assert_images_current();
    const ds_system_t *s = ds_model_system(&s_model, "system");
    TEST_ASSERT_NOT_NULL(s);
    assert_series(box(W_CPU), &s->cpu_history, 0, 100);
    assert_series(box(W_MEM), &s->mem_history, 0, 100);
    assert_series(box(W_TEMP), &s->temp_history, 20, 100);
    TEST_ASSERT_EQUAL(1, count_series(chart_of(box(W_CPU))));
    TEST_ASSERT_EQUAL(2, count_series(chart_of(box(W_NET))));
}

/* A bigger box: the chart takes the rest of the card, its image the same. */
static void test_chart_fills_bigger_box(void)
{
    apply_one("network", 6, 4);
    apply_sample("topic_system_ok.json");
    ds_ui_show_screen(0, false);
    at_ms(1000);
    lv_obj_t *b = ds_scr_layout_box(0, 0);
    lv_obj_t *chart = chart_of(b);
    TEST_ASSERT_NOT_NULL(chart);
    /* 768×364 box, 14 px padding, chart from y 84. */
    TEST_ASSERT_EQUAL_INT32(740, lv_obj_get_width(chart));
    TEST_ASSERT_EQUAL_INT32(252, lv_obj_get_height(chart));
    const lv_draw_buf_t *buf = image_buf(b);
    TEST_ASSERT_EQUAL_UINT32(740, buf->header.w);
    TEST_ASSERT_EQUAL_UINT32(252, buf->header.h);
    TEST_ASSERT_TRUE(image_matches_chart(b));
}

/* --- In-place update ------------------------------------------------------------ */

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
    TEST_ASSERT_EQUAL_MESSAGE(1, count_visible(box(W_CPU), buf), buf);
    assert_series(box(W_CPU), &ds_model_system(&s_model, "system")->cpu_history, 0, 100);
    assert_series(box(W_MEM), &ds_model_system(&s_model, "system")->mem_history, 0, 100);
    assert_images_current();
}

static void test_updates_in_place(void)
{
    start_active();
    show_system();
    lv_obj_t *charts[4];
    lv_obj_t *images[4];
    const lv_draw_buf_t *bufs[4];
    for (int w = 0; w < 4; w++) {
        charts[w] = chart_of(box(w));
        TEST_ASSERT_NOT_NULL(charts[w]);
        images[w] = image_of(box(w));
        bufs[w] = image_buf(box(w));
    }
    uint32_t cpu_hash = image_hash(box(W_CPU));
    int objects = count_objects(tile());

    apply_variant("ok", 64, 3, 12, 30 * 1024 * 1024, 1);
    assert_cpu_texts(64);
    TEST_ASSERT_EQUAL(1, count_visible(tile(), "30 MB/s"));
    TEST_ASSERT_EQUAL(1, count_visible(tile(), "skala 50 MB/s"));
    TEST_ASSERT_EQUAL(0, count_visible(tile(), "gnome-shell"));
    TEST_ASSERT_EQUAL(0, count_visible(tile(), DS_ICON_HISTORY));

    apply_variant("ok", 91, 40, 60, 2048, 0);
    assert_cpu_texts(91);
    TEST_ASSERT_EQUAL(1, count_visible(tile(), "2,0 kB/s"));
    TEST_ASSERT_EQUAL(1, count_visible(tile(), "skala 1,0 MB/s"));
    TEST_ASSERT_EQUAL(1, count_visible(tile(), "—"));
    TEST_ASSERT_EQUAL(0, count_visible(tile(), "9%"));

    apply_variant("ok", 5, 70, 30, 1000, 3);
    assert_cpu_texts(5);
    TEST_ASSERT_EQUAL(1, count_visible(tile(), "gnome-shell"));
    TEST_ASSERT_EQUAL(0, count_visible(tile(), "—"));

    /* Stale: every widget shows its marker, data still shown. */
    apply_variant("stale", 77, 10, 60, 1000, 2);
    assert_cpu_texts(77);
    TEST_ASSERT_EQUAL(6, count_visible(tile(), DS_ICON_HISTORY));

    /* The same objects and image buffers, drawn anew (no allocation every 2 s). */
    for (int w = 0; w < 4; w++) {
        TEST_ASSERT_EQUAL_PTR(charts[w], chart_of(box(w)));
        TEST_ASSERT_EQUAL_PTR(images[w], image_of(box(w)));
        TEST_ASSERT_EQUAL_PTR(bufs[w], image_buf(box(w)));
    }
    TEST_ASSERT_NOT_EQUAL_UINT32(cpu_hash, image_hash(box(W_CPU)));
    TEST_ASSERT_EQUAL(objects, count_objects(tile()));

    apply_variant("ok", 12, 10, 60, 1000, 3);
    TEST_ASSERT_EQUAL(0, count_visible(tile(), DS_ICON_HISTORY));
    TEST_ASSERT_EQUAL(objects, count_objects(tile()));
}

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

    lv_obj_t *chart = chart_of(box(W_CPU));
    TEST_ASSERT_NOT_NULL(chart);
    int32_t *y = lv_chart_get_series_y_array(chart, lv_chart_get_series_next(chart, NULL));
    for (int i = 0; i < 57; i++) {
        TEST_ASSERT_EQUAL_INT32(LV_CHART_POINT_NONE, y[i]);
    }
    TEST_ASSERT_EQUAL_INT32(10, y[57]);
    TEST_ASSERT_EQUAL_INT32(20, y[58]);
    TEST_ASSERT_EQUAL_INT32(30, y[59]);

    lv_obj_t *temp = chart_of(box(W_TEMP));
    int32_t *t = lv_chart_get_series_y_array(temp, lv_chart_get_series_next(temp, NULL));
    TEST_ASSERT_EQUAL_INT32(LV_CHART_POINT_NONE, t[57]);
    TEST_ASSERT_EQUAL_INT32(20, t[58]);
    TEST_ASSERT_EQUAL_INT32(50, t[59]);
}

static void test_no_sensor_and_back(void)
{
    start_active();
    show_system();
    lv_obj_t *chart = chart_of(box(W_TEMP));
    lv_obj_t *img = image_of(box(W_TEMP));
    TEST_ASSERT_NOT_NULL(chart);
    TEST_ASSERT_NOT_NULL(img);

    cJSON *doc = system_doc();
    doc_set_data(doc, "temperature", cJSON_CreateNull());
    apply_doc_free(doc);
    TEST_ASSERT_EQUAL_PTR(chart, chart_of(box(W_TEMP)));
    TEST_ASSERT_EQUAL_PTR(img, image_of(box(W_TEMP)));
    TEST_ASSERT_TRUE(lv_obj_is_hidden(img));
    TEST_ASSERT_EQUAL(1, count_visible(box(W_TEMP), "Brak czujnika temperatury"));
    TEST_ASSERT_EQUAL(1, count_visible(box(W_TEMP), "—"));
    TEST_ASSERT_EQUAL(0, count_visible(tile(), "55 °C"));

    apply_sample("topic_system_ok.json");
    TEST_ASSERT_EQUAL_PTR(chart, chart_of(box(W_TEMP)));
    TEST_ASSERT_EQUAL_PTR(img, image_of(box(W_TEMP)));
    TEST_ASSERT_FALSE(lv_obj_is_hidden(img));
    TEST_ASSERT_TRUE(image_matches_chart(box(W_TEMP)));
    TEST_ASSERT_EQUAL(0, count_visible(tile(), "Brak czujnika temperatury"));
    TEST_ASSERT_EQUAL(1, count_visible(tile(), "55 °C"));
}

/* --- Images while the tile is out of view ------------------------------------------ */

static void test_images_drawn_when_tile_scrolls_in(void)
{
    start_active(); /* the data arrives while the first screen is shown */
    assert_all_charts();
    TEST_ASSERT_FALSE(image_matches_chart(box(W_CPU)));

    show_system();
    assert_images_current();

    ds_ui_show_screen(SCR_MUSIC, false);
    at_ms(2000);
    uint32_t shown = image_hash(box(W_CPU));
    apply_variant("ok", 64, 3, 12, 2048, 1);
    assert_series(box(W_CPU), &ds_model_system(&s_model, "system")->cpu_history, 0, 100);
    TEST_ASSERT_EQUAL_UINT32(shown, image_hash(box(W_CPU)));

    /* A finger halfway between Muzyka and Komputer: drawn before any of it shows. */
    lv_obj_t *view = lv_obj_get_parent(tile());
    lv_obj_scroll_to_x(view, SCR_SYSTEM * DS_UI_SCREEN_W + DS_UI_SCREEN_W / 2, LV_ANIM_OFF);
    assert_images_current();
    TEST_ASSERT_NOT_EQUAL_UINT32(shown, image_hash(box(W_CPU)));
}

/* Two instances of one type on two screens: each draws its own image, when its tile shows. */
static void test_two_instances_draw_on_their_own_tiles(void)
{
    apply_layout("{'version':1,'grid':{'cols':6,'rows':4},'bar':[],'macros_screen':null,"
                 "'screens':["
                 "{'name':'A','icon':'memory','color':'blue','widgets':[{'type':'cpu','at':[0,0],"
                 "'size':[2,2],'options':{},'topics':['system'],'available':true,'reason':null}]},"
                 "{'name':'B','icon':'memory','color':'blue','widgets':[{'type':'cpu','at':[2,1],"
                 "'size':[3,3],'options':{},'topics':['system'],'available':true,'reason':null}]}],"
                 "'topics':['system']}");
    ds_ui_show_screen(0, false);
    at_ms(1000);
    apply_sample("topic_system_ok.json");
    lv_obj_t *a = ds_scr_layout_box(0, 0);
    lv_obj_t *b = ds_scr_layout_box(1, 0);
    TEST_ASSERT_TRUE(image_matches_chart(a));
    TEST_ASSERT_FALSE(image_matches_chart(b));
    TEST_ASSERT_EQUAL_INT32(220, lv_obj_get_width(chart_of(a)));
    TEST_ASSERT_EQUAL_INT32(350, lv_obj_get_width(chart_of(b)));

    ds_ui_show_screen(1, false);
    at_ms(2000);
    TEST_ASSERT_TRUE(image_matches_chart(b));
    uint32_t a_hash = image_hash(a);
    apply_variant("ok", 64, 3, 12, 2048, 1);
    TEST_ASSERT_TRUE(image_matches_chart(b));
    TEST_ASSERT_EQUAL_UINT32(a_hash, image_hash(a));
    TEST_ASSERT_EQUAL(1, count_visible(a, "64%"));
    TEST_ASSERT_EQUAL(1, count_visible(b, "64%"));

    ds_ui_show_screen(0, false);
    at_ms(3000);
    TEST_ASSERT_TRUE(image_matches_chart(a));
}

/* --- Remaining edge cases -------------------------------------------------------------- */

static void test_disk_null(void)
{
    start_active();
    cJSON *doc = system_doc();
    doc_set_data(doc, "disk", cJSON_CreateNull());
    apply_doc_free(doc);
    show_system();
    TEST_ASSERT_EQUAL(1, count_visible(box(W_DISK), "—"));
    TEST_ASSERT_EQUAL(1, count_visible(box(W_DISK), "brak danych"));
    TEST_ASSERT_EQUAL(0, count_visible(tile(), "61%"));
    lv_obj_t *bar = find_class(box(W_DISK), &lv_bar_class);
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
    TEST_ASSERT_EQUAL(1, count_visible(box(W_MEM), "swap —"));
}

static void test_top_cpu_zero_and_empty(void)
{
    start_active();
    cJSON *doc = system_doc();
    cJSON *top = cJSON_GetObjectItem(doc_obj(doc, "processes"), "top_cpu");
    doc_set(cJSON_GetArrayItem(top, 0), "cpu_pct", cJSON_CreateNumber(0));
    apply_doc_free(doc);
    show_system();
    TEST_ASSERT_EQUAL(1, count_visible(box(W_PROC), "<1%"));
    TEST_ASSERT_EQUAL(0, count_visible(box(W_PROC), "9%"));

    doc = system_doc();
    doc_set(doc_obj(doc, "processes"), "top_cpu", cJSON_CreateArray());
    apply_doc_free(doc);
    TEST_ASSERT_EQUAL(1, count_visible(box(W_PROC), "—"));
    TEST_ASSERT_EQUAL(0, count_visible(box(W_PROC), "<1%"));
    TEST_ASSERT_EQUAL(0, count_visible(box(W_PROC), "gnome-shell"));
    TEST_ASSERT_EQUAL(0, count_visible(box(W_PROC), "4%"));
    TEST_ASSERT_EQUAL(0, count_visible(box(W_PROC), "3%"));
    TEST_ASSERT_EQUAL(1, count_visible(box(W_PROC), "chrome"));
    TEST_ASSERT_EQUAL(1, count_visible(box(W_PROC), "3,2 GB"));
}

static void test_long_process_name(void)
{
    static const char *name = "kworker/u16:3-events_unbound-flush-very-long-xy";
    start_active();
    cJSON *doc = system_doc();
    cJSON *top = cJSON_GetObjectItem(doc_obj(doc, "processes"), "top_cpu");
    doc_set(cJSON_GetArrayItem(top, 0), "name", cJSON_CreateString(name));
    apply_doc_free(doc);
    show_system();
    lv_obj_t *l = find_label(box(W_PROC), "kworker/u16:3");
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
    /* Each widget: the grey card with its title and the error. */
    TEST_ASSERT_EQUAL(6, count_visible(tile(), "Brak odczytu /proc/stat"));
    TEST_ASSERT_EQUAL(1, count_visible(box(W_CPU), "Procesor"));
    TEST_ASSERT_EQUAL(1, count_visible(box(W_DISK), "Dysk"));
    TEST_ASSERT_EQUAL(1, count_visible(box(W_PROC), "Procesy"));
    assert_no_charts();
    TEST_ASSERT_EQUAL(0, count_visible(tile(), "23%"));
    TEST_ASSERT_NULL(find_class(box(W_DISK), &lv_bar_class));

    apply_sample("topic_system_ok.json");
    assert_all_charts();
    TEST_ASSERT_EQUAL(0, count_visible(tile(), "Brak odczytu /proc/stat"));
    TEST_ASSERT_EQUAL(1, count_visible(tile(), "23%"));
    assert_series(box(W_CPU), &ds_model_system(&s_model, "system")->cpu_history, 0, 100);
    assert_images_current();
}

static void test_disabled(void)
{
    start_active();
    show_system();
    apply_json("{\"v\":1,\"type\":\"topic\",\"name\":\"system\",\"state\":{\"status\":"
               "\"disabled\",\"updated_at\":null,\"error\":null,\"data\":null}}");
    TEST_ASSERT_EQUAL(6, count_visible(tile(), "Wyłączone w configu"));
    assert_no_charts();
}

/* A layout that lists no system topic (the widget's topic is off): no data, no charts. */
static void test_topic_off(void)
{
    apply_layout("{'version':1,'grid':{'cols':6,'rows':4},'bar':[],'macros_screen':null,"
                 "'screens':[{'name':'A','icon':'memory','color':'blue','widgets':["
                 "{'type':'cpu','at':[0,0],'size':[2,2],'options':{},'topics':['system'],"
                 "'available':true,'reason':null}]}],'topics':[]}");
    apply_sample("topic_system_ok.json");
    lv_obj_t *b = ds_scr_layout_box(0, 0);
    TEST_ASSERT_NOT_NULL(b);
    TEST_ASSERT_EQUAL(1, count_visible(b, "Brak danych"));
    TEST_ASSERT_EQUAL(0, count_visible(b, "23%"));
    TEST_ASSERT_NULL(chart_of(b));
}

/* --- Lock and disconnect ------------------------------------------------------------- */

static void test_lock_clears_and_unlock_restores(void)
{
    start_active();
    show_system();
    assert_all_charts();
    apply_sample("snapshot_locked.json");
    assert_no_charts();
    TEST_ASSERT_EQUAL(6, count_all(tile(), "Brak danych"));
    TEST_ASSERT_EQUAL(0, count_all(tile(), "chrome"));
    TEST_ASSERT_EQUAL(0, count_all(tile(), "23%"));
    TEST_ASSERT_EQUAL(0, count_all(tile(), "125 / 215 GB"));
    TEST_ASSERT_NULL(find_class(box(W_DISK), &lv_bar_class));

    apply_sample("snapshot_active.json");
    assert_all_charts();
    TEST_ASSERT_EQUAL(1, count_visible(tile(), "23%"));
    TEST_ASSERT_EQUAL(0, count_all(tile(), "Brak danych"));
    /*
     * The snapshot reaches the widgets while the carousel is still hidden under the lock
     * layer, and unlocking scrolls nothing (as on the former screen): the images are drawn
     * with the next reading, 2 s later.
     */
    apply_sample("topic_system_ok.json");
    assert_images_current();
}

static void test_disconnect_clears_and_reconnect_restores(void)
{
    start_active();
    show_system();
    assert_all_charts();
    /* Like ds_app: content cleared, the session reset, then the disconnect reported. */
    ds_slot_mask_t mask = ds_model_content_mask(&s_model) | ds_model_mask(&s_model, "session");
    ds_model_clear_content(&s_model);
    ds_model_reset_topic(&s_model, "session");
    ds_ui_model_changed(&s_model, mask);
    ds_ui_connection(false);
    ds_test_render();
    assert_no_charts();
    TEST_ASSERT_EQUAL(6, count_all(tile(), "Brak danych"));
    TEST_ASSERT_EQUAL(0, count_all(tile(), "chrome"));

    ds_ui_connection(true);
    start_active();
    assert_all_charts();
    TEST_ASSERT_EQUAL(1, count_visible(tile(), "23%"));
}

/* --- Lifetime ----------------------------------------------------------------------- */

/* A chart widget hooks the carousel's scroll and removes the hook when it goes. */
static void test_scroll_hook_removed_with_widget(void)
{
    apply_layout("{'version':1,'grid':{'cols':6,'rows':4},'bar':[],'macros_screen':null,"
                 "'screens':[{'name':'A','icon':'memory','color':'blue','widgets':["
                 "{'type':'cpu','at':[0,0],'size':[2,2],'options':{},'topics':['system'],"
                 "'available':true,'reason':null},"
                 "{'type':'disk','at':[2,0],'size':[2,1],'options':{},'topics':['system'],"
                 "'available':true,'reason':null},"
                 "{'type':'network','at':[2,1],'size':[2,2],'options':{},'topics':['system'],"
                 "'available':true,'reason':null}]},"
                 "{'name':'B','icon':'home','color':'green','widgets':[]}],"
                 "'topics':['system']}");
    apply_sample("topic_system_ok.json");
    lv_obj_t *view = ds_carousel_view();
    TEST_ASSERT_NOT_NULL(view);
    uint32_t hooked = lv_obj_get_event_count(view);
    lv_obj_delete(ds_scr_layout_box(0, 0));
    TEST_ASSERT_EQUAL_UINT32(hooked - 1, lv_obj_get_event_count(view));
    lv_obj_delete(ds_scr_layout_box(0, 1)); /* no chart, no hook */
    TEST_ASSERT_EQUAL_UINT32(hooked - 1, lv_obj_get_event_count(view));
    lv_obj_delete(ds_scr_layout_box(0, 2));
    TEST_ASSERT_EQUAL_UINT32(hooked - 2, lv_obj_get_event_count(view));
    /* Scrolling after the widgets went reaches none of them (ASan: no use after free). */
    lv_obj_scroll_to_x(view, DS_UI_SCREEN_W, LV_ANIM_OFF);
    at_ms(1000);
}

/*
 * The layout changes while a window is open and data keeps coming: the widgets go with
 * the old tileview, a scroll of the new one reaches none of them (the Computer widgets
 * have no actions and open no windows; the window here is the shell's).
 */
static void test_layout_change_with_window_open(void)
{
    start_active();
    show_system();
    TEST_ASSERT_NOT_NULL(ds_modal_open("Okno"));
    apply_variant("ok", 64, 3, 12, 2048, 1);
    apply_one("cpu", 3, 2);
    apply_variant("ok", 65, 3, 12, 2048, 1);
    lv_obj_t *view = ds_carousel_view();
    lv_obj_scroll_to_x(view, 0, LV_ANIM_OFF);
    at_ms(2000);
    lv_obj_t *b = ds_scr_layout_box(0, 0);
    TEST_ASSERT_NOT_NULL(b);
    TEST_ASSERT_EQUAL(1, count_visible(b, "65%"));
    TEST_ASSERT_TRUE(image_matches_chart(b));
    start_active();
    show_system();
    assert_images_current();
}

int main(void)
{
    UNITY_BEGIN();
    RUN_TEST(test_snapshot_screen);
    RUN_TEST(test_snapshot_start);
    RUN_TEST(test_snapshot_no_sensor);
    RUN_TEST(test_snapshot_cpu);
    RUN_TEST(test_snapshot_memory);
    RUN_TEST(test_snapshot_temperature);
    RUN_TEST(test_snapshot_network);
    RUN_TEST(test_snapshot_disk);
    RUN_TEST(test_snapshot_processes);
    RUN_TEST(test_texts_from_sample);
    RUN_TEST(test_charts_from_sample);
    RUN_TEST(test_chart_fills_bigger_box);
    RUN_TEST(test_updates_in_place);
    RUN_TEST(test_short_history);
    RUN_TEST(test_no_sensor_and_back);
    RUN_TEST(test_images_drawn_when_tile_scrolls_in);
    RUN_TEST(test_two_instances_draw_on_their_own_tiles);
    RUN_TEST(test_disk_null);
    RUN_TEST(test_swap_zero);
    RUN_TEST(test_top_cpu_zero_and_empty);
    RUN_TEST(test_long_process_name);
    RUN_TEST(test_error_then_data);
    RUN_TEST(test_disabled);
    RUN_TEST(test_topic_off);
    RUN_TEST(test_lock_clears_and_unlock_restores);
    RUN_TEST(test_disconnect_clears_and_reconnect_restores);
    RUN_TEST(test_scroll_hook_removed_with_widget);
    RUN_TEST(test_layout_change_with_window_open);
    return UNITY_END();
}
