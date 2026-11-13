/* Start, Communication and Work screens (task 10): scr_* snapshots and touch. */
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#include "app/ds_app.h"
#include "assets/ds_icons.h"
#include "ds_fake_net.h"
#include "ds_platform.h"
#include "ds_samples.h"
#include "ds_test_display.h"
#include "model/ds_model.h"
#include "model/ds_proto.h"
#include "model/ds_text.h"
#include "ui/ds_carousel.h"
#include "ui/ds_modal.h"
#include "ui/ds_theme.h"
#include "ui/ds_toast.h"
#include "ui/ds_ui.h"
#include "ui/scr_comm.h"
#include "ui/ds_widgets.h"
#include "ui/scr_start.h"
#include "ui/scr_util.h"
#include "ui/scr_work.h"
#include "ds_test_model.h"
#include "unity.h"

#define EPOCH_0941 1791272460 /* 2026-10-06 09:41 in Warsaw */

/* The model is about 270 KB: static only. */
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
    if (kind == DS_MSG_EVENT) {
        ds_ui_event(&ev);
    }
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
    ds_test_render();
}

/* A model change in the test (e.g. an empty list) reported as from ds_app. */
static void model_changed(ds_topic_t t)
{
    ds_ui_model_changed(&s_model, DS_TM_BIT(&s_model, t));
}

