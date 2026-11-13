/* Macros widget (layouts plan E7): favourites, "Wszystkie" and the full-screen popup. */
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "assets/ds_fonts.h"
#include "assets/ds_icons.h"
#include "cJSON.h"
#include "ui/ds_macro_look.h"
#include "ui/ds_modal.h"
#include "ui/ds_toast.h"
#include "ui/w_macros.h"
#include "w_e7_support.h"

static void register_types(void)
{
    ds_widget_register(ds_w_macros_type());
}

void setUp(void)
{
    e7_set_up(register_types);
}

void tearDown(void)
{
    e7_tear_down();
}

/* --- Helpers ----------------------------------------------------------------------------- */

static lv_obj_t *macros_box(void)
{
    return box_of(E7_SCR_MACROS, 0);
}

static lv_obj_t *fav(const char *id)
{
    return ds_w_macros_button(macros_box(), id);
}

static lv_obj_t *all_button(void)
{
    return ds_w_macros_all_button(macros_box());
}

static lv_obj_t *board_tile(const char *id)
{
    return ds_w_macros_board_tile(macros_box(), id);
}

/* Tile icon glyph and color (the source icon is the button's first child). */
static const char *button_glyph(lv_obj_t *b)
{
    TEST_ASSERT_NOT_NULL(b);
    return lv_label_get_text(lv_obj_get_child(lv_obj_get_child(b, 0), 0));
}

static uint32_t button_color(lv_obj_t *b)
{
    TEST_ASSERT_NOT_NULL(b);
    lv_color_t c = lv_obj_get_style_bg_color(lv_obj_get_child(b, 0), LV_PART_MAIN);
    return lv_color_to_u32(c) & 0xffffffu;
}

static cJSON *macros_doc(void)
{
    char *json = ds_samples_load("topic_macros_ok.json");
    TEST_ASSERT_NOT_NULL(json);
    cJSON *root = cJSON_Parse(json);
    free(json);
    TEST_ASSERT_NOT_NULL(root);
    return root;
}

static cJSON *doc_data(cJSON *root)
{
    cJSON *data = cJSON_GetObjectItemCaseSensitive(
        cJSON_GetObjectItemCaseSensitive(root, "state"), "data");
    TEST_ASSERT_NOT_NULL(data);
    return data;
}

static cJSON *doc_macro(cJSON *root, const char *id)
{
    cJSON *it = NULL;
    cJSON_ArrayForEach(it, cJSON_GetObjectItemCaseSensitive(doc_data(root), "macros"))
    {
        if (strcmp(cJSON_GetObjectItemCaseSensitive(it, "id")->valuestring, id) == 0) {
            return it;
        }
    }
    TEST_FAIL_MESSAGE(id);
    return NULL;
}

static void apply_doc(cJSON *root)
{
    char *json = cJSON_PrintUnformatted(root);
    cJSON_Delete(root);
    TEST_ASSERT_NOT_NULL(json);
    apply_json(json);
    cJSON_free(json);
}

static void set_running(cJSON *root, const char *id, bool running)
{
    cJSON_ReplaceItemInObjectCaseSensitive(doc_macro(root, id), "running",
                                           cJSON_CreateBool(running));
}

/* The sample with favorites replaced by favorites_json (NULL: no field, older daemon). */
static void apply_favorites(const char *favorites_json)
{
    cJSON *root = macros_doc();
    cJSON_DeleteItemFromObjectCaseSensitive(doc_data(root), "favorites");
    if (favorites_json != NULL) {
        cJSON *f = cJSON_Parse(favorites_json);
        TEST_ASSERT_NOT_NULL(f);
        cJSON_AddItemToObject(doc_data(root), "favorites", f);
    }
    apply_doc(root);
}

static const char *const k_sample_ids[] = {"startup", "lock", "standup", "focus",
                                           "jira",    "docs", "branch.open_ticket"};
#define N_SAMPLE_IDS (sizeof(k_sample_ids) / sizeof(k_sample_ids[0]))

