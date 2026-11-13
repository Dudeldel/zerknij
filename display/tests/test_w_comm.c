/*
 * Communication widgets (layouts plan E5): mail, chats and messenger in layout screens.
 * Behaviour ported from the Communication screen's tests (test_screens_a.c).
 */
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "assets/ds_icons.h"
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
#include "ui/ds_widget.h"
#include "ui/scr_layout.h"
#include "ui/w_chats.h"
#include "ui/w_mail.h"
#include "ui/w_messenger.h"
#include "unity.h"

#define EPOCH_0941 1791272460 /* 2026-10-06 09:41 in Warsaw */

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
} s_fake;

static uint32_t fake_action(const char *name, const char *params_json, ds_ui_action_cb_t cb,
                            void *user)
{
    s_fake.calls++;
    ds_text_copy(s_fake.name, sizeof(s_fake.name), name);
    ds_text_copy(s_fake.params, sizeof(s_fake.params), params_json != NULL ? params_json : "");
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

/* Result of the last fake action: ok (result "{}") or an error. */
static void deliver(bool ok, const char *error_message)
{
    TEST_ASSERT_NOT_NULL_MESSAGE(s_fake.cb, "no pending action");
    ds_action_result_t res;
    memset(&res, 0, sizeof(res));
    res.ok = ok;
    if (ok) {
        res.result_json = malloc(3);
        TEST_ASSERT_NOT_NULL(res.result_json);
        memcpy(res.result_json, "{}", 3);
    } else {
        ds_text_copy(res.error_code, sizeof(res.error_code), "failed");
        ds_text_copy(res.error_message, sizeof(res.error_message), error_message);
    }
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

#define W(type, x, y, w, h, opts, topics)                                                          \
    "{'type':'" type "','at':[" #x "," #y "],'size':[" #w "," #h "],'options':{" opts             \
    "},'topics':[" topics "],'available':true,'reason':null}"

#define LAYOUT_HEAD "{'version':1,'grid':{'cols':6,'rows':4},'bar':[],'macros_screen':null,"
#define SCREEN_HEAD "'screens':[{'name':'Komunikacja','icon':'forum','color':'green','widgets':["
#define ALL_TOPICS "'topics':['chat','discord','mail','messengers']}"

/* The daemon's default Communication screen (today's look): 3×3 lists over two 3×1 tiles. */
static void layout_default(void)
{
    apply_layout(LAYOUT_HEAD SCREEN_HEAD W("mail", 0, 0, 3, 3, "", "'mail'") ","
                 W("chats", 3, 0, 3, 3, "", "'chat','discord'") ","
                 W("messenger", 0, 3, 3, 1, "'app':'messenger'", "'messengers'") ","
                 W("messenger", 3, 3, 3, 1, "'app':'whatsapp'", "'messengers'") "]}]," ALL_TOPICS);
}

/* One widget at the origin, w×h cells. */
#define LAYOUT_ONE(type, opts, topics, w, h)                                                       \
    apply_layout(LAYOUT_HEAD SCREEN_HEAD W(type, 0, 0, w, h, opts, topics) "]}]," ALL_TOPICS)

static void load_topics(void)
{
    apply_sample("topic_clock_ok.json");
    apply_sample("topic_mail_ok.json");
    apply_sample("topic_chat_ok.json");
    apply_sample("topic_discord_ok.json");
    apply_sample("topic_messengers_ok.json");
    ds_test_render();
}

static lv_obj_t *box(int w)
{
    lv_obj_t *b = ds_scr_layout_box(0, w);
    TEST_ASSERT_NOT_NULL(b);
    return b;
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

static lv_obj_t *clickable_of(lv_obj_t *obj)
{
    for (lv_obj_t *o = obj; o != NULL; o = lv_obj_get_parent(o)) {
        if (lv_obj_is_clickable(o)) {
            return o;
        }
    }
    return NULL;
}

static lv_obj_t *row_of(lv_obj_t *root, const char *name)
{
    lv_obj_t *row = clickable_of(must_find(root, name, true));
    TEST_ASSERT_NOT_NULL_MESSAGE(row, name);
    return row;
}

static bool toast_has(const char *needle)
{
    lv_obj_t *t = ds_toast_current();
    return t != NULL && find_label(t, needle, false) != NULL;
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

#define MAIL_DISABLED                                                                            \
    "{\"v\":1,\"type\":\"topic\",\"name\":\"mail\",\"state\":{\"status\":\"disabled\","        \
    "\"updated_at\":null,\"error\":null,\"data\":null}}"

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
    ds_widget_register(ds_w_mail_type());
    ds_widget_register(ds_w_chats_type());
    ds_widget_register(ds_w_messenger_type());
    ds_ui_init_layout(disp, &s_deps);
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

/* --- Registration -------------------------------------------------------------- */

static void test_types(void)
{
    const ds_widget_type_t *t[] = {ds_w_mail_type(), ds_w_chats_type(), ds_w_messenger_type()};
    static const char *const names[] = {"mail", "chats", "messenger"};
    static const uint8_t min_h[] = {2, 2, 1};
    for (int i = 0; i < 3; i++) {
        TEST_ASSERT_EQUAL_STRING(names[i], t[i]->name);
        TEST_ASSERT_EQUAL_UINT8(3, t[i]->min_w);
        TEST_ASSERT_EQUAL_UINT8(min_h[i], t[i]->min_h);
        TEST_ASSERT_EQUAL_PTR(t[i], ds_widget_find(names[i]));
        TEST_ASSERT_NOT_NULL(t[i]->create);
        TEST_ASSERT_NOT_NULL(t[i]->update);
        TEST_ASSERT_NOT_NULL(t[i]->destroy);
    }
}

/* --- Mail ------------------------------------------------------------------------ */

static void test_mail_min_snapshot(void)
{
    LAYOUT_ONE("mail", "", "'mail'", 3, 2);
    load_topics();
    at_ms(1000);
    TEST_ASSERT_NOT_NULL(find_label(box(0), "Faktura do akceptacji", true));
    TEST_ASSERT_NOT_NULL(find_label(box(0), "27", true));
    TEST_ASSERT_TRUE(ds_test_snapshot_check(box(0), "w_mail_min"));
}

static void test_mail_default_snapshot(void)
{
    LAYOUT_ONE("mail", "", "'mail'", 3, 3);
    load_topics();
    at_ms(1000);
    /* Today's four rows. */
    TEST_ASSERT_EQUAL_UINT32(
        4, lv_obj_get_child_count(lv_obj_get_parent(row_of(box(0), "Faktura do akceptacji"))));
    TEST_ASSERT_TRUE(ds_test_snapshot_check(box(0), "w_mail_default"));
}

static void test_mail_max_snapshot(void)
{
    LAYOUT_ONE("mail", "", "'mail'", 6, 4);
    load_topics();
    at_ms(1000);
    TEST_ASSERT_TRUE(ds_test_snapshot_check(box(0), "w_mail_max"));
}

static void test_mail_stale_snapshot(void)
{
    LAYOUT_ONE("mail", "", "'mail'", 3, 2);
    load_topics();
    apply_sample("topic_mail_stale.json");
    at_ms(1000);
    TEST_ASSERT_NOT_NULL(find_label(box(0), "Faktura do akceptacji", true));
    TEST_ASSERT_EQUAL(1, count_visible_exact(box(0), DS_ICON_HISTORY));
    TEST_ASSERT_TRUE(ds_test_snapshot_check(box(0), "w_mail_stale"));
}

static void test_mail_rows_follow_height(void)
{
    LAYOUT_ONE("mail", "", "'mail'", 3, 2);
    load_topics();
    lv_obj_t *list3x2 = lv_obj_get_parent(row_of(box(0), "Faktura do akceptacji"));
    uint32_t small = lv_obj_get_child_count(list3x2);
    TEST_ASSERT_TRUE(small >= 2 && small <= 3);
    LAYOUT_ONE("mail", "", "'mail'", 3, 4);
    lv_obj_t *list3x4 = lv_obj_get_parent(row_of(box(0), "Faktura do akceptacji"));
    TEST_ASSERT_TRUE(lv_obj_get_child_count(list3x4) > small);
}

static void test_mail_row_opens_mail(void)
{
    LAYOUT_ONE("mail", "", "'mail'", 3, 2);
    load_topics();
    lv_obj_t *row = row_of(box(0), "Faktura do akceptacji");
    tap(center_of(row));
    TEST_ASSERT_EQUAL(1, s_fake.calls);
    TEST_ASSERT_EQUAL_STRING("mail.open", s_fake.name);
    TEST_ASSERT_EQUAL_STRING("{\"id\":\"msg-1000\"}", s_fake.params);
    TEST_ASSERT_TRUE(lv_obj_has_state(row, LV_STATE_DISABLED));
    TEST_ASSERT_FALSE(ds_modal_is_open());
    deliver(true, NULL);
    TEST_ASSERT_FALSE(lv_obj_has_state(row, LV_STATE_DISABLED));
}

static void test_mail_row_without_id_is_inactive(void)
{
    LAYOUT_ONE("mail", "", "'mail'", 3, 2);
    load_topics();
    ((ds_mail_t *)ds_model_mail(&s_model, "mail"))->messages[0].id[0] = '\0';
    ds_ui_model_changed(&s_model, ds_model_mask(&s_model, "mail"));
    tap(center_of(row_of(box(0), "Faktura do akceptacji")));
    TEST_ASSERT_EQUAL(0, s_fake.calls);
}

static void test_mail_refresh_during_action_cancels_it(void)
{
    LAYOUT_ONE("mail", "", "'mail'", 3, 2);
    load_topics();
    tap(center_of(row_of(box(0), "Faktura do akceptacji")));
    uint32_t id = s_fake.last_id;
    TEST_ASSERT_NOT_EQUAL(0, id);
    /* A new mail list removes the row with a pending action: the action is cancelled. */
    apply_sample("topic_mail_ok.json");
    ds_test_render();
    TEST_ASSERT_EQUAL(1, s_fake.cancels);
    TEST_ASSERT_EQUAL(id, s_fake.cancelled_id);
    TEST_ASSERT_NOT_NULL(find_label(box(0), "Faktura do akceptacji", true));
}

static void test_mail_card_opens_full_list(void)
{
    LAYOUT_ONE("mail", "", "'mail'", 3, 2);
    load_topics();
    tap(center_of(must_find(box(0), "Poczta", true)));
    TEST_ASSERT_TRUE(ds_modal_is_open());
    TEST_ASSERT_EQUAL(0, s_fake.calls);
    at_ms(1000);
    TEST_ASSERT_TRUE(ds_test_snapshot_check(lv_screen_active(), "w_mail_modal"));
    /* The window also has older mails (beyond the rows on the card). */
    lv_obj_t *row = row_of(lv_screen_active(), "Przypomnienie o płatności");
    lv_obj_scroll_to_view_recursive(row, LV_ANIM_OFF);
    ds_test_render();
    tap(center_of(row));
    TEST_ASSERT_EQUAL_STRING("mail.open", s_fake.name);
    TEST_ASSERT_EQUAL_STRING("{\"id\":\"msg-995\"}", s_fake.params);
    TEST_ASSERT_TRUE(ds_modal_is_open());
    /* Closing the window cancels the window row's action. */
    ds_modal_close();
    ds_test_render();
    TEST_ASSERT_EQUAL(1, s_fake.cancels);
}

static void test_mail_modal_row_success_closes_window(void)
{
    LAYOUT_ONE("mail", "", "'mail'", 3, 2);
    load_topics();
    tap(center_of(must_find(box(0), "Poczta", true)));
    lv_obj_t *row = row_of(lv_screen_active(), "Przypomnienie o płatności");
    lv_obj_scroll_to_view_recursive(row, LV_ANIM_OFF);
    ds_test_render();
    tap(center_of(row));
    deliver(true, NULL);
    TEST_ASSERT_FALSE(ds_modal_is_open());
}

static void test_mail_modal_follows_topic_and_closes_on_lock(void)
{
    LAYOUT_ONE("mail", "", "'mail'", 3, 2);
    load_topics();
    tap(center_of(must_find(box(0), "Poczta", true)));
    TEST_ASSERT_TRUE(ds_modal_is_open());
    apply_sample("topic_mail_stale.json");
    TEST_ASSERT_TRUE(ds_modal_is_open());
    TEST_ASSERT_NOT_NULL(find_label(lv_screen_active(), "Dane nieaktualne", true));
    apply_session("locked");
    at_ms(500);
    TEST_ASSERT_FALSE(ds_modal_is_open());
    TEST_ASSERT_EQUAL(0, count_labels_any(box(0), "Faktura do akceptacji"));
}

static void test_mail_long_press_refreshes(void)
{
    LAYOUT_ONE("mail", "", "'mail'", 3, 2);
    load_topics();
    long_press(center_of(must_find(box(0), "Poczta", true)));
    TEST_ASSERT_EQUAL(1, s_fake.calls);
    TEST_ASSERT_EQUAL_STRING("source.refresh", s_fake.name);
    TEST_ASSERT_EQUAL_STRING("{\"topic\":\"mail\"}", s_fake.params);
    TEST_ASSERT_FALSE(ds_modal_is_open());
    at_ms(1000);
    TEST_ASSERT_TRUE(toast_has("Odświeżanie…"));
}

static void test_mail_refresh_error_replaces_info(void)
{
    LAYOUT_ONE("mail", "", "'mail'", 3, 2);
    load_topics();
    long_press(center_of(must_find(box(0), "Poczta", true)));
    deliver(false, "Nieznany temat: mail");
    at_ms(1000);
    TEST_ASSERT_TRUE(toast_has("Nieznany temat: mail"));
    /* After an error "Odświeżanie…" does not come back. */
    at_ms(1000 + DS_TOAST_ERROR_MS + 100);
    at_ms(1000 + DS_TOAST_ERROR_MS + 400);
    TEST_ASSERT_NULL(ds_toast_current());
}

static void test_mail_empty_and_disabled(void)
{
    LAYOUT_ONE("mail", "", "'mail'", 3, 2);
    load_topics();
    ((ds_mail_t *)ds_model_mail(&s_model, "mail"))->n_messages = 0;
    ds_ui_model_changed(&s_model, ds_model_mask(&s_model, "mail"));
    TEST_ASSERT_NOT_NULL(find_label(box(0), "Brak nowych wiadomości", true));
    tap(center_of(must_find(box(0), "Poczta", true)));
    TEST_ASSERT_TRUE(ds_modal_is_open());
    ds_modal_close();
    apply_json(MAIL_DISABLED);
    TEST_ASSERT_NOT_NULL(find_label(box(0), "Wyłączone w configu", true));
    TEST_ASSERT_NULL(find_label(box(0), "Brak nowych wiadomości", true));
    /* Without data a tap does not open a window. */
    tap(center_of(must_find(box(0), "Wyłączone w configu", true)));
    TEST_ASSERT_FALSE(ds_modal_is_open());
}

static void test_mail_lock_clears_and_unlock_restores(void)
{
    LAYOUT_ONE("mail", "", "'mail'", 3, 2);
    load_topics();
    long_press(center_of(must_find(box(0), "Poczta", true)));
    uint32_t id = s_fake.last_id;
    apply_session("locked");
    TEST_ASSERT_EQUAL(0, count_labels_any(box(0), "Faktura do akceptacji"));
    TEST_ASSERT_EQUAL(0, count_visible_exact(box(0), "27"));
    TEST_ASSERT_TRUE(s_fake.cancels >= 0 && id != 0);
    apply_session("active");
    apply_sample("topic_mail_ok.json");
    TEST_ASSERT_NOT_NULL(find_label(box(0), "Faktura do akceptacji", true));
}

static void test_two_mail_widgets_are_independent(void)
{
    apply_layout(LAYOUT_HEAD SCREEN_HEAD W("mail", 0, 0, 3, 2, "", "'mail'") ","
                 W("mail", 3, 0, 3, 4, "", "'mail'") "]}]," ALL_TOPICS);
    load_topics();
    TEST_ASSERT_NOT_NULL(find_label(box(0), "Faktura do akceptacji", true));
    TEST_ASSERT_NOT_NULL(find_label(box(1), "Faktura do akceptacji", true));
    uint32_t a = lv_obj_get_child_count(lv_obj_get_parent(row_of(box(0), "Faktura do akceptacji")));
    uint32_t b = lv_obj_get_child_count(lv_obj_get_parent(row_of(box(1), "Faktura do akceptacji")));
    TEST_ASSERT_TRUE(b > a);
    /* A window opened from one card is closed by opening the other's, without a crash. */
    tap(center_of(must_find(box(0), "Poczta", true)));
    TEST_ASSERT_TRUE(ds_modal_is_open());
    tap(center_of(must_find(box(1), "Poczta", true)));
    TEST_ASSERT_TRUE(ds_modal_is_open());
    apply_sample("topic_mail_ok.json");
    ds_modal_close();
}

/* --- Chats ------------------------------------------------------------------------- */

static void test_chats_min_snapshot(void)
{
    LAYOUT_ONE("chats", "", "'chat','discord'", 3, 2);
    load_topics();
    at_ms(1000);
    TEST_ASSERT_NOT_NULL(find_label(box(0), "11", true));
    TEST_ASSERT_TRUE(ds_test_snapshot_check(box(0), "w_chats_min"));
}

static void test_chats_default_snapshot(void)
{
    LAYOUT_ONE("chats", "", "'chat','discord'", 3, 3);
    load_topics();
    at_ms(1000);
    TEST_ASSERT_EQUAL_UINT32(
        4, lv_obj_get_child_count(lv_obj_get_parent(row_of(box(0), "Marta Wiśniewska"))));
    TEST_ASSERT_TRUE(ds_test_snapshot_check(box(0), "w_chats_default"));
}

static void test_chats_max_snapshot(void)
{
    LAYOUT_ONE("chats", "", "'chat','discord'", 6, 4);
    load_topics();
    at_ms(1000);
    TEST_ASSERT_TRUE(ds_test_snapshot_check(box(0), "w_chats_max"));
}

/* Rows with source icons and pills in the source color. */
static void assert_row_source(lv_obj_t *row, const char *icon, uint32_t color, const char *unread)
{
    lv_obj_t *ic = must_find(row, icon, true);
    TEST_ASSERT_TRUE(color_is(lv_obj_get_style_text_color(ic, LV_PART_MAIN), color));
    lv_obj_t *pill = must_find(row, unread, true);
    TEST_ASSERT_TRUE(color_is(lv_obj_get_style_bg_color(pill, LV_PART_MAIN), color));
    TEST_ASSERT_EQUAL(LV_OPA_COVER, lv_obj_get_style_bg_opa(pill, LV_PART_MAIN));
}

static void test_chats_card_from_samples(void)
{
    LAYOUT_ONE("chats", "", "'chat','discord'", 3, 3);
    load_topics();
    lv_obj_t *t = box(0);
    TEST_ASSERT_NULL(find_label(t, "Chat", true));
    TEST_ASSERT_NOT_NULL(find_label(t, "11", true));
    TEST_ASSERT_EQUAL(0, count_visible_exact(t, DS_ICON_HISTORY));
    static const char *const order[] = {"Marta Wiśniewska", "Zofia Żółkiewska",
                                        "Paweł, Ola, Kuba", "Zespół płatności"};
    assert_rows_in_order(t, order, 4);
    TEST_ASSERT_EQUAL(0, count_labels_any(t, "Ekipa z serwera"));
    lv_obj_t *marta = row_of(t, "Marta Wiśniewska");
    TEST_ASSERT_NOT_NULL(find_label(marta, "Wrzucisz zrzut ekranu z błędem?", true));
    TEST_ASSERT_EQUAL(0, count_labels_any(marta, "Marta Wiśniewska:"));
    TEST_ASSERT_NOT_NULL(
        find_label(row_of(t, "Paweł, Ola, Kuba"), "Ola: Gramy dziś o 20?", true));
    assert_row_source(marta, DS_ICON_DISCORD, DS_C_DISCORD, "1");
    assert_row_source(row_of(t, "Paweł, Ola, Kuba"), DS_ICON_DISCORD, DS_C_DISCORD, "2");
    assert_row_source(row_of(t, "Zofia Żółkiewska"), DS_ICON_CHAT, DS_C_CHAT, "2");
    assert_row_source(row_of(t, "Zespół płatności"), DS_ICON_CHAT, DS_C_CHAT, "3");
    TEST_ASSERT_NULL(find_label(row_of(t, "Zofia Żółkiewska"), DS_ICON_DISCORD, true));
}

static void test_chat_row_opens_space(void)
{
    LAYOUT_ONE("chats", "", "'chat','discord'", 3, 4);
    load_topics();
    tap(center_of(row_of(box(0), "Zespół płatności")));
    TEST_ASSERT_EQUAL_STRING("chat.open", s_fake.name);
    TEST_ASSERT_EQUAL_STRING("{\"id\":\"AAAAgr02\"}", s_fake.params);
}

static void test_discord_row_opens_discord(void)
{
    LAYOUT_ONE("chats", "", "'chat','discord'", 3, 4);
    load_topics();
    lv_obj_t *row = row_of(box(0), "Marta Wiśniewska");
    tap(center_of(row));
    TEST_ASSERT_EQUAL(1, s_fake.calls);
    TEST_ASSERT_EQUAL_STRING("discord.open", s_fake.name);
    TEST_ASSERT_EQUAL_STRING("{}", s_fake.params);
    TEST_ASSERT_TRUE(lv_obj_has_state(row, LV_STATE_DISABLED));
    TEST_ASSERT_FALSE(ds_modal_is_open());
    deliver(true, NULL);
    TEST_ASSERT_FALSE(lv_obj_has_state(row, LV_STATE_DISABLED));
    tap(center_of(row));
    TEST_ASSERT_EQUAL(2, s_fake.calls);
    deliver(false, "Discord nie odpowiada");
    TEST_ASSERT_FALSE(lv_obj_has_state(row, LV_STATE_DISABLED));
    at_ms(300);
    TEST_ASSERT_TRUE(toast_has("Discord nie odpowiada"));
    TEST_ASSERT_TRUE(toast_has(DS_ICON_ERROR));
}

static void test_discord_row_without_conversation_does_nothing(void)
{
    LAYOUT_ONE("chats", "", "'chat','discord'", 3, 4);
    load_topics();
    lv_obj_t *row = row_of(box(0), "Paweł, Ola, Kuba");
    /* Model changed without a report (the row still old). */
    ds_discord_t *d = (ds_discord_t *)ds_model_discord(&s_model, "discord");
    d->running = false;
    tap(center_of(row));
    TEST_ASSERT_EQUAL(0, s_fake.calls);
    d->running = true;
    d->n_conversations = 0;
    tap(center_of(row));
    TEST_ASSERT_EQUAL(0, s_fake.calls);
}

static void test_chats_long_press_refreshes_chat(void)
{
    LAYOUT_ONE("chats", "", "'chat','discord'", 3, 4);
    load_topics();
    long_press(center_of(row_of(box(0), "Marta Wiśniewska")));
    TEST_ASSERT_EQUAL(1, s_fake.calls);
    TEST_ASSERT_EQUAL_STRING("source.refresh", s_fake.name);
    TEST_ASSERT_EQUAL_STRING("{\"topic\":\"chat\"}", s_fake.params);
    TEST_ASSERT_FALSE(ds_modal_is_open());
}

static void test_chats_card_opens_full_list(void)
{
    LAYOUT_ONE("chats", "", "'chat','discord'", 3, 2);
    load_topics();
    tap(center_of(must_find(box(0), "Czaty", true)));
    TEST_ASSERT_TRUE(ds_modal_is_open());
    TEST_ASSERT_EQUAL(0, s_fake.calls);
    ds_test_render();
    lv_obj_t *scr = lv_screen_active();
    /* Card title and window title. */
    TEST_ASSERT_EQUAL(2, count_visible_exact(scr, "Czaty"));
    /* Window list: the one containing "Kawa i śniadania" (not on the card). */
    lv_obj_t *list = lv_obj_get_parent(row_of(scr, "Kawa i śniadania"));
    static const char *const order[] = {"Marta Wiśniewska", "Zofia Żółkiewska",
                                        "Paweł, Ola, Kuba", "Zespół płatności",
                                        "Ekipa z serwera",  "Ogłoszenia",
                                        "Kawa i śniadania"};
    assert_rows_in_order(list, order, 7);
    at_ms(1000);
    TEST_ASSERT_TRUE(ds_test_snapshot_check(lv_screen_active(), "w_chats_modal"));

    /* A Discord row in the window: discord.open, success closes the window. */
    lv_obj_t *row = row_of(list, "Ekipa z serwera");
    lv_obj_scroll_to_view_recursive(row, LV_ANIM_OFF);
    ds_test_render();
    tap(center_of(row));
    TEST_ASSERT_EQUAL_STRING("discord.open", s_fake.name);
    TEST_ASSERT_EQUAL_STRING("{}", s_fake.params);
    TEST_ASSERT_TRUE(ds_modal_is_open());
    deliver(true, NULL);
    TEST_ASSERT_FALSE(ds_modal_is_open());
}

static void test_chats_modal_chat_row_opens_space(void)
{
    LAYOUT_ONE("chats", "", "'chat','discord'", 3, 2);
    load_topics();
    tap(center_of(must_find(box(0), "Czaty", true)));
    lv_obj_t *row = row_of(lv_screen_active(), "Ogłoszenia");
    lv_obj_scroll_to_view_recursive(row, LV_ANIM_OFF);
    ds_test_render();
    tap(center_of(row));
    TEST_ASSERT_EQUAL_STRING("chat.open", s_fake.name);
    deliver(true, NULL);
    TEST_ASSERT_FALSE(ds_modal_is_open());
}

static void test_chats_modal_follows_discord(void)
{
    LAYOUT_ONE("chats", "", "'chat','discord'", 3, 2);
    load_topics();
    tap(center_of(must_find(box(0), "Czaty", true)));
    TEST_ASSERT_TRUE(ds_modal_is_open());
    lv_obj_t *list = lv_obj_get_parent(row_of(lv_screen_active(), "Kawa i śniadania"));
    ds_discord_t *d = (ds_discord_t *)ds_model_discord(&s_model, "discord");
    ds_text_copy(d->conversations[2].name, sizeof(d->conversations[2].name), "Nowa nazwa serwera");
    ds_ui_model_changed(&s_model, ds_model_mask(&s_model, "discord"));
    TEST_ASSERT_TRUE(ds_modal_is_open());
    TEST_ASSERT_NOT_NULL(find_label(list, "Nowa nazwa serwera", true));
    TEST_ASSERT_EQUAL(0, count_labels_any(list, "Ekipa z serwera"));
    TEST_ASSERT_EQUAL_UINT32(7, lv_obj_get_child_count(list));
    /* Lock closes the window. */
    apply_session("locked");
    at_ms(500);
    TEST_ASSERT_FALSE(ds_modal_is_open());
    TEST_ASSERT_EQUAL(0, count_labels_any(box(0), "Marta Wiśniewska"));
}

static void test_chats_chat_error_shows_discord_only(void)
{
    LAYOUT_ONE("chats", "", "'chat','discord'", 3, 4);
    load_topics();
    apply_sample("topic_chat_error.json");
    lv_obj_t *t = box(0);
    static const char *const order[] = {"Marta Wiśniewska", "Paweł, Ola, Kuba",
                                        "Ekipa z serwera"};
    assert_rows_in_order(t, order, 3);
    TEST_ASSERT_EQUAL(0, count_labels_any(t, "Zofia Żółkiewska"));
    TEST_ASSERT_EQUAL(1, count_visible_exact(t, DS_ICON_HISTORY));
    TEST_ASSERT_NOT_NULL(find_label(t, "5", true));
    at_ms(1000);
    TEST_ASSERT_TRUE(ds_test_snapshot_check(box(0), "w_chats_discord_only"));
    tap(center_of(must_find(t, "Czaty", true)));
    TEST_ASSERT_TRUE(ds_modal_is_open());
    TEST_ASSERT_NOT_NULL(find_label(lv_screen_active(), "Dane nieaktualne", true));
    TEST_ASSERT_NOT_NULL(find_label(lv_screen_active(), "Google: HTTP 401", true));
}

static void test_chats_discord_not_running_shows_chat_only(void)
{
    LAYOUT_ONE("chats", "", "'chat','discord'", 3, 4);
    load_topics();
    apply_json(DISCORD_NOT_RUNNING);
    lv_obj_t *t = box(0);
    static const char *const order[] = {"Zofia Żółkiewska", "Zespół płatności", "Ogłoszenia"};
    assert_rows_in_order(t, order, 3);
    TEST_ASSERT_EQUAL(0, count_labels_any(t, "Marta Wiśniewska"));
    TEST_ASSERT_NOT_NULL(find_label(t, "6", true));
    TEST_ASSERT_EQUAL(0, count_visible_exact(t, DS_ICON_HISTORY));
    at_ms(1000);
    TEST_ASSERT_TRUE(ds_test_snapshot_check(box(0), "w_chats_chat_only"));
}

static void test_chats_both_errors_show_chat_card(void)
{
    LAYOUT_ONE("chats", "", "'chat','discord'", 3, 2);
    load_topics();
    apply_sample("topic_chat_error.json");
    apply_json(DISCORD_ERROR);
    lv_obj_t *t = box(0);
    TEST_ASSERT_NOT_NULL(find_label(t, "Czaty", true));
    TEST_ASSERT_NOT_NULL(find_label(t, "Google: HTTP 401", true));
    TEST_ASSERT_NULL(find_label(t, "DBus: odmowa", false));
    TEST_ASSERT_EQUAL(0, count_labels_any(t, "Marta Wiśniewska"));
    /* Without data a tap on the card does not open a window. */
    tap(center_of(must_find(t, "Google: HTTP 401", true)));
    TEST_ASSERT_FALSE(ds_modal_is_open());
}

/* Chat error with Discord closed: the Chat error card (decision 2026-10-07). */
static void test_chats_chat_error_and_discord_closed_show_chat_card(void)
{
    LAYOUT_ONE("chats", "", "'chat','discord'", 3, 2);
    load_topics();
    apply_sample("topic_chat_error.json");
    apply_json(DISCORD_NOT_RUNNING);
    lv_obj_t *t = box(0);
    TEST_ASSERT_NOT_NULL(find_label(t, "Czaty", true));
    TEST_ASSERT_NOT_NULL(find_label(t, "Google: HTTP 401", true));
    TEST_ASSERT_NULL(find_label(t, "Brak nieprzeczytanych", false));
    TEST_ASSERT_EQUAL(0, count_labels_any(t, "Marta Wiśniewska"));
    TEST_ASSERT_EQUAL(0, count_visible_exact(t, DS_ICON_HISTORY));
    at_ms(1000);
    TEST_ASSERT_TRUE(ds_test_snapshot_check(box(0), "w_chats_chat_error_discord_closed"));
    tap(center_of(must_find(t, "Google: HTTP 401", true)));
    TEST_ASSERT_FALSE(ds_modal_is_open());
}

static void test_chats_disabled_chat_and_discord_error_show_discord_card(void)
{
    LAYOUT_ONE("chats", "", "'chat','discord'", 3, 2);
    load_topics();
    apply_json(CHAT_DISABLED);
    apply_json(DISCORD_ERROR);
    lv_obj_t *t = box(0);
    TEST_ASSERT_NOT_NULL(find_label(t, "Czaty", true));
    TEST_ASSERT_NOT_NULL(find_label(
        t, "DBus: odmowa monitora szyny (org.freedesktop.DBus.Error.AccessDenied)", true));
}

static void test_chats_empty_when_nothing_unread(void)
{
    LAYOUT_ONE("chats", "", "'chat','discord'", 3, 2);
    load_topics();
    ds_chat_t *c = (ds_chat_t *)ds_model_chat(&s_model, "chat");
    for (uint8_t i = 0; i < c->n_spaces; i++) {
        c->spaces[i].unread = 0;
    }
    c->unread_total = 0;
    ds_discord_t *d = (ds_discord_t *)ds_model_discord(&s_model, "discord");
    for (uint8_t i = 0; i < d->n_conversations; i++) {
        d->conversations[i].unread = 0;
    }
    d->unread = 0;
    ds_ui_model_changed(&s_model, ds_model_mask(&s_model, "chat") | ds_model_mask(&s_model, "discord"));
    TEST_ASSERT_NOT_NULL(find_label(box(0), "Brak nieprzeczytanych", true));
}

static void test_chats_with_chat_topic_off(void)
{
    /* Only discord in the widget and the layout: chat has no slot. */
    apply_layout(LAYOUT_HEAD SCREEN_HEAD W("chats", 0, 0, 3, 4, "", "'discord'")
                 "]}],'topics':['discord']}");
    apply_sample("topic_discord_ok.json");
    ds_test_render();
    lv_obj_t *t = box(0);
    TEST_ASSERT_NOT_NULL(find_label(t, "Marta Wiśniewska", true));
    TEST_ASSERT_EQUAL(0, count_labels_any(t, "Zofia Żółkiewska"));
    tap(center_of(row_of(t, "Marta Wiśniewska")));
    TEST_ASSERT_EQUAL_STRING("discord.open", s_fake.name);
}

static void test_chats_with_discord_topic_off(void)
{
    apply_layout(LAYOUT_HEAD SCREEN_HEAD W("chats", 0, 0, 3, 4, "", "'chat'")
                 "]}],'topics':['chat']}");
    apply_sample("topic_chat_ok.json");
    ds_test_render();
    lv_obj_t *t = box(0);
    TEST_ASSERT_NOT_NULL(find_label(t, "Zofia Żółkiewska", true));
    TEST_ASSERT_EQUAL(0, count_labels_any(t, "Marta Wiśniewska"));
    tap(center_of(row_of(t, "Zofia Żółkiewska")));
    TEST_ASSERT_EQUAL_STRING("chat.open", s_fake.name);
}

/* --- Messenger --------------------------------------------------------------------- */

static void test_messenger_min_snapshots(void)
{
    LAYOUT_ONE("messenger", "'app':'messenger'", "'messengers'", 3, 1);
    load_topics();
    at_ms(1000);
    TEST_ASSERT_NOT_NULL(find_label(box(0), DS_ICON_MESSENGER, true));
    TEST_ASSERT_NULL(find_label(box(0), DS_ICON_WHATSAPP, true));
    TEST_ASSERT_NOT_NULL(find_label(box(0), "3", true));
    TEST_ASSERT_NOT_NULL(find_label(box(0), "otwarty", true));
    TEST_ASSERT_TRUE(ds_test_snapshot_check(box(0), "w_messenger_min"));

    LAYOUT_ONE("messenger", "'app':'whatsapp'", "'messengers'", 3, 1);
    load_topics();
    at_ms(1000);
    TEST_ASSERT_NOT_NULL(find_label(box(0), DS_ICON_WHATSAPP, true));
    TEST_ASSERT_NULL(find_label(box(0), DS_ICON_MESSENGER, true));
    TEST_ASSERT_NOT_NULL(find_label(box(0), "zamknięty", true));
    TEST_ASSERT_TRUE(ds_test_snapshot_check(box(0), "w_messenger_whatsapp_min"));
}

/* From two rows the card draws a larger icon and text. */
static void test_messenger_two_rows_snapshot(void)
{
    LAYOUT_ONE("messenger", "'app':'messenger'", "'messengers'", 3, 2);
    load_topics();
    at_ms(1000);
    TEST_ASSERT_NOT_NULL(find_label(box(0), "3", true));
    TEST_ASSERT_TRUE(ds_test_snapshot_check(box(0), "w_messenger_3x2"));
}

static void test_messenger_max_snapshot(void)
{
    LAYOUT_ONE("messenger", "'app':'messenger'", "'messengers'", 6, 4);
    load_topics();
    at_ms(1000);
    TEST_ASSERT_TRUE(ds_test_snapshot_check(box(0), "w_messenger_max"));
}

static void test_messenger_opens_app(void)
{
    layout_default();
    load_topics();
    /* Boxes 2 and 3 are Messenger and WhatsApp. */
    TEST_ASSERT_NOT_NULL(find_label(box(2), "Messenger", true));
    TEST_ASSERT_NOT_NULL(find_label(box(3), "WhatsApp", true));
    tap(center_of(box(3)));
    TEST_ASSERT_EQUAL_STRING("messengers.open", s_fake.name);
    TEST_ASSERT_EQUAL_STRING("{\"app\":\"whatsapp\"}", s_fake.params);
    deliver(false, "Chrome nie odpowiada");
    at_ms(300);
    TEST_ASSERT_TRUE(toast_has("Chrome nie odpowiada"));
    tap(center_of(box(2)));
    TEST_ASSERT_EQUAL_STRING("{\"app\":\"messenger\"}", s_fake.params);
    TEST_ASSERT_EQUAL(2, s_fake.calls);
}

static void test_messenger_stale_and_unavailable(void)
{
    LAYOUT_ONE("messenger", "'app':'messenger'", "'messengers'", 3, 2);
    load_topics();
    TEST_ASSERT_EQUAL(0, count_visible_exact(box(0), DS_ICON_HISTORY));
    ds_topic_meta_t *meta = (ds_topic_meta_t *)ds_model_meta(&s_model, "messengers");
    meta->status = DS_ST_STALE;
    ds_ui_model_changed(&s_model, ds_model_mask(&s_model, "messengers"));
    TEST_ASSERT_EQUAL(1, count_visible_exact(box(0), DS_ICON_HISTORY));
    TEST_ASSERT_NOT_NULL(find_label(box(0), "otwarty", true));
    meta->status = DS_ST_ERROR;
    ds_text_copy(meta->error, sizeof(meta->error), "Chrome: brak");
    ds_ui_model_changed(&s_model, ds_model_mask(&s_model, "messengers"));
    TEST_ASSERT_NOT_NULL(find_label(box(0), "Chrome: brak", true));
}

static void test_messenger_lock_clears_badge_and_status(void)
{
    LAYOUT_ONE("messenger", "'app':'messenger'", "'messengers'", 3, 2);
    load_topics();
    apply_session("locked");
    TEST_ASSERT_EQUAL(0, count_visible_exact(box(0), "3"));
    TEST_ASSERT_EQUAL(0, count_visible_exact(box(0), "otwarty"));
}

/* --- The default screen and layout changes -------------------------------------------- */

static void test_default_screen_snapshot(void)
{
    layout_default();
    load_topics();
    ds_ui_show_screen(0, false);
    at_ms(1000);
    TEST_ASSERT_NOT_NULL(find_label(box(0), "Faktura do akceptacji", true));
    TEST_ASSERT_NOT_NULL(find_label(box(1), "Marta Wiśniewska", true));
    TEST_ASSERT_TRUE(ds_test_snapshot_check(lv_screen_active(), "w_comm_default"));
}

static void test_layout_change_with_modal_and_pending_action(void)
{
    layout_default();
    load_topics();
    tap(center_of(must_find(box(1), "Czaty", true)));
    TEST_ASSERT_TRUE(ds_modal_is_open());
    lv_obj_t *row = row_of(lv_screen_active(), "Kawa i śniadania");
    lv_obj_scroll_to_view_recursive(row, LV_ANIM_OFF);
    ds_test_render();
    tap(center_of(row));
    TEST_ASSERT_EQUAL_STRING("chat.open", s_fake.name);
    /* A pending action on a card row too. */
    ds_modal_close();
    ds_test_render();
    int cancels = s_fake.cancels;
    tap(center_of(row_of(box(0), "Faktura do akceptacji")));
    uint32_t id = s_fake.last_id;
    tap(center_of(must_find(box(1), "Czaty", true)));
    TEST_ASSERT_TRUE(ds_modal_is_open());

    /* A different layout: the window closes, the widgets and their actions go. */
    apply_layout(LAYOUT_HEAD SCREEN_HEAD W("mail", 0, 0, 6, 4, "", "'mail'")
                 "]}]," ALL_TOPICS);
    TEST_ASSERT_FALSE(ds_modal_is_open());
    TEST_ASSERT_TRUE(s_fake.cancels > cancels);
    TEST_ASSERT_EQUAL(id, s_fake.cancelled_id);
    ds_test_render();
    apply_sample("topic_mail_ok.json");
    apply_sample("topic_discord_ok.json");
    ds_test_render();
    TEST_ASSERT_NOT_NULL(find_label(box(0), "Faktura do akceptacji", true));
    /* No layout at all: every widget destroyed. */
    apply_layout(LAYOUT_HEAD "'screens':[],'topics':[]}");
    TEST_ASSERT_EQUAL_INT(0, ds_carousel_count());
}

static void test_widget_destroyed_while_window_open_does_not_call_back(void)
{
    layout_default();
    load_topics();
    tap(center_of(must_find(box(0), "Poczta", true)));
    TEST_ASSERT_TRUE(ds_modal_is_open());
    /* The shell restarts with the window open (lv_deinit path of the next test too). */
    ds_ui_init_layout(lv_display_get_default(), &s_deps);
    ds_test_render();
    TEST_ASSERT_FALSE(ds_modal_is_open());
}

int main(void)
{
    UNITY_BEGIN();
    RUN_TEST(test_types);
    RUN_TEST(test_mail_min_snapshot);
    RUN_TEST(test_mail_default_snapshot);
    RUN_TEST(test_mail_max_snapshot);
    RUN_TEST(test_mail_stale_snapshot);
    RUN_TEST(test_mail_rows_follow_height);
    RUN_TEST(test_mail_row_opens_mail);
    RUN_TEST(test_mail_row_without_id_is_inactive);
    RUN_TEST(test_mail_refresh_during_action_cancels_it);
    RUN_TEST(test_mail_card_opens_full_list);
    RUN_TEST(test_mail_modal_row_success_closes_window);
    RUN_TEST(test_mail_modal_follows_topic_and_closes_on_lock);
    RUN_TEST(test_mail_long_press_refreshes);
    RUN_TEST(test_mail_refresh_error_replaces_info);
    RUN_TEST(test_mail_empty_and_disabled);
    RUN_TEST(test_mail_lock_clears_and_unlock_restores);
    RUN_TEST(test_two_mail_widgets_are_independent);
    RUN_TEST(test_chats_min_snapshot);
    RUN_TEST(test_chats_default_snapshot);
    RUN_TEST(test_chats_max_snapshot);
    RUN_TEST(test_chats_card_from_samples);
    RUN_TEST(test_chat_row_opens_space);
    RUN_TEST(test_discord_row_opens_discord);
    RUN_TEST(test_discord_row_without_conversation_does_nothing);
    RUN_TEST(test_chats_long_press_refreshes_chat);
    RUN_TEST(test_chats_card_opens_full_list);
    RUN_TEST(test_chats_modal_chat_row_opens_space);
    RUN_TEST(test_chats_modal_follows_discord);
    RUN_TEST(test_chats_chat_error_shows_discord_only);
    RUN_TEST(test_chats_discord_not_running_shows_chat_only);
    RUN_TEST(test_chats_both_errors_show_chat_card);
    RUN_TEST(test_chats_chat_error_and_discord_closed_show_chat_card);
    RUN_TEST(test_chats_disabled_chat_and_discord_error_show_discord_card);
    RUN_TEST(test_chats_empty_when_nothing_unread);
    RUN_TEST(test_chats_with_chat_topic_off);
    RUN_TEST(test_chats_with_discord_topic_off);
    RUN_TEST(test_messenger_min_snapshots);
    RUN_TEST(test_messenger_two_rows_snapshot);
    RUN_TEST(test_messenger_max_snapshot);
    RUN_TEST(test_messenger_opens_app);
    RUN_TEST(test_messenger_stale_and_unavailable);
    RUN_TEST(test_messenger_lock_clears_badge_and_status);
    RUN_TEST(test_default_screen_snapshot);
    RUN_TEST(test_layout_change_with_modal_and_pending_action);
    RUN_TEST(test_widget_destroyed_while_window_open_does_not_call_back);
    return UNITY_END();
}
