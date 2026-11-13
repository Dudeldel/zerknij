/*
 * Work widgets (layouts plan E6): jira, bitbucket and tasks. Behaviour ported from the Work
 * screen's tests (test_screens_a.c), plus sizes, several instances and layout changes with a
 * window and a pending action.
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
#include "ui/scr_layout.h"
#include "ui/w_bitbucket.h"
#include "ui/w_jira.h"
#include "ui/w_tasks.h"
#include "unity.h"

#define EPOCH_0941 1791272460 /* 2026-10-06 09:41 in Warsaw */
/* The Praca screen of the sample layout (topic_layout_ok.json). */
#define PRACA 2

/* The model is large: static only. */
static ds_model_t s_model;

/* --- Dependency fakes ------------------------------------------------------ */

static struct {
    int calls;
    char name[64];
    char params[2048];
    ds_ui_action_cb_t cb;
    void *user;
    uint32_t next_id;
    uint32_t last_id;
    int cancels;
    uint32_t cancelled_id;
    bool sync_error; /* cb immediately with an error, returns 0 (no connection) */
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
    s_fake.last_id = ++s_fake.next_id;
    return s_fake.last_id;
}

static void fake_cancel(uint32_t id)
{
    s_fake.cancels++;
    s_fake.cancelled_id = id;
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

/* Result from the action_result_*.json sample (through the parser, as in ds_app). */
static void deliver_sample(const char *name)
{
    char *json = ds_samples_load(name);
    TEST_ASSERT_NOT_NULL_MESSAGE(json, name);
    ds_action_result_t res;
    TEST_ASSERT_EQUAL(DS_MSG_ACTION_RESULT,
                      ds_proto_apply(&s_model, json, strlen(json), NULL, NULL, &res));
    free(json);
    TEST_ASSERT_NOT_NULL_MESSAGE(s_fake.cb, "no pending action");
    ds_ui_action_cb_t cb = s_fake.cb;
    s_fake.cb = NULL;
    cb(s_fake.user, &res);
    free(res.result_json);
}

/* --- Helpers ----------------------------------------------------------------- */

static void at_ms(uint32_t ms)
{
    ds_platform_host_set_ms(ms);
    ds_test_render();
}

/* A JSON message through the parser and change reporting (as in ds_app). */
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

/* A layout topic message with data written with ' for " (readability); static buffer. */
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

#define W(type, x, y, w, h, topics)                                                                \
    "{'type':'" type "','at':[" #x "," #y "],'size':[" #w "," #h "],'options':{},'topics':["       \
    topics "],'available':true,'reason':null}"
#define LAYOUT_HEAD "{'version':1,'grid':{'cols':6,'rows':4},'bar':[],'macros_screen':null,"
#define LAYOUT_TAIL ",'topics':['bitbucket','jira','tasks']}"

/* One screen with the given widgets. */
#define ONE_SCREEN(widgets)                                                                        \
    LAYOUT_HEAD "'screens':[{'name':'Praca','icon':'confirmation_number','color':'blue',"           \
                "'widgets':[" widgets "]}]" LAYOUT_TAIL

/* The active snapshot with the default layout (the sample's) and its data. */
static void start_default(void)
{
    ds_ui_connection(true);
    apply_sample("topic_layout_ok.json");
    apply_sample("snapshot_active.json");
    ds_ui_show_screen(PRACA, false);
    ds_test_render();
}

/* The snapshot (it brings the default layout and the data), then a layout of our own. */
static void start_with(const char *layout)
{
    ds_ui_connection(true);
    apply_sample("snapshot_active.json");
    apply_layout(layout);
    ds_test_render();
}

static void model_changed(const char *topic)
{
    ds_ui_model_changed(&s_model, ds_model_mask(&s_model, topic));
}

static lv_point_t center_of(lv_obj_t *obj)
{
    lv_area_t a;
    lv_obj_get_coords(obj, &a);
    lv_point_t p = {(a.x1 + a.x2) / 2, (a.y1 + a.y2) / 2};
    return p;
}

/* Touch pointer driven from the test. */
static lv_indev_t *s_indev;
static lv_point_t s_touch_point;
static lv_indev_state_t s_touch_state;

static void touch_read(lv_indev_t *indev, lv_indev_data_t *data)
{
    (void)indev;
    data->point = s_touch_point;
    data->state = s_touch_state;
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

/* The tile of the Praca screen (default layout) or the only one (single-widget layouts). */
static lv_obj_t *tile(int s)
{
    lv_obj_t *t = ds_carousel_tile(s);
    TEST_ASSERT_NOT_NULL(t);
    return t;
}

static void tap_ticket(void)
{
    tap(center_of(clickable_of(must_find(tile(PRACA), "Błąd zaokrąglenia", false))));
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
    ds_widget_register(ds_w_jira_type());
    ds_widget_register(ds_w_bitbucket_type());
    ds_widget_register(ds_w_tasks_type());
    ds_ui_init_layout(disp, &s_deps);
    s_indev = lv_indev_create();
    lv_indev_set_type(s_indev, LV_INDEV_TYPE_POINTER);
    lv_indev_set_read_cb(s_indev, touch_read);
    s_touch_state = LV_INDEV_STATE_RELEASED;
}

void tearDown(void)
{
    /* Rounding masks after lv_snapshot: a full refresh before lv_deinit. */
    lv_obj_invalidate(lv_screen_active());
    lv_refr_now(NULL);
    lv_deinit();
    ds_model_deinit(&s_model);
}

/* --- Types and snapshots -------------------------------------------------------- */

static void test_types_registered(void)
{
    const ds_widget_type_t *t[] = {ds_w_jira_type(), ds_w_bitbucket_type(), ds_w_tasks_type()};
    const char *names[] = {"jira", "bitbucket", "tasks"};
    for (int i = 0; i < 3; i++) {
        TEST_ASSERT_NOT_NULL(t[i]);
        TEST_ASSERT_EQUAL_STRING(names[i], t[i]->name);
        TEST_ASSERT_EQUAL_UINT8(2, t[i]->min_w);
        TEST_ASSERT_EQUAL_UINT8(3, t[i]->min_h);
        TEST_ASSERT_NOT_NULL(t[i]->create);
        TEST_ASSERT_NOT_NULL(t[i]->update);
        TEST_ASSERT_NOT_NULL(t[i]->destroy);
        TEST_ASSERT_EQUAL_PTR(t[i], ds_widget_find(names[i]));
    }
}

static void test_snapshot_default_layout(void)
{
    start_default();
    at_ms(1000);
    TEST_ASSERT_NOT_NULL(find_label(tile(PRACA), "DEMO-412", true));
    TEST_ASSERT_NOT_NULL(find_label(tile(PRACA), "Eksport CSV: kodowanie UTF-8", true));
    TEST_ASSERT_NOT_NULL(find_label(tile(PRACA), "Zapłacić za prąd", true));
    TEST_ASSERT_TRUE(ds_test_snapshot_check(lv_screen_active(), "w_work_default"));
}

/* One widget of a type at size w×h in the top left corner. */
#define SNAP(name, type, topic, w, h, snap)                                                        \
    static void name(void)                                                                         \
    {                                                                                              \
        start_with(ONE_SCREEN(W(type, 0, 0, w, h, "'" topic "'")));                               \
        at_ms(1000);                                                                               \
        TEST_ASSERT_TRUE(ds_test_snapshot_check(lv_screen_active(), snap));                        \
    }

SNAP(test_snapshot_jira_min, "jira", "jira", 2, 3, "w_jira_min")
SNAP(test_snapshot_jira_default, "jira", "jira", 2, 4, "w_jira_default")
SNAP(test_snapshot_jira_max, "jira", "jira", 6, 4, "w_jira_max")
SNAP(test_snapshot_bitbucket_min, "bitbucket", "bitbucket", 2, 3, "w_bitbucket_min")
SNAP(test_snapshot_bitbucket_default, "bitbucket", "bitbucket", 2, 4, "w_bitbucket_default")
SNAP(test_snapshot_bitbucket_max, "bitbucket", "bitbucket", 6, 4, "w_bitbucket_max")
SNAP(test_snapshot_tasks_min, "tasks", "tasks", 2, 3, "w_tasks_min")
SNAP(test_snapshot_tasks_default, "tasks", "tasks", 2, 4, "w_tasks_default")
SNAP(test_snapshot_tasks_max, "tasks", "tasks", 6, 4, "w_tasks_max")

static void test_snapshot_tasks_disabled(void)
{
    start_default();
    apply_sample("topic_tasks_disabled.json");
    at_ms(1000);
    TEST_ASSERT_NOT_NULL(find_label(tile(PRACA), "Wyłączone w configu", true));
    TEST_ASSERT_NULL(find_label(tile(PRACA), "Zapłacić za prąd", false));
    TEST_ASSERT_TRUE(ds_test_snapshot_check(lv_screen_active(), "w_tasks_disabled"));
}

/* --- Tasks ------------------------------------------------------------------------ */

static void test_task_complete_then_undo(void)
{
    start_default();
    lv_obj_t *row = clickable_of(must_find(tile(PRACA), "Zamówić prezent dla zespołu", true));
    tap(center_of(row));
    TEST_ASSERT_EQUAL_STRING("tasks.complete", s_fake.name);
    TEST_ASSERT_EQUAL_STRING("{\"id\":\"list1/task1\"}", s_fake.params);
    deliver(true, "{}", NULL);
    at_ms(300);
    lv_obj_t *toast = ds_toast_current();
    TEST_ASSERT_NOT_NULL(toast);
    lv_obj_t *undo = clickable_of(must_find(toast, "Cofnij", true));
    tap(center_of(undo));
    TEST_ASSERT_EQUAL(2, s_fake.calls);
    TEST_ASSERT_EQUAL_STRING("tasks.uncomplete", s_fake.name);
    TEST_ASSERT_EQUAL_STRING("{\"id\":\"list1/task1\"}", s_fake.params);
}

static void test_task_done_marks_row_and_undo_restores_it(void)
{
    start_default();
    tap(center_of(clickable_of(must_find(tile(PRACA), "Zamówić prezent dla zespołu", true))));
    deliver(true, "{}", NULL);
    at_ms(300);
    /* Checked off: a check icon, the row is no longer an action. */
    lv_obj_t *title = must_find(tile(PRACA), "Zamówić prezent dla zespołu", true);
    TEST_ASSERT_EQUAL(1, count_visible_exact(tile(PRACA), DS_ICON_CHECK));
    TEST_ASSERT_EQUAL(LV_TEXT_DECOR_STRIKETHROUGH,
                      lv_obj_get_style_text_decor(title, LV_PART_MAIN));
    tap(center_of(clickable_of(must_find(ds_toast_current(), "Cofnij", true))));
    s_fake.cb = NULL;
    TEST_ASSERT_EQUAL(0, count_visible_exact(tile(PRACA), DS_ICON_CHECK));
    title = must_find(tile(PRACA), "Zamówić prezent dla zespołu", true);
    TEST_ASSERT_EQUAL(LV_TEXT_DECOR_NONE, lv_obj_get_style_text_decor(title, LV_PART_MAIN));
}

static void test_task_complete_survives_list_refresh(void)
{
    start_default();
    lv_obj_t *row = clickable_of(must_find(tile(PRACA), "Zamówić prezent dla zespołu", true));
    tap(center_of(row));
    /* The task list refreshed before the result: "Cofnij" appears anyway. */
    apply_sample("topic_tasks_ok.json");
    TEST_ASSERT_EQUAL(0, s_fake.cancels);
    deliver(true, "{}", NULL);
    at_ms(300);
    TEST_ASSERT_TRUE(toast_has("Odhaczono"));
}

static void test_task_sync_error_rebuilds_list(void)
{
    start_default();
    s_fake.sync_error = true;
    lv_obj_t *row = clickable_of(must_find(tile(PRACA), "Zamówić prezent dla zespołu", true));
    tap(center_of(row));
    at_ms(300);
    TEST_ASSERT_TRUE(toast_has("Brak połączenia z daemonem"));
    /* List rebuilt: the row is active again. */
    row = clickable_of(must_find(tile(PRACA), "Zamówić prezent dla zespołu", true));
    TEST_ASSERT_FALSE(lv_obj_has_state(row, LV_STATE_DISABLED));
    s_fake.sync_error = false;
    tap(center_of(row));
    TEST_ASSERT_EQUAL(2, s_fake.calls);
}

static void test_tasks_state_reset_when_data_lost(void)
{
    start_default();
    tap(center_of(clickable_of(must_find(tile(PRACA), "Zamówić prezent dla zespołu", true))));
    uint32_t id = s_fake.last_id;
    apply_sample("snapshot_locked.json");
    TEST_ASSERT_EQUAL(1, s_fake.cancels);
    TEST_ASSERT_EQUAL(id, s_fake.cancelled_id);
    apply_sample("snapshot_active.json");
    lv_obj_t *row = clickable_of(must_find(tile(PRACA), "Zamówić prezent dla zespołu", true));
    TEST_ASSERT_FALSE(lv_obj_has_state(row, LV_STATE_DISABLED));
    tap(center_of(row));
    TEST_ASSERT_EQUAL(2, s_fake.calls);
}

static void test_undo_after_data_lost_does_nothing(void)
{
    start_default();
    tap(center_of(clickable_of(must_find(tile(PRACA), "Zamówić prezent dla zespołu", true))));
    deliver(true, "{}", NULL);
    at_ms(300);
    lv_obj_t *undo = clickable_of(must_find(ds_toast_current(), "Cofnij", true));
    /* The tasks went away (lock): "Cofnij" for an old task must not act. */
    apply_sample("snapshot_locked.json");
    int before = s_fake.calls;
    if (ds_toast_current() != NULL) {
        tap(center_of(undo));
    }
    TEST_ASSERT_EQUAL(before, s_fake.calls);
}

/* --- Jira ------------------------------------------------------------------------ */

static void test_jira_ticket_transitions(void)
{
    start_default();
    tap_ticket();
    TEST_ASSERT_TRUE(ds_modal_is_open());
    TEST_ASSERT_EQUAL(0, s_fake.calls);
    ds_test_render();

    lv_obj_t *change = clickable_of(must_find(lv_screen_active(), "Zmień status", true));
    tap(center_of(change));
    TEST_ASSERT_EQUAL_STRING("jira.transitions", s_fake.name);
    TEST_ASSERT_EQUAL_STRING("{\"key\":\"DEMO-412\"}", s_fake.params);
    TEST_ASSERT_TRUE(lv_obj_has_state(change, LV_STATE_DISABLED));

    deliver_sample("action_result_ok.json");
    at_ms(1000);
    TEST_ASSERT_TRUE(ds_test_snapshot_check(lv_screen_active(), "w_jira_transitions"));
    TEST_ASSERT_NOT_NULL(find_label(lv_screen_active(), "Rozpocznij pracę", true));
    TEST_ASSERT_NOT_NULL(find_label(lv_screen_active(), "Zakończ", true));
    TEST_ASSERT_EQUAL(3, count_labels_any(lv_screen_active(), "→ "));
    lv_obj_t *second = clickable_of(must_find(lv_screen_active(), "Do przeglądu", true));
    tap(center_of(second));
    TEST_ASSERT_EQUAL(2, s_fake.calls);
    TEST_ASSERT_EQUAL_STRING("jira.transition", s_fake.name);
    TEST_ASSERT_EQUAL_STRING("{\"key\":\"DEMO-412\",\"transition_id\":\"21\"}", s_fake.params);
    deliver(true, "{\"key\":\"DEMO-412\",\"status\":\"Code review\"}", NULL);
    ds_test_render();
    TEST_ASSERT_FALSE(ds_modal_is_open());
}

static void test_jira_open_from_modal(void)
{
    start_default();
    tap_ticket();
    ds_test_render();
    tap(center_of(clickable_of(must_find(lv_screen_active(), "Otwórz", true))));
    TEST_ASSERT_EQUAL_STRING("jira.open", s_fake.name);
    TEST_ASSERT_EQUAL_STRING("{\"key\":\"DEMO-412\"}", s_fake.params);
}

static void test_modal_close_cancels_transitions(void)
{
    start_default();
    tap_ticket();
    ds_test_render();
    tap(center_of(clickable_of(must_find(lv_screen_active(), "Zmień status", true))));
    uint32_t id = s_fake.last_id;
    ds_modal_close();
    TEST_ASSERT_EQUAL(1, s_fake.cancels);
    TEST_ASSERT_EQUAL(id, s_fake.cancelled_id);
    ds_test_render();
    /* Removing the window content after closing does not cancel a second time. */
    TEST_ASSERT_EQUAL(1, s_fake.cancels);
}

static void test_ticket_modal_closes_when_issue_gone(void)
{
    start_default();
    tap_ticket();
    TEST_ASSERT_TRUE(ds_modal_is_open());
    /* Another ticket disappeared: the window stays. */
    DS_TM_JIRA(&s_model)->n_issues--;
    model_changed("jira");
    TEST_ASSERT_TRUE(ds_modal_is_open());
    /* DEMO-412 (the first) disappeared from issues: the window closes. */
    memmove(&DS_TM_JIRA(&s_model)->issues[0], &DS_TM_JIRA(&s_model)->issues[1],
            sizeof(DS_TM_JIRA(&s_model)->issues[0]) * (size_t)(DS_TM_JIRA(&s_model)->n_issues - 1));
    DS_TM_JIRA(&s_model)->n_issues--;
    model_changed("jira");
    TEST_ASSERT_FALSE(ds_modal_is_open());
}

static void test_change_status_inactive_during_transition(void)
{
    start_default();
    tap_ticket();
    ds_test_render();
    lv_obj_t *change = clickable_of(must_find(lv_screen_active(), "Zmień status", true));
    tap(center_of(change));
    deliver_sample("action_result_ok.json");
    ds_test_render();
    TEST_ASSERT_EQUAL(3, count_labels_any(lv_screen_active(), "→ "));
    lv_obj_t *second = clickable_of(must_find(lv_screen_active(), "Do przeglądu", true));
    lv_obj_scroll_to_view_recursive(second, LV_ANIM_OFF);
    ds_test_render();
    tap(center_of(second));
    TEST_ASSERT_EQUAL_STRING("jira.transition", s_fake.name);
    TEST_ASSERT_TRUE(lv_obj_has_state(change, LV_STATE_DISABLED));
    deliver(false, NULL, "Przejście niedozwolone");
    TEST_ASSERT_FALSE(lv_obj_has_state(change, LV_STATE_DISABLED));
    TEST_ASSERT_TRUE(ds_modal_is_open());
}

static void test_rebuild_keeps_scroll_position(void)
{
    start_default();
    lv_obj_t *list = lv_obj_get_parent(clickable_of(must_find(tile(PRACA), "DEMO-412", true)));
    lv_obj_scroll_to_y(list, 60, LV_ANIM_OFF);
    TEST_ASSERT_EQUAL(60, lv_obj_get_scroll_y(list));
    apply_sample("topic_jira_ok.json");
    TEST_ASSERT_NOT_NULL(find_label(tile(PRACA), "DEMO-412", true));
    TEST_ASSERT_EQUAL(60, lv_obj_get_scroll_y(list));
}

/* --- Bitbucket ------------------------------------------------------------------------ */

static void test_pr_row_opens_pr(void)
{
    start_default();
    tap(center_of(clickable_of(must_find(tile(PRACA), "Eksport CSV: kodowanie UTF-8", true))));
    TEST_ASSERT_EQUAL_STRING("bitbucket.open", s_fake.name);
    TEST_ASSERT_EQUAL_STRING("{\"id\":\"demo#56\"}", s_fake.params);
    deliver_sample("action_result_error.json");
    at_ms(300);
    TEST_ASSERT_TRUE(toast_has("Komputer jest zablokowany"));
}

static void test_bitbucket_empty_list(void)
{
    start_default();
    DS_TM_BITBUCKET(&s_model)->n_reviews = 0;
    model_changed("bitbucket");
    TEST_ASSERT_NOT_NULL(find_label(tile(PRACA), "Brak PR-ów do przeglądu", true));
}

/* --- Refresh --------------------------------------------------------------------------- */

static void test_long_press_column_header_refreshes(void)
{
    start_default();
    long_press(center_of(must_find(tile(PRACA), "Bitbucket", true)));
    TEST_ASSERT_EQUAL_STRING("source.refresh", s_fake.name);
    TEST_ASSERT_EQUAL_STRING("{\"topic\":\"bitbucket\"}", s_fake.params);
}

static void test_long_press_row_refreshes_without_action(void)
{
    start_default();
    long_press(center_of(clickable_of(must_find(tile(PRACA), "Błąd zaokrąglenia", false))));
    TEST_ASSERT_EQUAL(1, s_fake.calls);
    TEST_ASSERT_EQUAL_STRING("source.refresh", s_fake.name);
    TEST_ASSERT_EQUAL_STRING("{\"topic\":\"jira\"}", s_fake.params);
    TEST_ASSERT_FALSE(ds_modal_is_open());
    s_fake.cb = NULL;
    long_press(center_of(clickable_of(must_find(tile(PRACA), "Zapłacić za prąd", true))));
    TEST_ASSERT_EQUAL(2, s_fake.calls);
    TEST_ASSERT_EQUAL_STRING("{\"topic\":\"tasks\"}", s_fake.params);
}

static void test_refresh_uses_the_widgets_topic(void)
{
    /* The widget reads the topic from its layout entry, not a fixed name. */
    start_with(ONE_SCREEN(W("jira", 0, 0, 2, 4, "'jira'") "," W("tasks", 2, 0, 2, 4, "")));
    TEST_ASSERT_NOT_NULL(find_label(tile(0), "DEMO-412", true));
    /* A widget whose topic is off: its card says so and a long press sends nothing. */
    TEST_ASSERT_NOT_NULL(find_label(tile(0), "Wyłączone w configu", true));
    long_press(center_of(must_find(tile(0), "Wyłączone w configu", true)));
    TEST_ASSERT_EQUAL(0, s_fake.calls);
}

/* --- States ------------------------------------------------------------------------------ */

static const char *const k_secrets[] = {"DEMO-412", "Eksport CSV", "Zapłacić za prąd",
                                        "Zamówić prezent"};

static void assert_no_content(lv_obj_t *root)
{
    for (size_t i = 0; i < sizeof(k_secrets) / sizeof(k_secrets[0]); i++) {
        TEST_ASSERT_EQUAL_MESSAGE(0, count_labels_any(root, k_secrets[i]), k_secrets[i]);
    }
}

static void test_lock_clears_content(void)
{
    start_default();
    TEST_ASSERT_NOT_NULL(find_label(tile(PRACA), "DEMO-412", true));
    apply_sample("snapshot_locked.json");
    assert_no_content(tile(PRACA));
    apply_sample("snapshot_active.json");
    TEST_ASSERT_NOT_NULL(find_label(tile(PRACA), "DEMO-412", true));
}

static void test_disconnect_clears_content(void)
{
    start_default();
    ds_model_clear_content(&s_model);
    ds_ui_connection(false);
    assert_no_content(tile(PRACA));
}

static void test_stale_marks_every_widget(void)
{
    start_default();
    TEST_ASSERT_EQUAL(0, count_visible_exact(tile(PRACA), DS_ICON_HISTORY));
    ds_tm_meta(&s_model, "jira")->status = DS_ST_STALE;
    ds_tm_meta(&s_model, "bitbucket")->status = DS_ST_STALE;
    ds_tm_meta(&s_model, "tasks")->status = DS_ST_STALE;
    ds_ui_model_changed(&s_model, ds_model_mask(&s_model, "jira") |
                                      ds_model_mask(&s_model, "bitbucket") |
                                      ds_model_mask(&s_model, "tasks"));
    TEST_ASSERT_EQUAL(3, count_visible_exact(tile(PRACA), DS_ICON_HISTORY));
    /* Stale data stays visible. */
    TEST_ASSERT_NOT_NULL(find_label(tile(PRACA), "DEMO-412", true));
    ds_tm_meta(&s_model, "jira")->status = DS_ST_OK;
    model_changed("jira");
    TEST_ASSERT_EQUAL(2, count_visible_exact(tile(PRACA), DS_ICON_HISTORY));
}

static void test_error_shows_the_unavailable_card(void)
{
    start_default();
    ds_tm_meta(&s_model, "bitbucket")->status = DS_ST_ERROR;
    ds_text_copy(ds_tm_meta(&s_model, "bitbucket")->error,
                 sizeof(ds_tm_meta(&s_model, "bitbucket")->error), "Token wygasł");
    model_changed("bitbucket");
    TEST_ASSERT_NOT_NULL(find_label(tile(PRACA), "Token wygasł", true));
    TEST_ASSERT_NULL(find_label(tile(PRACA), "Eksport CSV: kodowanie UTF-8", false));
    ds_tm_meta(&s_model, "bitbucket")->status = DS_ST_OK;
    model_changed("bitbucket");
    TEST_ASSERT_NULL(find_label(tile(PRACA), "Token wygasł", true));
    TEST_ASSERT_NOT_NULL(find_label(tile(PRACA), "Eksport CSV: kodowanie UTF-8", true));
}

/* --- Several instances and layout changes ----------------------------------------------- */

static void test_two_jira_widgets_each_have_their_own_window(void)
{
    start_with(ONE_SCREEN(W("jira", 0, 0, 3, 4, "'jira'") "," W("jira", 3, 0, 3, 4, "'jira'")));
    /* Two columns with the same ticket: tap the one on the right. */
    int shown = count_labels_any(tile(0), "DEMO-412");
    TEST_ASSERT_EQUAL(2, shown);
    lv_obj_t *second = NULL;
    lv_obj_t *first = ds_scr_layout_box(0, 0);
    lv_obj_t *box2 = ds_scr_layout_box(0, 1);
    TEST_ASSERT_NOT_NULL(first);
    TEST_ASSERT_NOT_NULL(box2);
    second = must_find(box2, "Błąd zaokrąglenia", false);
    tap(center_of(clickable_of(second)));
    TEST_ASSERT_TRUE(ds_modal_is_open());
    ds_test_render();
    tap(center_of(clickable_of(must_find(lv_screen_active(), "Zmień status", true))));
    TEST_ASSERT_EQUAL_STRING("jira.transitions", s_fake.name);
    /* Opening a ticket in the first one closes the window of the second (its action goes). */
    /* (The window covers the widget, so the row gets the click event directly.) */
    lv_obj_send_event(clickable_of(must_find(first, "Błąd zaokrąglenia", false)),
                      LV_EVENT_SHORT_CLICKED, NULL);
    TEST_ASSERT_EQUAL(1, s_fake.cancels);
    TEST_ASSERT_TRUE(ds_modal_is_open());
    ds_test_render();
    tap(center_of(clickable_of(must_find(lv_screen_active(), "Otwórz", true))));
    TEST_ASSERT_EQUAL_STRING("jira.open", s_fake.name);
}

static void test_layout_change_with_window_and_pending_action(void)
{
    start_default();
    /* A pending task action, then a ticket window with a pending transitions action. */
    tap(center_of(clickable_of(must_find(tile(PRACA), "Zamówić prezent dla zespołu", true))));
    TEST_ASSERT_EQUAL_STRING("tasks.complete", s_fake.name);
    tap_ticket();
    ds_test_render();
    tap(center_of(clickable_of(must_find(lv_screen_active(), "Zmień status", true))));
    TEST_ASSERT_EQUAL_STRING("jira.transitions", s_fake.name);
    /* A different layout: both widgets go, the window closes, both actions are cancelled. */
    apply_layout(ONE_SCREEN(W("bitbucket", 0, 0, 2, 4, "'bitbucket'")));
    TEST_ASSERT_FALSE(ds_modal_is_open());
    TEST_ASSERT_EQUAL(2, s_fake.cancels);
    ds_test_render();
    TEST_ASSERT_NOT_NULL(find_label(tile(0), "Eksport CSV: kodowanie UTF-8", true));
    /* A late result of a cancelled action must not be delivered by the app: nothing to do. */
}

static void test_undo_outlives_its_widget(void)
{
    start_default();
    tap(center_of(clickable_of(must_find(tile(PRACA), "Zamówić prezent dla zespołu", true))));
    deliver(true, "{}", NULL);
    at_ms(300);
    lv_obj_t *undo = clickable_of(must_find(ds_toast_current(), "Cofnij", true));
    /* The layout changes while "Cofnij" is on the screen: the widget is destroyed. */
    apply_layout(ONE_SCREEN(W("bitbucket", 0, 0, 2, 4, "'bitbucket'")));
    TEST_ASSERT_NOT_NULL(ds_toast_current());
    tap(center_of(undo));
    TEST_ASSERT_EQUAL(2, s_fake.calls);
    TEST_ASSERT_EQUAL_STRING("tasks.uncomplete", s_fake.name);
    TEST_ASSERT_EQUAL_STRING("{\"id\":\"list1/task1\"}", s_fake.params);
}

static void test_layout_change_drops_a_pending_uncomplete_result(void)
{
    start_default();
    tap(center_of(clickable_of(must_find(tile(PRACA), "Zamówić prezent dla zespołu", true))));
    deliver(true, "{}", NULL);
    at_ms(300);
    tap(center_of(clickable_of(must_find(ds_toast_current(), "Cofnij", true))));
    TEST_ASSERT_EQUAL_STRING("tasks.uncomplete", s_fake.name);
    apply_layout(ONE_SCREEN(W("bitbucket", 0, 0, 2, 4, "'bitbucket'")));
    /* The result arrives after the widget is gone: an error still reaches the user. */
    deliver(false, NULL, "Nie udało się cofnąć");
    at_ms(600);
    TEST_ASSERT_TRUE(toast_has("Nie udało się cofnąć"));
}

static void test_widgets_in_a_bigger_layout_than_their_minimum(void)
{
    /* Every size from the minimum to the maximum draws without a crash. */
    static const struct {
        int w, h;
    } sizes[] = {{2, 3}, {3, 3}, {2, 4}, {4, 4}, {6, 3}, {6, 4}};
    for (size_t i = 0; i < sizeof(sizes) / sizeof(sizes[0]); i++) {
        char json[1024];
        snprintf(json, sizeof(json),
                 LAYOUT_HEAD "'screens':[{'name':'Praca','icon':'home','color':'blue','widgets':["
                             "{'type':'jira','at':[0,0],'size':[%d,%d],'options':{},"
                             "'topics':['jira'],'available':true,'reason':null}]}]" LAYOUT_TAIL,
                 sizes[i].w, sizes[i].h);
        if (i == 0) {
            ds_ui_connection(true);
            apply_sample("snapshot_active.json");
        }
        apply_layout(json);
        ds_test_render();
        TEST_ASSERT_NOT_NULL(find_label(tile(0), "DEMO-412", true));
    }
}

int main(void)
{
    UNITY_BEGIN();
    RUN_TEST(test_types_registered);
    RUN_TEST(test_snapshot_default_layout);
    RUN_TEST(test_snapshot_jira_min);
    RUN_TEST(test_snapshot_jira_default);
    RUN_TEST(test_snapshot_jira_max);
    RUN_TEST(test_snapshot_bitbucket_min);
    RUN_TEST(test_snapshot_bitbucket_default);
    RUN_TEST(test_snapshot_bitbucket_max);
    RUN_TEST(test_snapshot_tasks_min);
    RUN_TEST(test_snapshot_tasks_default);
    RUN_TEST(test_snapshot_tasks_max);
    RUN_TEST(test_snapshot_tasks_disabled);
    RUN_TEST(test_task_complete_then_undo);
    RUN_TEST(test_task_done_marks_row_and_undo_restores_it);
    RUN_TEST(test_task_complete_survives_list_refresh);
    RUN_TEST(test_task_sync_error_rebuilds_list);
    RUN_TEST(test_tasks_state_reset_when_data_lost);
    RUN_TEST(test_undo_after_data_lost_does_nothing);
    RUN_TEST(test_jira_ticket_transitions);
    RUN_TEST(test_jira_open_from_modal);
    RUN_TEST(test_modal_close_cancels_transitions);
    RUN_TEST(test_ticket_modal_closes_when_issue_gone);
    RUN_TEST(test_change_status_inactive_during_transition);
    RUN_TEST(test_rebuild_keeps_scroll_position);
    RUN_TEST(test_pr_row_opens_pr);
    RUN_TEST(test_bitbucket_empty_list);
    RUN_TEST(test_long_press_column_header_refreshes);
    RUN_TEST(test_long_press_row_refreshes_without_action);
    RUN_TEST(test_refresh_uses_the_widgets_topic);
    RUN_TEST(test_lock_clears_content);
    RUN_TEST(test_disconnect_clears_content);
    RUN_TEST(test_stale_marks_every_widget);
    RUN_TEST(test_error_shows_the_unavailable_card);
    RUN_TEST(test_two_jira_widgets_each_have_their_own_window);
    RUN_TEST(test_layout_change_with_window_and_pending_action);
    RUN_TEST(test_undo_outlives_its_widget);
    RUN_TEST(test_layout_change_drops_a_pending_uncomplete_result);
    RUN_TEST(test_widgets_in_a_bigger_layout_than_their_minimum);
    return UNITY_END();
}