static void assert_favorites_in(lv_obj_t *box, const char *const *ids, int n)
{
    for (size_t i = 0; i < N_SAMPLE_IDS; i++) {
        bool f = false;
        for (int k = 0; k < n; k++) {
            f = f || strcmp(ids[k], k_sample_ids[i]) == 0;
        }
        if (f) {
            TEST_ASSERT_NOT_NULL_MESSAGE(ds_w_macros_button(box, k_sample_ids[i]),
                                         k_sample_ids[i]);
        } else {
            TEST_ASSERT_NULL_MESSAGE(ds_w_macros_button(box, k_sample_ids[i]), k_sample_ids[i]);
        }
    }
    /* Order as in the list: successive tiles further in the grid (row, then column). */
    for (int k = 1; k < n; k++) {
        lv_obj_update_layout(ds_w_macros_button(box, ids[k]));
        lv_area_t a;
        lv_area_t b;
        lv_obj_get_coords(ds_w_macros_button(box, ids[k - 1]), &a);
        lv_obj_get_coords(ds_w_macros_button(box, ids[k]), &b);
        TEST_ASSERT_TRUE(b.y1 > a.y1 || (b.y1 == a.y1 && b.x1 > a.x1));
    }
    lv_obj_t *all = ds_w_macros_all_button(box);
    TEST_ASSERT_NOT_NULL(all);
    TEST_ASSERT_EQUAL(1, count_labels(all, "Wszystkie", true));
    TEST_ASSERT_EQUAL(1, count_labels(all, "7 makr", true));
    TEST_ASSERT_EQUAL(n + 1, (int)lv_obj_get_child_count(lv_obj_get_parent(all)));
}

static void assert_favorites(const char *const *ids, int n)
{
    assert_favorites_in(macros_box(), ids, n);
}

static void open_board(void)
{
    step();
    tap(all_button());
    step();
    TEST_ASSERT_TRUE(ds_modal_is_open());
}

/* Popup tile name label (the tile's last child). */
static lv_obj_t *board_name(const char *id)
{
    lv_obj_t *t = board_tile(id);
    TEST_ASSERT_NOT_NULL_MESSAGE(t, id);
    return lv_obj_get_child(t, -1);
}

/* A macros topic with macros m0..m<n-1> (look from macro_icons.json in order, no favorites):
 * running for index run, a 64-character name for long_at (-1: none), a name suffix. */
static void apply_board_macros(int n, int run, int long_at, const char *suffix)
{
    char path[1024];
    snprintf(path, sizeof(path), "%s/macro_icons.json", DS_PROTOCOL_DIR);
    FILE *f = fopen(path, "rb");
    TEST_ASSERT_NOT_NULL_MESSAGE(f, path);
    char *buf = malloc(65536);
    TEST_ASSERT_NOT_NULL(buf);
    size_t len = fread(buf, 1, 65535, f);
    fclose(f);
    buf[len] = '\0';
    cJSON *look = cJSON_Parse(buf);
    free(buf);
    TEST_ASSERT_NOT_NULL(look);
    const cJSON *icons = cJSON_GetObjectItemCaseSensitive(look, "icons");
    const cJSON *colors = cJSON_GetObjectItemCaseSensitive(look, "colors");
    int n_icons = cJSON_GetArraySize(icons);
    int n_colors = cJSON_GetArraySize(colors);

    cJSON *root = cJSON_Parse("{\"v\":1,\"type\":\"topic\",\"name\":\"macros\",\"state\":"
                              "{\"status\":\"ok\",\"updated_at\":null,\"error\":null,"
                              "\"data\":{\"macros\":[]}}}");
    cJSON *arr = cJSON_GetObjectItemCaseSensitive(doc_data(root), "macros");
    for (int i = 0; i < n; i++) {
        char id[16];
        char label[96];
        snprintf(id, sizeof(id), "m%d", i);
        if (i == long_at) {
            snprintf(label, sizeof(label), "%s",
                     "Porządki w repozytoriach, gałęziach i zadaniach naszego zespołu.");
        } else {
            snprintf(label, sizeof(label), "Makro %d%s", i, suffix);
        }
        cJSON *m = cJSON_CreateObject();
        cJSON_AddStringToObject(m, "id", id);
        cJSON_AddStringToObject(m, "label", label);
        cJSON_AddStringToObject(m, "icon", cJSON_GetArrayItem(icons, i % n_icons)->valuestring);
        cJSON_AddStringToObject(m, "color",
                                cJSON_GetArrayItem(colors, i % n_colors)->valuestring);
        cJSON_AddBoolToObject(m, "running", i == run);
        cJSON_AddNullToObject(m, "last_run");
        cJSON_AddItemToArray(arr, m);
    }
    cJSON_Delete(look);
    apply_doc(root);
}

#define LONG_NAME_AT 9

/* --- Types ------------------------------------------------------------------------------- */

static void test_types(void)
{
    TEST_ASSERT_EQUAL_STRING("macros", ds_w_macros_type()->name);
    TEST_ASSERT_EQUAL_UINT8(2, ds_w_macros_type()->min_w);
    TEST_ASSERT_EQUAL_UINT8(2, ds_w_macros_type()->min_h);
}

/* --- Favourites -------------------------------------------------------------------------- */

