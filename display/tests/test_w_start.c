/*
 * Start widgets (layouts plan E4): meeting_next, meetings_today, weather_now and
 * weather_hours, ported from the former Start screen's tests.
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
#include "ds_test_model.h"
#include "model/ds_model.h"
#include "model/ds_proto.h"
#include "model/ds_text.h"
#include "ui/ds_carousel.h"
#include "ui/ds_modal.h"
#include "ui/ds_theme.h"
#include "ui/ds_toast.h"
#include "ui/ds_ui.h"
#include "ui/ds_widget.h"
#include "ui/ds_widgets_all.h"
#include "ui/scr_layout.h"
#include "ui/w_meeting_next.h"
#include "ui/w_meetings_today.h"
#include "ui/w_weather_hours.h"
#include "ui/w_weather_now.h"
#include "unity.h"

#define EPOCH_0941 1791272460 /* 2026-10-06 09:41 in Warsaw */

/* The model is about 270 KB: static only. */
static ds_model_t s_model;

/* --- Action fakes ------------------------------------------------------------------ */

static struct {
    int calls;
    char name[64];
    char params[2048];
    ds_ui_action_cb_t cb;
    void *user;
    uint32_t next_id;
    int cancels;
    bool sync_error; /* cb immediately with an error, returns 0 (like ds_app without a connection) */
} s_fake;

static uint32_t fake_action(const char *name, const char *params_json, ds_ui_action_cb_t cb,
                            void *user)
{
    s_fake.calls++;
    ds_text_copy(s_fake.name, sizeof(s_fake.name), name);
    ds_text_copy(s_fake.params, sizeof(s_fake.params), params_json != NULL ? params_json : "");
    if (s_fake.sync_error) {
        ds_action_result_t res;
        memset(&res, 0, sizeof(res));
        ds_text_copy(res.error_code, sizeof(res.error_code), "unavailable");
        ds_text_copy(res.error_message, sizeof(res.error_message), "Brak połączenia z daemonem");
        cb(user, &res);
        s_fake.cb = NULL;
        return 0;
    }
    s_fake.cb = cb;
    s_fake.user = user;
    return ++s_fake.next_id;
}

static void fake_cancel(uint32_t id)
{
    (void)id;
    s_fake.cancels++;
    /* As ds_app: a cancelled action never delivers its result. */
    s_fake.cb = NULL;
}

static bool fake_fetch_art(ds_ui_http_cb_t cb, void *user)
{
    (void)cb;
    (void)user;
    return false;
}

static const ds_ui_deps_t s_deps = {fake_action, fake_cancel, fake_fetch_art};

/* Result of the last fake action: ok with result_json (may be NULL) or an error. */
static void deliver(bool ok, const char *result_json, const char *error_message)
{
    TEST_ASSERT_NOT_NULL_MESSAGE(s_fake.cb, "no pending action");
    ds_action_result_t res;
    memset(&res, 0, sizeof(res));
    res.ok = ok;
    char *json = NULL;
    if (result_json != NULL) {
        size_t n = strlen(result_json);
        json = malloc(n + 1);
        TEST_ASSERT_NOT_NULL(json);
        memcpy(json, result_json, n + 1);
    }
    res.result_json = json;
    if (!ok) {
        ds_text_copy(res.error_code, sizeof(res.error_code), "failed");
        ds_text_copy(res.error_message, sizeof(res.error_message),
                     error_message != NULL ? error_message : "");
    }
    ds_ui_action_cb_t cb = s_fake.cb;
    s_fake.cb = NULL;
    cb(s_fake.user, &res);
    free(json);
}

/* --- Model and layout helpers ------------------------------------------------------- */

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
}

static void apply_sample(const char *name)
{
    char *json = ds_samples_load(name);
    TEST_ASSERT_NOT_NULL_MESSAGE(json, name);
    apply_json(json);
    free(json);
}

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

/* One widget entry written to out (the topic follows from the type). */
static void widget_json(char *out, size_t cap, const char *type, int x, int y, int w, int h)
{
    const char *topic = strncmp(type, "weather", 7) == 0 ? "'weather'" : "'calendar'";
    snprintf(out, cap,
             "{'type':'%s','at':[%d,%d],'size':[%d,%d],'options':{},'topics':[%s],"
             "'available':true,'reason':null}",
             type, x, y, w, h, topic);
}

/* The same without its topic: the layout lists none for the widget (the topic is off). */
static void widget_json_off(char *out, size_t cap, const char *type, int x, int y, int w, int h)
{
    snprintf(out, cap,
             "{'type':'%s','at':[%d,%d],'size':[%d,%d],'options':{},'topics':[],"
             "'available':true,'reason':null}",
             type, x, y, w, h);
}

/* A layout of one screen with the given widgets (comma-separated entries). */
static void apply_widgets(const char *widgets)
{
    static char buf[4096];
    snprintf(buf, sizeof(buf),
             "{'version':1,'grid':{'cols':6,'rows':4},'bar':[],'macros_screen':null,"
             "'screens':[{'name':'Start','icon':'schedule','color':'orange','widgets':[%s]}],"
             "'topics':['calendar','weather']}",
             widgets);
    apply_layout(buf);
}

static void apply_one(const char *type, int w, int h)
{
    char e[512];
    widget_json(e, sizeof(e), type, 0, 0, w, h);
    apply_widgets(e);
}

/*
 * The four Start widgets in 3×2 quarters, weather_hours included (the default layout has
 * weather_now 3×4 with the hours instead: layout_default_start in test_default_layout).
 */
static void apply_start_quarters(void)
{
    char all[2048];
    char e[512];
    all[0] = '\0';
    static const struct {
        const char *type;
        int x, y;
    } k_default[] = {{"meeting_next", 0, 0},
                     {"meetings_today", 0, 2},
                     {"weather_now", 3, 0},
                     {"weather_hours", 3, 2}};
    for (int i = 0; i < 4; i++) {
        widget_json(e, sizeof(e), k_default[i].type, k_default[i].x, k_default[i].y, 3, 2);
        if (i > 0) {
            strcat(all, ",");
        }
        strcat(all, e);
    }
    apply_widgets(all);
}

static void model_changed(const char *topic)
{
    ds_ui_model_changed(&s_model, ds_model_mask(&s_model, topic));
}

static lv_obj_t *box(int index)
{
    lv_obj_t *b = ds_scr_layout_box(0, index);
    TEST_ASSERT_NOT_NULL(b);
    return b;
}

