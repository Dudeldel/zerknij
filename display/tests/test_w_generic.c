/* Generic widgets (layouts plan E9): list, value and counter on view.<source>.<shape> topics. */
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "assets/ds_fonts.h"
#include "assets/ds_icons.h"
#include "ds_platform.h"
#include "ds_samples.h"
#include "ds_test_display.h"
#include "model/ds_model.h"
#include "model/ds_proto.h"
#include "ui/ds_carousel.h"
#include "ui/ds_macro_look.h"
#include "ui/ds_theme.h"
#include "ui/ds_toast.h"
#include "ui/ds_ui.h"
#include "ui/ds_widget.h"
#include "ui/scr_layout.h"
#include "ui/w_counter.h"
#include "ui/w_list.h"
#include "ui/w_value.h"
#include "unity.h"

#define EPOCH_0941 1791272460 /* 2026-10-06 09:41 in Warsaw */

static ds_model_t s_model;

/* --- Dependency fakes (actions) -------------------------------------------------- */

#define MAX_CALLS 16

typedef struct {
    char name[64];
    char params[256];
    ds_ui_action_cb_t cb;
    void *user;
} call_t;

static struct {
    call_t calls[MAX_CALLS];
    int n;
    int cancels;
} s_fake;

static uint32_t fake_action(const char *name, const char *params_json, ds_ui_action_cb_t cb,
                            void *user)
{
    TEST_ASSERT_TRUE(s_fake.n < MAX_CALLS);
    call_t *c = &s_fake.calls[s_fake.n++];
    snprintf(c->name, sizeof(c->name), "%s", name);
    snprintf(c->params, sizeof(c->params), "%s", params_json != NULL ? params_json : "");
    c->cb = cb;
    c->user = user;
    return (uint32_t)s_fake.n;
}

static void fake_cancel(uint32_t id)
{
    (void)id;
    s_fake.cancels++;
}

static bool fake_fetch_art(ds_ui_http_cb_t cb, void *user)
{
    (void)cb;
    (void)user;
    return false;
}

static const ds_ui_deps_t s_deps = {fake_action, fake_cancel, fake_fetch_art};

static void deliver_ok(int i)
{
    TEST_ASSERT_TRUE(i < s_fake.n);
    ds_action_result_t res;
    memset(&res, 0, sizeof(res));
    res.ok = true;
    s_fake.calls[i].cb(s_fake.calls[i].user, &res);
}

static void deliver_error(int i, const char *message)
{
    TEST_ASSERT_TRUE(i < s_fake.n);
    ds_action_result_t res;
    memset(&res, 0, sizeof(res));
    snprintf(res.error_code, sizeof(res.error_code), "failed");
    snprintf(res.error_message, sizeof(res.error_message), "%s", message);
    s_fake.calls[i].cb(s_fake.calls[i].user, &res);
}

/* --- Helpers ----------------------------------------------------------------------- */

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
    ds_model_release_retired(&s_model);
}

static void apply_sample(const char *name)
{
    char *json = ds_samples_load(name);
    TEST_ASSERT_NOT_NULL_MESSAGE(json, name);
    apply_json(json);
    free(json);
}

static void unquote(char *s)
{
    for (; *s != '\0'; s++) {
        if (*s == '\'') {
            *s = '"';
        }
    }
}

/* A view topic message written with ' for " (readability). */
static void apply_view(const char *topic, const char *status, const char *error_message,
                       const char *data)
{
    static char buf[16384];
    char err[256] = "null";
    if (error_message != NULL) {
        snprintf(err, sizeof(err),
                 "{'kind':'network','message':'%s','since':'2026-10-06T09:40:00+02:00'}",
                 error_message);
    }
    int n = snprintf(buf, sizeof(buf),
                     "{'v':1,'type':'topic','name':'%s','state':{'status':'%s',"
                     "'updated_at':'2026-10-06T09:40:30+02:00','error':%s,'data':%s}}",
                     topic, status, err, data);
    TEST_ASSERT_TRUE(n > 0 && (size_t)n < sizeof(buf));
    unquote(buf);
    apply_json(buf);
}

/* A layout with one screen and one widget of type at 0,0 with size w×h (cells). */
static void apply_layout_with(const char *type, int w, int h, const char *topic)
{
    static char buf[2048];
    snprintf(buf, sizeof(buf),
             "{'v':1,'type':'topic','name':'layout','state':{'status':'ok',"
             "'updated_at':'2026-10-06T09:41:00+02:00','error':null,'data':"
             "{'version':1,'grid':{'cols':6,'rows':4},'bar':[],'macros_screen':null,"
             "'screens':[{'name':'A','icon':'home','color':'green','widgets':["
             "{'type':'%s','at':[0,0],'size':[%d,%d],'options':{},'topics':['%s'],"
             "'available':true,'reason':null}]}],'topics':['%s']}}}",
             type, w, h, topic, topic);
    unquote(buf);
    apply_json(buf);
}