static void test_texts_and_running(void)
{
    start_active();
    lv_obj_t *box = macros_box();
    TEST_ASSERT_EQUAL(1, count_labels(box, "Startup", true));
    TEST_ASSERT_EQUAL(1, count_labels(box, "ok 07:59", true));
    TEST_ASSERT_EQUAL(1, count_labels(box, "błąd: failed", true));
    TEST_ASSERT_EQUAL(1, count_labels(box, "nie uruchamiano", true));
    TEST_ASSERT_EQUAL(0, count_labels(box, "w trakcie…", true));
    TEST_ASSERT_EQUAL(1, count_labels(box, "Wszystkie", true));
    TEST_ASSERT_EQUAL(1, count_labels(box, "7 makr", true));
    TEST_ASSERT_EQUAL(0, count_labels(box, "Skupienie", true));
    TEST_ASSERT_NULL(fav("focus"));
    TEST_ASSERT_FALSE(lv_obj_has_state(fav("startup"), LV_STATE_DISABLED));
    TEST_ASSERT_NULL(fav("nieznane"));
}

static void test_favorites_from_sample_and_edge_cases(void)
{
    start_active();
    static const char *const first3[] = {"startup", "lock", "standup"};
    assert_favorites(first3, 3);
    TEST_ASSERT_EQUAL_STRING(DS_ICON_APPS, button_glyph(all_button()));
    TEST_ASSERT_EQUAL_HEX32(DS_C_MUTED, button_color(all_button()));
    /* Older daemon without the field: the first three macros. */
    apply_favorites(NULL);
    assert_favorites(first3, 3);
    /* Explicit empty list: just "Wszystkie". */
    apply_favorites("[]");
    assert_favorites(NULL, 0);
    /* Unknown id skipped. */
    apply_favorites("[\"x\",\"jira\"]");
    static const char *const jira[] = {"jira"};
    assert_favorites(jira, 1);
    /* An id too long (empty in the model) and a repeat skipped. */
    apply_favorites("[\"bardzo-dlugie-id-ulubionego-makra-ktore-nie-miesci-sie-w-polu-modelu-"
                    "ekranu-xxxxxxxxxxxx\",\"jira\",\"jira\"]");
    assert_favorites(jira, 1);
    TEST_ASSERT_NULL(fav(""));
    /* Order from the list, not from the topic. */
    apply_favorites("[\"standup\",\"startup\"]");
    static const char *const order[] = {"standup", "startup"};
    assert_favorites(order, 2);
}

static void test_fewer_favorites_at_smaller_sizes(void)
{
    start_active();
    static const char *const ids[] = {"startup", "lock", "standup"};
    static const struct {
        int w, h, favs;
    } k_cases[] = {{2, 2, 1}, {3, 2, 1}, {2, 3, 2}, {3, 3, 2}, {2, 4, 3},
                   {4, 2, 3}, {6, 2, 3}, {4, 4, 3}, {6, 4, 3}};
    for (size_t i = 0; i < sizeof(k_cases) / sizeof(k_cases[0]); i++) {
        apply_layout_with("macros", k_cases[i].w, k_cases[i].h, "{}", "macros");
        apply_sample("topic_macros_ok.json");
        char msg[32];
        snprintf(msg, sizeof(msg), "%d×%d", k_cases[i].w, k_cases[i].h);
        TEST_ASSERT_NOT_NULL_MESSAGE(ds_w_macros_all_button(widget_box()), msg);
        assert_favorites_in(widget_box(), ids, k_cases[i].favs);
    }
}

static void test_empty_topic(void)
{
    start_active();
    apply_json("{\"v\":1,\"type\":\"topic\",\"name\":\"macros\",\"state\":{\"status\":\"ok\","
               "\"updated_at\":null,\"error\":null,\"data\":{\"macros\":[],\"favorites\":[]}}}");
    TEST_ASSERT_NULL(all_button());
    TEST_ASSERT_EQUAL(1, count_labels(macros_box(), "Brak makr w configu", true));
}

static void test_unavailable(void)
{
    start_active();
    apply_status("macros", "disabled");
    TEST_ASSERT_NULL(all_button());
    TEST_ASSERT_EQUAL(1, count_labels(macros_box(), "Makra", true));
    TEST_ASSERT_EQUAL(1, count_labels(macros_box(), "Wyłączone w configu", true));
}