/* --- Tree helpers ------------------------------------------------------------------- */

static bool tree_visible(lv_obj_t *obj)
{
    for (lv_obj_t *o = obj; o != NULL; o = lv_obj_get_parent(o)) {
        if (lv_obj_is_hidden(o)) {
            return false;
        }
    }
    return true;
}

/* First visible label under root with text equal to needle (exact) or containing it. */
static lv_obj_t *find_label(lv_obj_t *root, const char *needle, bool exact)
{
    if (lv_obj_check_type(root, &lv_label_class) && tree_visible(root)) {
        const char *text = lv_label_get_text(root);
        if (text != NULL && (exact ? strcmp(text, needle) == 0 : strstr(text, needle) != NULL)) {
            return root;
        }
    }
    uint32_t cnt = lv_obj_get_child_count(root);
    for (uint32_t i = 0; i < cnt; i++) {
        lv_obj_t *found = find_label(lv_obj_get_child(root, (int32_t)i), needle, exact);
        if (found != NULL) {
            return found;
        }
    }
    return NULL;
}

/* Number of labels under root (hidden too) with text containing needle. */
static int count_labels_any(lv_obj_t *root, const char *needle)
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
        n += count_labels_any(lv_obj_get_child(root, (int32_t)i), needle);
    }
    return n;
}

static int count_visible_exact(lv_obj_t *root, const char *text)
{
    int n = 0;
    if (lv_obj_check_type(root, &lv_label_class) && tree_visible(root) &&
        strcmp(lv_label_get_text(root), text) == 0) {
        n++;
    }
    uint32_t cnt = lv_obj_get_child_count(root);
    for (uint32_t i = 0; i < cnt; i++) {
        n += count_visible_exact(lv_obj_get_child(root, (int32_t)i), text);
    }
    return n;
}

static lv_obj_t *must_find(lv_obj_t *root, const char *needle, bool exact)
{
    lv_obj_t *l = find_label(root, needle, exact);
    TEST_ASSERT_NOT_NULL_MESSAGE(l, needle);
    return l;
}

/* Nearest ancestor (or the object itself) that is clickable. */
static lv_obj_t *clickable_of(lv_obj_t *obj)
{
    for (lv_obj_t *o = obj; o != NULL; o = lv_obj_get_parent(o)) {
        if (lv_obj_is_clickable(o)) {
            return o;
        }
    }
    return NULL;
}

static bool toast_has(const char *needle)
{
    lv_obj_t *t = ds_toast_current();
    return t != NULL && find_label(t, needle, false) != NULL;
}

/* --- Touch --------------------------------------------------------------------------- */

static lv_indev_t *s_indev;
static lv_point_t s_touch_point;
static lv_indev_state_t s_touch_state;

static void touch_read(lv_indev_t *indev, lv_indev_data_t *data)
{
    (void)indev;
    data->point = s_touch_point;
    data->state = s_touch_state;
}

static lv_point_t center_of(lv_obj_t *obj)
{
    lv_area_t a;
    lv_obj_get_coords(obj, &a);
    lv_point_t p = {(a.x1 + a.x2) / 2, (a.y1 + a.y2) / 2};
    return p;
}

static void tap(lv_point_t p)
{
    s_touch_point = p;
    s_touch_state = LV_INDEV_STATE_PRESSED;
    lv_indev_read(s_indev);
    s_touch_state = LV_INDEV_STATE_RELEASED;
    lv_indev_read(s_indev);
}

/* Long press: pressed for 600 ms (LVGL threshold 400 ms). */
static void long_press(lv_point_t p)
{
    uint32_t now = ds_platform_ms();
    s_touch_point = p;
    s_touch_state = LV_INDEV_STATE_PRESSED;
    lv_indev_read(s_indev);
    ds_platform_host_set_ms(now + 600);
    lv_indev_read(s_indev);
    s_touch_state = LV_INDEV_STATE_RELEASED;
    lv_indev_read(s_indev);
}

/* --- Fixture ------------------------------------------------------------------------- */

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

/* Data of the samples: layout first (it adds the calendar slot), then the topics. */
static void load_data(void)
{
    apply_sample("topic_clock_ok.json");
    apply_sample("topic_calendar_ok.json");
    apply_sample("topic_weather_ok.json");
}

void setUp(void)
{
    memset(&s_fake, 0, sizeof(s_fake));
    ds_platform_host_set_ms(0);
    ds_platform_host_set_epoch(EPOCH_0941);
    ds_model_init(&s_model);
    lv_display_t *disp = ds_test_display_create();
    TEST_ASSERT_NOT_NULL(disp);
    ds_theme_init(disp);
    ds_widget_registry_clear();
    ds_widget_register(ds_w_meeting_next_type());
    ds_widget_register(ds_w_meetings_today_type());
    ds_widget_register(ds_w_weather_now_type());
    ds_widget_register(ds_w_weather_hours_type());
    ds_ui_init(disp, &s_deps);
    s_indev = lv_indev_create();
    lv_indev_set_type(s_indev, LV_INDEV_TYPE_POINTER);
    lv_indev_set_read_cb(s_indev, touch_read);
    s_touch_state = LV_INDEV_STATE_RELEASED;
    ds_ui_connection(true);
    apply_session("active");
}

void tearDown(void)
{
    /* Rounding masks after lv_snapshot: a full refresh before lv_deinit. */
    lv_obj_invalidate(lv_screen_active());
    lv_refr_now(NULL);
    lv_deinit();
    ds_model_deinit(&s_model);
}

/* Shifts a calendar event by days. */
static void shift_event(uint8_t i, int days)
{
    DS_TM_CALENDAR(&s_model)->events[i].start += (int64_t)days * 86400;
    DS_TM_CALENDAR(&s_model)->events[i].end += (int64_t)days * 86400;
    DS_TM_CALENDAR(&s_model)->events[i].ongoing = false;
}

static void quarters_screen(void)
{
    apply_start_quarters();
    load_data();
    at_ms(1000);
}

#define NEXT 0
#define TODAY 1
#define WX_NOW 2
#define WX_HOURS 3

/* --- Registration -------------------------------------------------------------------- */

