/*
 * Shared helpers of the E7 widget tests (test_w_agents, test_w_music, test_w_macros): the
 * dependency fakes, samples, layouts with one widget, touch and label queries. Header-only,
 * every helper static inline (each test file uses a part of them).
 */
#ifndef W_E7_SUPPORT_H
#define W_E7_SUPPORT_H

#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "ds_platform.h"
#include "ds_samples.h"
#include "ds_test_display.h"
#include "model/ds_model.h"
#include "model/ds_proto.h"
#include "ui/ds_carousel.h"
#include "ui/ds_theme.h"
#include "ui/ds_ui.h"
#include "ui/ds_widget.h"
#include "ui/scr_layout.h"
#include "unity.h"

#define EPOCH_0941 1791272460 /* 2026-10-06 09:41 in Warsaw */

/* Screens of the default layout (topic_layout_ok.json). */
#define E7_SCR_AGENTS 3
#define E7_SCR_MUSIC 5
#define E7_SCR_MACROS 6

static ds_model_t s_model;

/* --- Dependency fakes ------------------------------------------------------------------- */

#define E7_MAX_CALLS 32

typedef struct {
    char name[64];
    bool has_params;
    char params[256];
    ds_ui_action_cb_t cb;
    void *user;
} e7_call_t;

typedef struct {
    ds_ui_http_cb_t cb;
    void *user;
} e7_fetch_t;

#define E7_MAX_FETCHES 16

static struct {
    e7_call_t calls[E7_MAX_CALLS];
    bool cancelled[E7_MAX_CALLS];
    int n;
    int cancels;
    uint32_t last_cancel;
    int fetches;
    bool fetch_ret;
    e7_fetch_t fetch[E7_MAX_FETCHES];
} s_fake;

static inline uint32_t e7_fake_action(const char *name, const char *params_json,
                                      ds_ui_action_cb_t cb, void *user)
{
    TEST_ASSERT_TRUE(s_fake.n < E7_MAX_CALLS);
    e7_call_t *c = &s_fake.calls[s_fake.n++];
    snprintf(c->name, sizeof(c->name), "%s", name);
    c->has_params = params_json != NULL;
    snprintf(c->params, sizeof(c->params), "%s", params_json != NULL ? params_json : "");
    c->cb = cb;
    c->user = user;
    return (uint32_t)s_fake.n;
}

static inline void e7_fake_cancel(uint32_t id)
{
    s_fake.cancels++;
    s_fake.last_cancel = id;
    if (id >= 1 && id <= E7_MAX_CALLS) {
        s_fake.cancelled[id - 1] = true;
    }
}

static inline bool e7_fake_fetch_art(ds_ui_http_cb_t cb, void *user)
{
    TEST_ASSERT_TRUE(s_fake.fetches < E7_MAX_FETCHES);
    s_fake.fetch[s_fake.fetches].cb = cb;
    s_fake.fetch[s_fake.fetches].user = user;
    s_fake.fetches++;
    return s_fake.fetch_ret;
}

static const ds_ui_deps_t s_e7_deps = {e7_fake_action, e7_fake_cancel, e7_fake_fetch_art};

/* --- Time and messages ------------------------------------------------------------------ */

static inline void at_ms(uint32_t ms)
{
    ds_platform_host_set_ms(ms);
    ds_test_render();
}

static uint32_t s_step_ms;

/* Test time forward by 50 ms (from 1000 ms on the first step). */
static inline void step(void)
{
    s_step_ms = s_step_ms < 1000 ? 1050 : s_step_ms + 50;
    at_ms(s_step_ms);
}

static inline void apply_json(const char *json)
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
}

static inline void apply_sample(const char *name)
{
    char *json = ds_samples_load(name);
    TEST_ASSERT_NOT_NULL_MESSAGE(json, name);
    apply_json(json);
    free(json);
}

/* ' for " in test JSON (readability). */
static inline void unquote(char *s)
{
    for (; *s != '\0'; s++) {
        if (*s == '\'') {
            *s = '"';
        }
    }
}