static void test_icons_from_topic(void)
{
    start_active();
    TEST_ASSERT_EQUAL_STRING(ds_macro_icon_glyph("rocket_launch"), button_glyph(fav("startup")));
    uint32_t orange = 0;
    TEST_ASSERT_TRUE(ds_macro_color_hex("orange", &orange));
    TEST_ASSERT_EQUAL_HEX32(orange, button_color(fav("startup")));
    TEST_ASSERT_EQUAL_STRING(DS_ICON_LOCK, button_glyph(fav("lock")));
    TEST_ASSERT_EQUAL_HEX32(DS_C_MACROS, button_color(fav("lock")));
    /* Older daemon and unknown names: a bolt in the macro color. */
    cJSON *root = macros_doc();
    cJSON_DeleteItemFromObjectCaseSensitive(doc_data(root), "favorites");
    cJSON_DeleteItemFromObjectCaseSensitive(doc_macro(root, "startup"), "icon");
    cJSON_DeleteItemFromObjectCaseSensitive(doc_macro(root, "startup"), "color");
    cJSON_ReplaceItemInObjectCaseSensitive(doc_macro(root, "lock"), "icon",
                                           cJSON_CreateString("nowa_ikona"));
    cJSON_ReplaceItemInObjectCaseSensitive(doc_macro(root, "standup"), "color",
                                           cJSON_CreateString("magenta"));
    apply_doc(root);
    TEST_ASSERT_EQUAL_STRING(DS_ICON_BOLT, button_glyph(fav("startup")));
    TEST_ASSERT_EQUAL_HEX32(DS_C_MACROS, button_color(fav("startup")));
    TEST_ASSERT_EQUAL_STRING(DS_ICON_BOLT, button_glyph(fav("lock")));
    TEST_ASSERT_EQUAL_HEX32(DS_C_MACROS, button_color(fav("standup")));
}

static void test_state_updated_in_place(void)
{
    start_active();
    lv_obj_t *b = fav("startup");
    char *json = ds_samples_load("topic_macros_ok.json");
    char *p = strstr(json, "\"running\": false");
    TEST_ASSERT_NOT_NULL(p);
    memcpy(p, "\"running\": true ", 16);
    apply_json(json);
    free(json);
    TEST_ASSERT_EQUAL_PTR(b, fav("startup"));
    TEST_ASSERT_TRUE(lv_obj_has_state(b, LV_STATE_DISABLED));
    TEST_ASSERT_EQUAL(1, count_labels(macros_box(), "w trakcie…", true));
    apply_sample("topic_macros_ok.json");
    TEST_ASSERT_EQUAL_PTR(b, fav("startup"));
    TEST_ASSERT_FALSE(lv_obj_has_state(b, LV_STATE_DISABLED));
    TEST_ASSERT_EQUAL(1, count_labels(macros_box(), "ok 07:59", true));
}

static void test_cleared_on_lock_and_disconnect(void)
{
    start_active();
    apply_sample("snapshot_locked.json");
    TEST_ASSERT_NULL(fav("startup"));
    TEST_ASSERT_EQUAL(0, count_all_labels(macros_box(), "Startup"));
    apply_sample("snapshot_active.json");
    TEST_ASSERT_NOT_NULL(fav("startup"));
    disconnect();
    TEST_ASSERT_NULL(fav("startup"));
    TEST_ASSERT_EQUAL(0, count_all_labels(macros_box(), "Startup"));
}

/* --- Actions --------------------------------------------------------------------------- */

static void test_busy_until_result(void)
{
    start_active();
    show(E7_SCR_MACROS);
    lv_obj_t *b = fav("startup");
    tap(b);
    TEST_ASSERT_EQUAL(1, s_fake.n);
    TEST_ASSERT_EQUAL_STRING("macro.run", s_fake.calls[0].name);
    TEST_ASSERT_EQUAL_STRING("{\"id\":\"startup\"}", s_fake.calls[0].params);
    TEST_ASSERT_TRUE(lv_obj_has_state(b, LV_STATE_DISABLED));
    TEST_ASSERT_EQUAL(1, count_labels(macros_box(), "w trakcie…", true));
    tap(b);
    TEST_ASSERT_EQUAL(1, s_fake.n);
    /* A topic update (rebuild with a changed name) keeps the in-progress state. */
    cJSON *root = macros_doc();
    cJSON_ReplaceItemInObjectCaseSensitive(doc_macro(root, "startup"), "label",
                                           cJSON_CreateString("Start dnia"));
    apply_doc(root);
    TEST_ASSERT_TRUE(lv_obj_has_state(fav("startup"), LV_STATE_DISABLED));
    ds_action_result_t ok = result_ok("{\"ok\":true,\"steps\":[]}");
    deliver(0, &ok);
    TEST_ASSERT_FALSE(lv_obj_has_state(fav("startup"), LV_STATE_DISABLED));
    TEST_ASSERT_NULL(ds_toast_current());
}