static void test_registered_types(void)
{
    ds_widget_registry_clear();
    ds_widget_register_all();
    static const struct {
        const char *name;
        int min_w, min_h;
    } k_types[] = {{"meeting_next", 3, 2},
                   {"meetings_today", 3, 2},
                   {"weather_now", 3, 2},
                   {"weather_hours", 3, 2}};
    for (size_t i = 0; i < sizeof(k_types) / sizeof(k_types[0]); i++) {
        const ds_widget_type_t *t = ds_widget_find(k_types[i].name);
        TEST_ASSERT_NOT_NULL_MESSAGE(t, k_types[i].name);
        TEST_ASSERT_EQUAL_INT(k_types[i].min_w, t->min_w);
        TEST_ASSERT_EQUAL_INT(k_types[i].min_h, t->min_h);
    }
    /* The countdown and the past part of the list depend on the clock. */
    TEST_ASSERT_EQUAL_STRING("clock", ds_widget_find("meeting_next")->extra_topics[0]);
    TEST_ASSERT_EQUAL_STRING("clock", ds_widget_find("meetings_today")->extra_topics[0]);
}

/* --- Snapshots ------------------------------------------------------------------------ */

static void test_snapshot_quarters_screen(void)
{
    quarters_screen();
    TEST_ASSERT_NOT_NULL(find_label(box(NEXT), "Przegląd architektury", true));
    TEST_ASSERT_NOT_NULL(find_label(box(NEXT), "za 1 h 19 min", true));
    TEST_ASSERT_NOT_NULL(find_label(box(TODAY), "5 spotkań", true));
    TEST_ASSERT_NOT_NULL(find_label(box(WX_NOW), "Pochmurno", true));
    TEST_ASSERT_NOT_NULL(find_label(box(WX_HOURS), "Najbliższe godziny", true));
    TEST_ASSERT_TRUE(ds_test_snapshot_check(lv_screen_active(), "w_start_quarters"));
}

static void snapshot_one(const char *type, int w, int h, const char *name)
{
    apply_one(type, w, h);
    load_data();
    at_ms(1000);
    TEST_ASSERT_TRUE(ds_test_snapshot_check(lv_screen_active(), name));
}

static void test_snapshot_meeting_next(void)
{
    snapshot_one("meeting_next", 3, 2, "w_meeting_next_min");
}

static void test_snapshot_meeting_next_max(void)
{
    snapshot_one("meeting_next", 6, 2, "w_meeting_next_max");
}

static void test_snapshot_meeting_next_none(void)
{
    apply_one("meeting_next", 3, 2);
    load_data();
    DS_TM_CALENDAR(&s_model)->n_events = 0;
    DS_TM_CALENDAR(&s_model)->next_id[0] = '\0';
    model_changed("calendar");
    at_ms(1000);
    TEST_ASSERT_NOT_NULL(find_label(box(0), "Brak spotkań dziś", true));
    TEST_ASSERT_NULL(find_label(box(0), "Dołącz", true));
    TEST_ASSERT_TRUE(ds_test_snapshot_check(lv_screen_active(), "w_meeting_next_none"));
}

static void test_snapshot_meeting_next_tomorrow(void)
{
    apply_one("meeting_next", 3, 2);
    load_data();
    for (uint8_t i = 0; i < DS_TM_CALENDAR(&s_model)->n_events; i++) {
        shift_event(i, 1);
    }
    ds_text_copy(DS_TM_CALENDAR(&s_model)->next_id, sizeof(DS_TM_CALENDAR(&s_model)->next_id),
                 "ev-001");
    model_changed("calendar");
    at_ms(1000);
    TEST_ASSERT_NOT_NULL(find_label(box(0), "jutro", true));
    TEST_ASSERT_NOT_NULL(find_label(box(0), "Daily zespołu", true));
    TEST_ASSERT_NOT_NULL(find_label(box(0), "Dołącz", true));
    TEST_ASSERT_TRUE(ds_test_snapshot_check(lv_screen_active(), "w_meeting_next_tomorrow"));
}

static void test_snapshot_meetings_today(void)
{
    snapshot_one("meetings_today", 3, 2, "w_meetings_today_min");
}

static void test_snapshot_meetings_today_max(void)
{
    snapshot_one("meetings_today", 6, 4, "w_meetings_today_max");
}

static void test_snapshot_meetings_today_none(void)
{
    apply_one("meetings_today", 3, 2);
    load_data();
    DS_TM_CALENDAR(&s_model)->n_events = 0;
    DS_TM_CALENDAR(&s_model)->next_id[0] = '\0';
    model_changed("calendar");
    at_ms(1000);
    TEST_ASSERT_NOT_NULL(find_label(box(0), "Brak spotkań dziś", true));
    TEST_ASSERT_TRUE(ds_test_snapshot_check(lv_screen_active(), "w_meetings_today_none"));
}

static void test_snapshot_weather_now(void)
{
    snapshot_one("weather_now", 3, 2, "w_weather_now_min");
}

static void test_snapshot_weather_now_3x3(void)
{
    snapshot_one("weather_now", 3, 3, "w_weather_now_3x3");
}

static void test_snapshot_weather_now_3x4(void)
{
    snapshot_one("weather_now", 3, 4, "w_weather_now_3x4");
}

static void test_snapshot_weather_now_max(void)
{
    snapshot_one("weather_now", 6, 4, "w_weather_now_max");
}

static void test_snapshot_weather_hours(void)
{
    snapshot_one("weather_hours", 3, 2, "w_weather_hours_min");
}

static void test_snapshot_weather_hours_max(void)
{
    snapshot_one("weather_hours", 6, 2, "w_weather_hours_max");
}

/* --- Every size draws inside its box ---------------------------------------------------- */

/* Visible objects under obj lie inside area; a scrolling list is checked as a whole only. */
static void assert_inside(lv_obj_t *obj, const lv_area_t *area, const char *what)
{
    if (lv_obj_is_hidden(obj)) {
        return;
    }
    lv_area_t a;
    lv_obj_get_coords(obj, &a);
    char msg[96];
    snprintf(msg, sizeof(msg), "%s: object %d,%d..%d,%d outside %d,%d..%d,%d", what, (int)a.x1,
             (int)a.y1, (int)a.x2, (int)a.y2, (int)area->x1, (int)area->y1, (int)area->x2,
             (int)area->y2);
    TEST_ASSERT_TRUE_MESSAGE(a.x1 >= area->x1 && a.y1 >= area->y1 && a.x2 <= area->x2 &&
                                 a.y2 <= area->y2,
                             msg);
    if (lv_obj_is_scrollable(obj)) {
        return;
    }
    uint32_t cnt = lv_obj_get_child_count(obj);
    for (uint32_t i = 0; i < cnt; i++) {
        assert_inside(lv_obj_get_child(obj, (int32_t)i), area, what);
    }
}