/* Connected, hello and the active snapshot: the default layout with its data. */
static inline void start_active(void)
{
    ds_ui_connection(true);
    apply_sample("hello.json");
    apply_sample("snapshot_active.json");
    ds_test_render();
}

/* Disconnect as ds_app does it: the model's content cleared, then the shell told. */
static inline void disconnect(void)
{
    ds_model_clear_content(&s_model);
    ds_ui_connection(false);
}

static inline void show(int screen)
{
    ds_ui_show_screen(screen, false);
    at_ms(1000);
}

/* Topic with this status and no data (disabled, redacted, ...). */
static inline void apply_status(const char *topic, const char *status)
{
    char json[256];
    snprintf(json, sizeof(json),
             "{\"v\":1,\"type\":\"topic\",\"name\":\"%s\",\"state\":{\"status\":\"%s\","
             "\"updated_at\":null,\"error\":null,\"data\":null}}",
             topic, status);
    apply_json(json);
}

/* Topic in the error state with this message. */
static inline void apply_error(const char *topic, const char *message)
{
    char json[512];
    snprintf(json, sizeof(json),
             "{\"v\":1,\"type\":\"topic\",\"name\":\"%s\",\"state\":{\"status\":\"error\","
             "\"updated_at\":null,\"error\":{\"code\":\"failed\",\"message\":\"%s\"},"
             "\"data\":null}}",
             topic, message);
    apply_json(json);
}

/*
 * A layout of one screen with the given widgets (JSON objects with ' for ", without
 * available/reason) and topics (a JSON list with ').
 */
static inline void apply_layout_widgets(const char *widgets, const char *topics)
{
    static char buf[4096];
    int n = snprintf(buf, sizeof(buf),
                     "{'v':1,'type':'topic','name':'layout','state':{'status':'ok',"
                     "'updated_at':'2026-10-06T09:41:00+02:00','error':null,'data':"
                     "{'version':1,'grid':{'cols':6,'rows':4},'bar':[],'macros_screen':null,"
                     "'screens':[{'name':'A','icon':'home','color':'green','widgets':[%s]}],"
                     "'topics':%s}}}",
                     widgets, topics);
    TEST_ASSERT_TRUE(n > 0 && (size_t)n < sizeof(buf));
    unquote(buf);
    apply_json(buf);
}

/* One widget of type at 0,0, w×h cells, with options (JSON object) and one topic. */
static inline void apply_layout_with(const char *type, int w, int h, const char *options,
                                     const char *topic)
{
    char widget[512];
    snprintf(widget, sizeof(widget),
             "{'type':'%s','at':[0,0],'size':[%d,%d],'options':%s,'topics':['%s'],"
             "'available':true,'reason':null}",
             type, w, h, options, topic);
    char topics[128];
    snprintf(topics, sizeof(topics), "['%s']", topic);
    apply_layout_widgets(widget, topics);
}

/* One screen without widgets. */
static inline void apply_empty_layout(void)
{
    apply_layout_widgets("", "[]");
}

/* The box of widget w on screen s, laid out. */
static inline lv_obj_t *box_of(int s, int w)
{
    lv_obj_t *box = ds_scr_layout_box(s, w);
    TEST_ASSERT_NOT_NULL(box);
    lv_obj_update_layout(box);
    return box;
}

static inline lv_obj_t *widget_box(void)
{
    return box_of(0, 0);
}

/* --- Action results ------------------------------------------------------------------------ */

static inline ds_action_result_t result_ok(const char *result_json)
{
    ds_action_result_t res;
    memset(&res, 0, sizeof(res));
    res.ok = true;
    if (result_json != NULL) {
        res.result_json = malloc(strlen(result_json) + 1);
        strcpy(res.result_json, result_json);
    }
    return res;
}

static inline ds_action_result_t result_error(const char *code, const char *message)
{
    ds_action_result_t res;
    memset(&res, 0, sizeof(res));
    snprintf(res.error_code, sizeof(res.error_code), "%s", code);
    snprintf(res.error_message, sizeof(res.error_message), "%s", message);
    return res;
}