static void test_standup_text_window(void)
{
    start_active();
    show(E7_SCR_MACROS);
    tap(fav("standup"));
    TEST_ASSERT_EQUAL_STRING("{\"id\":\"standup\"}", s_fake.calls[0].params);
    ds_action_result_t res = load_result("action_result_standup.json");
    deliver(0, &res);
    at_ms(1100);
    TEST_ASSERT_TRUE(ds_modal_is_open());
    TEST_ASSERT_EQUAL(1, count_labels(lv_screen_active(), "Standup (od", false));
    /* The window title is the macro's name (also on the favourite under the window). */
    TEST_ASSERT_EQUAL(2, count_labels(lv_screen_active(), "Podsumowanie wczoraj", true));
    snap(lv_screen_active(), "w_macros_standup_modal");
}

static void test_text_window_title_falls_back_to_id(void)
{
    start_active();
    show(E7_SCR_MACROS);
    cJSON *root = macros_doc();
    cJSON_ReplaceItemInObjectCaseSensitive(doc_macro(root, "standup"), "label",
                                           cJSON_CreateString(""));
    apply_doc(root);
    step();
    tap(fav("standup"));
    ds_action_result_t res = load_result("action_result_standup.json");
    deliver(0, &res);
    step();
    TEST_ASSERT_TRUE(ds_modal_is_open());
    TEST_ASSERT_EQUAL(2, count_labels(lv_screen_active(), "standup", true));
}

static void test_failed_step_and_error_toasts(void)
{
    start_active();
    show(E7_SCR_MACROS);
    tap(fav("startup"));
    ds_action_result_t res = result_ok(
        "{\"ok\":false,\"steps\":[{\"index\":0,\"ok\":true,\"skipped\":false,\"error\":null},"
        "{\"index\":1,\"ok\":false,\"skipped\":false,\"error\":{\"code\":\"failed\","
        "\"message\":\"Chrome: nie uruchomiono\"}},{\"index\":2,\"ok\":false,\"skipped\":"
        "false,\"error\":{\"code\":\"timeout\",\"message\":\"Drugi błąd\"}}]}");
    deliver(0, &res);
    at_ms(1300);
    TEST_ASSERT_NOT_NULL(ds_toast_current());
    TEST_ASSERT_EQUAL(1, count_labels(lv_screen_active(), "Chrome: nie uruchomiono", false));
    TEST_ASSERT_EQUAL(0, count_labels(lv_screen_active(), "Drugi błąd", false));
    TEST_ASSERT_FALSE(ds_modal_is_open());

    tap(fav("lock"));
    ds_action_result_t err = result_error("busy", "Makro lock już działa");
    deliver(1, &err);
    at_ms(1600);
    TEST_ASSERT_EQUAL(1, count_labels(lv_screen_active(), "Makro lock już działa", true));
    TEST_ASSERT_FALSE(lv_obj_has_state(fav("lock"), LV_STATE_DISABLED));
}

static void test_two_instances_keep_their_own_pending(void)
{
    start_active();
    apply_layout_widgets("{'type':'macros','at':[0,0],'size':[3,4],'options':{},"
                         "'topics':['macros'],'available':true,'reason':null},"
                         "{'type':'macros','at':[3,0],'size':[3,4],'options':{},"
                         "'topics':['macros'],'available':true,'reason':null}",
                         "['macros']");
    apply_sample("topic_macros_ok.json");
    lv_obj_t *a = ds_w_macros_button(box_of(0, 0), "startup");
    lv_obj_t *b = ds_w_macros_button(box_of(0, 1), "startup");
    TEST_ASSERT_NOT_NULL(a);
    TEST_ASSERT_NOT_NULL(b);
    tap(a);
    TEST_ASSERT_EQUAL(1, s_fake.n);
    TEST_ASSERT_TRUE(lv_obj_has_state(a, LV_STATE_DISABLED));
    TEST_ASSERT_FALSE(lv_obj_has_state(b, LV_STATE_DISABLED));
    tap(b);
    TEST_ASSERT_EQUAL(2, s_fake.n);
    ds_action_result_t ok = result_ok("{\"ok\":true,\"steps\":[]}");
    deliver(1, &ok);
    TEST_ASSERT_TRUE(lv_obj_has_state(a, LV_STATE_DISABLED));
    TEST_ASSERT_FALSE(lv_obj_has_state(b, LV_STATE_DISABLED));
    ds_action_result_t ok2 = result_ok("{\"ok\":true,\"steps\":[]}");
    deliver(0, &ok2);
    TEST_ASSERT_FALSE(lv_obj_has_state(a, LV_STATE_DISABLED));
}

/* --- "Wszystkie" popup ---------------------------------------------------------------- */