/* Fills the longest titles and descriptions the model takes (every text at its limit). */
static void make_texts_long(void)
{
    char longtext[DS_STR_NAME];
    for (size_t i = 0; i + 1 < sizeof(longtext); i++) {
        longtext[i] = (i % 8 == 7) ? ' ' : (char)('W');
    }
    longtext[sizeof(longtext) - 1] = '\0';
    ds_calendar_t *cal = DS_TM_CALENDAR(&s_model);
    for (uint8_t i = 0; i < cal->n_events; i++) {
        ds_text_copy(cal->events[i].title, sizeof(cal->events[i].title), longtext);
    }
    ds_text_copy(DS_TM_WEATHER(&s_model)->description, sizeof(DS_TM_WEATHER(&s_model)->description),
                 longtext);
    DS_TM_WEATHER(&s_model)->temp_c = -12.4;
    DS_TM_WEATHER(&s_model)->apparent_c = -19.6;
    DS_TM_WEATHER(&s_model)->wind_kmh = 123.0;
    model_changed("calendar");
    model_changed("weather");
}

static void test_every_size_draws_inside_the_box(void)
{
    static const struct {
        const char *type;
        int max_w, max_h;
    } k_types[] = {{"meeting_next", 6, 2},
                   {"meetings_today", 6, 4},
                   {"weather_now", 6, 4},
                   {"weather_hours", 6, 2}};
    /* The calendar slot exists once a layout lists it: layout first, then the data. */
    apply_start_quarters();
    load_data();
    /* Twice: the samples, then the longest texts (titles, description, wide numbers). */
    for (int variant = 0; variant < 2; variant++) {
        if (variant == 1) {
            make_texts_long();
        }
        for (size_t t = 0; t < sizeof(k_types) / sizeof(k_types[0]); t++) {
            for (int w = 3; w <= k_types[t].max_w; w++) {
                for (int h = 2; h <= k_types[t].max_h; h++) {
                    char what[64];
                    snprintf(what, sizeof(what), "%s %dx%d%s", k_types[t].type, w, h,
                             variant == 1 ? " long" : "");
                    apply_one(k_types[t].type, w, h);
                    at_ms(1000 + (uint32_t)(variant * 1000 + t * 100 + w * 10 + h));
                    lv_obj_update_layout(lv_screen_active());
                    lv_area_t area;
                    lv_obj_get_coords(box(0), &area);
                    int32_t cell_w = 118 * w + 12 * (w - 1);
                    int32_t cell_h = 82 * h + 12 * (h - 1);
                    TEST_ASSERT_EQUAL_INT32_MESSAGE(cell_w, lv_area_get_width(&area), what);
                    TEST_ASSERT_EQUAL_INT32_MESSAGE(cell_h, lv_area_get_height(&area), what);
                    TEST_ASSERT_NOT_NULL_MESSAGE(lv_obj_get_child(box(0), 0), what);
                    assert_inside(box(0), &area, what);
                }
            }
        }
    }
}

/* --- Join (meeting_next) ----------------------------------------------------------------- */

static void test_join_button_runs_meet_join(void)
{
    quarters_screen();
    lv_obj_t *btn = clickable_of(must_find(box(NEXT), "Dołącz", true));
    tap(center_of(btn));
    TEST_ASSERT_EQUAL(1, s_fake.calls);
    TEST_ASSERT_EQUAL_STRING("meet.join", s_fake.name);
    TEST_ASSERT_EQUAL_STRING("{\"event_id\":\"ev-002\"}", s_fake.params);
    TEST_ASSERT_TRUE(lv_obj_has_state(btn, LV_STATE_DISABLED));

    /* While in progress a second tap sends nothing. */
    tap(center_of(btn));
    TEST_ASSERT_EQUAL(1, s_fake.calls);

    deliver(true, "{\"autojoin\":false}", NULL);
    TEST_ASSERT_FALSE(lv_obj_has_state(btn, LV_STATE_DISABLED));
    at_ms(1300);
    TEST_ASSERT_TRUE(toast_has("Otwarto spotkanie"));
}

static void test_join_autojoin_true_without_toast(void)
{
    quarters_screen();
    lv_obj_t *btn = clickable_of(must_find(box(NEXT), "Dołącz", true));
    tap(center_of(btn));
    deliver(true, "{\"autojoin\":true}", NULL);
    at_ms(1300);
    TEST_ASSERT_FALSE(lv_obj_has_state(btn, LV_STATE_DISABLED));
    TEST_ASSERT_NULL(ds_toast_current());
}

static void test_join_sync_error_shows_toast_and_unblocks(void)
{
    quarters_screen();
    s_fake.sync_error = true;
    lv_obj_t *btn = clickable_of(must_find(box(NEXT), "Dołącz", true));
    tap(center_of(btn));
    TEST_ASSERT_EQUAL(1, s_fake.calls);
    TEST_ASSERT_FALSE(lv_obj_has_state(btn, LV_STATE_DISABLED));
    at_ms(1300);
    TEST_ASSERT_TRUE(toast_has("Brak połączenia z daemonem"));
}

static void test_join_survives_clock_update(void)
{
    quarters_screen();
    lv_obj_t *btn = clickable_of(must_find(box(NEXT), "Dołącz", true));
    tap(center_of(btn));
    /* The clock does not interrupt the button's action every minute. */
    DS_TM_CLOCK(&s_model)->epoch += 60;
    ds_text_copy(DS_TM_CLOCK(&s_model)->time, sizeof(DS_TM_CLOCK(&s_model)->time), "09:42");
    model_changed("clock");
    TEST_ASSERT_EQUAL(0, s_fake.cancels);
    TEST_ASSERT_NOT_NULL(find_label(box(NEXT), "za 1 h 18 min", true));
    deliver(true, "{\"autojoin\":false}", NULL);
    TEST_ASSERT_FALSE(lv_obj_has_state(btn, LV_STATE_DISABLED));
}

static void test_join_hidden_without_meet_link(void)
{
    quarters_screen();
    DS_TM_CALENDAR(&s_model)->events[1].has_meet = false;
    model_changed("calendar");
    TEST_ASSERT_NULL(find_label(box(NEXT), "Dołącz", true));
    /* The today list keeps its row, without the action. */
    tap(center_of(must_find(box(TODAY), "Przegląd architektury", true)));
    TEST_ASSERT_EQUAL(0, s_fake.calls);
}

