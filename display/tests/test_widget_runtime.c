/* Widget runtime (layouts plan E3): registry, grid, layout screens, bar from the layout. */
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "app/ds_app.h"
#include "assets/ds_icons.h"
#include "ds_fake_net.h"
#include "ds_platform.h"
#include "ds_samples.h"
#include "cJSON.h"
#include "ds_test_display.h"
#include "main/ds_main.h"
#include "model/ds_model.h"
#include "model/ds_proto.h"
#include "ui/ds_bar.h"
#include "ui/ds_carousel.h"
#include "ui/ds_locked.h"
#include "ui/ds_modal.h"
#include "ui/ds_theme.h"
#include "ui/ds_toast.h"
#include "ui/ds_ui.h"
#include "ui/ds_widget.h"
#include "ui/ds_widgets.h"
#include "ui/ds_widgets_all.h"
#include "ui/scr_layout.h"
#include "unity.h"

#define EPOCH_0941 1791272460 /* 2026-10-06 09:41 in Warsaw */

static ds_model_t s_model;

/* --- Test widget type "probe": records its calls by creation order ------------- */

#define PROBES 64

static struct {
    int created;
    int destroyed;
    int updates;
    ds_slot_mask_t last;
    bool alive[PROBES];
    int calls[PROBES];
    ds_slot_mask_t masks[PROBES];
    char topic[PROBES][DS_STR_TOPIC];
    /* What a child's LV_EVENT_DELETE and destroy read from cfg and the layout. */
    char deleted_type[PROBES][DS_LAYOUT_TYPE];
    char destroyed_type[PROBES][DS_LAYOUT_TYPE];
    int32_t destroyed_screens[PROBES];
} s_probe;

typedef struct {
    int id;
    const ds_layout_t *l;
    const ds_layout_widget_t *cfg;
} probe_state_t;

/* A child's delete handler reads cfg and the layout (they must still be valid). */
static void on_probe_card_delete(lv_event_t *e)
{
    probe_state_t *st = lv_event_get_user_data(e);
    snprintf(s_probe.deleted_type[st->id], DS_LAYOUT_TYPE, "%s", st->cfg->type);
    TEST_ASSERT_TRUE(st->l->n_screens >= 0);
}

static void *probe_create(lv_obj_t *parent, const ds_layout_t *l, const ds_layout_widget_t *cfg)
{
    probe_state_t *st = malloc(sizeof(*st));
    TEST_ASSERT_NOT_NULL(st);
    TEST_ASSERT_TRUE(s_probe.created < PROBES);
    st->id = s_probe.created++;
    st->l = l;
    st->cfg = cfg;
    s_probe.alive[st->id] = true;
    const char *topic = ds_layout_widget_topic(l, cfg, 0);
    snprintf(s_probe.topic[st->id], DS_STR_TOPIC, "%s", topic != NULL ? topic : "");

    lv_obj_t *card = ds_card_create(parent);
    lv_obj_set_size(card, LV_PCT(100), LV_PCT(100));
    lv_obj_t *label = lv_label_create(card);
    lv_obj_add_style(label, &ds_style_title, 0);
    lv_label_set_text_fmt(label, "%s: %s", cfg->type, s_probe.topic[st->id]);
    lv_obj_add_event_cb(card, on_probe_card_delete, LV_EVENT_DELETE, st);
    return st;
}

static void probe_update(void *state, const ds_model_t *m, ds_slot_mask_t changed)
{
    TEST_ASSERT_NOT_NULL(m);
    probe_state_t *st = state;
    s_probe.updates++;
    s_probe.last = changed;
    s_probe.calls[st->id]++;
    s_probe.masks[st->id] |= changed;
}

static void probe_destroy(void *state)
{
    probe_state_t *st = state;
    snprintf(s_probe.destroyed_type[st->id], DS_LAYOUT_TYPE, "%s", st->cfg->type);
    s_probe.destroyed_screens[st->id] = st->l->n_screens;
    s_probe.destroyed++;
    s_probe.alive[st->id] = false;
    free(st);
}

static const ds_widget_type_t k_probe = {"probe", 1, 1, probe_create, probe_update, probe_destroy,
                                         NULL};

/* A second type with a minimum of 2×2 and a fixed topic (clock). */
static const char *const k_clock_topics[] = {"clock", NULL};
static const ds_widget_type_t k_big = {"big", 2, 2, probe_create, probe_update, probe_destroy,
                                       k_clock_topics};

/* --- Helpers ----------------------------------------------------------------- */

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
static const char *layout_message(const char *data)
{
    static char buf[16384];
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
    return buf;
}