static void test_board_opens_and_runs(void)
{
    start_active();
    show(E7_SCR_MACROS);
    TEST_ASSERT_NULL(board_tile("jira"));
    open_board();
    TEST_ASSERT_EQUAL(1, count_labels(lv_screen_active(), "Makra", true));
    for (size_t i = 0; i < N_SAMPLE_IDS; i++) {
        TEST_ASSERT_NOT_NULL_MESSAGE(board_tile(k_sample_ids[i]), k_sample_ids[i]);
    }
    TEST_ASSERT_NULL(board_tile("nieznane"));
    lv_area_t a;
    lv_obj_get_coords(board_tile("startup"), &a);
    TEST_ASSERT_EQUAL_INT32(118, lv_area_get_width(&a));
    TEST_ASSERT_EQUAL_INT32(120, lv_area_get_height(&a));
    TEST_ASSERT_EQUAL_STRING("Skupienie", lv_label_get_text(board_name("focus")));
    /* focus is running: a spinner instead of the icon, inactive. */
    TEST_ASSERT_TRUE(lv_obj_has_state(board_tile("focus"), LV_STATE_DISABLED));
    TEST_ASSERT_TRUE(has_spinner(board_tile("focus")));
    TEST_ASSERT_FALSE(lv_obj_has_state(board_tile("jira"), LV_STATE_DISABLED));
    TEST_ASSERT_FALSE(has_spinner(board_tile("jira")));

    tap(board_tile("jira"));
    TEST_ASSERT_EQUAL(1, s_fake.n);
    TEST_ASSERT_EQUAL_STRING("macro.run", s_fake.calls[0].name);
    TEST_ASSERT_EQUAL_STRING("{\"id\":\"jira\"}", s_fake.calls[0].params);
    TEST_ASSERT_FALSE(ds_modal_is_open());
    TEST_ASSERT_NULL(board_tile("jira"));
    step();

    /* Reopened: jira waits for its result, so the tile is inactive. */
    open_board();
    TEST_ASSERT_TRUE(lv_obj_has_state(board_tile("jira"), LV_STATE_DISABLED));
    tap(board_tile("jira"));
    TEST_ASSERT_EQUAL(1, s_fake.n);
    TEST_ASSERT_TRUE(ds_modal_is_open());
    ds_action_result_t ok = result_ok("{\"ok\":true,\"steps\":[]}");
    deliver(0, &ok);
    TEST_ASSERT_FALSE(lv_obj_has_state(board_tile("jira"), LV_STATE_DISABLED));
}

static void test_board_follows_topic(void)
{
    start_active();
    show(E7_SCR_MACROS);
    open_board();
    tap(board_tile("focus"));
    TEST_ASSERT_EQUAL(0, s_fake.n);
    /* Only running changes: the same tiles, state in place. */
    lv_obj_t *docs = board_tile("docs");
    cJSON *root = macros_doc();
    set_running(root, "focus", false);
    set_running(root, "docs", true);
    apply_doc(root);
    TEST_ASSERT_TRUE(ds_modal_is_open());
    TEST_ASSERT_EQUAL_PTR(docs, board_tile("docs"));
    TEST_ASSERT_FALSE(lv_obj_has_state(board_tile("focus"), LV_STATE_DISABLED));
    TEST_ASSERT_TRUE(has_spinner(board_tile("docs")));
    tap(board_tile("focus"));
    TEST_ASSERT_EQUAL(1, s_fake.n);
    TEST_ASSERT_EQUAL_STRING("{\"id\":\"focus\"}", s_fake.calls[0].params);

    /* A topic without docs, with a different name and icon for jira: rebuilt. */
    open_board();
    root = macros_doc();
    cJSON_DeleteItemFromArray(cJSON_GetObjectItemCaseSensitive(doc_data(root), "macros"), 5);
    cJSON_ReplaceItemInObjectCaseSensitive(doc_macro(root, "jira"), "label",
                                           cJSON_CreateString("Tablica"));
    cJSON_ReplaceItemInObjectCaseSensitive(doc_macro(root, "jira"), "icon",
                                           cJSON_CreateString("dashboard"));
    apply_doc(root);
    TEST_ASSERT_TRUE(ds_modal_is_open());
    TEST_ASSERT_NULL(board_tile("docs"));
    TEST_ASSERT_EQUAL_STRING("Tablica", lv_label_get_text(board_name("jira")));
    lv_obj_t *slot = lv_obj_get_child(board_tile("jira"), 0);
    TEST_ASSERT_EQUAL_STRING(ds_macro_icon_glyph("dashboard"),
                             lv_label_get_text(lv_obj_get_child(lv_obj_get_child(slot, 0), 0)));
    step();
    tap(board_tile("branch.open_ticket"));
    TEST_ASSERT_EQUAL(2, s_fake.n);
    TEST_ASSERT_EQUAL_STRING("{\"id\":\"branch.open_ticket\"}", s_fake.calls[1].params);
    TEST_ASSERT_EQUAL(1, count_labels(all_button(), "6 makr", true));
}