/* --- Today's rows (meetings_today) ------------------------------------------------------- */

static void test_today_row_joins_meeting(void)
{
    quarters_screen();
    lv_obj_t *row = clickable_of(must_find(box(TODAY), "Daily zespołu", true));
    tap(center_of(row));
    TEST_ASSERT_EQUAL(1, s_fake.calls);
    TEST_ASSERT_EQUAL_STRING("meet.join", s_fake.name);
    TEST_ASSERT_EQUAL_STRING("{\"event_id\":\"ev-001\"}", s_fake.params);
    TEST_ASSERT_TRUE(lv_obj_has_state(row, LV_STATE_DISABLED));
    /* The clock refreshes only the row states: the action continues. */
    DS_TM_CLOCK(&s_model)->epoch += 60;
    model_changed("clock");
    TEST_ASSERT_EQUAL(0, s_fake.cancels);
    TEST_ASSERT_EQUAL_PTR(row, clickable_of(must_find(box(TODAY), "Daily zespołu", true)));
    TEST_ASSERT_TRUE(lv_obj_has_state(row, LV_STATE_DISABLED));
    deliver(true, "{\"autojoin\":false}", NULL);
    TEST_ASSERT_FALSE(lv_obj_has_state(row, LV_STATE_DISABLED));
    at_ms(1300);
    TEST_ASSERT_TRUE(toast_has("Otwarto spotkanie"));
}

static void test_today_row_join_error_toast(void)
{
    quarters_screen();
    /* 1:1 is below the visible rows of a 3×2 widget: scroll to it. */
    lv_obj_t *label = must_find(box(TODAY), "Rozmowa 1:1", true);
    lv_obj_scroll_to_view(label, LV_ANIM_OFF);
    lv_obj_update_layout(lv_screen_active());
    tap(center_of(clickable_of(label)));
    TEST_ASSERT_EQUAL_STRING("{\"event_id\":\"ev-003\"}", s_fake.params);
    deliver(false, NULL, "Chrome nie odpowiada");
    at_ms(1300);
    TEST_ASSERT_TRUE(toast_has("Chrome nie odpowiada"));
}

static void test_today_row_without_meet_does_nothing(void)
{
    quarters_screen();
    DS_TM_CALENDAR(&s_model)->events[0].has_meet = false;
    DS_TM_CALENDAR(&s_model)->events[1].id[0] = '\0';
    model_changed("calendar");
    tap(center_of(must_find(box(TODAY), "Daily zespołu", true)));
    tap(center_of(must_find(box(TODAY), "Przegląd architektury", true)));
    TEST_ASSERT_EQUAL(0, s_fake.calls);
}

static void test_long_press_today_row_refreshes_calendar(void)
{
    quarters_screen();
    long_press(center_of(must_find(box(TODAY), "Daily zespołu", true)));
    TEST_ASSERT_EQUAL(1, s_fake.calls);
    TEST_ASSERT_EQUAL_STRING("source.refresh", s_fake.name);
    TEST_ASSERT_EQUAL_STRING("{\"topic\":\"calendar\"}", s_fake.params);
}

static void test_today_lists_only_todays_meetings(void)
{
    quarters_screen();
    /* The daemon's calendar reaches 24 h ahead: the last two are tomorrow. */
    shift_event(3, 1);
    shift_event(4, 1);
    model_changed("calendar");
    TEST_ASSERT_NOT_NULL(find_label(box(TODAY), "3 spotkania", true));
    TEST_ASSERT_NULL(find_label(box(TODAY), "Retrospektywa sprintu", true));
    TEST_ASSERT_NULL(find_label(box(TODAY), "Szkolenie: bezpieczeństwo", true));
    TEST_ASSERT_NOT_NULL(find_label(box(NEXT), "za 1 h 19 min", true));
}

static void test_clock_only_restyles_today_rows(void)
{
    quarters_screen();
    lv_obj_t *row = lv_obj_get_parent(must_find(box(TODAY), "Daily zespołu", true));
    TEST_ASSERT_EQUAL(1, count_visible_exact(box(TODAY), "trwa"));
    /* 10:05: Daily (09:30-10:00) past, without "trwa"; rows are the same objects. */
    DS_TM_CLOCK(&s_model)->epoch += 24 * 60;
    ds_text_copy(DS_TM_CLOCK(&s_model)->time, sizeof(DS_TM_CLOCK(&s_model)->time), "10:05");
    model_changed("clock");
    TEST_ASSERT_EQUAL_PTR(row, lv_obj_get_parent(must_find(box(TODAY), "Daily zespołu", true)));
    TEST_ASSERT_EQUAL(0, count_visible_exact(box(TODAY), "trwa"));
    TEST_ASSERT_NOT_NULL(find_label(box(NEXT), "za 55 min", true));
}

static void test_rebuild_keeps_scroll_position(void)
{
    quarters_screen();
    lv_obj_t *list = lv_obj_get_parent(clickable_of(must_find(box(TODAY), "Daily zespołu", true)));
    lv_obj_scroll_to_y(list, 20, LV_ANIM_OFF);
    TEST_ASSERT_EQUAL(20, lv_obj_get_scroll_y(list));
    apply_sample("topic_calendar_ok.json");
    TEST_ASSERT_NOT_NULL(find_label(box(TODAY), "Daily zespołu", true));
    TEST_ASSERT_EQUAL(20, lv_obj_get_scroll_y(list));
}

/* --- Countdown and states of the next meeting ---------------------------------------------- */

static void test_next_meeting_countdown_variants(void)
{
    quarters_screen();
    /* In 25 min. */
    DS_TM_CLOCK(&s_model)->epoch = DS_TM_CALENDAR(&s_model)->events[1].start - 25 * 60;
    model_changed("clock");
    TEST_ASSERT_NOT_NULL(find_label(box(NEXT), "za 25 min", true));
    /* In progress. */
    DS_TM_CLOCK(&s_model)->epoch = DS_TM_CALENDAR(&s_model)->events[1].start + 60;
    model_changed("clock");
    TEST_ASSERT_NOT_NULL(find_label(box(NEXT), "trwa", true));
    /* Whole hours. */
    DS_TM_CLOCK(&s_model)->epoch = DS_TM_CALENDAR(&s_model)->events[1].start - 2 * 3600;
    model_changed("clock");
    TEST_ASSERT_NOT_NULL(find_label(box(NEXT), "za 2 h", true));
}