/* Action result from a sample (result_json to be freed by deliver). */
static inline ds_action_result_t load_result(const char *name)
{
    char *json = ds_samples_load(name);
    TEST_ASSERT_NOT_NULL_MESSAGE(json, name);
    ds_action_result_t res;
    TEST_ASSERT_EQUAL(DS_MSG_ACTION_RESULT,
                      ds_proto_apply(&s_model, json, strlen(json), NULL, NULL, &res));
    free(json);
    return res;
}

/* The result of call i; like ds_app, a cancelled action's result does not reach cb. */
static inline void deliver(int i, ds_action_result_t *res)
{
    TEST_ASSERT_TRUE(i < s_fake.n);
    if (!s_fake.cancelled[i]) {
        s_fake.calls[i].cb(s_fake.calls[i].user, res);
    }
    free(res->result_json);
    res->result_json = NULL;
}

/* --- Touch ------------------------------------------------------------------------------ */

static lv_indev_t *s_indev;
static lv_point_t s_touch_point;
static lv_indev_state_t s_touch_state;

static inline void e7_touch_read(lv_indev_t *indev, lv_indev_data_t *data)
{
    (void)indev;
    data->point = s_touch_point;
    data->state = s_touch_state;
}

static inline void tap(lv_obj_t *obj)
{
    TEST_ASSERT_NOT_NULL(obj);
    lv_area_t a;
    lv_obj_get_coords(obj, &a);
    s_touch_point.x = (a.x1 + a.x2) / 2;
    s_touch_point.y = (a.y1 + a.y2) / 2;
    s_touch_state = LV_INDEV_STATE_PRESSED;
    lv_indev_read(s_indev);
    s_touch_state = LV_INDEV_STATE_RELEASED;
    lv_indev_read(s_indev);
}

/* --- Labels and geometry ------------------------------------------------------------------ */

static inline bool tree_visible(lv_obj_t *obj)
{
    for (lv_obj_t *o = obj; o != NULL; o = lv_obj_get_parent(o)) {
        if (lv_obj_is_hidden(o) || lv_obj_get_style_opa(o, LV_PART_MAIN) == LV_OPA_TRANSP) {
            return false;
        }
    }
    return true;
}

/* Visible labels under root whose text contains needle (exact: equal). */
static inline int count_labels(lv_obj_t *root, const char *needle, bool exact)
{
    int n = 0;
    if (lv_obj_check_type(root, &lv_label_class) && tree_visible(root)) {
        const char *text = lv_label_get_text(root);
        if (text != NULL && (exact ? strcmp(text, needle) == 0 : strstr(text, needle) != NULL)) {
            n++;
        }
    }
    uint32_t cnt = lv_obj_get_child_count(root);
    for (uint32_t i = 0; i < cnt; i++) {
        n += count_labels(lv_obj_get_child(root, (int32_t)i), needle, exact);
    }
    return n;
}

/* Like count_labels, but hidden labels too (content in object memory). */
static inline int count_all_labels(lv_obj_t *root, const char *needle)
{
    int n = 0;
    if (lv_obj_check_type(root, &lv_label_class)) {
        const char *text = lv_label_get_text(root);
        if (text != NULL && strstr(text, needle) != NULL) {
            n++;
        }
    }
    uint32_t cnt = lv_obj_get_child_count(root);
    for (uint32_t i = 0; i < cnt; i++) {
        n += count_all_labels(lv_obj_get_child(root, (int32_t)i), needle);
    }
    return n;
}

/* obj and all its descendants (hidden ones too). */
static inline int count_objects(lv_obj_t *obj)
{
    int n = 1;
    uint32_t cnt = lv_obj_get_child_count(obj);
    for (uint32_t i = 0; i < cnt; i++) {
        n += count_objects(lv_obj_get_child(obj, (int32_t)i));
    }
    return n;
}