static void test_board_closed_on_lock_and_disconnect(void)
{
    start_active();
    show(E7_SCR_MACROS);
    open_board();
    apply_sample("snapshot_locked.json");
    TEST_ASSERT_FALSE(ds_modal_is_open());
    TEST_ASSERT_NULL(board_tile("jira"));
    apply_sample("snapshot_active.json");
    step();
    TEST_ASSERT_FALSE(ds_modal_is_open());

    open_board();
    disconnect();
    TEST_ASSERT_FALSE(ds_modal_is_open());
    TEST_ASSERT_NULL(board_tile("jira"));
    start_active();
    step();
    TEST_ASSERT_FALSE(ds_modal_is_open());
    open_board();
    TEST_ASSERT_NOT_NULL(board_tile("jira"));
    TEST_ASSERT_EQUAL(0, s_fake.n);
}

static void test_board_result_after_close(void)
{
    start_active();
    show(E7_SCR_MACROS);
    open_board();
    tap(board_tile("standup"));
    TEST_ASSERT_FALSE(ds_modal_is_open());
    TEST_ASSERT_TRUE(lv_obj_has_state(fav("standup"), LV_STATE_DISABLED));
    TEST_ASSERT_EQUAL(1, count_labels(macros_box(), "w trakcie…", true));
    ds_action_result_t res = load_result("action_result_standup.json");
    deliver(0, &res);
    step();
    TEST_ASSERT_TRUE(ds_modal_is_open());
    TEST_ASSERT_EQUAL(2, count_labels(lv_screen_active(), "Podsumowanie wczoraj", true));
    TEST_ASSERT_FALSE(lv_obj_has_state(fav("standup"), LV_STATE_DISABLED));
    ds_modal_close();

    open_board();
    tap(board_tile("docs"));
    ds_action_result_t err = result_error("busy", "Makro docs już działa");
    deliver(1, &err);
    step();
    TEST_ASSERT_EQUAL(1, count_labels(lv_screen_active(), "Makro docs już działa", true));
    TEST_ASSERT_EQUAL(0, s_fake.cancels);
}

static void test_board_limits(void)
{
    start_active();
    show(E7_SCR_MACROS);
    apply_board_macros(30, 4, LONG_NAME_AT, "");
    TEST_ASSERT_EQUAL(1, count_labels(all_button(), "24 makra", true));
    open_board();
    char id[16];
    for (int i = 0; i < DS_MAX_MACROS; i++) {
        snprintf(id, sizeof(id), "m%d", i);
        TEST_ASSERT_NOT_NULL_MESSAGE(board_tile(id), id);
    }
    TEST_ASSERT_NULL(board_tile("m24"));
    snprintf(id, sizeof(id), "m%d", LONG_NAME_AT);
    lv_obj_t *name = board_name(id);
    lv_obj_update_layout(name);
    int32_t line = lv_font_get_line_height(&ds_font_16);
    TEST_ASSERT_GREATER_THAN_INT32(line, lv_obj_get_height(name));
    TEST_ASSERT_LESS_OR_EQUAL_INT32(2 * line + lv_obj_get_style_text_line_space(name, 0),
                                    lv_obj_get_height(name));
    TEST_ASSERT_NOT_NULL(strstr(lv_label_get_text(name), "..."));
    lv_obj_t *content = lv_obj_get_parent(lv_obj_get_parent(board_tile("m0")));
    TEST_ASSERT_GREATER_THAN_INT32(0, lv_obj_get_scroll_bottom(content));
}

static void test_board_scroll_kept_on_rebuild(void)
{
    start_active();
    show(E7_SCR_MACROS);
    apply_board_macros(24, -1, -1, "");
    open_board();
    lv_obj_t *content = lv_obj_get_parent(lv_obj_get_parent(board_tile("m0")));
    lv_obj_scroll_to_y(content, 60, LV_ANIM_OFF);
    TEST_ASSERT_EQUAL(60, lv_obj_get_scroll_y(content));
    lv_obj_t *t = board_tile("m3");
    apply_board_macros(24, 3, -1, "");
    TEST_ASSERT_EQUAL_PTR(t, board_tile("m3"));
    TEST_ASSERT_TRUE(lv_obj_has_state(t, LV_STATE_DISABLED));
    TEST_ASSERT_EQUAL(60, lv_obj_get_scroll_y(content));
    apply_board_macros(24, 3, -1, "x");
    content = lv_obj_get_parent(lv_obj_get_parent(board_tile("m0")));
    TEST_ASSERT_EQUAL(60, lv_obj_get_scroll_y(content));
    TEST_ASSERT_EQUAL_STRING("Makro 0x", lv_label_get_text(board_name("m0")));
}