static void test_no_next_meeting_but_more_today(void)
{
    quarters_screen();
    DS_TM_CALENDAR(&s_model)->next_id[0] = '\0';
    model_changed("calendar");
    TEST_ASSERT_NOT_NULL(find_label(box(NEXT), "Brak kolejnych spotkań dziś", true));
    TEST_ASSERT_NULL(find_label(box(NEXT), "Dołącz", true));
}

/* --- Weather ------------------------------------------------------------------------------ */

static void test_weather_now_content(void)
{
    quarters_screen();
    TEST_ASSERT_NOT_NULL(find_label(box(WX_NOW), "13°", true));
    TEST_ASSERT_NOT_NULL(find_label(box(WX_NOW), "Pochmurno", true));
    TEST_ASSERT_NOT_NULL(find_label(box(WX_NOW), "Odczuwalna 12°", true));
    TEST_ASSERT_NOT_NULL(find_label(box(WX_NOW), "10° / 16°", true));
    TEST_ASSERT_NOT_NULL(find_label(box(WX_NOW), "70%", true));
    TEST_ASSERT_NOT_NULL(find_label(box(WX_NOW), "15 km/h", true));
    /* The hours belong to weather_hours at 3×2. */
    TEST_ASSERT_NULL(find_label(box(WX_NOW), "Najbliższe godziny", true));
    TEST_ASSERT_NOT_NULL(find_label(box(WX_HOURS), "10:00", true));
    TEST_ASSERT_NOT_NULL(find_label(box(WX_HOURS), "14°", true));
}

static void test_weather_now_unknown_precipitation(void)
{
    quarters_screen();
    DS_TM_WEATHER(&s_model)->today.has_precip_prob_pct = false;
    model_changed("weather");
    TEST_ASSERT_NOT_NULL(find_label(box(WX_NOW), "–", true));
    TEST_ASSERT_NULL(find_label(box(WX_NOW), "70%", true));
}

static void test_weather_now_hours_only_when_tall(void)
{
    load_data();
    apply_one("weather_now", 3, 3);
    TEST_ASSERT_NULL(find_label(box(0), "Najbliższe godziny", true));
    apply_one("weather_now", 3, 4);
    TEST_ASSERT_NOT_NULL(find_label(box(0), "Najbliższe godziny", true));
    TEST_ASSERT_NOT_NULL(find_label(box(0), "10:00", true));
    /* A new forecast refreshes the strip. */
    DS_TM_WEATHER(&s_model)->hours[0].temp_c = 21.0;
    model_changed("weather");
    TEST_ASSERT_NOT_NULL(find_label(box(0), "21°", true));
}

static void test_stale_marks_weather_and_calendar(void)
{
    quarters_screen();
    TEST_ASSERT_EQUAL(0, count_visible_exact(box(WX_NOW), DS_ICON_HISTORY));
    TEST_ASSERT_EQUAL(0, count_visible_exact(box(WX_HOURS), DS_ICON_HISTORY));
    ds_tm_meta(&s_model, "weather")->status = DS_ST_STALE;
    model_changed("weather");
    TEST_ASSERT_EQUAL(1, count_visible_exact(box(WX_NOW), DS_ICON_HISTORY));
    TEST_ASSERT_EQUAL(1, count_visible_exact(box(WX_HOURS), DS_ICON_HISTORY));
    TEST_ASSERT_EQUAL(0, count_visible_exact(box(NEXT), DS_ICON_HISTORY));
    ds_tm_meta(&s_model, "calendar")->status = DS_ST_STALE;
    model_changed("calendar");
    TEST_ASSERT_EQUAL(1, count_visible_exact(box(NEXT), DS_ICON_HISTORY));
    /* The data stays while stale. */
    TEST_ASSERT_NOT_NULL(find_label(box(NEXT), "Przegląd architektury", true));
    TEST_ASSERT_NOT_NULL(find_label(box(WX_NOW), "Pochmurno", true));
    ds_tm_meta(&s_model, "weather")->status = DS_ST_OK;
    model_changed("weather");
    TEST_ASSERT_EQUAL(0, count_visible_exact(box(WX_NOW), DS_ICON_HISTORY));
}

static void test_long_press_weather_refreshes_weather(void)
{
    quarters_screen();
    long_press(center_of(must_find(box(WX_NOW), "Pochmurno", true)));
    TEST_ASSERT_EQUAL(1, s_fake.calls);
    TEST_ASSERT_EQUAL_STRING("source.refresh", s_fake.name);
    TEST_ASSERT_EQUAL_STRING("{\"topic\":\"weather\"}", s_fake.params);
    s_fake.cb = NULL;
    long_press(center_of(must_find(box(WX_HOURS), "Najbliższe godziny", true)));
    TEST_ASSERT_EQUAL(2, s_fake.calls);
    TEST_ASSERT_EQUAL_STRING("{\"topic\":\"weather\"}", s_fake.params);
}

/* --- Unavailable topics ------------------------------------------------------------------- */

static void test_calendar_unavailable_shows_grey_card(void)
{
    quarters_screen();
    ds_topic_meta_t *meta = ds_tm_meta(&s_model, "calendar");
    meta->status = DS_ST_ERROR;
    ds_text_copy(meta->error, sizeof(meta->error), "Brak dostępu do kalendarza");
    model_changed("calendar");
    for (int i = NEXT; i <= TODAY; i++) {
        TEST_ASSERT_NOT_NULL(find_label(box(i), "Kalendarz", true));
        TEST_ASSERT_NOT_NULL(find_label(box(i), "Brak dostępu do kalendarza", true));
        TEST_ASSERT_NULL(find_label(box(i), "Przegląd architektury", true));
        TEST_ASSERT_NULL(find_label(box(i), "Daily zespołu", true));
    }
    TEST_ASSERT_NULL(find_label(box(NEXT), "Dołącz", true));
    /* Disabled in the config, then back. */
    meta->status = DS_ST_DISABLED;
    model_changed("calendar");
    TEST_ASSERT_NOT_NULL(find_label(box(NEXT), "Wyłączone w configu", true));
    TEST_ASSERT_NULL(find_label(box(NEXT), "Brak dostępu do kalendarza", true));
    apply_sample("topic_calendar_ok.json");
    TEST_ASSERT_NULL(find_label(box(NEXT), "Wyłączone w configu", true));
    TEST_ASSERT_NOT_NULL(find_label(box(NEXT), "Przegląd architektury", true));
    TEST_ASSERT_NOT_NULL(find_label(box(TODAY), "Daily zespołu", true));
}