static inline bool has_spinner(lv_obj_t *obj)
{
    if (lv_obj_check_type(obj, &lv_spinner_class) && !lv_obj_is_hidden(obj)) {
        return true;
    }
    for (uint32_t i = 0; i < lv_obj_get_child_count(obj); i++) {
        if (has_spinner(lv_obj_get_child(obj, (int32_t)i))) {
            return true;
        }
    }
    return false;
}

/*
 * Every visible object under obj lies within a; a scrolling container must lie within it,
 * its content may run past it (it scrolls).
 */
static inline void e7_assert_objects_within(lv_obj_t *obj, const lv_area_t *a, const char *what)
{
    if (!tree_visible(obj)) {
        return;
    }
    if (!lv_obj_check_type(obj, &lv_label_class) || lv_label_get_text(obj)[0] != '\0') {
        lv_area_t c;
        lv_obj_get_coords(obj, &c);
        char msg[256];
        snprintf(msg, sizeof(msg), "%s: %s \"%s\" (%d,%d)-(%d,%d) in (%d,%d)-(%d,%d)", what,
                 lv_obj_check_type(obj, &lv_label_class) ? "label" : "object",
                 lv_obj_check_type(obj, &lv_label_class) ? lv_label_get_text(obj) : "",
                 (int)c.x1, (int)c.y1, (int)c.x2, (int)c.y2, (int)a->x1, (int)a->y1, (int)a->x2,
                 (int)a->y2);
        TEST_ASSERT_TRUE_MESSAGE(c.x1 >= a->x1 && c.y1 >= a->y1 && c.x2 <= a->x2 && c.y2 <= a->y2,
                                 msg);
    }
    if (lv_obj_is_scrollable(obj) && lv_obj_get_scroll_dir(obj) == LV_DIR_VER) {
        return;
    }
    uint32_t cnt = lv_obj_get_child_count(obj);
    for (uint32_t i = 0; i < cnt; i++) {
        e7_assert_objects_within(lv_obj_get_child(obj, (int32_t)i), a, what);
    }
}

static inline void assert_within_box(lv_obj_t *box, const char *what)
{
    lv_obj_update_layout(box);
    lv_area_t a;
    lv_obj_get_coords(box, &a);
    uint32_t cnt = lv_obj_get_child_count(box);
    for (uint32_t i = 0; i < cnt; i++) {
        e7_assert_objects_within(lv_obj_get_child(box, (int32_t)i), &a, what);
    }
}

/* Snapshot of a widget's box after a render. */
static inline void snap(lv_obj_t *obj, const char *name)
{
    at_ms(1000);
    lv_obj_update_layout(lv_screen_active());
    TEST_ASSERT_TRUE_MESSAGE(ds_test_snapshot_check(obj, name), name);
}

/* --- setUp and tearDown --------------------------------------------------------------- */

/* Shell in layout mode with the types registered by reg, connected, session active. */
static inline void e7_set_up(void (*reg)(void))
{
    memset(&s_fake, 0, sizeof(s_fake));
    s_fake.fetch_ret = true;
    s_step_ms = 0;
    ds_platform_host_set_ms(0);
    ds_platform_host_set_epoch(EPOCH_0941);
    ds_model_init(&s_model);
    lv_display_t *disp = ds_test_display_create();
    TEST_ASSERT_NOT_NULL(disp);
    ds_theme_init(disp);
    ds_widget_registry_clear();
    reg();
    ds_ui_init_layout(disp, &s_e7_deps);
    s_indev = lv_indev_create();
    lv_indev_set_type(s_indev, LV_INDEV_TYPE_POINTER);
    lv_indev_set_read_cb(s_indev, e7_touch_read);
    s_touch_state = LV_INDEV_STATE_RELEASED;
}

static inline void e7_tear_down(void)
{
    /* Rounding mask cache: a full refresh before lv_deinit. */
    lv_obj_invalidate(lv_screen_active());
    lv_refr_now(NULL);
    lv_deinit();
    ds_model_deinit(&s_model);
}

#endif /* W_E7_SUPPORT_H */