/* A layout change while the popup is open and a macro runs: popup closed, action cancelled. */
static void test_layout_change_with_board_and_pending(void)
{
    start_active();
    show(E7_SCR_MACROS);
    tap(fav("standup"));
    open_board();
    tap(board_tile("jira"));
    TEST_ASSERT_EQUAL(2, s_fake.n);
    open_board();
    TEST_ASSERT_TRUE(ds_modal_is_open());
    apply_layout_with("macros", 2, 2, "{}", "macros");
    TEST_ASSERT_FALSE(ds_modal_is_open());
    TEST_ASSERT_EQUAL(2, s_fake.cancels);
    step();
    /* Late results go nowhere (no window, no toast). */
    ds_action_result_t res = load_result("action_result_standup.json");
    deliver(0, &res);
    ds_action_result_t err = result_error("busy", "Makro jira już działa");
    deliver(1, &err);
    step();
    TEST_ASSERT_FALSE(ds_modal_is_open());
    TEST_ASSERT_EQUAL(0, count_labels(lv_screen_active(), "Makro jira już działa", true));
    /* The new widget works with its own popup. */
    apply_sample("topic_macros_ok.json");
    step();
    tap(ds_w_macros_all_button(widget_box()));
    step();
    TEST_ASSERT_TRUE(ds_modal_is_open());
    TEST_ASSERT_NOT_NULL(ds_w_macros_board_tile(widget_box(), "jira"));
    /* And removing every screen with it open. */
    apply_empty_layout();
    TEST_ASSERT_FALSE(ds_modal_is_open());
    step();
}

/* --- Every size draws within its box ------------------------------------------------- */

static void test_within_box_at_every_size(void)
{
    start_active();
    for (int w = 2; w <= 6; w++) {
        for (int h = 2; h <= 4; h++) {
            apply_layout_with("macros", w, h, "{}", "macros");
            apply_sample("topic_macros_ok.json");
            char what[32];
            snprintf(what, sizeof(what), "macros %d×%d", w, h);
            assert_within_box(widget_box(), what);
            apply_status("macros", "disabled");
            snprintf(what, sizeof(what), "macros disabled %d×%d", w, h);
            assert_within_box(widget_box(), what);
        }
    }
}

/* --- Snapshots ------------------------------------------------------------------------- */

static void test_snapshots(void)
{
    start_active();
    snap(macros_box(), "w_macros");
    apply_layout_with("macros", 2, 2, "{}", "macros");
    apply_sample("topic_macros_ok.json");
    snap(widget_box(), "w_macros_min");
    apply_layout_with("macros", 3, 2, "{}", "macros");
    apply_sample("topic_macros_ok.json");
    snap(widget_box(), "w_macros_3x2");
    apply_layout_with("macros", 2, 4, "{}", "macros");
    apply_sample("topic_macros_ok.json");
    snap(widget_box(), "w_macros_2x4");
}

static void test_snapshot_board(void)
{
    start_active();
    show(E7_SCR_MACROS);
    snap(lv_screen_active(), "w_screen_macros");
    open_board();
    snap(lv_screen_active(), "w_macros_board");
}

static void test_snapshot_board_full(void)
{
    start_active();
    show(E7_SCR_MACROS);
    apply_board_macros(24, 4, LONG_NAME_AT, "");
    open_board();
    snap(lv_screen_active(), "w_macros_board_full");
}

int main(void)
{
    UNITY_BEGIN();
    RUN_TEST(test_types);
    RUN_TEST(test_texts_and_running);
    RUN_TEST(test_favorites_from_sample_and_edge_cases);
    RUN_TEST(test_fewer_favorites_at_smaller_sizes);
    RUN_TEST(test_empty_topic);
    RUN_TEST(test_unavailable);
    RUN_TEST(test_icons_from_topic);
    RUN_TEST(test_state_updated_in_place);
    RUN_TEST(test_cleared_on_lock_and_disconnect);
    RUN_TEST(test_busy_until_result);
    RUN_TEST(test_standup_text_window);
    RUN_TEST(test_text_window_title_falls_back_to_id);
    RUN_TEST(test_failed_step_and_error_toasts);
    RUN_TEST(test_two_instances_keep_their_own_pending);
    RUN_TEST(test_board_opens_and_runs);
    RUN_TEST(test_board_follows_topic);
    RUN_TEST(test_board_closed_on_lock_and_disconnect);
    RUN_TEST(test_board_result_after_close);
    RUN_TEST(test_board_limits);
    RUN_TEST(test_board_scroll_kept_on_rebuild);
    RUN_TEST(test_layout_change_with_board_and_pending);
    RUN_TEST(test_within_box_at_every_size);
    RUN_TEST(test_snapshots);
    RUN_TEST(test_snapshot_board);
    RUN_TEST(test_snapshot_board_full);
    return UNITY_END();
}