static void test_weather_unavailable_shows_grey_card(void)
{
    quarters_screen();
    ds_topic_meta_t *meta = ds_tm_meta(&s_model, "weather");
    meta->status = DS_ST_ERROR;
    ds_text_copy(meta->error, sizeof(meta->error), "Open-Meteo nie odpowiada");
    model_changed("weather");
    for (int i = WX_NOW; i <= WX_HOURS; i++) {
        TEST_ASSERT_NOT_NULL(find_label(box(i), "Pogoda", true));
        TEST_ASSERT_NOT_NULL(find_label(box(i), "Open-Meteo nie odpowiada", true));
        TEST_ASSERT_NULL(find_label(box(i), "Pochmurno", true));
        TEST_ASSERT_NULL(find_label(box(i), "10:00", true));
    }
    apply_sample("topic_weather_ok.json");
    TEST_ASSERT_NULL(find_label(box(WX_NOW), "Open-Meteo nie odpowiada", true));
    TEST_ASSERT_NOT_NULL(find_label(box(WX_NOW), "Pochmurno", true));
    TEST_ASSERT_NOT_NULL(find_label(box(WX_HOURS), "10:00", true));
}

/* --- Privacy -------------------------------------------------------------------------------- */

static const char *const k_secrets[] = {"Przegląd architektury", "Daily zespołu",
                                        "Rozmowa 1:1", "Retrospektywa sprintu"};

static void assert_no_meetings(lv_obj_t *root)
{
    for (size_t i = 0; i < sizeof(k_secrets) / sizeof(k_secrets[0]); i++) {
        TEST_ASSERT_EQUAL_MESSAGE(0, count_labels_any(root, k_secrets[i]), k_secrets[i]);
    }
}

static void test_lock_clears_calendar_widgets(void)
{
    quarters_screen();
    apply_sample("snapshot_locked.json");
    ds_test_render();
    assert_no_meetings(box(NEXT));
    assert_no_meetings(box(TODAY));
    TEST_ASSERT_NULL(find_label(box(NEXT), "Dołącz", true));
    TEST_ASSERT_NULL(find_label(box(TODAY), "spotkań", false));
    /* The weather is visible while locked (the daemon's lock policy), and stays. */
    TEST_ASSERT_EQUAL(1, count_labels_any(box(WX_NOW), "Pochmurno"));
    /* A tap on a cleared row sends nothing. */
    tap(center_of(box(TODAY)));
    TEST_ASSERT_EQUAL(0, s_fake.calls);
}

static void test_disconnect_clears_calendar_widgets(void)
{
    quarters_screen();
    /* Like ds_app on disconnect: model cleared, then the report. */
    ds_model_clear_content(&s_model);
    ds_model_reset_topic(&s_model, "session");
    ds_ui_connection(false);
    at_ms(1500);
    assert_no_meetings(box(NEXT));
    assert_no_meetings(box(TODAY));
    TEST_ASSERT_NULL(find_label(box(NEXT), "Dołącz", true));
}

static void test_unlock_without_new_data_shows_nothing(void)
{
    quarters_screen();
    apply_sample("snapshot_locked.json");
    apply_session("active");
    at_ms(1500);
    assert_no_meetings(box(NEXT));
    assert_no_meetings(box(TODAY));
    /* The snapshot after unlock brings the calendar back. */
    apply_sample("topic_calendar_ok.json");
    TEST_ASSERT_NOT_NULL(find_label(box(NEXT), "Przegląd architektury", true));
}

/* --- Several instances, layout changes ----------------------------------------------------- */

static void test_two_instances_of_a_type(void)
{
    char a[512];
    char b[512];
    char both[1100];
    widget_json(a, sizeof(a), "meetings_today", 0, 0, 3, 2);
    widget_json(b, sizeof(b), "meetings_today", 3, 0, 3, 2);
    snprintf(both, sizeof(both), "%s,%s", a, b);
    apply_widgets(both);
    load_data();
    at_ms(1000);
    TEST_ASSERT_NOT_NULL(find_label(box(0), "Daily zespołu", true));
    TEST_ASSERT_NOT_NULL(find_label(box(1), "Daily zespołu", true));
    /* Each row acts on its own: only the tapped one is busy. */
    lv_obj_t *r0 = clickable_of(must_find(box(0), "Daily zespołu", true));
    lv_obj_t *r1 = clickable_of(must_find(box(1), "Daily zespołu", true));
    TEST_ASSERT_NOT_EQUAL(r0, r1);
    tap(center_of(r1));
    TEST_ASSERT_TRUE(lv_obj_has_state(r1, LV_STATE_DISABLED));
    TEST_ASSERT_FALSE(lv_obj_has_state(r0, LV_STATE_DISABLED));
    /* A new meeting list reaches both. */
    shift_event(3, 1);
    shift_event(4, 1);
    model_changed("calendar");
    TEST_ASSERT_NOT_NULL(find_label(box(0), "3 spotkania", true));
    TEST_ASSERT_NOT_NULL(find_label(box(1), "3 spotkania", true));
    s_fake.cb = NULL;
}

static void test_layout_change_with_modal_and_pending_action(void)
{
    quarters_screen();
    /* A pending join and an open window while the layout changes. */
    tap(center_of(clickable_of(must_find(box(NEXT), "Dołącz", true))));
    TEST_ASSERT_EQUAL(1, s_fake.calls);
    lv_obj_t *content = ds_modal_open("Okno");
    TEST_ASSERT_NOT_NULL(content);
    apply_one("weather_now", 6, 4);
    TEST_ASSERT_FALSE(ds_modal_is_open());
    /* The widget is gone and its action cancelled: ds_app then never delivers the result
     * (the fake dropped the callback on cancel), so no toast can come for the dead widget. */
    TEST_ASSERT_EQUAL(1, s_fake.cancels);
    TEST_ASSERT_NULL(s_fake.cb);
    at_ms(1500);
    TEST_ASSERT_NULL(ds_toast_current());
    TEST_ASSERT_NOT_NULL(find_label(box(0), "Pochmurno", true));
    /* And again, back to the default layout, then a lock and an unlock. */
    apply_start_quarters();
    apply_sample("snapshot_locked.json");
    apply_start_quarters();
    apply_session("active");
    apply_sample("topic_calendar_ok.json");
    at_ms(2000);
    TEST_ASSERT_NOT_NULL(find_label(box(WX_NOW), "Pochmurno", true));
}