static void apply_empty_layout(void)
{
    char buf[512];
    snprintf(buf, sizeof(buf),
             "{'v':1,'type':'topic','name':'layout','state':{'status':'ok',"
             "'updated_at':'2026-10-06T09:41:00+02:00','error':null,'data':"
             "{'version':1,'grid':{'cols':6,'rows':4},'bar':[],'macros_screen':null,"
             "'screens':[],'topics':[]}}}");
    unquote(buf);
    apply_json(buf);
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

/* Visible labels under obj with exactly this text. */
static int count_labels(lv_obj_t *obj, const char *text)
{
    int n = 0;
    if (lv_obj_check_type(obj, &lv_label_class) && tree_visible(obj) &&
        strcmp(lv_label_get_text(obj), text) == 0) {
        n++;
    }
    uint32_t cnt = lv_obj_get_child_count(obj);
    for (uint32_t i = 0; i < cnt; i++) {
        n += count_labels(lv_obj_get_child(obj, (int32_t)i), text);
    }
    return n;
}

/* First visible label with this text; NULL when none. */
static lv_obj_t *find_label(lv_obj_t *obj, const char *text)
{
    if (lv_obj_check_type(obj, &lv_label_class) && tree_visible(obj) &&
        strcmp(lv_label_get_text(obj), text) == 0) {
        return obj;
    }
    uint32_t cnt = lv_obj_get_child_count(obj);
    for (uint32_t i = 0; i < cnt; i++) {
        lv_obj_t *r = find_label(lv_obj_get_child(obj, (int32_t)i), text);
        if (r != NULL) {
            return r;
        }
    }
    return NULL;
}

static const lv_font_t *font_of(lv_obj_t *obj, const char *text)
{
    lv_obj_t *l = find_label(obj, text);
    TEST_ASSERT_NOT_NULL_MESSAGE(l, text);
    return lv_obj_get_style_text_font(l, LV_PART_MAIN);
}

/* Every visible label under obj lies within the area a. */
static void assert_labels_within(lv_obj_t *obj, const lv_area_t *a)
{
    if (lv_obj_check_type(obj, &lv_label_class) && tree_visible(obj) &&
        lv_label_get_text(obj)[0] != '\0') {
        lv_area_t c;
        lv_obj_get_coords(obj, &c);
        char msg[160];
        snprintf(msg, sizeof(msg), "label \"%s\" (%d,%d)-(%d,%d) in (%d,%d)-(%d,%d)",
                 lv_label_get_text(obj), (int)c.x1, (int)c.y1, (int)c.x2, (int)c.y2, (int)a->x1,
                 (int)a->y1, (int)a->x2, (int)a->y2);
        TEST_ASSERT_TRUE_MESSAGE(c.x1 >= a->x1 && c.y1 >= a->y1 && c.x2 <= a->x2 && c.y2 <= a->y2,
                                 msg);
    }
    uint32_t cnt = lv_obj_get_child_count(obj);
    for (uint32_t i = 0; i < cnt; i++) {
        assert_labels_within(lv_obj_get_child(obj, (int32_t)i), a);
    }
}

static void assert_within_box(lv_obj_t *box)
{
    lv_obj_update_layout(box);
    lv_area_t a;
    lv_obj_get_coords(box, &a);
    assert_labels_within(box, &a);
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

static void tap(lv_obj_t *obj)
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

/* The widget's box (screen 0, widget 0) after the layout was laid out. */
static lv_obj_t *widget_box(void)
{
    lv_obj_t *box = ds_scr_layout_box(0, 0);
    TEST_ASSERT_NOT_NULL(box);
    lv_obj_update_layout(box);
    return box;
}

/* The list widget's scrolling list: the card's second child (after the header). */
static lv_obj_t *list_of(lv_obj_t *box)
{
    lv_obj_t *card = lv_obj_get_child(box, 0);
    TEST_ASSERT_EQUAL_UINT32(2, lv_obj_get_child_count(card));
    return lv_obj_get_child(card, 1);
}

static lv_obj_t *row_of(int i)
{
    lv_obj_t *row = lv_obj_get_child(list_of(widget_box()), i);
    TEST_ASSERT_NOT_NULL(row);
    return row;
}

/* A list view with n items, every one with an action. */
static void apply_long_list(int n, const char *badge_suffix)
{
    static char data[12000];
    int len = snprintf(data, sizeof(data), "{'header':'Długa lista','items':[");
    for (int i = 0; i < n; i++) {
        len += snprintf(data + len, sizeof(data) - (size_t)len,
                        "%s{'title':'Pozycja %d','subtitle':'Podtytuł %d','icon':'star',"
                        "'badge':'%d%s','action':{'name':'example.open','params':{'id':'item-%d'}}}",
                        i > 0 ? "," : "", i, i, i, badge_suffix, i);
    }
    snprintf(data + len, sizeof(data) - (size_t)len, "],'count':%d}", n);
    apply_view("view.example.list", "ok", NULL, data);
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
    ds_widget_register(ds_w_list_type());
    ds_widget_register(ds_w_value_type());
    ds_widget_register(ds_w_counter_type());
    ds_ui_init_layout(disp, &s_deps);
    s_indev = lv_indev_create();
    lv_indev_set_type(s_indev, LV_INDEV_TYPE_POINTER);
    lv_indev_set_read_cb(s_indev, touch_read);
    s_touch_state = LV_INDEV_STATE_RELEASED;
    ds_ui_connection(true);
    apply_json("{\"v\":1,\"type\":\"topic\",\"name\":\"session\",\"state\":{\"status\":\"ok\","
               "\"updated_at\":\"2026-10-06T07:58:12+02:00\",\"error\":null,\"data\":{\"state\":"
               "\"active\",\"since\":\"2026-10-06T07:58:12+02:00\"}}}");
}

void tearDown(void)
{
    lv_obj_invalidate(lv_screen_active());
    lv_refr_now(NULL);
    lv_deinit();
    ds_model_deinit(&s_model);
}

/* --- Types ----------------------------------------------------------------------------- */

static void test_types(void)
{
    TEST_ASSERT_EQUAL_STRING("list", ds_w_list_type()->name);
    TEST_ASSERT_EQUAL_UINT8(2, ds_w_list_type()->min_w);
    TEST_ASSERT_EQUAL_UINT8(2, ds_w_list_type()->min_h);
    TEST_ASSERT_EQUAL_STRING("value", ds_w_value_type()->name);
    TEST_ASSERT_EQUAL_UINT8(1, ds_w_value_type()->min_w);
    TEST_ASSERT_EQUAL_UINT8(1, ds_w_value_type()->min_h);
    TEST_ASSERT_EQUAL_STRING("counter", ds_w_counter_type()->name);
    TEST_ASSERT_EQUAL_UINT8(1, ds_w_counter_type()->min_w);
    TEST_ASSERT_EQUAL_UINT8(1, ds_w_counter_type()->min_h);
}

/* --- List ------------------------------------------------------------------------------ */

static void test_list_rows(void)
{
    apply_layout_with("list", 3, 2, "view.example.list");
    apply_sample("topic_view_list_ok.json");
    at_ms(1000);
    lv_obj_t *box = widget_box();
    TEST_ASSERT_EQUAL_INT(1, count_labels(box, "Przykład"));
    TEST_ASSERT_EQUAL_INT(1, count_labels(box, "3")); /* the count in the header */
    TEST_ASSERT_EQUAL_INT(1, count_labels(box, "Zaktualizować dokumentację"));
    TEST_ASSERT_EQUAL_INT(1, count_labels(box, "Dziś"));
    TEST_ASSERT_EQUAL_INT(1, count_labels(box, "2")); /* the badge of the first row */
    TEST_ASSERT_EQUAL_INT(1, count_labels(box, "Przejrzeć zgłoszenia"));
    TEST_ASSERT_EQUAL_INT(1, count_labels(box, "Tylko do odczytu"));
    TEST_ASSERT_EQUAL_INT(1, count_labels(box, ds_macro_icon_glyph("description")));
    TEST_ASSERT_EQUAL_INT(1, count_labels(box, ds_macro_icon_glyph("star")));
    TEST_ASSERT_EQUAL_UINT32(3, lv_obj_get_child_count(list_of(box)));
    /* Rows with an action are tappable, the note without one is not (and not dimmed). */
    TEST_ASSERT_TRUE(lv_obj_is_clickable(row_of(0)));
    TEST_ASSERT_TRUE(lv_obj_is_clickable(row_of(1)));
    TEST_ASSERT_FALSE(lv_obj_is_clickable(row_of(2)));
    TEST_ASSERT_FALSE(lv_obj_has_state(row_of(2), LV_STATE_DISABLED));
    TEST_ASSERT_EQUAL_INT(0, count_labels(box, "Brak pozycji"));
}

static void test_list_tap_runs_action(void)
{
    apply_layout_with("list", 3, 2, "view.example.list");
    apply_sample("topic_view_list_ok.json");
    at_ms(1000);

    tap(row_of(0));
    TEST_ASSERT_EQUAL_INT(1, s_fake.n);
    TEST_ASSERT_EQUAL_STRING("example.open", s_fake.calls[0].name);
    TEST_ASSERT_NOT_NULL(strstr(s_fake.calls[0].params, "\"id\":\"item-1\""));
    /* Busy while running: the row is dimmed and a second tap is ignored. */
    TEST_ASSERT_TRUE(lv_obj_has_state(row_of(0), LV_STATE_DISABLED));
    tap(row_of(1));
    TEST_ASSERT_EQUAL_INT(1, s_fake.n);
    deliver_ok(0);
    TEST_ASSERT_FALSE(lv_obj_has_state(row_of(0), LV_STATE_DISABLED));
    TEST_ASSERT_NULL(ds_toast_current());

    /* The second row: its own parameters; an error gives a toast and frees the row. */
    tap(row_of(1));
    TEST_ASSERT_EQUAL_INT(2, s_fake.n);
    TEST_ASSERT_NOT_NULL(strstr(s_fake.calls[1].params, "\"id\":\"item-2\""));
    deliver_error(1, "Nie udało się otworzyć");
    at_ms(1300);
    TEST_ASSERT_NOT_NULL(ds_toast_current());
    TEST_ASSERT_EQUAL_INT(1, count_labels(lv_screen_active(), "Nie udało się otworzyć"));
    TEST_ASSERT_FALSE(lv_obj_has_state(row_of(1), LV_STATE_DISABLED));

    /* A row without an action does nothing. */
    tap(row_of(2));
    TEST_ASSERT_EQUAL_INT(2, s_fake.n);
}

static void test_list_pending_survives_update(void)
{
    apply_layout_with("list", 3, 2, "view.example.list");
    apply_sample("topic_view_list_ok.json");
    tap(row_of(0));
    TEST_ASSERT_EQUAL_INT(1, s_fake.n);
    /* The topic arrives again: the rows are rebuilt, the action stays attached and shown. */
    apply_sample("topic_view_list_ok.json");
    TEST_ASSERT_EQUAL_INT(0, s_fake.cancels);
    TEST_ASSERT_TRUE(lv_obj_has_state(row_of(0), LV_STATE_DISABLED));
    TEST_ASSERT_FALSE(lv_obj_has_state(row_of(1), LV_STATE_DISABLED));
    deliver_ok(0);
    TEST_ASSERT_FALSE(lv_obj_has_state(row_of(0), LV_STATE_DISABLED));
}

static void test_list_layout_change_cancels_pending(void)
{
    apply_layout_with("list", 3, 2, "view.example.list");
    apply_sample("topic_view_list_ok.json");
    tap(row_of(0));
    TEST_ASSERT_EQUAL_INT(1, s_fake.n);
    /* A new layout while the action runs: the widget goes, the action is cancelled. */
    apply_empty_layout();
    TEST_ASSERT_EQUAL_INT(1, s_fake.cancels);
    TEST_ASSERT_EQUAL_INT(0, ds_ui_screen_count());
    /* And one more list built and replaced without a pending action. */
    apply_layout_with("list", 2, 2, "view.example.list");
    apply_sample("topic_view_list_ok.json");
    apply_layout_with("list", 6, 4, "view.example.list");
    TEST_ASSERT_EQUAL_INT(1, s_fake.cancels);
    TEST_ASSERT_EQUAL_UINT32(3, lv_obj_get_child_count(list_of(widget_box())));
}

static void test_list_long_scrolls(void)
{
    apply_layout_with("list", 3, 2, "view.example.list");
    apply_long_list(20, "");
    at_ms(1000);
    lv_obj_t *list = list_of(widget_box());
    TEST_ASSERT_EQUAL_UINT32(20, lv_obj_get_child_count(list));
    TEST_ASSERT_TRUE(lv_obj_get_scroll_bottom(list) > 0);
    TEST_ASSERT_EQUAL_INT32(0, lv_obj_get_scroll_y(list));
    /* The header counts the 20 items and says so ("20"). */
    TEST_ASSERT_EQUAL_INT(1, count_labels(widget_box(), "Długa lista"));
    TEST_ASSERT_EQUAL_INT(1, count_labels(widget_box(), "20"));

    lv_obj_scroll_to_y(list, 150, LV_ANIM_OFF);
    int32_t y = lv_obj_get_scroll_y(list);
    TEST_ASSERT_EQUAL_INT32(150, y);
    /* An update keeps the scroll position. */
    apply_long_list(20, "!");
    TEST_ASSERT_EQUAL_INT32(150, lv_obj_get_scroll_y(lv_obj_get_child(lv_obj_get_child(widget_box(), 0), 1)));
    /* The bottom row is reachable and tappable. */
    lv_obj_scroll_to_y(list, 100000, LV_ANIM_OFF);
    lv_obj_update_layout(list);
    TEST_ASSERT_EQUAL_INT32(0, lv_obj_get_scroll_bottom(list));
    tap(lv_obj_get_child(list, 19));
    TEST_ASSERT_EQUAL_INT(1, s_fake.n);
    TEST_ASSERT_NOT_NULL(strstr(s_fake.calls[0].params, "item-19"));
}

static void test_list_locked_shows_count_only(void)
{
    apply_layout_with("list", 3, 2, "view.example.list");
    apply_sample("topic_view_list_ok.json");
    apply_sample("topic_view_list_locked.json");
    at_ms(1000);
    lv_obj_t *box = widget_box();
    TEST_ASSERT_EQUAL_INT(0, count_labels(box, "Przykład"));
    TEST_ASSERT_EQUAL_INT(0, count_labels(box, "Zaktualizować dokumentację"));
    TEST_ASSERT_EQUAL_INT(0, count_labels(box, "Brak pozycji"));
    TEST_ASSERT_EQUAL_INT(1, count_labels(box, "3"));
    TEST_ASSERT_EQUAL_UINT32(0, lv_obj_get_child_count(list_of(box)));
    TEST_ASSERT_TRUE(ds_test_snapshot_check(box, "w_list_locked"));

    /* Unlocked again: the items return. */
    apply_sample("topic_view_list_ok.json");
    TEST_ASSERT_EQUAL_UINT32(3, lv_obj_get_child_count(list_of(widget_box())));
    TEST_ASSERT_EQUAL_INT(1, count_labels(widget_box(), "Przykład"));

    /* Locked without a count (counts hidden): an empty card. */
    apply_view("view.example.list", "redacted", NULL, "null");
    TEST_ASSERT_EQUAL_UINT32(0, lv_obj_get_child_count(list_of(widget_box())));
    TEST_ASSERT_EQUAL_INT(0, count_labels(widget_box(), "Przykład"));
    TEST_ASSERT_EQUAL_INT(0, count_labels(widget_box(), "3"));
}

static void test_list_states(void)
{
    apply_layout_with("list", 3, 2, "view.example.list");
    /* No state yet: an empty card. */
    TEST_ASSERT_EQUAL_UINT32(0, lv_obj_get_child_count(list_of(widget_box())));

    /* Error: the grey card with the source and the message, the data card hidden. */
    apply_view("view.example.list", "error", "Google: HTTP 401", "null");
    lv_obj_t *box = widget_box();
    TEST_ASSERT_EQUAL_INT(1, count_labels(box, "Google: HTTP 401"));
    TEST_ASSERT_EQUAL_INT(1, count_labels(box, "Example"));
    TEST_ASSERT_TRUE(lv_obj_is_hidden(lv_obj_get_child(box, 0)));
    /* Disabled. */
    apply_view("view.example.list", "disabled", "Brak sekcji example", "null");
    TEST_ASSERT_EQUAL_INT(1, count_labels(widget_box(), "Wyłączone w configu"));
    TEST_ASSERT_EQUAL_INT(0, count_labels(widget_box(), "Google: HTTP 401"));
    TEST_ASSERT_EQUAL_UINT32(2, lv_obj_get_child_count(widget_box()));

    /* Stale: the data stay, with the stale mark. */
    apply_view("view.example.list", "stale", "Brak połączenia",
               "{'header':'Stare','items':[{'title':'Jedna','subtitle':null,'icon':null,"
               "'badge':null,'action':null}],'count':1}");
    box = widget_box();
    TEST_ASSERT_EQUAL_INT(1, count_labels(box, "Jedna"));
    TEST_ASSERT_EQUAL_INT(1, count_labels(box, DS_ICON_HISTORY));
    TEST_ASSERT_EQUAL_INT(0, count_labels(box, "Wyłączone w configu"));
    apply_view("view.example.list", "ok", NULL,
               "{'header':'Nowe','items':[{'title':'Jedna','subtitle':null,'icon':null,"
               "'badge':null,'action':null}],'count':1}");
    TEST_ASSERT_EQUAL_INT(0, count_labels(widget_box(), DS_ICON_HISTORY));
    TEST_ASSERT_EQUAL_UINT32(1, lv_obj_get_child_count(widget_box()));

    /* Empty list. */
    apply_view("view.example.list", "ok", NULL, "{'header':'Pusto','items':[],'count':0}");
    TEST_ASSERT_EQUAL_INT(1, count_labels(widget_box(), "Brak pozycji"));
    TEST_ASSERT_EQUAL_INT(1, count_labels(widget_box(), "Pusto"));

    /* The content is cleared (disconnect, lock): nothing is left. */
    apply_sample("topic_view_list_ok.json");
    ds_model_clear_content(&s_model);
    ds_ui_model_changed(&s_model, DS_SLOT_MASK_ALL);
    TEST_ASSERT_EQUAL_UINT32(0, lv_obj_get_child_count(list_of(widget_box())));
    TEST_ASSERT_EQUAL_INT(0, count_labels(widget_box(), "Przykład"));
}

static void test_list_within_box_at_min(void)
{
    apply_layout_with("list", 2, 2, "view.example.list");
    apply_sample("topic_view_list_ok.json");
    lv_obj_t *box = widget_box();
    lv_area_t a;
    lv_obj_get_coords(box, &a);
    TEST_ASSERT_EQUAL_INT32(248, lv_area_get_width(&a));
    TEST_ASSERT_EQUAL_INT32(176, lv_area_get_height(&a));
    /* The header is inside the card (rows may scroll out under it). */
    lv_obj_t *header = lv_obj_get_child(lv_obj_get_child(box, 0), 0);
    assert_labels_within(header, &a);
    TEST_ASSERT_EQUAL_INT(1, count_labels(box, "Przykład"));
}

/* --- Value ----------------------------------------------------------------------------- */

static void test_value_sizes(void)
{
    /* 3×2: label, the value in ds_font_72 (digits and degree), the detail. */
    apply_layout_with("value", 3, 2, "view.weather.value");
    apply_sample("topic_view.weather.value_ok.json");
    lv_obj_t *box = widget_box();
    TEST_ASSERT_EQUAL_INT(1, count_labels(box, "Pogoda"));
    TEST_ASSERT_EQUAL_INT(1, count_labels(box, "13°"));
    TEST_ASSERT_EQUAL_INT(1, count_labels(box, "Pochmurno"));
    TEST_ASSERT_EQUAL_PTR(&ds_font_72, font_of(box, "13°"));
    assert_within_box(box);

    /* 2×1: the value in ds_font_28 with the detail next to it on one line. */
    apply_layout_with("value", 2, 1, "view.weather.value");
    box = widget_box();
    TEST_ASSERT_EQUAL_INT(1, count_labels(box, "Pogoda"));
    TEST_ASSERT_EQUAL_INT(1, count_labels(box, "Pochmurno"));
    TEST_ASSERT_EQUAL_PTR(&ds_font_28, font_of(box, "13°"));
    lv_area_t v, d;
    lv_obj_get_coords(find_label(box, "13°"), &v);
    lv_obj_get_coords(find_label(box, "Pochmurno"), &d);
    TEST_ASSERT_TRUE(d.x1 > v.x2);
    assert_within_box(box);

    /* 1×1: label and value, no detail. */
    apply_layout_with("value", 1, 1, "view.weather.value");
    box = widget_box();
    TEST_ASSERT_EQUAL_INT(1, count_labels(box, "Pogoda"));
    TEST_ASSERT_EQUAL_INT(1, count_labels(box, "13°"));
    TEST_ASSERT_EQUAL_INT(0, count_labels(box, "Pochmurno"));
    TEST_ASSERT_EQUAL_PTR(&ds_font_28, font_of(box, "13°"));
    assert_within_box(box);

    /* 1×2: the big value only when it fits the column. */
    apply_layout_with("value", 1, 2, "view.weather.value");
    box = widget_box();
    TEST_ASSERT_EQUAL_INT(1, count_labels(box, "Pochmurno"));
    assert_within_box(box);
}

static void test_value_font_follows_text(void)
{
    apply_layout_with("value", 3, 2, "view.weather.value");
    /* Letters are not in ds_font_72: ds_font_28. */
    apply_view("view.weather.value", "ok", NULL,
               "{'label':'Stan','value':'Brak danych','detail':null,'count':null}");
    lv_obj_t *box = widget_box();
    TEST_ASSERT_EQUAL_PTR(&ds_font_28, font_of(box, "Brak danych"));
    TEST_ASSERT_EQUAL_INT(0, count_labels(box, "Pochmurno"));
    /* Digits too wide for one line in ds_font_72 shrink to fit. */
    apply_view("view.weather.value", "ok", NULL,
               "{'label':'Liczba','value':'12345678901234','detail':'','count':null}");
    box = widget_box();
    TEST_ASSERT_TRUE(font_of(box, "12345678901234") != &ds_font_72);
    assert_within_box(box);
    /* A very long text is cut with an ellipsis inside the box. */
    apply_view("view.weather.value", "ok", NULL,
               "{'label':'Długa etykieta długa etykieta długa etykieta','value':"
               "'Bardzo długi tekst wartości, który nie zmieści się w jednej linii','detail':"
               "'Bardzo długi opis który także się nie zmieści w dwóch liniach tego widgetu "
               "więc zostanie skrócony wielokropkiem','count':null}");
    assert_within_box(widget_box());
    /* No label: the value alone. */
    apply_layout_with("value", 1, 1, "view.weather.value");
    apply_view("view.weather.value", "ok", NULL,
               "{'label':'','value':'42','detail':null,'count':null}");
    TEST_ASSERT_EQUAL_INT(1, count_labels(widget_box(), "42"));
    assert_within_box(widget_box());
}

static void test_value_states(void)
{
    apply_layout_with("value", 2, 1, "view.weather.value");
    TEST_ASSERT_EQUAL_UINT32(0, lv_obj_get_child_count(lv_obj_get_child(widget_box(), 0)));
    apply_view("view.weather.value", "stale", "Brak sieci",
               "{'label':'Pogoda','value':'13°','detail':'Pochmurno','count':null}");
    TEST_ASSERT_EQUAL_INT(1, count_labels(widget_box(), "13°"));
    TEST_ASSERT_EQUAL_INT(1, count_labels(widget_box(), DS_ICON_HISTORY));
    assert_within_box(widget_box());
    apply_view("view.weather.value", "ok", NULL,
               "{'label':'Pogoda','value':'14°','detail':'Słonecznie','count':null}");
    TEST_ASSERT_EQUAL_INT(0, count_labels(widget_box(), DS_ICON_HISTORY));
    TEST_ASSERT_EQUAL_INT(1, count_labels(widget_box(), "14°"));
    TEST_ASSERT_EQUAL_INT(0, count_labels(widget_box(), "13°"));

    /* Locked with a count: the count only; without one nothing. */
    apply_view("view.weather.value", "redacted", NULL, "{'count':4}");
    TEST_ASSERT_EQUAL_INT(1, count_labels(widget_box(), "4"));
    TEST_ASSERT_EQUAL_INT(0, count_labels(widget_box(), "Pogoda"));
    apply_view("view.weather.value", "redacted", NULL, "null");
    TEST_ASSERT_EQUAL_UINT32(0, lv_obj_get_child_count(lv_obj_get_child(widget_box(), 0)));

    /* Error in a wide box: source and message. */
    apply_view("view.weather.value", "error", "Brak klucza API", "null");
    TEST_ASSERT_EQUAL_INT(1, count_labels(widget_box(), "Weather"));
    TEST_ASSERT_EQUAL_INT(1, count_labels(widget_box(), "Brak klucza API"));
    /* One column: the narrow card, the wrapped title only. */
    apply_layout_with("value", 1, 1, "view.weather.value");
    apply_view("view.weather.value", "error", "Brak klucza API", "null");
    lv_obj_t *box = widget_box();
    TEST_ASSERT_EQUAL_INT(1, count_labels(box, "Weather"));
    TEST_ASSERT_EQUAL_INT(0, count_labels(box, "Brak klucza API"));
    assert_within_box(box);

    /* Cleared. */
    apply_view("view.weather.value", "ok", NULL,
               "{'label':'Pogoda','value':'13°','detail':null,'count':null}");
    ds_model_clear_content(&s_model);
    ds_ui_model_changed(&s_model, DS_SLOT_MASK_ALL);
    TEST_ASSERT_EQUAL_INT(0, count_labels(widget_box(), "13°"));
}

/* --- Counter --------------------------------------------------------------------------- */

static void test_counter_sizes(void)
{
    apply_layout_with("counter", 1, 1, "view.example.counter");
    apply_sample("topic_view_counter_ok.json");
    lv_obj_t *box = widget_box();
    TEST_ASSERT_EQUAL_INT(1, count_labels(box, "3"));
    TEST_ASSERT_EQUAL_INT(1, count_labels(box, "Przykład"));
    TEST_ASSERT_EQUAL_PTR(&ds_font_28, font_of(box, "3"));
    TEST_ASSERT_EQUAL_PTR(&ds_font_16, font_of(box, "Przykład"));
    assert_within_box(box);

    apply_layout_with("counter", 2, 1, "view.example.counter");
    box = widget_box();
    TEST_ASSERT_EQUAL_PTR(&ds_font_28, font_of(box, "3"));
    assert_within_box(box);

    apply_layout_with("counter", 2, 2, "view.example.counter");
    box = widget_box();
    TEST_ASSERT_EQUAL_PTR(&ds_font_72, font_of(box, "3"));
    TEST_ASSERT_EQUAL_PTR(&ds_font_20, font_of(box, "Przykład"));
    assert_within_box(box);

    /* A count that does not fit shrinks; over 999 reads "999+". */
    apply_view("view.example.counter", "ok", NULL, "{'count':1234,'label':'Dużo'}");
    box = widget_box();
    TEST_ASSERT_EQUAL_INT(1, count_labels(box, "999+"));
    TEST_ASSERT_TRUE(font_of(box, "999+") != &ds_font_72);
    assert_within_box(box);
    apply_view("view.example.counter", "ok", NULL, "{'count':0,'label':''}");
    TEST_ASSERT_EQUAL_INT(1, count_labels(widget_box(), "0"));
}

static void test_counter_states(void)
{
    apply_layout_with("counter", 1, 1, "view.example.counter");
    TEST_ASSERT_EQUAL_UINT32(0, lv_obj_get_child_count(lv_obj_get_child(widget_box(), 0)));
    apply_view("view.example.counter", "stale", "Brak sieci", "{'count':5,'label':'Zadania'}");
    TEST_ASSERT_EQUAL_INT(1, count_labels(widget_box(), "5"));
    TEST_ASSERT_EQUAL_INT(1, count_labels(widget_box(), DS_ICON_HISTORY));
    apply_view("view.example.counter", "redacted", NULL, "{'count':7}");
    TEST_ASSERT_EQUAL_INT(1, count_labels(widget_box(), "7"));
    TEST_ASSERT_EQUAL_INT(0, count_labels(widget_box(), "Zadania"));
    TEST_ASSERT_EQUAL_INT(0, count_labels(widget_box(), DS_ICON_HISTORY));
    apply_view("view.example.counter", "error", "Błąd", "null");
    lv_obj_t *box = widget_box();
    TEST_ASSERT_EQUAL_INT(1, count_labels(box, "Example"));
    TEST_ASSERT_EQUAL_INT(0, count_labels(box, "7"));
    assert_within_box(box);
    apply_view("view.example.counter", "ok", NULL, "{'count':9,'label':'Przykład'}");
    TEST_ASSERT_EQUAL_INT(1, count_labels(widget_box(), "9"));
    ds_model_clear_content(&s_model);
    ds_ui_model_changed(&s_model, DS_SLOT_MASK_ALL);
    TEST_ASSERT_EQUAL_INT(0, count_labels(widget_box(), "9"));
}

/* Two instances of one type on the same topic draw independently. */
static void test_two_instances(void)
{
    char buf[2048];
    snprintf(buf, sizeof(buf),
             "{'v':1,'type':'topic','name':'layout','state':{'status':'ok',"
             "'updated_at':'2026-10-06T09:41:00+02:00','error':null,'data':"
             "{'version':1,'grid':{'cols':6,'rows':4},'bar':[],'macros_screen':null,"
             "'screens':[{'name':'A','icon':'home','color':'green','widgets':["
             "{'type':'counter','at':[0,0],'size':[1,1],'options':{},'topics':"
             "['view.example.counter'],'available':true,'reason':null},"
             "{'type':'counter','at':[1,0],'size':[2,2],'options':{},'topics':"
             "['view.example.counter'],'available':true,'reason':null}]}],"
             "'topics':['view.example.counter']}}}");
    unquote(buf);
    apply_json(buf);
    apply_sample("topic_view_counter_ok.json");
    TEST_ASSERT_EQUAL_INT(2, count_labels(ds_carousel_tile(0), "3"));
    TEST_ASSERT_EQUAL_PTR(&ds_font_28, font_of(ds_scr_layout_box(0, 0), "3"));
    TEST_ASSERT_EQUAL_PTR(&ds_font_72, font_of(ds_scr_layout_box(0, 1), "3"));
    apply_view("view.example.counter", "ok", NULL, "{'count':8,'label':'Inne'}");
    TEST_ASSERT_EQUAL_INT(2, count_labels(ds_carousel_tile(0), "8"));
}

/* --- Snapshots ------------------------------------------------------------------------- */

static void snap(const char *name)
{
    at_ms(1000);
    lv_obj_update_layout(lv_screen_active());
    TEST_ASSERT_TRUE_MESSAGE(ds_test_snapshot_check(widget_box(), name), name);
}

static void test_snapshots_list(void)
{
    apply_layout_with("list", 2, 2, "view.example.list");
    apply_sample("topic_view_list_ok.json");
    snap("w_list_min");
    apply_layout_with("list", 3, 2, "view.example.list");
    apply_sample("topic_view_list_ok.json");
    snap("w_list_mid");
    apply_layout_with("list", 6, 4, "view.example.list");
    apply_long_list(9, "");
    snap("w_list_max");
}

static void test_snapshots_value(void)
{
    apply_layout_with("value", 1, 1, "view.weather.value");
    apply_sample("topic_view.weather.value_ok.json");
    snap("w_value_min");
    apply_layout_with("value", 2, 1, "view.weather.value");
    apply_sample("topic_view.weather.value_ok.json");
    snap("w_value_mid");
    apply_layout_with("value", 3, 2, "view.weather.value");
    apply_sample("topic_view.weather.value_ok.json");
    snap("w_value_max");
}

static void test_snapshots_counter(void)
{
    apply_layout_with("counter", 1, 1, "view.example.counter");
    apply_sample("topic_view_counter_ok.json");
    snap("w_counter_min");
    apply_layout_with("counter", 2, 1, "view.example.counter");
    apply_sample("topic_view_counter_ok.json");
    snap("w_counter_mid");
    apply_layout_with("counter", 2, 2, "view.example.counter");
    apply_sample("topic_view_counter_ok.json");
    snap("w_counter_max");
}

int main(void)
{
    UNITY_BEGIN();
    RUN_TEST(test_types);
    RUN_TEST(test_list_rows);
    RUN_TEST(test_list_tap_runs_action);
    RUN_TEST(test_list_pending_survives_update);
    RUN_TEST(test_list_layout_change_cancels_pending);
    RUN_TEST(test_list_long_scrolls);
    RUN_TEST(test_list_locked_shows_count_only);
    RUN_TEST(test_list_states);
    RUN_TEST(test_list_within_box_at_min);
    RUN_TEST(test_value_sizes);
    RUN_TEST(test_value_font_follows_text);
    RUN_TEST(test_value_states);
    RUN_TEST(test_counter_sizes);
    RUN_TEST(test_counter_states);
    RUN_TEST(test_two_instances);
    RUN_TEST(test_snapshots_list);
    RUN_TEST(test_snapshots_value);
    RUN_TEST(test_snapshots_counter);
    return UNITY_END();
}