static void show(ds_screen_t s)
{
    ds_ui_show_screen(s, false);
    ds_test_render();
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

static lv_obj_t *tile(ds_screen_t s)
{
    return ds_carousel_tile(s);
}

void setUp(void)
{
    memset(&s_fake, 0, sizeof(s_fake));
    ds_platform_host_set_ms(0);
    ds_platform_host_set_epoch(EPOCH_0941);
    ds_model_deinit(&s_model);
    ds_tm_model_init_all(&s_model);
    lv_display_t *disp = ds_test_display_create();
    TEST_ASSERT_NOT_NULL(disp);
    ds_theme_init(disp);
    ds_ui_register_screen(DS_SCR_START, ds_scr_start_ops());
    ds_ui_register_screen(DS_SCR_COMM, ds_scr_comm_ops());
    ds_ui_register_screen(DS_SCR_WORK, ds_scr_work_ops());
    ds_ui_init(disp, &s_deps);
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
}

/* --- Snapshots --------------------------------------------------------------- */

static void test_snapshot_start(void)
{
    start_active();
    at_ms(1000);
    TEST_ASSERT_NOT_NULL(find_label(tile(DS_SCR_START), "Przegląd architektury", true));
    TEST_ASSERT_NOT_NULL(find_label(tile(DS_SCR_START), "za 1 h 19 min", true));
    TEST_ASSERT_TRUE(ds_test_snapshot_check(lv_screen_active(), "scr_start"));
}

static void test_snapshot_start_no_meetings(void)
{
    start_active();
    DS_TM_CALENDAR(&s_model)->n_events = 0;
    DS_TM_CALENDAR(&s_model)->next_id[0] = '\0';
    model_changed(DS_T_CALENDAR);
    at_ms(1000);
    TEST_ASSERT_NOT_NULL(find_label(tile(DS_SCR_START), "Brak spotkań dziś", true));
    TEST_ASSERT_NULL(find_label(tile(DS_SCR_START), "Dołącz", true));
    TEST_ASSERT_TRUE(ds_test_snapshot_check(lv_screen_active(), "scr_start_no_meetings"));
}

static void test_snapshot_comm(void)
{
    start_active();
    show(DS_SCR_COMM);
    at_ms(1000);
    TEST_ASSERT_EQUAL(DS_SCR_COMM, ds_ui_current_screen());
    TEST_ASSERT_NOT_NULL(find_label(tile(DS_SCR_COMM), "Faktura do akceptacji", true));
    TEST_ASSERT_TRUE(ds_test_snapshot_check(lv_screen_active(), "scr_comm"));
}

static void test_snapshot_comm_mail_stale(void)
{
    start_active();
    apply_sample("topic_mail_stale.json");
    show(DS_SCR_COMM);
    at_ms(1000);
    TEST_ASSERT_NOT_NULL(find_label(tile(DS_SCR_COMM), "Faktura do akceptacji", true));
    TEST_ASSERT_TRUE(ds_test_snapshot_check(lv_screen_active(), "scr_comm_mail_stale"));
}

static void test_snapshot_work(void)
{
    start_active();
    show(DS_SCR_WORK);
    at_ms(1000);
    TEST_ASSERT_NOT_NULL(find_label(tile(DS_SCR_WORK), "DEMO-412", false));
    TEST_ASSERT_TRUE(ds_test_snapshot_check(lv_screen_active(), "scr_work"));
}

static void test_snapshot_work_tasks_disabled(void)
{
    start_active();
    apply_sample("topic_tasks_disabled.json");
    show(DS_SCR_WORK);
    at_ms(1000);
    TEST_ASSERT_NOT_NULL(find_label(tile(DS_SCR_WORK), "Wyłączone w configu", true));
    TEST_ASSERT_NULL(find_label(tile(DS_SCR_WORK), "Zapłacić za prąd", false));
    TEST_ASSERT_TRUE(ds_test_snapshot_check(lv_screen_active(), "scr_work_tasks_disabled"));
}

/* --- Start ------------------------------------------------------------------- */

static void test_join_button_runs_meet_join(void)
{
    start_active();
    lv_obj_t *btn = clickable_of(must_find(tile(DS_SCR_START), "Dołącz", true));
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
    at_ms(300);
    TEST_ASSERT_TRUE(toast_has("Otwarto spotkanie"));
}

static void test_join_autojoin_true_without_toast(void)
{
    start_active();
    lv_obj_t *btn = clickable_of(must_find(tile(DS_SCR_START), "Dołącz", true));
    tap(center_of(btn));
    deliver(true, "{\"autojoin\":true}", NULL);
    at_ms(300);
    TEST_ASSERT_FALSE(lv_obj_has_state(btn, LV_STATE_DISABLED));
    TEST_ASSERT_NULL(ds_toast_current());
}

static void test_join_sync_error_shows_toast_and_unblocks(void)
{
    start_active();
    s_fake.sync_error = true;
    lv_obj_t *btn = clickable_of(must_find(tile(DS_SCR_START), "Dołącz", true));
    tap(center_of(btn));
    TEST_ASSERT_EQUAL(1, s_fake.calls);
    TEST_ASSERT_FALSE(lv_obj_has_state(btn, LV_STATE_DISABLED));
    at_ms(300);
    TEST_ASSERT_TRUE(toast_has("Brak połączenia z daemonem"));
}

static void test_join_survives_clock_update(void)
{
    start_active();
    lv_obj_t *btn = clickable_of(must_find(tile(DS_SCR_START), "Dołącz", true));
    tap(center_of(btn));
    /* The clock does not interrupt the button's action every minute. */
    DS_TM_CLOCK(&s_model)->epoch += 60;
    ds_text_copy(DS_TM_CLOCK(&s_model)->time, sizeof(DS_TM_CLOCK(&s_model)->time), "09:42");
    model_changed(DS_T_CLOCK);
    TEST_ASSERT_EQUAL(0, s_fake.cancels);
    TEST_ASSERT_NOT_NULL(find_label(tile(DS_SCR_START), "za 1 h 18 min", true));
    deliver(true, "{\"autojoin\":false}", NULL);
    TEST_ASSERT_FALSE(lv_obj_has_state(btn, LV_STATE_DISABLED));
}

static void test_today_row_joins_meeting(void)
{
    start_active();
    lv_obj_t *row = clickable_of(must_find(tile(DS_SCR_START), "Daily zespołu", true));
    tap(center_of(row));
    TEST_ASSERT_EQUAL(1, s_fake.calls);
    TEST_ASSERT_EQUAL_STRING("meet.join", s_fake.name);
    TEST_ASSERT_EQUAL_STRING("{\"event_id\":\"ev-001\"}", s_fake.params);
    TEST_ASSERT_TRUE(lv_obj_has_state(row, LV_STATE_DISABLED));
    /* The clock refreshes only the row states: the action continues. */
    DS_TM_CLOCK(&s_model)->epoch += 60;
    model_changed(DS_T_CLOCK);
    TEST_ASSERT_EQUAL(0, s_fake.cancels);
    TEST_ASSERT_EQUAL_PTR(row, clickable_of(must_find(tile(DS_SCR_START), "Daily zespołu", true)));
    TEST_ASSERT_TRUE(lv_obj_has_state(row, LV_STATE_DISABLED));
    deliver(true, "{\"autojoin\":false}", NULL);
    TEST_ASSERT_FALSE(lv_obj_has_state(row, LV_STATE_DISABLED));
    at_ms(300);
    TEST_ASSERT_TRUE(toast_has("Otwarto spotkanie"));
}

static void test_today_row_join_error_toast(void)
{
    start_active();
    tap(center_of(clickable_of(must_find(tile(DS_SCR_START), "Rozmowa 1:1", true))));
    TEST_ASSERT_EQUAL_STRING("{\"event_id\":\"ev-003\"}", s_fake.params);
    deliver(false, NULL, "Chrome nie odpowiada");
    at_ms(300);
    TEST_ASSERT_TRUE(toast_has("Chrome nie odpowiada"));
}

static void test_today_row_without_meet_does_nothing(void)
{
    start_active();
    DS_TM_CALENDAR(&s_model)->events[2].has_meet = false;
    DS_TM_CALENDAR(&s_model)->events[3].id[0] = '\0';
    model_changed(DS_T_CALENDAR);
    tap(center_of(must_find(tile(DS_SCR_START), "Rozmowa 1:1", true)));
    tap(center_of(must_find(tile(DS_SCR_START), "Retrospektywa sprintu", true)));
    TEST_ASSERT_EQUAL(0, s_fake.calls);
}

static void test_long_press_today_row_refreshes_calendar(void)
{
    start_active();
    long_press(center_of(must_find(tile(DS_SCR_START), "Daily zespołu", true)));
    TEST_ASSERT_EQUAL(1, s_fake.calls);
    TEST_ASSERT_EQUAL_STRING("source.refresh", s_fake.name);
    TEST_ASSERT_EQUAL_STRING("{\"topic\":\"calendar\"}", s_fake.params);
}

static void test_next_meeting_countdown_variants(void)
{
    start_active();
    /* In 25 min. */
    DS_TM_CLOCK(&s_model)->epoch = DS_TM_CALENDAR(&s_model)->events[1].start - 25 * 60;
    model_changed(DS_T_CLOCK);
    TEST_ASSERT_NOT_NULL(find_label(tile(DS_SCR_START), "za 25 min", true));
    /* In progress. */
    DS_TM_CLOCK(&s_model)->epoch = DS_TM_CALENDAR(&s_model)->events[1].start + 60;
    model_changed(DS_T_CLOCK);
    TEST_ASSERT_NOT_NULL(find_label(tile(DS_SCR_START), "trwa", true));
}

/* --- Communication -------------------------------------------------------------- */

static void test_mail_row_opens_mail(void)
{
    start_active();
    show(DS_SCR_COMM);
    lv_obj_t *row = clickable_of(must_find(tile(DS_SCR_COMM), "Faktura do akceptacji", true));
    tap(center_of(row));
    TEST_ASSERT_EQUAL(1, s_fake.calls);
    TEST_ASSERT_EQUAL_STRING("mail.open", s_fake.name);
    TEST_ASSERT_EQUAL_STRING("{\"id\":\"msg-1000\"}", s_fake.params);
    TEST_ASSERT_TRUE(lv_obj_has_state(row, LV_STATE_DISABLED));
    deliver(true, "{}", NULL);
    TEST_ASSERT_FALSE(lv_obj_has_state(row, LV_STATE_DISABLED));
}

static void test_mail_row_without_id_is_inactive(void)
{
    start_active();
    DS_TM_MAIL(&s_model)->messages[0].id[0] = '\0';
    model_changed(DS_T_MAIL);
    show(DS_SCR_COMM);
    lv_obj_t *row = clickable_of(must_find(tile(DS_SCR_COMM), "Faktura do akceptacji", true));
    tap(center_of(row));
    TEST_ASSERT_EQUAL(0, s_fake.calls);
}

static void test_refresh_during_action_cancels_it(void)
{
    start_active();
    show(DS_SCR_COMM);
    lv_obj_t *row = clickable_of(must_find(tile(DS_SCR_COMM), "Faktura do akceptacji", true));
    tap(center_of(row));
    uint32_t id = s_fake.last_id;
    TEST_ASSERT_NOT_EQUAL(0, id);

    /* A new mail list removes the row with a pending action: the action is cancelled. */
    apply_sample("topic_mail_ok.json");
    ds_test_render();
    TEST_ASSERT_EQUAL(1, s_fake.cancels);
    TEST_ASSERT_EQUAL(id, s_fake.cancelled_id);
    TEST_ASSERT_NOT_NULL(find_label(tile(DS_SCR_COMM), "Faktura do akceptacji", true));
}

static void test_mail_card_opens_full_list(void)
{
    start_active();
    show(DS_SCR_COMM);
    lv_obj_t *title = must_find(tile(DS_SCR_COMM), "Poczta", true);
    tap(center_of(title));
    TEST_ASSERT_TRUE(ds_modal_is_open());
    TEST_ASSERT_EQUAL(0, s_fake.calls);
    at_ms(1000);
    TEST_ASSERT_TRUE(ds_test_snapshot_check(lv_screen_active(), "scr_comm_mail_list"));
    /* The window also has older mails (beyond the four on the tile). */
    lv_obj_t *row = clickable_of(must_find(lv_screen_active(), "Przypomnienie o płatności", true));
    lv_obj_scroll_to_view_recursive(row, LV_ANIM_OFF);
    ds_test_render();
    tap(center_of(row));
    TEST_ASSERT_EQUAL_STRING("mail.open", s_fake.name);
    TEST_ASSERT_EQUAL_STRING("{\"id\":\"msg-995\"}", s_fake.params);
    /* Closing the window cancels the window row's action. */
    ds_modal_close();
    ds_test_render();
    TEST_ASSERT_EQUAL(1, s_fake.cancels);
}

static void test_long_press_mail_card_refreshes(void)
{
    start_active();
    show(DS_SCR_COMM);
    long_press(center_of(must_find(tile(DS_SCR_COMM), "Poczta", true)));
    TEST_ASSERT_EQUAL(1, s_fake.calls);
    TEST_ASSERT_EQUAL_STRING("source.refresh", s_fake.name);
    TEST_ASSERT_EQUAL_STRING("{\"topic\":\"mail\"}", s_fake.params);
    TEST_ASSERT_FALSE(ds_modal_is_open());
    at_ms(1000);
    TEST_ASSERT_TRUE(toast_has("Odświeżanie…"));
}

static void test_chat_row_opens_space(void)
{
    start_active();
    show(DS_SCR_COMM);
    lv_obj_t *row = clickable_of(must_find(tile(DS_SCR_COMM), "Zespół płatności", true));
    tap(center_of(row));
    TEST_ASSERT_EQUAL_STRING("chat.open", s_fake.name);
    TEST_ASSERT_EQUAL_STRING("{\"id\":\"AAAAgr02\"}", s_fake.params);
}

static void test_messenger_tile_opens_app(void)
{
    start_active();
    show(DS_SCR_COMM);
    lv_obj_t *card = clickable_of(must_find(tile(DS_SCR_COMM), "WhatsApp", true));
    tap(center_of(card));
    TEST_ASSERT_EQUAL_STRING("messengers.open", s_fake.name);
    TEST_ASSERT_EQUAL_STRING("{\"app\":\"whatsapp\"}", s_fake.params);
    deliver(false, NULL, "Chrome nie odpowiada");
    at_ms(300);
    TEST_ASSERT_TRUE(toast_has("Chrome nie odpowiada"));
}

/* --- Work -------------------------------------------------------------------- */

static void test_task_complete_then_undo(void)
{
    start_active();
    show(DS_SCR_WORK);
    lv_obj_t *row = clickable_of(must_find(tile(DS_SCR_WORK), "Zamówić prezent dla zespołu", true));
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

static void test_task_complete_survives_list_refresh(void)
{
    start_active();
    show(DS_SCR_WORK);
    lv_obj_t *row = clickable_of(must_find(tile(DS_SCR_WORK), "Zamówić prezent dla zespołu", true));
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
    start_active();
    show(DS_SCR_WORK);
    s_fake.sync_error = true;
    lv_obj_t *row = clickable_of(must_find(tile(DS_SCR_WORK), "Zamówić prezent dla zespołu", true));
    tap(center_of(row));
    at_ms(300);
    TEST_ASSERT_TRUE(toast_has("Brak połączenia z daemonem"));
    /* List rebuilt: the row is active again. */
    row = clickable_of(must_find(tile(DS_SCR_WORK), "Zamówić prezent dla zespołu", true));
    TEST_ASSERT_FALSE(lv_obj_has_state(row, LV_STATE_DISABLED));
    s_fake.sync_error = false;
    tap(center_of(row));
    TEST_ASSERT_EQUAL(2, s_fake.calls);
}

static void test_refresh_error_replaces_info(void)
{
    start_active();
    show(DS_SCR_COMM);
    long_press(center_of(must_find(tile(DS_SCR_COMM), "Poczta", true)));
    deliver(false, NULL, "Nieznany temat: mail");
    at_ms(1000);
    TEST_ASSERT_TRUE(toast_has("Nieznany temat: mail"));
    /* After an error "Odświeżanie…" does not come back. */
    at_ms(1000 + DS_TOAST_ERROR_MS + 100);
    at_ms(1000 + DS_TOAST_ERROR_MS + 400);
    TEST_ASSERT_NULL(ds_toast_current());
}

static void test_jira_ticket_transitions(void)
{
    start_active();
    show(DS_SCR_WORK);
    lv_obj_t *row = clickable_of(must_find(tile(DS_SCR_WORK), "Błąd zaokrąglenia", false));
    tap(center_of(row));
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
    TEST_ASSERT_TRUE(ds_test_snapshot_check(lv_screen_active(), "scr_work_jira_transitions"));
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
    start_active();
    show(DS_SCR_WORK);
    tap(center_of(clickable_of(must_find(tile(DS_SCR_WORK), "Błąd zaokrąglenia", false))));
    ds_test_render();
    tap(center_of(clickable_of(must_find(lv_screen_active(), "Otwórz", true))));
    TEST_ASSERT_EQUAL_STRING("jira.open", s_fake.name);
    TEST_ASSERT_EQUAL_STRING("{\"key\":\"DEMO-412\"}", s_fake.params);
}

static void test_modal_close_cancels_transitions(void)
{
    start_active();
    show(DS_SCR_WORK);
    tap(center_of(clickable_of(must_find(tile(DS_SCR_WORK), "Błąd zaokrąglenia", false))));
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

static void test_pr_row_opens_pr(void)
{
    start_active();
    show(DS_SCR_WORK);
    tap(center_of(clickable_of(must_find(tile(DS_SCR_WORK), "Eksport CSV: kodowanie UTF-8", true))));
    TEST_ASSERT_EQUAL_STRING("bitbucket.open", s_fake.name);
    TEST_ASSERT_EQUAL_STRING("{\"id\":\"demo#56\"}", s_fake.params);
    deliver_sample("action_result_error.json");
    at_ms(300);
    TEST_ASSERT_TRUE(toast_has("Komputer jest zablokowany"));
}

static void test_long_press_column_header_refreshes(void)
{
    start_active();
    show(DS_SCR_WORK);
    long_press(center_of(must_find(tile(DS_SCR_WORK), "Bitbucket", true)));
    TEST_ASSERT_EQUAL_STRING("source.refresh", s_fake.name);
    TEST_ASSERT_EQUAL_STRING("{\"topic\":\"bitbucket\"}", s_fake.params);
}

/* --- Privacy -------------------------------------------------------------------- */

static const char *const k_secrets[] = {"Przegląd architektury", "Faktura do akceptacji",
                                        "Zespół płatności",      "DEMO-412",
                                        "Eksport CSV",           "Zapłacić za prąd",
                                        "Zofia",                 "Daily zespołu"};

/* No label under root (hidden too) contains content from the samples. */
static void assert_no_content(lv_obj_t *root)
{
    for (size_t i = 0; i < sizeof(k_secrets) / sizeof(k_secrets[0]); i++) {
        TEST_ASSERT_EQUAL_MESSAGE(0, count_labels_any(root, k_secrets[i]), k_secrets[i]);
    }
}

static void test_lock_clears_screen_content(void)
{
    start_active();
    apply_sample("snapshot_locked.json");
    ds_test_render();
    for (int s = DS_SCR_START; s <= DS_SCR_WORK; s++) {
        assert_no_content(tile((ds_screen_t)s));
    }
}

static void test_lock_with_open_modal_clears_everything(void)
{
    start_active();
    show(DS_SCR_COMM);
    tap(center_of(must_find(tile(DS_SCR_COMM), "Poczta", true)));
    TEST_ASSERT_TRUE(ds_modal_is_open());
    apply_sample("snapshot_locked.json");
    at_ms(500);
    TEST_ASSERT_FALSE(ds_modal_is_open());
    assert_no_content(lv_screen_active());
}

static void test_disconnect_clears_everything(void)
{
    start_active();
    show(DS_SCR_WORK);
    tap(center_of(clickable_of(must_find(tile(DS_SCR_WORK), "Błąd zaokrąglenia", false))));
    TEST_ASSERT_TRUE(ds_modal_is_open());
    /* Like ds_app on disconnect: model cleared, then the report. */
    ds_model_clear_content(&s_model);
    ds_model_reset_topic(&s_model, "session");
    ds_ui_connection(false);
    at_ms(500);
    TEST_ASSERT_FALSE(ds_modal_is_open());
    assert_no_content(lv_screen_active());
}

static void test_unlock_without_new_data_shows_nothing(void)
{
    start_active();
    apply_sample("snapshot_locked.json");
    apply_sample("topic_session_ok.json");
    at_ms(500);
    TEST_ASSERT_TRUE(ds_model_active(&s_model));
    assert_no_content(lv_screen_active());
}

/* --- Review fixes --------------------------------------------------------------- */

/* Shifts a calendar event by days. */
static void shift_event(uint8_t i, int days)
{
    DS_TM_CALENDAR(&s_model)->events[i].start += (int64_t)days * 86400;
    DS_TM_CALENDAR(&s_model)->events[i].end += (int64_t)days * 86400;
    DS_TM_CALENDAR(&s_model)->events[i].ongoing = false;
}

static void test_today_lists_only_todays_meetings(void)
{
    start_active();
    /* The daemon's calendar reaches 24 h ahead: the last two are tomorrow. */
    shift_event(3, 1);
    shift_event(4, 1);
    model_changed(DS_T_CALENDAR);
    TEST_ASSERT_NOT_NULL(find_label(tile(DS_SCR_START), "3 spotkania", true));
    TEST_ASSERT_NULL(find_label(tile(DS_SCR_START), "Retrospektywa sprintu", true));
    TEST_ASSERT_NULL(find_label(tile(DS_SCR_START), "Szkolenie: bezpieczeństwo", true));
    TEST_ASSERT_NOT_NULL(find_label(tile(DS_SCR_START), "za 1 h 19 min", true));
}

static void test_snapshot_start_tomorrow(void)
{
    start_active();
    for (uint8_t i = 0; i < DS_TM_CALENDAR(&s_model)->n_events; i++) {
        shift_event(i, 1);
    }
    ds_text_copy(DS_TM_CALENDAR(&s_model)->next_id, sizeof(DS_TM_CALENDAR(&s_model)->next_id), "ev-001");
    model_changed(DS_T_CALENDAR);
    at_ms(1000);
    TEST_ASSERT_NOT_NULL(find_label(tile(DS_SCR_START), "jutro", true));
    TEST_ASSERT_NOT_NULL(find_label(tile(DS_SCR_START), "Daily zespołu", true));
    TEST_ASSERT_NOT_NULL(find_label(tile(DS_SCR_START), "Brak spotkań dziś", true));
    TEST_ASSERT_NOT_NULL(find_label(tile(DS_SCR_START), "Dołącz", true));
    TEST_ASSERT_TRUE(ds_test_snapshot_check(lv_screen_active(), "scr_start_tomorrow"));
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

static void test_stale_marks_weather_and_messengers(void)
{
    start_active();
    TEST_ASSERT_EQUAL(0, count_visible_exact(tile(DS_SCR_START), DS_ICON_HISTORY));
    TEST_ASSERT_EQUAL(0, count_visible_exact(tile(DS_SCR_COMM), DS_ICON_HISTORY));
    ds_tm_meta(&s_model, "weather")->status = DS_ST_STALE;
    ds_tm_meta(&s_model, "messengers")->status = DS_ST_STALE;
    ds_ui_model_changed(&s_model, DS_TM_BIT(&s_model, DS_T_WEATHER) | DS_TM_BIT(&s_model, DS_T_MESSENGERS));
    TEST_ASSERT_EQUAL(1, count_visible_exact(tile(DS_SCR_START), DS_ICON_HISTORY));
    TEST_ASSERT_EQUAL(2, count_visible_exact(tile(DS_SCR_COMM), DS_ICON_HISTORY));
    ds_tm_meta(&s_model, "weather")->status = DS_ST_OK;
    model_changed(DS_T_WEATHER);
    TEST_ASSERT_EQUAL(0, count_visible_exact(tile(DS_SCR_START), DS_ICON_HISTORY));
}

static void test_long_press_work_row_refreshes_without_action(void)
{
    start_active();
    show(DS_SCR_WORK);
    long_press(center_of(clickable_of(must_find(tile(DS_SCR_WORK), "Błąd zaokrąglenia", false))));
    TEST_ASSERT_EQUAL(1, s_fake.calls);
    TEST_ASSERT_EQUAL_STRING("source.refresh", s_fake.name);
    TEST_ASSERT_EQUAL_STRING("{\"topic\":\"jira\"}", s_fake.params);
    TEST_ASSERT_FALSE(ds_modal_is_open());
    s_fake.cb = NULL;
    long_press(center_of(clickable_of(must_find(tile(DS_SCR_WORK), "Zapłacić za prąd", true))));
    TEST_ASSERT_EQUAL(2, s_fake.calls);
    TEST_ASSERT_EQUAL_STRING("{\"topic\":\"tasks\"}", s_fake.params);
}

static void test_rebuild_keeps_scroll_position(void)
{
    start_active();
    show(DS_SCR_WORK);
    lv_obj_t *list = lv_obj_get_parent(clickable_of(must_find(tile(DS_SCR_WORK), "DEMO-412", true)));
    lv_obj_scroll_to_y(list, 60, LV_ANIM_OFF);
    TEST_ASSERT_EQUAL(60, lv_obj_get_scroll_y(list));
    apply_sample("topic_jira_ok.json");
    TEST_ASSERT_NOT_NULL(find_label(tile(DS_SCR_WORK), "DEMO-412", true));
    TEST_ASSERT_EQUAL(60, lv_obj_get_scroll_y(list));
}

static void test_clock_only_restyles_today_rows(void)
{
    start_active();
    lv_obj_t *daily = must_find(tile(DS_SCR_START), "Daily zespołu", true);
    lv_obj_t *row = lv_obj_get_parent(daily);
    TEST_ASSERT_EQUAL(1, count_visible_exact(tile(DS_SCR_START), "trwa"));
    /* 10:05: Daily (09:30-10:00) past, without "trwa"; rows are the same objects. */
    DS_TM_CLOCK(&s_model)->epoch += 24 * 60;
    ds_text_copy(DS_TM_CLOCK(&s_model)->time, sizeof(DS_TM_CLOCK(&s_model)->time), "10:05");
    model_changed(DS_T_CLOCK);
    TEST_ASSERT_EQUAL_PTR(row, lv_obj_get_parent(must_find(tile(DS_SCR_START), "Daily zespołu", true)));
    TEST_ASSERT_EQUAL(0, count_visible_exact(tile(DS_SCR_START), "trwa"));
    TEST_ASSERT_NOT_NULL(find_label(tile(DS_SCR_START), "za 55 min", true));
}

static int s_undos;
static void count_undo(void *user)
{
    (void)user;
    s_undos++;
}

static void test_info_does_not_drop_undo(void)
{
    start_active();
    at_ms(1000);
    s_undos = 0;
    ds_toast_undo("Odhaczono", count_undo, NULL);
    at_ms(1500);
    ds_toast_info("bitbucket", "Odświeżanie…");
    at_ms(1700);
    TEST_ASSERT_TRUE(toast_has("Odświeżanie…"));
    /* After the notice (3 s) "Cofnij" returns with the rest of its time (up to 6000 ms). */
    at_ms(1500 + DS_TOAST_INFO_MS + 50);
    at_ms(1500 + DS_TOAST_INFO_MS + 300);
    TEST_ASSERT_TRUE(toast_has("Cofnij"));
    tap(center_of(clickable_of(must_find(ds_toast_current(), "Cofnij", true))));
    TEST_ASSERT_EQUAL(1, s_undos);
}

static void test_modal_stale_note_follows_topic(void)
{
    start_active();
    show(DS_SCR_COMM);
    tap(center_of(must_find(tile(DS_SCR_COMM), "Poczta", true)));
    TEST_ASSERT_NULL(find_label(lv_screen_active(), "Dane nieaktualne", true));
    apply_sample("topic_mail_stale.json");
    TEST_ASSERT_TRUE(ds_modal_is_open());
    TEST_ASSERT_NOT_NULL(find_label(lv_screen_active(), "Dane nieaktualne", true));
    TEST_ASSERT_NOT_NULL(
        find_label(lv_screen_active(), "Thunderbird: brak połączenia z rozszerzeniem", true));
    apply_sample("topic_mail_ok.json");
    TEST_ASSERT_TRUE(ds_modal_is_open());
    TEST_ASSERT_NULL(find_label(lv_screen_active(), "Dane nieaktualne", true));
}

static void test_ticket_modal_closes_when_issue_gone(void)
{
    start_active();
    show(DS_SCR_WORK);
    tap(center_of(clickable_of(must_find(tile(DS_SCR_WORK), "Błąd zaokrąglenia", false))));
    TEST_ASSERT_TRUE(ds_modal_is_open());
    /* Another ticket disappeared: the window stays. */
    DS_TM_JIRA(&s_model)->n_issues--;
    model_changed(DS_T_JIRA);
    TEST_ASSERT_TRUE(ds_modal_is_open());
    /* DEMO-412 (the first) disappeared from issues: the window closes. */
    memmove(&DS_TM_JIRA(&s_model)->issues[0], &DS_TM_JIRA(&s_model)->issues[1],
            sizeof(DS_TM_JIRA(&s_model)->issues[0]) * (size_t)(DS_TM_JIRA(&s_model)->n_issues - 1));
    DS_TM_JIRA(&s_model)->n_issues--;
    model_changed(DS_T_JIRA);
    TEST_ASSERT_FALSE(ds_modal_is_open());
}

static void test_change_status_inactive_during_transition(void)
{
    start_active();
    show(DS_SCR_WORK);
    tap(center_of(clickable_of(must_find(tile(DS_SCR_WORK), "Błąd zaokrąglenia", false))));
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

static void test_hidden_counters_have_no_text(void)
{
    start_active();
    lv_obj_t *badge = ds_badge_create(lv_screen_active());
    ds_badge_set(badge, 5);
    ds_badge_set(badge, 0);
    TEST_ASSERT_TRUE(lv_obj_is_hidden(badge));
    TEST_ASSERT_EQUAL_STRING("", lv_label_get_text(badge));
    /* Counter in the Mail header after lock: hidden and empty. */
    apply_sample("snapshot_locked.json");
    TEST_ASSERT_EQUAL(0, count_labels_any(tile(DS_SCR_COMM), "27"));
}

static void test_tasks_state_reset_when_data_lost(void)
{
    start_active();
    show(DS_SCR_WORK);
    tap(center_of(clickable_of(must_find(tile(DS_SCR_WORK), "Zamówić prezent dla zespołu", true))));
    uint32_t id = s_fake.last_id;
    apply_sample("snapshot_locked.json");
    TEST_ASSERT_EQUAL(1, s_fake.cancels);
    TEST_ASSERT_EQUAL(id, s_fake.cancelled_id);
    apply_sample("snapshot_active.json");
    lv_obj_t *row = clickable_of(must_find(tile(DS_SCR_WORK), "Zamówić prezent dla zespołu", true));
    TEST_ASSERT_FALSE(lv_obj_has_state(row, LV_STATE_DISABLED));
    tap(center_of(row));
    TEST_ASSERT_EQUAL(2, s_fake.calls);
}

/* --- "Czaty" tile (chat and discord) ---------------------------------------------- */

#define DISCORD_NOT_RUNNING                                                                      \
    "{\"v\":1,\"type\":\"topic\",\"name\":\"discord\",\"state\":{\"status\":\"ok\","           \
    "\"updated_at\":\"2026-10-06T09:40:30+02:00\",\"error\":null,\"data\":{\"running\":false,"  \
    "\"unread\":1,\"conversations\":[{\"id\":\"efef2f90929703ff\",\"name\":\"Marta "           \
    "Wiśniewska\",\"kind\":\"dm\",\"unread\":1,\"last\":{\"sender\":\"Marta Wiśniewska\","     \
    "\"text\":\"Wrzucisz zrzut ekranu z błędem?\",\"at\":\"2026-10-06T09:38:10+02:00\"}}]}}}"

#define DISCORD_ERROR                                                                            \
    "{\"v\":1,\"type\":\"topic\",\"name\":\"discord\",\"state\":{\"status\":\"error\","        \
    "\"updated_at\":null,\"error\":{\"kind\":\"unavailable\",\"message\":\"DBus: odmowa "      \
    "monitora szyny (org.freedesktop.DBus.Error.AccessDenied)\",\"since\":"                    \
    "\"2026-10-06T09:40:00+02:00\"},\"data\":null}}"

#define CHAT_DISABLED                                                                            \
    "{\"v\":1,\"type\":\"topic\",\"name\":\"chat\",\"state\":{\"status\":\"disabled\","        \
    "\"updated_at\":null,\"error\":null,\"data\":null}}"

/* Row (clickable ancestor) of the label with the name under root. */
static lv_obj_t *row_of(lv_obj_t *root, const char *name)
{
    lv_obj_t *row = clickable_of(must_find(root, name, true));
    TEST_ASSERT_NOT_NULL_MESSAGE(row, name);
    return row;
}

/* Header of the "Czaty" tile (container with title, marker and counter). */
static lv_obj_t *chats_header(void)
{
    return lv_obj_get_parent(must_find(tile(DS_SCR_COMM), "Czaty", true));
}

/*
 * Data card of the "Czaty" tile: rows searched only in it (the senders from samples
 * are also in Mail).
 */
static lv_obj_t *chats_card(void)
{
    return lv_obj_get_parent(chats_header());
}

/* Rows in order: names[i] is the i-th child of the same list. */
static void assert_rows_in_order(lv_obj_t *root, const char *const *names, uint32_t n)
{
    lv_obj_t *list = lv_obj_get_parent(row_of(root, names[0]));
    TEST_ASSERT_EQUAL_UINT32(n, lv_obj_get_child_count(list));
    for (uint32_t i = 0; i < n; i++) {
        lv_obj_t *row = row_of(root, names[i]);
        TEST_ASSERT_EQUAL_PTR_MESSAGE(list, lv_obj_get_parent(row), names[i]);
        TEST_ASSERT_EQUAL_INT32_MESSAGE((int32_t)i, lv_obj_get_index(row), names[i]);
    }
}

static bool color_is(lv_color_t c, uint32_t hex)
{
    return lv_color_eq(c, lv_color_hex(hex));
}

/* A row has a source icon and a pill with the count in the source color. */
static void assert_row_source(lv_obj_t *row, const char *icon, uint32_t color, const char *unread)
{
    lv_obj_t *ic = must_find(row, icon, true);
    TEST_ASSERT_TRUE(color_is(lv_obj_get_style_text_color(ic, LV_PART_MAIN), color));
    lv_obj_t *pill = must_find(row, unread, true);
    TEST_ASSERT_TRUE(color_is(lv_obj_get_style_bg_color(pill, LV_PART_MAIN), color));
    TEST_ASSERT_EQUAL(LV_OPA_COVER, lv_obj_get_style_bg_opa(pill, LV_PART_MAIN));
}

static void test_chats_tile_from_samples(void)
{
    start_active();
    show(DS_SCR_COMM);
    TEST_ASSERT_NULL(find_label(tile(DS_SCR_COMM), "Chat", true));
    lv_obj_t *t = chats_card();
    TEST_ASSERT_NOT_NULL(find_label(chats_header(), "11", true));
    TEST_ASSERT_EQUAL(0, count_visible_exact(chats_header(), DS_ICON_HISTORY));
    static const char *const order[] = {"Marta Wiśniewska", "Zofia Żółkiewska",
                                        "Paweł, Ola, Kuba", "Zespół płatności"};
    assert_rows_in_order(t, order, 4);
    TEST_ASSERT_EQUAL(0, count_labels_any(t, "Ekipa z serwera"));

    lv_obj_t *marta = row_of(t, "Marta Wiśniewska");
    TEST_ASSERT_NOT_NULL(find_label(marta, "Wrzucisz zrzut ekranu z błędem?", true));
    TEST_ASSERT_EQUAL(0, count_labels_any(marta, "Marta Wiśniewska:"));
    lv_obj_t *group = row_of(t, "Paweł, Ola, Kuba");
    TEST_ASSERT_NOT_NULL(find_label(group, "Ola: Gramy dziś o 20?", true));

    assert_row_source(marta, DS_ICON_DISCORD, DS_C_DISCORD, "1");
    assert_row_source(group, DS_ICON_DISCORD, DS_C_DISCORD, "2");
    assert_row_source(row_of(t, "Zofia Żółkiewska"), DS_ICON_CHAT, DS_C_CHAT, "2");
    assert_row_source(row_of(t, "Zespół płatności"), DS_ICON_CHAT, DS_C_CHAT, "3");
    TEST_ASSERT_NULL(find_label(row_of(t, "Zofia Żółkiewska"), DS_ICON_DISCORD, true));
    TEST_ASSERT_NULL(find_label(marta, DS_ICON_CHAT, true));
    /* Mail rows without a source icon. */
    lv_obj_t *mail = row_of(tile(DS_SCR_COMM), "Faktura do akceptacji");
    TEST_ASSERT_NULL(find_label(mail, DS_ICON_CHAT, true));
    TEST_ASSERT_NULL(find_label(mail, DS_ICON_DISCORD, true));
}

/* Messenger cards with brand logos instead of a shared sms icon. */
static void test_messenger_cards_brand_icons(void)
{
    start_active();
    show(DS_SCR_COMM);
    lv_obj_t *t = tile(DS_SCR_COMM);
    lv_obj_t *msgr = clickable_of(must_find(t, "Messenger", true));
    lv_obj_t *wa = clickable_of(must_find(t, "WhatsApp", true));
    TEST_ASSERT_NOT_NULL(find_label(msgr, DS_ICON_MESSENGER, true));
    TEST_ASSERT_NOT_NULL(find_label(wa, DS_ICON_WHATSAPP, true));
    TEST_ASSERT_NULL(find_label(t, DS_ICON_SMS, true));
}

static void test_discord_row_opens_discord(void)
{
    start_active();
    show(DS_SCR_COMM);
    lv_obj_t *row = row_of(chats_card(), "Marta Wiśniewska");
    tap(center_of(row));
    TEST_ASSERT_EQUAL(1, s_fake.calls);
    TEST_ASSERT_EQUAL_STRING("discord.open", s_fake.name);
    TEST_ASSERT_EQUAL_STRING("{}", s_fake.params);
    TEST_ASSERT_TRUE(lv_obj_has_state(row, LV_STATE_DISABLED));
    TEST_ASSERT_FALSE(ds_modal_is_open());
    deliver(true, "{}", NULL);
    TEST_ASSERT_FALSE(lv_obj_has_state(row, LV_STATE_DISABLED));

    tap(center_of(row));
    TEST_ASSERT_EQUAL(2, s_fake.calls);
    deliver(false, NULL, "Discord nie odpowiada");
    TEST_ASSERT_FALSE(lv_obj_has_state(row, LV_STATE_DISABLED));
    at_ms(300);
    TEST_ASSERT_TRUE(toast_has("Discord nie odpowiada"));
    TEST_ASSERT_TRUE(toast_has(DS_ICON_ERROR));
}

static void test_discord_row_without_conversation_does_nothing(void)
{
    start_active();
    show(DS_SCR_COMM);
    lv_obj_t *row = row_of(chats_card(), "Paweł, Ola, Kuba");
    /* Model changed without a report (the row still old). */
    DS_TM_DISCORD(&s_model)->running = false;
    tap(center_of(row));
    TEST_ASSERT_EQUAL(0, s_fake.calls);
    DS_TM_DISCORD(&s_model)->running = true;
    DS_TM_DISCORD(&s_model)->n_conversations = 0;
    tap(center_of(row));
    TEST_ASSERT_EQUAL(0, s_fake.calls);
}

static void test_long_press_discord_row_refreshes_chat(void)
{
    start_active();
    show(DS_SCR_COMM);
    long_press(center_of(row_of(chats_card(), "Marta Wiśniewska")));
    TEST_ASSERT_EQUAL(1, s_fake.calls);
    TEST_ASSERT_EQUAL_STRING("source.refresh", s_fake.name);
    TEST_ASSERT_EQUAL_STRING("{\"topic\":\"chat\"}", s_fake.params);
    TEST_ASSERT_FALSE(ds_modal_is_open());
}

static void test_chats_card_opens_full_list(void)
{
    start_active();
    show(DS_SCR_COMM);
    tap(center_of(must_find(tile(DS_SCR_COMM), "Czaty", true)));
    TEST_ASSERT_TRUE(ds_modal_is_open());
    TEST_ASSERT_EQUAL(0, s_fake.calls);
    ds_test_render();
    lv_obj_t *scr = lv_screen_active();
    /* Window title. */
    TEST_ASSERT_EQUAL(2, count_visible_exact(scr, "Czaty"));
    /* Window list: the one containing "Kawa i śniadania" (it is not on the tile). */
    lv_obj_t *list = lv_obj_get_parent(row_of(scr, "Kawa i śniadania"));
    static const char *const order[] = {"Marta Wiśniewska", "Zofia Żółkiewska",
                                        "Paweł, Ola, Kuba", "Zespół płatności",
                                        "Ekipa z serwera",  "Ogłoszenia",
                                        "Kawa i śniadania"};
    assert_rows_in_order(list, order, 7);
    at_ms(1000);
    TEST_ASSERT_TRUE(ds_test_snapshot_check(lv_screen_active(), "scr_comm_chats_list"));

    /* A Discord row in the window: discord.open, success closes the window. */
    lv_obj_t *row = row_of(list, "Ekipa z serwera");
    lv_obj_scroll_to_view_recursive(row, LV_ANIM_OFF);
    ds_test_render();
    tap(center_of(row));
    TEST_ASSERT_EQUAL_STRING("discord.open", s_fake.name);
    TEST_ASSERT_EQUAL_STRING("{}", s_fake.params);
    TEST_ASSERT_TRUE(ds_modal_is_open());
    deliver(true, "{}", NULL);
    TEST_ASSERT_FALSE(ds_modal_is_open());
}

static void test_chats_modal_follows_discord(void)
{
    start_active();
    show(DS_SCR_COMM);
    tap(center_of(must_find(tile(DS_SCR_COMM), "Czaty", true)));
    TEST_ASSERT_TRUE(ds_modal_is_open());
    lv_obj_t *list = lv_obj_get_parent(row_of(lv_screen_active(), "Kawa i śniadania"));
    ds_text_copy(DS_TM_DISCORD(&s_model)->conversations[2].name,
                 sizeof(DS_TM_DISCORD(&s_model)->conversations[2].name), "Nowa nazwa serwera");
    model_changed(DS_T_DISCORD);
    TEST_ASSERT_TRUE(ds_modal_is_open());
    TEST_ASSERT_NOT_NULL(find_label(list, "Nowa nazwa serwera", true));
    TEST_ASSERT_EQUAL(0, count_labels_any(list, "Ekipa z serwera"));
    TEST_ASSERT_EQUAL_UINT32(7, lv_obj_get_child_count(list));
    /* Lock closes the window. */
    apply_sample("snapshot_locked.json");
    at_ms(500);
    TEST_ASSERT_FALSE(ds_modal_is_open());
}

static void test_chats_chat_error_shows_discord_only(void)
{
    start_active();
    apply_sample("topic_chat_error.json");
    show(DS_SCR_COMM);
    lv_obj_t *t = chats_card();
    static const char *const order[] = {"Marta Wiśniewska", "Paweł, Ola, Kuba",
                                        "Ekipa z serwera"};
    assert_rows_in_order(t, order, 3);
    TEST_ASSERT_EQUAL(0, count_labels_any(t, "Zofia Żółkiewska"));
    TEST_ASSERT_EQUAL(1, count_visible_exact(chats_header(), DS_ICON_HISTORY));
    TEST_ASSERT_NOT_NULL(find_label(chats_header(), "5", true));
    at_ms(1000);
    TEST_ASSERT_TRUE(ds_test_snapshot_check(lv_screen_active(), "scr_comm_chats_discord_only"));
    tap(center_of(must_find(tile(DS_SCR_COMM), "Czaty", true)));
    TEST_ASSERT_TRUE(ds_modal_is_open());
    TEST_ASSERT_NOT_NULL(find_label(lv_screen_active(), "Dane nieaktualne", true));
    TEST_ASSERT_NOT_NULL(find_label(lv_screen_active(), "Google: HTTP 401", true));
}

static void test_chats_discord_not_running_shows_chat_only(void)
{
    start_active();
    apply_json(DISCORD_NOT_RUNNING);
    show(DS_SCR_COMM);
    lv_obj_t *t = chats_card();
    static const char *const order[] = {"Zofia Żółkiewska", "Zespół płatności", "Ogłoszenia"};
    assert_rows_in_order(t, order, 3);
    TEST_ASSERT_EQUAL(0, count_labels_any(t, "Marta Wiśniewska"));
    TEST_ASSERT_NOT_NULL(find_label(chats_header(), "6", true));
    TEST_ASSERT_EQUAL(0, count_visible_exact(chats_header(), DS_ICON_HISTORY));
    at_ms(1000);
    TEST_ASSERT_TRUE(ds_test_snapshot_check(lv_screen_active(), "scr_comm_chats_chat_only"));
}

static void test_chats_both_errors_show_chat_card(void)
{
    start_active();
    apply_sample("topic_chat_error.json");
    apply_json(DISCORD_ERROR);
    show(DS_SCR_COMM);
    lv_obj_t *t = tile(DS_SCR_COMM);
    TEST_ASSERT_NOT_NULL(find_label(t, "Czaty", true));
    TEST_ASSERT_NOT_NULL(find_label(t, "Google: HTTP 401", true));
    TEST_ASSERT_NULL(find_label(t, "DBus: odmowa", false));
    TEST_ASSERT_EQUAL(0, count_labels_any(t, "Marta Wiśniewska"));
    /* Without data a tap on the card does not open a window. */
    tap(center_of(must_find(t, "Google: HTTP 401", true)));
    TEST_ASSERT_FALSE(ds_modal_is_open());
}

/* Chat error with Discord closed: the Chat error card as before the stage (decision 2026-10-07). */
static void test_chats_chat_error_and_discord_closed_show_chat_card(void)
{
    start_active();
    apply_sample("topic_chat_error.json");
    apply_json(DISCORD_NOT_RUNNING);
    show(DS_SCR_COMM);
    lv_obj_t *t = tile(DS_SCR_COMM);
    TEST_ASSERT_NOT_NULL(find_label(t, "Czaty", true));
    TEST_ASSERT_NOT_NULL(find_label(t, "Google: HTTP 401", true));
    TEST_ASSERT_NULL(find_label(t, "Brak nieprzeczytanych", false));
    TEST_ASSERT_EQUAL(0, count_labels_any(t, "Marta Wiśniewska"));
    TEST_ASSERT_EQUAL(0, count_visible_exact(t, DS_ICON_HISTORY));
    at_ms(1000);
    TEST_ASSERT_TRUE(
        ds_test_snapshot_check(lv_screen_active(), "scr_comm_chats_chat_error_discord_closed"));
    /* Without data a tap on the card does not open a window. */
    tap(center_of(must_find(t, "Google: HTTP 401", true)));
    TEST_ASSERT_FALSE(ds_modal_is_open());
}

static void test_chats_disabled_chat_and_discord_error_show_discord_card(void)
{
    start_active();
    apply_json(CHAT_DISABLED);
    apply_json(DISCORD_ERROR);
    show(DS_SCR_COMM);
    lv_obj_t *t = tile(DS_SCR_COMM);
    TEST_ASSERT_NOT_NULL(find_label(t, "Czaty", true));
    TEST_ASSERT_NOT_NULL(find_label(
        t, "DBus: odmowa monitora szyny (org.freedesktop.DBus.Error.AccessDenied)", true));
    TEST_ASSERT_NULL(find_label(t, "Wyłączone w configu", true));
}

static void test_chats_without_discord_topic(void)
{
    start_active();
    /* Older daemon: there is no discord topic. */
    ds_model_reset_topic(&s_model, "discord");
    model_changed(DS_T_DISCORD);
    show(DS_SCR_COMM);
    lv_obj_t *t = chats_card();
    static const char *const order[] = {"Zofia Żółkiewska", "Zespół płatności", "Ogłoszenia"};
    assert_rows_in_order(t, order, 3);
    TEST_ASSERT_NOT_NULL(find_label(chats_header(), "6", true));
    TEST_ASSERT_EQUAL(0, count_visible_exact(chats_header(), DS_ICON_HISTORY));
}

static void test_chats_newer_discord_message_goes_first(void)
{
    start_active();
    show(DS_SCR_COMM);
    /* "Ekipa z serwera" gets a message at 09:40 (discord topic only). */
    DS_TM_DISCORD(&s_model)->conversations[2].last.at = EPOCH_0941 - 60;
    model_changed(DS_T_DISCORD);
    lv_obj_t *t = chats_card();
    static const char *const order[] = {"Ekipa z serwera", "Marta Wiśniewska",
                                        "Zofia Żółkiewska", "Paweł, Ola, Kuba"};
    assert_rows_in_order(t, order, 4);
    TEST_ASSERT_EQUAL(0, count_labels_any(t, "Zespół płatności"));
}

static void test_chats_lock_hides_content(void)
{
    static const char *const secrets[] = {"Marta Wiśniewska", "Zofia Żółkiewska",
                                          "Wrzucisz zrzut ekranu", "Gramy dziś o 20",
                                          "Ekipa z serwera", "Zażółć gęślą jaźń",
                                          "Wdrożenie przesunięte"};
    start_active();
    show(DS_SCR_COMM);
    TEST_ASSERT_NOT_NULL(find_label(tile(DS_SCR_COMM), "Marta Wiśniewska", true));
    /* Slot of the Czaty tile (data card and unavailable card). */
    lv_obj_t *slot = lv_obj_get_parent(lv_obj_get_parent(chats_header()));
    /* Lock: a snapshot with session locked and redacted topics. */
    apply_sample("snapshot_locked.json");
    ds_test_render();
    TEST_ASSERT_FALSE(ds_model_active(&s_model));
    for (size_t i = 0; i < sizeof(secrets) / sizeof(secrets[0]); i++) {
        TEST_ASSERT_EQUAL_MESSAGE(0, count_labels_any(slot, secrets[i]), secrets[i]);
        TEST_ASSERT_EQUAL_MESSAGE(0, count_labels_any(lv_screen_active(), secrets[i]), secrets[i]);
    }
    apply_sample("snapshot_active.json");
    ds_test_render();
    TEST_ASSERT_NOT_NULL(find_label(slot, "Marta Wiśniewska", true));
    TEST_ASSERT_NOT_NULL(find_label(slot, "Zofia Żółkiewska", true));
}

/* --- Screen helper functions --------------------------------------------------------- */

static void set_clock(const char *iso, const char *date)
{
    ds_text_copy(DS_TM_CLOCK(&s_model)->iso, sizeof(DS_TM_CLOCK(&s_model)->iso), iso);
    ds_text_copy(DS_TM_CLOCK(&s_model)->date, sizeof(DS_TM_CLOCK(&s_model)->date), date);
}

static void test_scr_hhmm_zones_and_midnight(void)
{
    char out[6];
    set_clock("2026-10-06T09:41:00+02:00", "2026-10-06");
    ds_scr_hhmm(&s_model, EPOCH_0941, out);
    TEST_ASSERT_EQUAL_STRING("09:41", out);
    /* 22:00Z is midnight in Warsaw: a new local day. */
    int64_t midnight = EPOCH_0941 + 51540;
    ds_scr_hhmm(&s_model, midnight, out);
    TEST_ASSERT_EQUAL_STRING("00:00", out);
    TEST_ASSERT_EQUAL(20733, ds_scr_local_day(&s_model, midnight));
    TEST_ASSERT_EQUAL(20732, ds_scr_local_day(&s_model, midnight - 1));
    set_clock("2026-10-06T02:41:00-05:00", "2026-10-06");
    ds_scr_hhmm(&s_model, EPOCH_0941, out);
    TEST_ASSERT_EQUAL_STRING("02:41", out);
    set_clock("2026-10-06T07:41:00Z", "2026-10-06");
    ds_scr_hhmm(&s_model, EPOCH_0941, out);
    TEST_ASSERT_EQUAL_STRING("07:41", out);
    /* Without a zone: UTC; time before 1970: correct hour. */
    set_clock("", "");
    ds_scr_hhmm(&s_model, -60, out);
    TEST_ASSERT_EQUAL_STRING("23:59", out);
    TEST_ASSERT_EQUAL(-1, ds_scr_local_day(&s_model, -60));
}

static void test_scr_date_days(void)
{
    int32_t d = -5;
    TEST_ASSERT_TRUE(ds_scr_date_days("1970-01-01", &d));
    TEST_ASSERT_EQUAL(0, d);
    TEST_ASSERT_TRUE(ds_scr_date_days("2000-03-01", &d));
    TEST_ASSERT_EQUAL(11017, d);
    TEST_ASSERT_TRUE(ds_scr_date_days("2024-02-29", &d));
    TEST_ASSERT_EQUAL(19782, d);
    TEST_ASSERT_TRUE(ds_scr_date_days("2026-10-06", &d));
    TEST_ASSERT_EQUAL(20732, d);
    const char *bad[] = {"2026-13-01", "2026-00-10", "2026-10-32", "2026-1-01", "", "2026/10/06",
                         "2026-10-06T"};
    for (size_t i = 0; i < sizeof(bad) / sizeof(bad[0]); i++) {
        d = 7;
        TEST_ASSERT_FALSE_MESSAGE(ds_scr_date_days(bad[i], &d), bad[i]);
        TEST_ASSERT_EQUAL(7, d);
    }
    TEST_ASSERT_FALSE(ds_scr_date_days(NULL, &d));
}

static void test_scr_due_text(void)
{
    char out[48];
    uint32_t color = 0;
    set_clock("2026-10-06T09:41:00+02:00", "2026-10-06");
    ds_scr_due_text(&s_model, "2026-10-05", out, sizeof(out), &color);
    TEST_ASSERT_EQUAL_STRING("Po terminie", out);
    TEST_ASSERT_EQUAL_HEX32(DS_C_DANGER, color);
    ds_scr_due_text(&s_model, "2026-10-06", out, sizeof(out), &color);
    TEST_ASSERT_EQUAL_STRING("Dziś", out);
    TEST_ASSERT_EQUAL_HEX32(DS_C_ACCENT_DARK, color);
    ds_scr_due_text(&s_model, "2026-10-07", out, sizeof(out), &color);
    TEST_ASSERT_EQUAL_STRING("Jutro", out);
    TEST_ASSERT_EQUAL_HEX32(DS_C_MUTED, color);
    ds_scr_due_text(&s_model, "2026-10-09", out, sizeof(out), &color);
    TEST_ASSERT_EQUAL_STRING("9 października", out);
    ds_scr_due_text(&s_model, "", out, sizeof(out), &color);
    TEST_ASSERT_EQUAL_STRING("", out);
    /* Year boundary. */
    set_clock("2026-12-31T23:59:00+01:00", "2026-12-31");
    ds_scr_due_text(&s_model, "2027-01-01", out, sizeof(out), &color);
    TEST_ASSERT_EQUAL_STRING("Jutro", out);
    ds_scr_due_text(&s_model, "2026-12-30", out, sizeof(out), &color);
    TEST_ASSERT_EQUAL_STRING("Po terminie", out);
}

static void test_scr_temp_and_round_clamp(void)
{
    char out[16];
    ds_scr_temp(out, sizeof(out), 13.4);
    TEST_ASSERT_EQUAL_STRING("13°", out);
    ds_scr_temp(out, sizeof(out), -2.5);
    TEST_ASSERT_EQUAL_STRING("-3°", out);
    ds_scr_temp(out, sizeof(out), -0.4);
    TEST_ASSERT_EQUAL_STRING("0°", out);
    ds_scr_temp(out, sizeof(out), 1e300);
    TEST_ASSERT_EQUAL_STRING("999°", out);
    ds_scr_temp(out, sizeof(out), -1e300);
    TEST_ASSERT_EQUAL_STRING("-999°", out);
    volatile double zero = 0.0;
    ds_scr_temp(out, sizeof(out), zero / zero);
    TEST_ASSERT_EQUAL_STRING("0°", out);
    TEST_ASSERT_EQUAL(999, ds_scr_round(5e12, 0, 999));
    TEST_ASSERT_EQUAL(0, ds_scr_round(-3.0, 0, 999));
    TEST_ASSERT_EQUAL(15, ds_scr_round(14.6, 0, 999));
}

/* --- Real ds_app with a network fake ---------------------------------------------- */

static void real_on_model(ds_slot_mask_t c)
{
    ds_ui_model_changed(ds_app_model(), c);
}

static void real_on_event(const ds_event_t *ev)
{
    ds_ui_event(ev);
}

static void real_on_connection(bool c)
{
    ds_ui_connection(c);
}

static const ds_app_listener_t k_real_listener = {real_on_model, real_on_event,
                                                  real_on_connection, NULL};

static bool real_fetch_art(ds_ui_http_cb_t cb, void *user)
{
    (void)cb;
    (void)user;
    return false;
}

static const ds_ui_deps_t k_real_deps = {ds_app_action, ds_app_cancel, real_fetch_art};

static void send_sample(const char *name)
{
    char *json = ds_samples_load(name);
    TEST_ASSERT_NOT_NULL_MESSAGE(json, name);
    ds_fake_net_message(json);
    free(json);
}

/* Id of the last sent action (from the frame {"…","id":"aN",…}). */
static void last_action_id(char *out, size_t cap)
{
    TEST_ASSERT_TRUE(ds_fake_net_sent_count() > 0);
    const char *frame = ds_fake_net_sent(ds_fake_net_sent_count() - 1);
    const char *p = strstr(frame, "\"id\":\"");
    TEST_ASSERT_NOT_NULL(p);
    p += 6;
    size_t n = 0;
    while (p[n] != '"' && n + 1 < cap) {
        out[n] = p[n];
        n++;
    }
    out[n] = '\0';
}

static void test_real_app_late_results_are_ignored(void)
{
    ds_ui_init(lv_display_get_default(), &k_real_deps);
    ds_app_set_listener(&k_real_listener);
    ds_app_init();
    ds_fake_net_reset();
    ds_app_init();
    ds_fake_net_open();
    send_sample("hello.json");
    send_sample("snapshot_active.json");
    ds_test_render();

    /* A mail row with an action removed by a new list: a late error without a tile. */
    show(DS_SCR_COMM);
    tap(center_of(clickable_of(must_find(tile(DS_SCR_COMM), "Faktura do akceptacji", true))));
    TEST_ASSERT_NOT_NULL(strstr(ds_fake_net_sent(ds_fake_net_sent_count() - 1), "mail.open"));
    char id[16];
    last_action_id(id, sizeof(id));
    send_sample("topic_mail_ok.json");
    char frame[256];
    snprintf(frame, sizeof(frame),
             "{\"v\":1,\"type\":\"action_result\",\"id\":\"%s\",\"ok\":false,\"result\":null,"
             "\"error\":{\"code\":\"failed\",\"message\":\"Spóźniony błąd\"}}",
             id);
    ds_fake_net_message(frame);
    at_ms(300);
    TEST_ASSERT_FALSE(toast_has("Spóźniony błąd"));

    /* jira.transitions after the window closes: the result does not open the transitions list. */
    show(DS_SCR_WORK);
    tap(center_of(clickable_of(must_find(tile(DS_SCR_WORK), "Błąd zaokrąglenia", false))));
    ds_test_render();
    tap(center_of(clickable_of(must_find(lv_screen_active(), "Zmień status", true))));
    TEST_ASSERT_NOT_NULL(strstr(ds_fake_net_sent(ds_fake_net_sent_count() - 1), "jira.transitions"));
    last_action_id(id, sizeof(id));
    ds_modal_close();
    ds_test_render();
    char *ok = ds_samples_load("action_result_ok.json");
    TEST_ASSERT_NOT_NULL(ok);
    char *pos = strstr(ok, "\"a-100\"");
    TEST_ASSERT_NOT_NULL(pos);
    char result[2048];
    snprintf(result, sizeof(result), "%.*s\"%s\"%s", (int)(pos - ok), ok, id, pos + 7);
    free(ok);
    ds_fake_net_message(result);
    at_ms(600);
    TEST_ASSERT_FALSE(ds_modal_is_open());
    TEST_ASSERT_NULL(find_label(lv_screen_active(), "Rozpocznij pracę", true));

    ds_app_set_listener(NULL);
}

int main(void)
{
    UNITY_BEGIN();
    RUN_TEST(test_snapshot_start);
    RUN_TEST(test_snapshot_start_no_meetings);
    RUN_TEST(test_snapshot_comm);
    RUN_TEST(test_snapshot_comm_mail_stale);
    RUN_TEST(test_snapshot_work);
    RUN_TEST(test_snapshot_work_tasks_disabled);
    RUN_TEST(test_join_button_runs_meet_join);
    RUN_TEST(test_join_autojoin_true_without_toast);
    RUN_TEST(test_join_sync_error_shows_toast_and_unblocks);
    RUN_TEST(test_join_survives_clock_update);
    RUN_TEST(test_next_meeting_countdown_variants);
    RUN_TEST(test_today_row_joins_meeting);
    RUN_TEST(test_today_row_join_error_toast);
    RUN_TEST(test_today_row_without_meet_does_nothing);
    RUN_TEST(test_long_press_today_row_refreshes_calendar);
    RUN_TEST(test_mail_row_opens_mail);
    RUN_TEST(test_mail_row_without_id_is_inactive);
    RUN_TEST(test_refresh_during_action_cancels_it);
    RUN_TEST(test_mail_card_opens_full_list);
    RUN_TEST(test_long_press_mail_card_refreshes);
    RUN_TEST(test_chat_row_opens_space);
    RUN_TEST(test_messenger_tile_opens_app);
    RUN_TEST(test_task_complete_then_undo);
    RUN_TEST(test_task_complete_survives_list_refresh);
    RUN_TEST(test_task_sync_error_rebuilds_list);
    RUN_TEST(test_refresh_error_replaces_info);
    RUN_TEST(test_jira_ticket_transitions);
    RUN_TEST(test_jira_open_from_modal);
    RUN_TEST(test_modal_close_cancels_transitions);
    RUN_TEST(test_pr_row_opens_pr);
    RUN_TEST(test_long_press_column_header_refreshes);
    RUN_TEST(test_lock_clears_screen_content);
    RUN_TEST(test_lock_with_open_modal_clears_everything);
    RUN_TEST(test_disconnect_clears_everything);
    RUN_TEST(test_unlock_without_new_data_shows_nothing);
    RUN_TEST(test_today_lists_only_todays_meetings);
    RUN_TEST(test_snapshot_start_tomorrow);
    RUN_TEST(test_stale_marks_weather_and_messengers);
    RUN_TEST(test_long_press_work_row_refreshes_without_action);
    RUN_TEST(test_rebuild_keeps_scroll_position);
    RUN_TEST(test_clock_only_restyles_today_rows);
    RUN_TEST(test_info_does_not_drop_undo);
    RUN_TEST(test_modal_stale_note_follows_topic);
    RUN_TEST(test_ticket_modal_closes_when_issue_gone);
    RUN_TEST(test_change_status_inactive_during_transition);
    RUN_TEST(test_hidden_counters_have_no_text);
    RUN_TEST(test_tasks_state_reset_when_data_lost);
    RUN_TEST(test_chats_tile_from_samples);
    RUN_TEST(test_messenger_cards_brand_icons);
    RUN_TEST(test_discord_row_opens_discord);
    RUN_TEST(test_discord_row_without_conversation_does_nothing);
    RUN_TEST(test_long_press_discord_row_refreshes_chat);
    RUN_TEST(test_chats_card_opens_full_list);
    RUN_TEST(test_chats_modal_follows_discord);
    RUN_TEST(test_chats_chat_error_shows_discord_only);
    RUN_TEST(test_chats_discord_not_running_shows_chat_only);
    RUN_TEST(test_chats_both_errors_show_chat_card);
    RUN_TEST(test_chats_chat_error_and_discord_closed_show_chat_card);
    RUN_TEST(test_chats_disabled_chat_and_discord_error_show_discord_card);
    RUN_TEST(test_chats_without_discord_topic);
    RUN_TEST(test_chats_newer_discord_message_goes_first);
    RUN_TEST(test_chats_lock_hides_content);
    RUN_TEST(test_scr_hhmm_zones_and_midnight);
    RUN_TEST(test_scr_date_days);
    RUN_TEST(test_scr_due_text);
    RUN_TEST(test_scr_temp_and_round_clamp);
    RUN_TEST(test_real_app_late_results_are_ignored);
    return UNITY_END();
}