/* --- A topic that is off, and unrelated changes ---------------------------------------------- */

static void test_topic_off_draws_an_empty_card(void)
{
    static const char *const k_types[] = {"meeting_next", "meetings_today", "weather_now",
                                          "weather_hours"};
    for (size_t i = 0; i < sizeof(k_types) / sizeof(k_types[0]); i++) {
        char e[512];
        widget_json_off(e, sizeof(e), k_types[i], 0, 0, 3, 2);
        apply_widgets(e);
        load_data();
        at_ms(1000 + (uint32_t)i * 10);
        const ds_layout_t *l = ds_model_layout(&s_model);
        TEST_ASSERT_NULL(ds_layout_widget_topic(l, &l->screens[0].widgets[0], 0));
        /* The widget is drawn (a card), without any data. */
        TEST_ASSERT_NOT_NULL_MESSAGE(lv_obj_get_child(box(0), 0), k_types[i]);
        assert_no_meetings(box(0));
        TEST_ASSERT_EQUAL_MESSAGE(0, count_labels_any(box(0), "Pochmurno"), k_types[i]);
        TEST_ASSERT_NULL_MESSAGE(find_label(box(0), "Dołącz", true), k_types[i]);
        TEST_ASSERT_NULL_MESSAGE(find_label(box(0), "10:00", true), k_types[i]);
        /* Changes of the topics it does not read, a clock tick, a lock: no crash. */
        model_changed("calendar");
        model_changed("weather");
        model_changed("clock");
        apply_sample("snapshot_locked.json");
        apply_session("active");
        TEST_ASSERT_NULL_MESSAGE(find_label(box(0), "Przegląd architektury", true), k_types[i]);
    }
}

static void test_weather_change_does_not_rebuild_calendar_widgets(void)
{
    quarters_screen();
    lv_obj_t *today_row = lv_obj_get_parent(must_find(box(TODAY), "Daily zespołu", true));
    lv_obj_t *title = must_find(box(NEXT), "Przegląd architektury", true);
    lv_obj_t *hour = lv_obj_get_parent(must_find(box(WX_HOURS), "10:00", true));
    apply_sample("topic_weather_ok.json");
    TEST_ASSERT_EQUAL_PTR(today_row, lv_obj_get_parent(must_find(box(TODAY), "Daily zespołu", true)));
    TEST_ASSERT_EQUAL_PTR(title, must_find(box(NEXT), "Przegląd architektury", true));
    /* The weather strip was rebuilt (it does follow the weather). */
    TEST_ASSERT_NOT_EQUAL(hour, lv_obj_get_parent(must_find(box(WX_HOURS), "10:00", true)));
    /* And the other way round: a calendar change leaves the weather widgets alone. */
    hour = lv_obj_get_parent(must_find(box(WX_HOURS), "10:00", true));
    lv_obj_t *temp = must_find(box(WX_NOW), "13°", true);
    apply_sample("topic_calendar_ok.json");
    TEST_ASSERT_EQUAL_PTR(hour, lv_obj_get_parent(must_find(box(WX_HOURS), "10:00", true)));
    TEST_ASSERT_EQUAL_PTR(temp, must_find(box(WX_NOW), "13°", true));
}

int main(void)
{
    UNITY_BEGIN();
    RUN_TEST(test_registered_types);
    RUN_TEST(test_snapshot_quarters_screen);
    RUN_TEST(test_snapshot_meeting_next);
    RUN_TEST(test_snapshot_meeting_next_max);
    RUN_TEST(test_snapshot_meeting_next_none);
    RUN_TEST(test_snapshot_meeting_next_tomorrow);
    RUN_TEST(test_snapshot_meetings_today);
    RUN_TEST(test_snapshot_meetings_today_max);
    RUN_TEST(test_snapshot_meetings_today_none);
    RUN_TEST(test_snapshot_weather_now);
    RUN_TEST(test_snapshot_weather_now_3x3);
    RUN_TEST(test_snapshot_weather_now_3x4);
    RUN_TEST(test_snapshot_weather_now_max);
    RUN_TEST(test_snapshot_weather_hours);
    RUN_TEST(test_snapshot_weather_hours_max);
    RUN_TEST(test_every_size_draws_inside_the_box);
    RUN_TEST(test_join_button_runs_meet_join);
    RUN_TEST(test_join_autojoin_true_without_toast);
    RUN_TEST(test_join_sync_error_shows_toast_and_unblocks);
    RUN_TEST(test_join_survives_clock_update);
    RUN_TEST(test_join_hidden_without_meet_link);
    RUN_TEST(test_today_row_joins_meeting);
    RUN_TEST(test_today_row_join_error_toast);
    RUN_TEST(test_today_row_without_meet_does_nothing);
    RUN_TEST(test_long_press_today_row_refreshes_calendar);
    RUN_TEST(test_today_lists_only_todays_meetings);
    RUN_TEST(test_clock_only_restyles_today_rows);
    RUN_TEST(test_rebuild_keeps_scroll_position);
    RUN_TEST(test_next_meeting_countdown_variants);
    RUN_TEST(test_no_next_meeting_but_more_today);
    RUN_TEST(test_weather_now_content);
    RUN_TEST(test_weather_now_unknown_precipitation);
    RUN_TEST(test_weather_now_hours_only_when_tall);
    RUN_TEST(test_stale_marks_weather_and_calendar);
    RUN_TEST(test_long_press_weather_refreshes_weather);
    RUN_TEST(test_calendar_unavailable_shows_grey_card);
    RUN_TEST(test_weather_unavailable_shows_grey_card);
    RUN_TEST(test_lock_clears_calendar_widgets);
    RUN_TEST(test_disconnect_clears_calendar_widgets);
    RUN_TEST(test_unlock_without_new_data_shows_nothing);
    RUN_TEST(test_two_instances_of_a_type);
    RUN_TEST(test_layout_change_with_modal_and_pending_action);
    RUN_TEST(test_topic_off_draws_an_empty_card);
    RUN_TEST(test_weather_change_does_not_rebuild_calendar_widgets);
    return UNITY_END();
}