static void apply_layout(const char *data)
{
    apply_json(layout_message(data));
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

/* A widget entry of a layout. */
#define W(type, x, y, w, h, topics, avail, reason)                                                 \
    "{'type':'" type "','at':[" #x "," #y "],'size':[" #w "," #h "],'options':{},'topics':[" topics \
    "],'available':" avail ",'reason':" reason "}"
#define WOK(type, x, y, w, h, topics) W(type, x, y, w, h, topics, "true", "null")

static const char *const k_layout_main =
    "{'version':1,'grid':{'cols':6,'rows':4},"
    "'bar':[{'kind':'jira','topic':'jira','screen':1},"
    "{'kind':'mail','topic':'mail','screen':0},"
    "{'kind':'hologram','topic':'mail','screen':0},"
    "{'kind':'counter','topic':'view.example.counter','screen':2},"
    "{'kind':'chats','topic':'chat','screen':null}],"
    "'macros_screen':2,"
    "'screens':["
    "{'name':'Start','icon':'schedule','color':'orange','widgets':[" WOK("probe", 0, 0, 3, 2, "'mail'") ","
    WOK("probe", 3, 0, 3, 1, "'jira'") "," WOK("hologram", 3, 1, 3, 1, "'mail'") ","
    W("probe", 0, 2, 2, 2, "'mail'", "false", "'module_off'") ","
    W("probe", 2, 2, 1, 2, "", "false", "'unknown_type'") ","
    WOK("probe", 3, 2, 3, 2, "'chat','discord'") "]},"
    "{'name':'Praca','icon':'confirmation_number','color':'blue','widgets':[" WOK("probe", 0, 0, 6, 4,
                                                                                  "'jira'") "]},"
    "{'name':'Inne','icon':'monitoring','color':'cyan','widgets':[]}],"
    "'topics':['chat','discord','jira','mail','view.example.counter']}";

/* Layout with n screens of one 6×4 probe each (bar empty, no macros). */
static void apply_n_screens(int n)
{
    static char buf[8192];
    int len = snprintf(buf, sizeof(buf),
                       "{'version':1,'grid':{'cols':6,'rows':4},'bar':[],'macros_screen':null,"
                       "'screens':[");
    for (int i = 0; i < n; i++) {
        len += snprintf(buf + len, sizeof(buf) - (size_t)len,
                        "%s{'name':'S%d','icon':'home','color':'green','widgets':[" WOK(
                            "probe", 0, 0, 6, 4, "'mail'") "]}",
                        i > 0 ? "," : "", i);
    }
    snprintf(buf + len, sizeof(buf) - (size_t)len, "],'topics':['mail']}");
    apply_layout(buf);
}

static void at_ms(uint32_t ms)
{
    ds_platform_host_set_ms(ms);
    ds_test_render();
}

/* Number of labels under obj with exactly this text. */
static int count_labels(lv_obj_t *obj, const char *text)
{
    int n = 0;
    if (lv_obj_check_type(obj, &lv_label_class) && strcmp(lv_label_get_text(obj), text) == 0) {
        n++;
    }
    uint32_t cnt = lv_obj_get_child_count(obj);
    for (uint32_t i = 0; i < cnt; i++) {
        n += count_labels(lv_obj_get_child(obj, (int32_t)i), text);
    }
    return n;
}

static bool visible(lv_obj_t *obj)
{
    for (lv_obj_t *o = obj; o != NULL; o = lv_obj_get_parent(o)) {
        if (lv_obj_is_hidden(o)) {
            return false;
        }
    }
    return true;
}

static void click(lv_obj_t *obj)
{
    TEST_ASSERT_NOT_NULL(obj);
    lv_obj_send_event(obj, LV_EVENT_CLICKED, NULL);
}

void setUp(void)
{
    memset(&s_probe, 0, sizeof(s_probe));
    ds_platform_host_set_ms(0);
    ds_platform_host_set_epoch(EPOCH_0941);
    ds_model_init(&s_model);
    lv_display_t *disp = ds_test_display_create();
    TEST_ASSERT_NOT_NULL(disp);
    ds_theme_init(disp);
    ds_widget_registry_clear();
    ds_widget_register(&k_probe);
    ds_widget_register(&k_big);
    ds_ui_init(disp, NULL);
    ds_ui_connection(true);
    apply_session("active");
}

void tearDown(void)
{
    lv_obj_invalidate(lv_screen_active());
    lv_refr_now(NULL);
    lv_deinit();
    ds_model_deinit(&s_model);
}

/* --- Registry and grid ------------------------------------------------------- */

static void test_register_and_find(void)
{
    TEST_ASSERT_EQUAL_PTR(&k_probe, ds_widget_find("probe"));
    TEST_ASSERT_EQUAL_PTR(&k_big, ds_widget_find("big"));
    TEST_ASSERT_NULL(ds_widget_find("hologram"));
    TEST_ASSERT_NULL(ds_widget_find(""));
    TEST_ASSERT_NULL(ds_widget_find(NULL));

    /* The same name again replaces the type. */
    static const ds_widget_type_t other = {"probe", 3, 3, probe_create, NULL, NULL, NULL};
    ds_widget_register(&other);
    TEST_ASSERT_EQUAL_PTR(&other, ds_widget_find("probe"));
    ds_widget_register(NULL);
    static const ds_widget_type_t unnamed = {NULL, 1, 1, probe_create, NULL, NULL, NULL};
    ds_widget_register(&unnamed);
    TEST_ASSERT_EQUAL_PTR(&other, ds_widget_find("probe"));

    /* A full registry ignores more types. */
    static ds_widget_type_t many[DS_WIDGET_MAX_TYPES + 2];
    static char names[DS_WIDGET_MAX_TYPES + 2][16];
    ds_widget_registry_clear();
    for (int i = 0; i < DS_WIDGET_MAX_TYPES + 2; i++) {
        snprintf(names[i], sizeof(names[i]), "t%d", i);
        many[i] = (ds_widget_type_t){names[i], 1, 1, probe_create, NULL, NULL, NULL};
        ds_widget_register(&many[i]);
    }
    TEST_ASSERT_EQUAL_PTR(&many[DS_WIDGET_MAX_TYPES - 1],
                          ds_widget_find(names[DS_WIDGET_MAX_TYPES - 1]));
    TEST_ASSERT_NULL(ds_widget_find(names[DS_WIDGET_MAX_TYPES]));
    ds_widget_registry_clear();
    TEST_ASSERT_NULL(ds_widget_find("t0"));
}

static void assert_rect(int32_t x1, int32_t y1, int32_t x2, int32_t y2, lv_area_t a)
{
    TEST_ASSERT_EQUAL_INT32(x1, a.x1);
    TEST_ASSERT_EQUAL_INT32(y1, a.y1);
    TEST_ASSERT_EQUAL_INT32(x2, a.x2);
    TEST_ASSERT_EQUAL_INT32(y2, a.y2);
}

static void test_grid_rects(void)
{
    /* 6×4 on 800×396: cells 118×82 (768 = 6·118 + 5·12, 364 = 4·82 + 3·12). */
    TEST_ASSERT_EQUAL_INT(396, DS_UI_TILE_H);
    for (uint8_t r = 0; r < 4; r++) {
        for (uint8_t c = 0; c < 6; c++) {
            const uint8_t at[2] = {c, r};
            const uint8_t one[2] = {1, 1};
            lv_area_t a = ds_widget_rect(6, 4, at, one);
            int32_t x = 16 + c * 130;
            int32_t y = 16 + r * 94;
            assert_rect(x, y, x + 117, y + 81, a);
        }
    }
    /* Edges: the last column and row end at the margin. */
    const uint8_t last[2] = {5, 3};
    const uint8_t one[2] = {1, 1};
    assert_rect(666, 298, 783, 379, ds_widget_rect(6, 4, last, one));
    /* Spans. */
    const uint8_t origin[2] = {0, 0};
    const uint8_t full[2] = {6, 4};
    assert_rect(16, 16, 783, 379, ds_widget_rect(6, 4, origin, full));
    const uint8_t q[2] = {3, 2};
    const uint8_t half[2] = {3, 2};
    assert_rect(406, 204, 783, 379, ds_widget_rect(6, 4, q, half));
    const uint8_t col2[2] = {2, 0};
    const uint8_t tall[2] = {2, 4};
    assert_rect(276, 16, 523, 379, ds_widget_rect(6, 4, col2, tall));
    const uint8_t r1[2] = {4, 1};
    const uint8_t s23[2] = {2, 3};
    assert_rect(536, 110, 783, 379, ds_widget_rect(6, 4, r1, s23));
    /* Rounding (7×5): 99×63 cells, the last column and row absorb the rest. */
    const uint8_t c0[2] = {0, 0};
    assert_rect(16, 16, 114, 78, ds_widget_rect(7, 5, c0, one));
    const uint8_t c6[2] = {6, 4};
    assert_rect(682, 316, 783, 379, ds_widget_rect(7, 5, c6, one));
    const uint8_t c5[2] = {5, 3};
    assert_rect(571, 241, 669, 303, ds_widget_rect(7, 5, c5, one));
}

/* --- Sizes in step with the daemon's catalog (protocol/widget_sizes.json) -------------- */

static cJSON *load_sizes(void)
{
    char path[1024];
    snprintf(path, sizeof(path), "%s/widget_sizes.json", DS_PROTOCOL_DIR);
    FILE *f = fopen(path, "rb");
    TEST_ASSERT_NOT_NULL_MESSAGE(f, path);
    static char buf[65536];
    size_t n = fread(buf, 1, sizeof(buf) - 1, f);
    fclose(f);
    buf[n] = '\0';
    cJSON *root = cJSON_Parse(buf);
    TEST_ASSERT_NOT_NULL(root);
    return root;
}

/* First registered type whose minimum differs from the file (or is missing there); NULL: none. */
static const char *size_mismatch(const cJSON *sizes)
{
    for (int i = 0; i < ds_widget_type_count(); i++) {
        const ds_widget_type_t *t = ds_widget_type_at(i);
        const cJSON *min = cJSON_GetObjectItemCaseSensitive(
            cJSON_GetObjectItemCaseSensitive(sizes, t->name), "min");
        if (!cJSON_IsArray(min) || cJSON_GetArraySize(min) != 2 ||
            cJSON_GetArrayItem(min, 0)->valueint != t->min_w ||
            cJSON_GetArrayItem(min, 1)->valueint != t->min_h) {
            return t->name;
        }
    }
    return NULL;
}

/* First type of the file that is not registered or has another minimum; NULL: none. */
static const char *catalog_missing(const cJSON *sizes)
{
    const cJSON *entry;
    cJSON_ArrayForEach(entry, sizes)
    {
        const ds_widget_type_t *t = ds_widget_find(entry->string);
        const cJSON *min = cJSON_GetObjectItemCaseSensitive(entry, "min");
        if (t == NULL || !cJSON_IsArray(min) || cJSON_GetArraySize(min) != 2 ||
            cJSON_GetArrayItem(min, 0)->valueint != t->min_w ||
            cJSON_GetArrayItem(min, 1)->valueint != t->min_h) {
            return entry->string;
        }
    }
    return NULL;
}

/* The display knows every type of the daemon's catalog, and no other (layouts plan E10). */
static void test_catalog_types_all_registered(void)
{
    cJSON *sizes = load_sizes();
    ds_widget_registry_clear();
    ds_widget_register_all();
    const char *missing = catalog_missing(sizes);
    TEST_ASSERT_NULL_MESSAGE(missing, missing);
    const char *extra = size_mismatch(sizes);
    TEST_ASSERT_NULL_MESSAGE(extra, extra);
    TEST_ASSERT_EQUAL_INT(cJSON_GetArraySize(sizes), ds_widget_type_count());

    /* The check itself: a catalog type that is not registered. */
    static const ds_widget_type_t disk = {"disk", 2, 1, probe_create, NULL, NULL, NULL};
    ds_widget_registry_clear();
    ds_widget_register(&disk);
    TEST_ASSERT_NOT_NULL(catalog_missing(sizes));
    TEST_ASSERT_NULL(size_mismatch(sizes));
    cJSON_Delete(sizes);
}

static void test_registered_min_sizes_match_catalog(void)
{
    cJSON *sizes = load_sizes();
    TEST_ASSERT_TRUE(cJSON_GetArraySize(sizes) > 20);
    ds_widget_registry_clear();
    ds_widget_register_all();
    const char *bad = size_mismatch(sizes);
    TEST_ASSERT_NULL_MESSAGE(bad, bad);

    /* The check itself: a type off the catalog's minimum, and one the catalog lacks. */
    static const ds_widget_type_t disk = {"disk", 1, 1, probe_create, NULL, NULL, NULL};
    ds_widget_registry_clear();
    ds_widget_register(&disk);
    TEST_ASSERT_EQUAL_STRING("disk", size_mismatch(sizes));
    static const ds_widget_type_t disk_ok = {"disk", 2, 1, probe_create, NULL, NULL, NULL};
    ds_widget_register(&disk_ok);
    TEST_ASSERT_NULL(size_mismatch(sizes));
    ds_widget_register(&k_probe);
    TEST_ASSERT_EQUAL_STRING("probe", size_mismatch(sizes));
    TEST_ASSERT_EQUAL_INT(2, ds_widget_type_count());
    TEST_ASSERT_NULL(ds_widget_type_at(2));
    TEST_ASSERT_NULL(ds_widget_type_at(-1));
    cJSON_Delete(sizes);
}

/* --- Layout screens ----------------------------------------------------------- */

static void test_layout_builds_tiles_and_tabs(void)
{
    apply_layout(k_layout_main);
    at_ms(1000);
    TEST_ASSERT_EQUAL_INT(3, ds_ui_screen_count());
    TEST_ASSERT_EQUAL_INT(3, ds_carousel_count());
    TEST_ASSERT_EQUAL_STRING("Praca", ds_ui_screen_name(1));
    TEST_ASSERT_EQUAL_STRING(DS_ICON_SCHEDULE, ds_ui_screen_icon(0));
    TEST_ASSERT_EQUAL_HEX32(DS_C_ACCENT, ds_ui_screen_color(0));
    TEST_ASSERT_EQUAL_STRING(DS_ICON_TICKET, ds_ui_screen_icon(1));
    TEST_ASSERT_EQUAL_HEX32(DS_C_JIRA, ds_ui_screen_color(1));
    TEST_ASSERT_EQUAL_STRING(DS_ICON_MONITORING, ds_ui_screen_icon(2));
    TEST_ASSERT_EQUAL_HEX32(DS_C_CYAN, ds_ui_screen_color(2));
    TEST_ASSERT_NULL(ds_carousel_tab(3));
    for (int i = 0; i < 3; i++) {
        lv_area_t a;
        lv_obj_get_coords(ds_carousel_tab(i), &a);
        TEST_ASSERT_INT32_WITHIN(1, DS_UI_SCREEN_W / 3, lv_area_get_width(&a));
        TEST_ASSERT_EQUAL(i == 0, lv_obj_has_state(ds_carousel_tab(i), LV_STATE_CHECKED));
    }
    /* Probes on screens 0 and 1: three on Start, one on Praca. */
    TEST_ASSERT_EQUAL_INT(4, s_probe.created);
    /* Boxes from the grid, in screen coordinates (tile under the 44 px bar). */
    lv_area_t a;
    lv_obj_get_coords(ds_scr_layout_box(0, 1), &a);
    assert_rect(406, 44 + 16, 783, 44 + 97, a);
    TEST_ASSERT_NULL(ds_scr_layout_box(0, 6));
    TEST_ASSERT_NULL(ds_scr_layout_box(3, 0));
    TEST_ASSERT_EQUAL_INT(1, count_labels(ds_carousel_tile(1), "probe: jira"));
    TEST_ASSERT_TRUE(ds_test_snapshot_check(lv_screen_active(), "layout_tiles_tabs"));
}

static void test_unknown_type_card(void)
{
    apply_layout(k_layout_main);
    /* Not registered (available) and unknown_type: "Nieznany widget", the type below. */
    TEST_ASSERT_EQUAL_INT(1, count_labels(ds_scr_layout_box(0, 2), "Nieznany widget"));
    TEST_ASSERT_EQUAL_INT(1, count_labels(ds_scr_layout_box(0, 2), "hologram"));
    TEST_ASSERT_EQUAL_INT(1, count_labels(ds_scr_layout_box(0, 4), "Nieznany widget"));
    TEST_ASSERT_EQUAL_INT(0, count_labels(ds_scr_layout_box(0, 4), "probe: "));
    /* The card fills the widget's rect. */
    lv_obj_update_layout(lv_screen_active());
    lv_obj_t *box = ds_scr_layout_box(0, 2);
    lv_obj_t *card = lv_obj_get_child(box, 0);
    lv_area_t b, c;
    lv_obj_get_coords(box, &b);
    lv_obj_get_coords(card, &c);
    assert_rect(b.x1, b.y1, b.x2, b.y2, c);

    /* Reason OTHER (over the display's bounds) and a size below the type's minimum. */
    apply_layout("{'version':1,'grid':{'cols':6,'rows':4},'bar':[],'macros_screen':null,"
                 "'screens':[{'name':'A','icon':'home','widgets':["
                 WOK("probe", 0, 0, 1, 1, "'mail'") "," W("x", 1, 0, 1, 1, "", "false", "'from_the_future'") ","
                 WOK("big", 2, 0, 1, 2, "'mail'") "," WOK("big", 3, 0, 2, 2, "'mail'") "]}],"
                 "'topics':['mail']}");
    TEST_ASSERT_EQUAL_INT(1, count_labels(ds_scr_layout_box(0, 1), "Nieznany widget"));
    /* Below the type's minimum: "Za mały widget" (the type is known, the place too small). */
    TEST_ASSERT_EQUAL_INT(1, count_labels(ds_scr_layout_box(0, 2), "Za mały widget"));
    TEST_ASSERT_EQUAL_INT(0, count_labels(ds_scr_layout_box(0, 2), "Nieznany widget"));
    const ds_layout_t *l = ds_model_layout(&s_model);
    TEST_ASSERT_EQUAL_STRING("Za mały widget", ds_widget_unavailable_text(&l->screens[0].widgets[2]));
    /* One column wide: the narrow form, only the wrapped text (no icon, no type). */
    lv_obj_t *narrow = lv_obj_get_child(ds_scr_layout_box(0, 2), 0);
    TEST_ASSERT_EQUAL_UINT32(1, lv_obj_get_child_count(narrow));
    TEST_ASSERT_EQUAL_UINT32(1, lv_obj_get_child_count(lv_obj_get_child(narrow, 0)));
    TEST_ASSERT_EQUAL_INT(0, count_labels(narrow, "big"));
    TEST_ASSERT_EQUAL_INT(0, count_labels(ds_scr_layout_box(0, 3), "Nieznany widget"));
    TEST_ASSERT_EQUAL_STRING("Nieznany widget", ds_widget_unavailable_text(&l->screens[0].widgets[1]));
    TEST_ASSERT_NULL(ds_widget_unavailable_text(&l->screens[0].widgets[0]));
}

static void test_module_off_card(void)
{
    apply_layout(k_layout_main);
    /* A registered type with available false and module_off: never created. */
    lv_obj_t *box = ds_scr_layout_box(0, 3);
    TEST_ASSERT_EQUAL_INT(1, count_labels(box, "Moduł wyłączony"));
    TEST_ASSERT_EQUAL_INT(1, count_labels(box, "probe"));
    TEST_ASSERT_EQUAL_INT(0, count_labels(box, "probe: mail"));
    const ds_layout_t *l = ds_model_layout(&s_model);
    const ds_layout_widget_t *w = l->screens[0].widgets;
    TEST_ASSERT_EQUAL_STRING("Moduł wyłączony", ds_widget_unavailable_text(&w[3]));
    TEST_ASSERT_EQUAL_STRING("Nieznany widget", ds_widget_unavailable_text(&w[4]));
}

static void test_zero_screens(void)
{
    apply_layout(k_layout_main);
    TEST_ASSERT_EQUAL_INT(3, ds_carousel_count());
    apply_layout("{'version':1,'grid':{'cols':6,'rows':4},'bar':[],'macros_screen':null,"
                 "'screens':[],'topics':[]}");
    TEST_ASSERT_EQUAL_INT(0, ds_ui_screen_count());
    TEST_ASSERT_EQUAL_INT(0, ds_carousel_count());
    TEST_ASSERT_NULL(ds_carousel_tab(0));
    TEST_ASSERT_NULL(ds_carousel_tile(0));
    TEST_ASSERT_EQUAL_INT(-1, ds_ui_current_screen());
    TEST_ASSERT_EQUAL_INT(0, ds_bar_counter_count());
    TEST_ASSERT_FALSE(visible(ds_bar_macros_button()));
    TEST_ASSERT_EQUAL_INT(s_probe.created, s_probe.destroyed);
    /* Auto-advance and a tap on nothing do nothing. */
    at_ms(DS_UI_AUTO_ADVANCE_MS + 100);
    at_ms(2 * DS_UI_AUTO_ADVANCE_MS + 200);
    ds_ui_show_screen(0, false);
    TEST_ASSERT_EQUAL_INT(-1, ds_ui_current_screen());
}

static void test_eight_screens(void)
{
    apply_n_screens(8);
    at_ms(10);
    TEST_ASSERT_EQUAL_INT(8, ds_carousel_count());
    TEST_ASSERT_EQUAL_INT(8, s_probe.created);
    for (int i = 0; i < 8; i++) {
        lv_area_t a;
        lv_obj_get_coords(ds_carousel_tab(i), &a);
        TEST_ASSERT_INT32_WITHIN(1, DS_UI_SCREEN_W / 8, lv_area_get_width(&a));
        TEST_ASSERT_NOT_NULL(ds_carousel_tile(i));
        TEST_ASSERT_NOT_NULL(ds_scr_layout_box(i, 0));
    }
    /* Auto-advance walks all eight and wraps. */
    ds_ui_show_screen(7, false);
    TEST_ASSERT_EQUAL_INT(7, ds_ui_current_screen());
    at_ms(10 + DS_UI_AUTO_ADVANCE_MS + 1);
    at_ms(10 + DS_UI_AUTO_ADVANCE_MS + 2000);
    TEST_ASSERT_EQUAL_INT(0, ds_ui_current_screen());
    /* A tab tap shows its screen. */
    click(ds_carousel_tab(5));
    TEST_ASSERT_EQUAL_INT(5, ds_ui_current_screen());
}

/* Layout with n screens of one 6×4 probe each and the carousel given as JSON (' for "). */
static void apply_n_screens_carousel(int n, const char *carousel)
{
    static char buf[8192];
    int len = snprintf(buf, sizeof(buf),
                       "{'version':1,'grid':{'cols':6,'rows':4},'bar':[],'macros_screen':null,"
                       "'carousel':%s,'screens':[",
                       carousel);
    for (int i = 0; i < n; i++) {
        len += snprintf(buf + len, sizeof(buf) - (size_t)len,
                        "%s{'name':'S%d','icon':'home','color':'green','widgets':[" WOK(
                            "probe", 0, 0, 6, 4, "'mail'") "]}",
                        i > 0 ? "," : "", i);
    }
    snprintf(buf + len, sizeof(buf) - (size_t)len, "],'topics':['mail']}");
    apply_layout(buf);
}

static void test_carousel_interval_from_layout(void)
{
    at_ms(10);
    apply_n_screens_carousel(3, "{'auto_advance':true,'interval_s':30}");
    TEST_ASSERT_EQUAL_INT(0, ds_ui_current_screen());
    /* Not after the default 15 s, only after 30 s. */
    at_ms(10 + 15000 + 100);
    TEST_ASSERT_EQUAL_INT(0, ds_ui_current_screen());
    at_ms(10 + 30000 + 100);
    at_ms(10 + 30000 + 2000);
    TEST_ASSERT_EQUAL_INT(1, ds_ui_current_screen());
    at_ms(10 + 60000 + 2200);
    at_ms(10 + 60000 + 4000);
    TEST_ASSERT_EQUAL_INT(2, ds_ui_current_screen());
}

static void test_carousel_auto_advance_off(void)
{
    at_ms(10);
    apply_n_screens_carousel(3, "{'auto_advance':false,'interval_s':15}");
    for (uint32_t t = 1; t <= 10; t++) {
        at_ms(10 + t * 60000u);
    }
    TEST_ASSERT_EQUAL_INT(0, ds_ui_current_screen());
    /* A tab tap still shows its screen, and it stays. */
    click(ds_carousel_tab(2));
    TEST_ASSERT_EQUAL_INT(2, ds_ui_current_screen());
    at_ms(10 + 20 * 60000u);
    TEST_ASSERT_EQUAL_INT(2, ds_ui_current_screen());

    /* The next layout turns it on again: the current screen is kept, then it advances. */
    apply_n_screens_carousel(3, "{'auto_advance':true,'interval_s':15}");
    TEST_ASSERT_EQUAL_INT(2, ds_ui_current_screen());
    at_ms(10 + 20 * 60000u + 15000 + 100);
    at_ms(10 + 20 * 60000u + 15000 + 2000);
    TEST_ASSERT_EQUAL_INT(0, ds_ui_current_screen());
}

static void test_rebuild_only_on_layout_change(void)
{
    apply_layout(k_layout_main);
    TEST_ASSERT_EQUAL_INT(4, s_probe.created);
    ds_ui_show_screen(1, false);
    lv_obj_t *tile = ds_carousel_tile(1);

    /* The same layout again, snapshots and topics: no rebuild. */
    apply_layout(k_layout_main);
    apply_sample("topic_mail_ok.json");
    apply_sample("topic_jira_ok.json");
    TEST_ASSERT_EQUAL_INT(4, s_probe.created);
    TEST_ASSERT_EQUAL_INT(0, s_probe.destroyed);
    TEST_ASSERT_EQUAL_PTR(tile, ds_carousel_tile(1));

    /* A different layout: every widget destroyed, the new ones created, screen 1 kept. */
    apply_n_screens(2);
    TEST_ASSERT_EQUAL_INT(4, s_probe.destroyed);
    TEST_ASSERT_EQUAL_INT(6, s_probe.created);
    TEST_ASSERT_EQUAL_INT(2, ds_carousel_count());
    TEST_ASSERT_EQUAL_INT(1, ds_ui_current_screen());

    /* No layout (an old daemon): the carousel is empty and stays so while the flag holds. */
    ds_ui_set_no_layout(true);
    TEST_ASSERT_EQUAL_INT(0, ds_carousel_count());
    TEST_ASSERT_EQUAL_INT(6, s_probe.destroyed);
    TEST_ASSERT_EQUAL(DS_LOCKED_NO_LAYOUT, ds_locked_mode());
    apply_layout(k_layout_main);
    TEST_ASSERT_EQUAL_INT(0, ds_carousel_count());
    ds_ui_apply_layout(ds_model_layout(&s_model));
    TEST_ASSERT_EQUAL_INT(0, ds_carousel_count());
    TEST_ASSERT_EQUAL_INT(6, s_probe.created);
    /* Cleared: the model's layout is built. */
    ds_ui_set_no_layout(false);
    TEST_ASSERT_EQUAL_INT(3, ds_carousel_count());
    TEST_ASSERT_EQUAL_INT(10, s_probe.created);
}

static void test_update_only_for_widget_topics(void)
{
    apply_layout(k_layout_main);
    /* After the build: one full refresh each (probes 0 mail, 1 jira, 2 chat+discord, 3 jira). */
    for (int i = 0; i < 4; i++) {
        TEST_ASSERT_EQUAL_INT(1, s_probe.calls[i]);
        TEST_ASSERT_EQUAL_UINT64(DS_SLOT_MASK_ALL, s_probe.masks[i]);
        s_probe.calls[i] = 0;
        s_probe.masks[i] = 0;
    }
    TEST_ASSERT_EQUAL_STRING("mail", s_probe.topic[0]);
    TEST_ASSERT_EQUAL_STRING("jira", s_probe.topic[1]);
    TEST_ASSERT_EQUAL_STRING("chat", s_probe.topic[2]);

    apply_sample("topic_mail_ok.json");
    TEST_ASSERT_EQUAL_INT(1, s_probe.calls[0]);
    TEST_ASSERT_EQUAL_UINT64(ds_model_mask(&s_model, "mail"), s_probe.masks[0]);
    TEST_ASSERT_EQUAL_INT(0, s_probe.calls[1] + s_probe.calls[2] + s_probe.calls[3]);

    apply_sample("topic_discord_ok.json");
    TEST_ASSERT_EQUAL_INT(1, s_probe.calls[2]);
    TEST_ASSERT_EQUAL_UINT64(ds_model_mask(&s_model, "discord"), s_probe.masks[2]);
    TEST_ASSERT_EQUAL_INT(1, s_probe.calls[0]);

    /* Clock: not a probe topic. */
    apply_sample("topic_clock_ok.json");
    TEST_ASSERT_EQUAL_INT(1, s_probe.calls[0] + s_probe.calls[1] + s_probe.calls[3]);

    /* Lock: the cleared topics reach their widgets (their bits only). */
    memset(s_probe.calls, 0, sizeof(s_probe.calls));
    memset(s_probe.masks, 0, sizeof(s_probe.masks));
    apply_session("locked");
    TEST_ASSERT_EQUAL_INT(1, s_probe.calls[0]);
    TEST_ASSERT_EQUAL_UINT64(ds_model_mask(&s_model, "mail"), s_probe.masks[0]);
    TEST_ASSERT_EQUAL_INT(1, s_probe.calls[1]);
    TEST_ASSERT_EQUAL_UINT64(ds_model_mask(&s_model, "jira"), s_probe.masks[1]);
    TEST_ASSERT_EQUAL_UINT64(ds_model_mask(&s_model, "chat") | ds_model_mask(&s_model, "discord"),
                             s_probe.masks[2]);

    /* Disconnect: a full refresh for everyone. */
    memset(s_probe.calls, 0, sizeof(s_probe.calls));
    ds_ui_connection(false);
    for (int i = 0; i < 4; i++) {
        TEST_ASSERT_EQUAL_INT(1, s_probe.calls[i]);
    }
    TEST_ASSERT_EQUAL_UINT64(DS_SLOT_MASK_ALL, s_probe.last);
}

static void test_extra_topics_reach_widget(void)
{
    apply_layout("{'version':1,'grid':{'cols':6,'rows':4},'bar':[],'macros_screen':null,"
                 "'screens':[{'name':'A','icon':'home','widgets':["
                 WOK("big", 0, 0, 2, 2, "'mail'") ","
                 WOK("probe", 2, 0, 2, 2, "'mail'") "]}],'topics':['mail']}");
    memset(s_probe.calls, 0, sizeof(s_probe.calls));
    apply_sample("topic_clock_ok.json");
    TEST_ASSERT_EQUAL_INT(1, s_probe.calls[0]);
    TEST_ASSERT_EQUAL_UINT64(ds_model_mask(&s_model, "clock"), s_probe.last);
    TEST_ASSERT_EQUAL_INT(0, s_probe.calls[1]);
}

/* --- Bar ------------------------------------------------------------------------ */

static void apply_bar_topics(void)
{
    apply_sample("topic_mail_ok.json");
    apply_sample("topic_jira_ok.json");
    apply_sample("topic_chat_ok.json");
    apply_sample("topic_discord_ok.json");
    apply_sample("topic_view_counter_ok.json");
}

static void test_bar_counters_from_layout(void)
{
    apply_layout(k_layout_main);
    apply_bar_topics();
    at_ms(1000);
    /* jira, mail, counter, chats; the unknown kind is skipped. */
    TEST_ASSERT_EQUAL_INT(4, ds_bar_counter_count());
    TEST_ASSERT_NULL(ds_bar_counter(4));
    TEST_ASSERT_EQUAL_STRING("3", lv_label_get_text(ds_bar_counter_badge(2)));
    TEST_ASSERT_TRUE(visible(ds_bar_counter_badge(2)));
    TEST_ASSERT_EQUAL_INT(ds_model_count(&s_model, "jira"),
                          atoi(lv_label_get_text(ds_bar_counter_badge(0))));
    TEST_ASSERT_EQUAL_INT(ds_model_count(&s_model, "mail"),
                          atoi(lv_label_get_text(ds_bar_counter_badge(1))));
    TEST_ASSERT_TRUE(visible(ds_bar_macros_button()));
    lv_obj_t *bar = lv_obj_get_parent(lv_obj_get_parent(ds_bar_counter(0)));
    TEST_ASSERT_TRUE(ds_test_snapshot_check(bar, "layout_bar_counters"));

    /* The counter view follows its topic. */
    char *json = ds_samples_load("topic_view_counter_ok.json");
    TEST_ASSERT_NOT_NULL(json);
    char *p = strstr(json, "\"count\": 3");
    TEST_ASSERT_NOT_NULL(p);
    p[9] = '7';
    apply_json(json);
    free(json);
    TEST_ASSERT_EQUAL_STRING("7", lv_label_get_text(ds_bar_counter_badge(2)));
}

static void test_counter_tap_targets(void)
{
    apply_layout(k_layout_main);
    ds_ui_show_screen(2, false);
    click(ds_bar_counter(1)); /* mail → 0 */
    TEST_ASSERT_EQUAL_INT(0, ds_ui_current_screen());
    click(ds_bar_counter(0)); /* jira → 1 */
    TEST_ASSERT_EQUAL_INT(1, ds_ui_current_screen());
    click(ds_bar_counter(2)); /* counter → 2 */
    TEST_ASSERT_EQUAL_INT(2, ds_ui_current_screen());
    click(ds_bar_counter(3)); /* chats → none */
    TEST_ASSERT_EQUAL_INT(2, ds_ui_current_screen());
    ds_ui_show_screen(0, false);
    click(ds_bar_macros_button()); /* macros → 2 */
    TEST_ASSERT_EQUAL_INT(2, ds_ui_current_screen());
}

static void test_macros_button_hidden_without_screen(void)
{
    /* Before a layout: no counters, no macros button. */
    TEST_ASSERT_EQUAL_INT(0, ds_bar_counter_count());
    TEST_ASSERT_FALSE(visible(ds_bar_macros_button()));
    apply_layout(k_layout_main);
    TEST_ASSERT_TRUE(visible(ds_bar_macros_button()));
    apply_n_screens(2);
    TEST_ASSERT_FALSE(visible(ds_bar_macros_button()));
    TEST_ASSERT_EQUAL_INT(0, ds_bar_counter_count());
    ds_ui_show_screen(1, false);
    click(ds_bar_macros_button());
    TEST_ASSERT_EQUAL_INT(1, ds_ui_current_screen());
}

/* --- Shell behaviour with a layout ----------------------------------------------- */

static void test_lock_layer_and_modal_with_layout(void)
{
    apply_layout(k_layout_main);
    lv_obj_t *content = ds_modal_open("Okno");
    TEST_ASSERT_NOT_NULL(content);
    /* A new layout closes the window (its content may belong to a widget). */
    apply_n_screens(2);
    TEST_ASSERT_FALSE(ds_modal_is_open());

    apply_session("locked");
    TEST_ASSERT_EQUAL(DS_LOCKED_SESSION, ds_locked_mode());
    TEST_ASSERT_FALSE(visible(ds_carousel_tile(0)));
    TEST_ASSERT_NULL(ds_modal_open("Okno"));
    apply_session("active");
    TEST_ASSERT_EQUAL(DS_LOCKED_HIDDEN, ds_locked_mode());
    TEST_ASSERT_TRUE(visible(ds_carousel_tile(0)));
}

static void test_reinit_destroys_widgets(void)
{
    apply_layout(k_layout_main);
    ds_ui_init(lv_display_get_default(), NULL);
    TEST_ASSERT_EQUAL_INT(4, s_probe.destroyed);
    TEST_ASSERT_EQUAL_INT(0, ds_carousel_count());
}

/* --- Lifetime of the layout through ds_app (the model frees a replaced block) ------- */

#define OLD_HELLO                                                                                  \
    "{\"v\":1,\"type\":\"hello\",\"protocol\":1,\"daemon\":\"0.0.9\",\"topics\":[\"session\","      \
    "\"clock\",\"weather\",\"mail\",\"health\"]}"

static const char *const k_layout_two =
    "{'version':1,'grid':{'cols':6,'rows':4},'bar':[],'macros_screen':null,"
    "'screens':[{'name':'A','icon':'home','widgets':[" WOK("probe", 0, 0, 3, 4, "'mail'") ","
    WOK("probe", 3, 0, 3, 4, "'jira'") "]}],'topics':['jira','mail']}";

static void send_sample(const char *name)
{
    char *json = ds_samples_load(name);
    TEST_ASSERT_NOT_NULL_MESSAGE(json, name);
    ds_fake_net_message(json);
    free(json);
}

/* The layout start with ds_app (fake network): hello, session and the main layout. */
static void start_app_with_layout(void)
{
    ds_platform_host_set_token(NULL);
    ds_fake_net_reset();
    ds_main_start(lv_display_get_default(), NULL);
    ds_fake_net_open();
    send_sample("hello.json");
    send_sample("topic_session_ok.json");
    ds_fake_net_message(layout_message(k_layout_main));
    TEST_ASSERT_EQUAL_INT(4, s_probe.created);
}

static void assert_destroyed_saw_layout(int from, int to)
{
    for (int i = from; i < to; i++) {
        TEST_ASSERT_FALSE(s_probe.alive[i]);
        TEST_ASSERT_EQUAL_STRING("probe", s_probe.deleted_type[i]);
        TEST_ASSERT_EQUAL_STRING("probe", s_probe.destroyed_type[i]);
        TEST_ASSERT_EQUAL_INT32(3, s_probe.destroyed_screens[i]);
    }
}

static void test_destroy_reads_layout_across_layout_change(void)
{
    start_app_with_layout();
    ds_fake_net_message(layout_message(k_layout_two));
    TEST_ASSERT_EQUAL_INT(4, s_probe.destroyed);
    assert_destroyed_saw_layout(0, 4);
    TEST_ASSERT_EQUAL_INT(6, s_probe.created);
}

static void test_destroy_reads_layout_across_hello_without_layout(void)
{
    start_app_with_layout();
    ds_fake_net_message(OLD_HELLO);
    TEST_ASSERT_NULL(ds_model_layout(ds_app_model()));
    TEST_ASSERT_EQUAL_INT(0, ds_carousel_count());
    TEST_ASSERT_EQUAL_INT(4, s_probe.destroyed);
    assert_destroyed_saw_layout(0, 4);
}

int main(void)
{
    UNITY_BEGIN();
    RUN_TEST(test_register_and_find);
    RUN_TEST(test_grid_rects);
    RUN_TEST(test_registered_min_sizes_match_catalog);
    RUN_TEST(test_catalog_types_all_registered);
    RUN_TEST(test_layout_builds_tiles_and_tabs);
    RUN_TEST(test_unknown_type_card);
    RUN_TEST(test_module_off_card);
    RUN_TEST(test_zero_screens);
    RUN_TEST(test_eight_screens);
    RUN_TEST(test_carousel_interval_from_layout);
    RUN_TEST(test_carousel_auto_advance_off);
    RUN_TEST(test_rebuild_only_on_layout_change);
    RUN_TEST(test_update_only_for_widget_topics);
    RUN_TEST(test_extra_topics_reach_widget);
    RUN_TEST(test_bar_counters_from_layout);
    RUN_TEST(test_counter_tap_targets);
    RUN_TEST(test_macros_button_hidden_without_screen);
    RUN_TEST(test_lock_layer_and_modal_with_layout);
    RUN_TEST(test_reinit_destroys_widgets);
    RUN_TEST(test_destroy_reads_layout_across_layout_change);
    RUN_TEST(test_destroy_reads_layout_across_hello_without_layout);
    return UNITY_END();
}
