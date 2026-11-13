/* Screen shell: bar, carousel, notifications, windows, lock and shell_* snapshots. */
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
#include "ds_test_display.h"
#include "model/ds_model.h"
#include "model/ds_proto.h"
#include "ui/ds_bar.h"
#include "ui/ds_carousel.h"
#include "ui/ds_locked.h"
#include "ui/ds_modal.h"
#include "ui/ds_theme.h"
#include "ui/ds_toast.h"
#include "ui/ds_ui.h"
#include "ui/scr_agents.h"
#include "ds_test_model.h"
#include "unity.h"

#define EPOCH_0941 1791272460 /* 2026-10-06 09:41 in Warsaw */

/* The model is about 270 KB: static only. */
static ds_model_t s_model;

/* --- Dependency fakes ------------------------------------------------------ */

static struct {
    int calls;
    char name[64];
    ds_ui_action_cb_t cb;
    void *user;
    uint32_t next_id;
    int cancels;
} s_fake;

static uint32_t fake_action(const char *name, const char *params_json, ds_ui_action_cb_t cb,
                            void *user)
{
    (void)params_json;
    s_fake.calls++;
    strncpy(s_fake.name, name, sizeof(s_fake.name) - 1);
    s_fake.cb = cb;
    s_fake.user = user;
    return ++s_fake.next_id;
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

/* Music screen fake: update call counter and model content in a label. */
static int s_music_updates;
static lv_obj_t *s_music_label;

static void music_create(lv_obj_t *tile)
{
    s_music_label = lv_label_create(tile);
    lv_label_set_text(s_music_label, "");
}

static void music_update(const ds_model_t *m, ds_slot_mask_t changed)
{
    (void)changed;
    s_music_updates++;
    lv_label_set_text(s_music_label, DS_TM_MEDIA(m)->title);
}

static const char *const k_music_topics[] = {"media", "session", NULL};
static const ds_screen_ops_t s_music_ops = {music_create, music_update, k_music_topics};

/* Communication screen fake with mail and chat content (privacy test). */
static lv_obj_t *s_comm_labels[3];

static void comm_create(lv_obj_t *tile)
{
    lv_obj_set_flex_flow(tile, LV_FLEX_FLOW_COLUMN);
    for (size_t i = 0; i < 3; i++) {
        s_comm_labels[i] = lv_label_create(tile);
        lv_label_set_text(s_comm_labels[i], "");
    }
}

static void comm_update(const ds_model_t *m, ds_slot_mask_t changed)
{
    (void)changed;
    bool has_mail = DS_TM_MAIL(m)->n_messages > 0;
    lv_label_set_text(s_comm_labels[0], has_mail ? DS_TM_MAIL(m)->messages[0].from : "");
    lv_label_set_text(s_comm_labels[1], has_mail ? DS_TM_MAIL(m)->messages[0].subject : "");
    lv_label_set_text(s_comm_labels[2], DS_TM_CHAT(m)->n_spaces > 0 ? DS_TM_CHAT(m)->spaces[0].name : "");
}

static const char *const k_comm_topics[] = {"mail", "chat", NULL};
static const ds_screen_ops_t s_comm_ops = {comm_create, comm_update, k_comm_topics};

/* --- Helpers ----------------------------------------------------------------- */

static void at_ms(uint32_t ms)
{
    ds_platform_host_set_ms(ms);
    ds_test_render();
}

/* A message for the test model and the shell, as in ds_app. */
static void apply_json(const char *json)
{
    ds_slot_mask_t changed = 0;
    ds_event_t ev;
    ds_action_result_t res;
    ds_msg_kind_t kind = ds_proto_apply(&s_model, json, strlen(json), &changed, &ev, &res);
    if (kind == DS_MSG_ACTION_RESULT) {
        free(res.result_json);
    }
    /* Order as in ds_app: model first, then the event. */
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

static ds_event_t load_event(const char *name)
{
    char *json = ds_samples_load(name);
    TEST_ASSERT_NOT_NULL_MESSAGE(json, name);
    /* On the test model: outside active the parser strips titles and projects from the event. */
    ds_event_t ev;
    TEST_ASSERT_EQUAL(DS_MSG_EVENT, ds_proto_apply(&s_model, json, strlen(json), NULL, &ev, NULL));
    free(json);
    return ev;
}

static void start_active(void)
{
    ds_ui_connection(true);
    apply_sample("hello.json");
    apply_sample("snapshot_active.json");
    ds_test_render();
}

/* Center of an object on the screen. */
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

/* Visible: the object and all ancestors without the hidden flag. */
/* Visible: the object and ancestors without the hidden flag and with opacity > 0 (also the label's text). */
static bool tree_visible(lv_obj_t *obj)
{
    if (lv_obj_get_style_text_opa(obj, LV_PART_MAIN) == LV_OPA_TRANSP) {
        return false;
    }
    for (lv_obj_t *o = obj; o != NULL; o = lv_obj_get_parent(o)) {
        if (lv_obj_is_hidden(o) || lv_obj_get_style_opa(o, LV_PART_MAIN) == LV_OPA_TRANSP) {
            return false;
        }
    }
    return true;
}

/* Number of visible labels under root whose text contains needle (exact: equal). */
static int count_visible_labels(lv_obj_t *root, const char *needle, bool exact)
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
        n += count_visible_labels(lv_obj_get_child(root, (int32_t)i), needle, exact);
    }
    return n;
}

void setUp(void)
{
    memset(&s_fake, 0, sizeof(s_fake));
    s_music_updates = 0;
    ds_platform_host_set_ms(0);
    ds_platform_host_set_epoch(EPOCH_0941);
    ds_model_deinit(&s_model);
    ds_tm_model_init_all(&s_model);
    lv_display_t *disp = ds_test_display_create();
    TEST_ASSERT_NOT_NULL(disp);
    ds_theme_init(disp);
    ds_ui_register_screen(DS_SCR_MUSIC, NULL);
    ds_ui_register_screen(DS_SCR_COMM, NULL);
    ds_ui_register_screen(DS_SCR_AGENTS, NULL);
    ds_ui_init(disp, &s_deps);
    s_indev = lv_indev_create();
    lv_indev_set_type(s_indev, LV_INDEV_TYPE_POINTER);
    lv_indev_set_read_cb(s_indev, touch_read);
    s_touch_state = LV_INDEV_STATE_RELEASED;
}

void tearDown(void)
{
    /*
     * lv_snapshot draws without refreshing the screen, and the LVGL rounding mask
     * cache is cleared only at the end of a refresh (lv_deinit does not
     * free it): one full refresh before lv_deinit.
     */
    lv_obj_invalidate(lv_screen_active());
    lv_refr_now(NULL);
    lv_deinit();
}

/* --- Snapshots --------------------------------------------------------------- */

static void test_snapshot_start_tile(void)
{
    start_active();
    at_ms(1000);
    TEST_ASSERT_TRUE(ds_test_snapshot_check(lv_screen_active(), "shell_start_tile"));
}

static void test_snapshot_locked(void)
{
    start_active();
    apply_sample("snapshot_locked.json");
    at_ms(1000);
    TEST_ASSERT_EQUAL(DS_LOCKED_SESSION, ds_locked_mode());
    TEST_ASSERT_TRUE(ds_test_snapshot_check(lv_screen_active(), "shell_locked"));
}

static void test_snapshot_disconnected(void)
{
    start_active();
    ds_model_clear_content(&s_model);
    ds_ui_connection(false);
    at_ms(1000);
    TEST_ASSERT_EQUAL(DS_LOCKED_DISCONNECTED, ds_locked_mode());
    TEST_ASSERT_TRUE(ds_test_snapshot_check(lv_screen_active(), "shell_disconnected"));
}

/* Task 12: without a token in the address, the no-connection layer with a different text. */
#define NO_TOKEN_TEXT "Brak tokenu: otwórz przez zerknij ui"
#define OFFLINE_TEXT "Brak połączenia z daemonem"

static void test_offline_text_no_token(void)
{
    ds_ui_set_offline_text(NO_TOKEN_TEXT);
    ds_ui_connection(false);
    at_ms(1000);
    lv_obj_t *scr = lv_screen_active();
    TEST_ASSERT_EQUAL(DS_LOCKED_DISCONNECTED, ds_locked_mode());
    TEST_ASSERT_EQUAL(1, count_visible_labels(scr, NO_TOKEN_TEXT, true));
    TEST_ASSERT_EQUAL(0, count_visible_labels(scr, OFFLINE_TEXT, true));
    TEST_ASSERT_TRUE(ds_test_snapshot_check(scr, "shell_no_token"));

    /* NULL restores the default text. */
    ds_ui_set_offline_text(NULL);
    TEST_ASSERT_EQUAL(1, count_visible_labels(scr, OFFLINE_TEXT, true));
    TEST_ASSERT_EQUAL(0, count_visible_labels(scr, NO_TOKEN_TEXT, true));

    /* A new shell starts from the default text. */
    ds_ui_set_offline_text(NO_TOKEN_TEXT);
    ds_ui_init(lv_display_get_default(), &s_deps);
    at_ms(1100);
    TEST_ASSERT_EQUAL(1, count_visible_labels(lv_screen_active(), OFFLINE_TEXT, true));
}

static void test_snapshot_toast_new_item(void)
{
    start_active();
    at_ms(1000);
    apply_sample("event_new_item.json");
    /* Sliding out takes 200 ms: snapshot after the animation ends. */
    at_ms(1000 + DS_TOAST_SLIDE_MS + 50);
    TEST_ASSERT_NOT_NULL(ds_toast_current());
    TEST_ASSERT_TRUE(ds_test_snapshot_check(lv_screen_active(), "shell_toast_new_item"));
}

static void test_snapshot_toast_discord(void)
{
    start_active();
    at_ms(1000);
    apply_sample("event_new_item_discord.json");
    at_ms(1000 + DS_TOAST_SLIDE_MS + 50);
    TEST_ASSERT_NOT_NULL(ds_toast_current());
    TEST_ASSERT_TRUE(ds_test_snapshot_check(lv_screen_active(), "shell_toast_discord"));
}

static void test_snapshot_toast_error(void)
{
    start_active();
    at_ms(1000);
    ds_ui_error("Jira: HTTP 503");
    at_ms(1000 + DS_TOAST_SLIDE_MS + 50);
    TEST_ASSERT_TRUE(ds_test_snapshot_check(lv_screen_active(), "shell_toast_error"));
}

static void undo_cb(void *user)
{
    (*(int *)user)++;
}

static void test_snapshot_toast_undo_and_undo_tap(void)
{
    static int undos;
    undos = 0;
    start_active();
    at_ms(1000);
    ds_toast_undo("Zadanie odhaczone", undo_cb, &undos);
    at_ms(1000 + DS_TOAST_SLIDE_MS + 50);
    TEST_ASSERT_TRUE(ds_test_snapshot_check(lv_screen_active(), "shell_toast_undo"));
    TEST_ASSERT_EQUAL(1, count_visible_labels(lv_screen_active(), "Cofnij", true));

    /* Tap on "Cofnij": on_undo once, the tile disappears. */
    lv_obj_t *toast = ds_toast_current();
    TEST_ASSERT_NOT_NULL(toast);
    lv_obj_t *btn = NULL;
    for (uint32_t i = 0; i < lv_obj_get_child_count(toast); i++) {
        lv_obj_t *c = lv_obj_get_child(toast, (int32_t)i);
        if (lv_obj_check_type(c, &lv_button_class)) {
            btn = c;
        }
    }
    TEST_ASSERT_NOT_NULL(btn);
    tap(center_of(btn));
    at_ms(1400);
    TEST_ASSERT_EQUAL(1, undos);
    TEST_ASSERT_NULL(ds_toast_current());
}

static void test_snapshot_modal(void)
{
    start_active();
    at_ms(1000);
    lv_obj_t *content = ds_modal_open("Standup");
    TEST_ASSERT_NOT_NULL(content);
    lv_obj_t *text = lv_label_create(content);
    lv_obj_set_width(text, LV_PCT(100));
    lv_label_set_long_mode(text, LV_LABEL_LONG_MODE_WRAP);
    lv_label_set_text(text,
                      "Wczoraj:\n"
                      "• DEMO-412 Błąd zaokrąglenia w podsumowaniu faktury: poprawka i testy\n"
                      "• Przegląd PR demo#57 (zaokrąglenia w fakturach)\n"
                      "• Spotkanie z zespołem płatności\n\n"
                      "Dziś:\n"
                      "• DEMO-413 Nowy błąd w eksporcie faktur\n"
                      "• Dokończyć migrację raportów do nowego API\n"
                      "• Przegląd architektury o 11:00\n\n"
                      "Blokery:\n"
                      "• Czekam na dostęp do środowiska testowego\n"
                      "• Brak decyzji w sprawie formatu eksportu (CSV czy XLSX)\n"
                      "• Ostatnia linia poza widokiem okna");
    at_ms(1100);
    TEST_ASSERT_TRUE(ds_modal_is_open());
    TEST_ASSERT_TRUE(lv_obj_is_scrollable(content));
    TEST_ASSERT_TRUE(ds_test_snapshot_check(lv_screen_active(), "shell_modal"));
}

/* --- Carousel ---------------------------------------------------------------- */

static void test_carousel_auto_advance_every_15s(void)
{
    start_active();
    TEST_ASSERT_EQUAL(DS_SCR_START, ds_ui_current_screen());
    at_ms(14000);
    TEST_ASSERT_EQUAL(DS_SCR_START, ds_ui_current_screen());
    at_ms(15000);
    TEST_ASSERT_EQUAL(DS_SCR_COMM, ds_ui_current_screen());
    at_ms(30000);
    TEST_ASSERT_EQUAL(DS_SCR_WORK, ds_ui_current_screen());
}

static void test_carousel_system_between_agents_and_music(void)
{
    start_active();
    ds_ui_show_screen(DS_SCR_AGENTS, false);
    at_ms(15000);
    TEST_ASSERT_EQUAL(DS_SCR_SYSTEM, ds_ui_current_screen());
    at_ms(30000);
    TEST_ASSERT_EQUAL(DS_SCR_MUSIC, ds_ui_current_screen());
}

static void test_carousel_wraps_to_start(void)
{
    start_active();
    ds_ui_show_screen(DS_SCR_MACROS, false);
    at_ms(15000);
    TEST_ASSERT_EQUAL(DS_SCR_START, ds_ui_current_screen());
}

static void test_touch_pauses_carousel_for_60s(void)
{
    start_active();
    at_ms(15000);
    TEST_ASSERT_EQUAL(DS_SCR_COMM, ds_ui_current_screen());
    ds_platform_host_set_ms(20000);
    tap((lv_point_t){400, 300});
    at_ms(20050);
    at_ms(30000);
    TEST_ASSERT_EQUAL(DS_SCR_COMM, ds_ui_current_screen());
    at_ms(79900);
    TEST_ASSERT_EQUAL(DS_SCR_COMM, ds_ui_current_screen());
    at_ms(80000);
    TEST_ASSERT_EQUAL(DS_SCR_WORK, ds_ui_current_screen());
}

static void test_carousel_swipe_always_enabled(void)
{
    start_active();
    lv_obj_t *tv = ds_carousel_view();
    TEST_ASSERT_TRUE(lv_obj_is_scrollable(tv));
    TEST_ASSERT_TRUE(lv_obj_get_scroll_dir(tv) & LV_DIR_HOR);
    ds_platform_host_set_ms(20000);
    tap((lv_point_t){400, 300});
    at_ms(20050);
    TEST_ASSERT_TRUE(lv_obj_is_scrollable(tv));
    TEST_ASSERT_TRUE(lv_obj_get_scroll_dir(tv) & LV_DIR_HOR);
}

/* --- Screen bar (at the bottom) --------------------------------------------- */

static void test_nav_tabs_span_full_width_with_screen_icons(void)
{
    start_active();
    lv_area_t first;
    lv_area_t last;
    lv_obj_get_coords(ds_carousel_tab(DS_SCR_START), &first);
    lv_obj_get_coords(ds_carousel_tab(DS_SCR_MACROS), &last);
    TEST_ASSERT_EQUAL_INT32(0, first.x1);
    TEST_ASSERT_EQUAL_INT32(DS_UI_SCREEN_W - 1, last.x2);
    int32_t prev_x2 = -1;
    for (int i = 0; i < DS_SCR__COUNT; i++) {
        lv_obj_t *tab = ds_carousel_tab((ds_screen_t)i);
        TEST_ASSERT_NOT_NULL(tab);
        lv_area_t a;
        lv_obj_get_coords(tab, &a);
        /* Strip tiles next to each other, of equal width (±1 px from rounding). */
        TEST_ASSERT_EQUAL_INT32(prev_x2 + 1, a.x1);
        TEST_ASSERT_INT32_WITHIN(1, DS_UI_SCREEN_W / DS_SCR__COUNT, lv_area_get_width(&a));
        TEST_ASSERT_EQUAL_INT32(DS_UI_SCREEN_H - DS_UI_NAV_H, a.y1);
        TEST_ASSERT_EQUAL_INT32(DS_UI_SCREEN_H - 1, a.y2);
        TEST_ASSERT_EQUAL(1, count_visible_labels(tab, ds_ui_screen_icon((ds_screen_t)i), true));
        prev_x2 = a.x2;
    }
    TEST_ASSERT_NULL(ds_carousel_tab(DS_SCR__COUNT));
}

static void test_nav_marks_only_current_screen(void)
{
    start_active();
    for (int i = 0; i < DS_SCR__COUNT; i++) {
        TEST_ASSERT_EQUAL(i == DS_SCR_START,
                          lv_obj_has_state(ds_carousel_tab((ds_screen_t)i), LV_STATE_CHECKED));
    }
    at_ms(15000);
    TEST_ASSERT_EQUAL(DS_SCR_COMM, ds_ui_current_screen());
    TEST_ASSERT_FALSE(lv_obj_has_state(ds_carousel_tab(DS_SCR_START), LV_STATE_CHECKED));
    TEST_ASSERT_TRUE(lv_obj_has_state(ds_carousel_tab(DS_SCR_COMM), LV_STATE_CHECKED));
}

static void test_tap_nav_tab_scrolls_to_screen(void)
{
    start_active();
    uint32_t t = 100;
    at_ms(t);
    /* From last to first, so every tap changes the screen. */
    for (int i = DS_SCR__COUNT - 1; i >= 0; i--) {
        tap(center_of(ds_carousel_tab((ds_screen_t)i)));
        t += 1000;
        at_ms(t);
        TEST_ASSERT_EQUAL(i, ds_ui_current_screen());
        TEST_ASSERT_TRUE(lv_obj_has_state(ds_carousel_tab((ds_screen_t)i), LV_STATE_CHECKED));
    }
    /* Scroll with animation: right after the tap the tile is still on its way, then in place. */
    lv_obj_t *tv = ds_carousel_view();
    tap(center_of(ds_carousel_tab(DS_SCR_MUSIC)));
    t += 50;
    at_ms(t);
    TEST_ASSERT_TRUE(lv_obj_get_scroll_x(tv) < DS_SCR_MUSIC * DS_UI_SCREEN_W);
    t += 1000;
    at_ms(t);
    TEST_ASSERT_EQUAL_INT32(DS_SCR_MUSIC * DS_UI_SCREEN_W, lv_obj_get_scroll_x(tv));
    TEST_ASSERT_EQUAL(DS_SCR_MUSIC, ds_ui_current_screen());
}

static void test_tap_nav_tab_pauses_carousel(void)
{
    start_active();
    ds_platform_host_set_ms(20000);
    tap(center_of(ds_carousel_tab(DS_SCR_AGENTS)));
    at_ms(20050);
    at_ms(21000);
    TEST_ASSERT_EQUAL(DS_SCR_AGENTS, ds_ui_current_screen());
    at_ms(79900);
    TEST_ASSERT_EQUAL(DS_SCR_AGENTS, ds_ui_current_screen());
}

static void test_placeholder_tiles_show_screen_names(void)
{
    start_active();
    TEST_ASSERT_EQUAL(1, count_visible_labels(ds_carousel_tile(DS_SCR_START), "Start", true));
    TEST_ASSERT_EQUAL_STRING("Makra", ds_ui_screen_name(DS_SCR_MACROS));
    TEST_ASSERT_EQUAL(1, count_visible_labels(ds_carousel_tile(DS_SCR_MACROS), "Makra", true));
    TEST_ASSERT_EQUAL_STRING("Komputer", ds_ui_screen_name(DS_SCR_SYSTEM));
    TEST_ASSERT_EQUAL_STRING("Agenci", ds_ui_screen_name(DS_SCR_AGENTS));
    TEST_ASSERT_EQUAL(1, count_visible_labels(ds_carousel_tile(DS_SCR_AGENTS), "Agenci", true));
    TEST_ASSERT_EQUAL(1, count_visible_labels(ds_carousel_tile(DS_SCR_SYSTEM), "Komputer", true));
}

/* Icon label of a bar tab and its text color. */
static lv_obj_t *tab_icon(ds_screen_t s)
{
    lv_obj_t *tab = ds_carousel_tab(s);
    TEST_ASSERT_NOT_NULL(tab);
    lv_obj_t *pill = lv_obj_get_child(tab, 0);
    TEST_ASSERT_NOT_NULL(pill);
    lv_obj_t *icon = lv_obj_get_child(pill, 0);
    TEST_ASSERT_TRUE(lv_obj_check_type(icon, &lv_label_class));
    return icon;
}

static uint32_t text_color(lv_obj_t *obj)
{
    return lv_color_to_u32(lv_obj_get_style_text_color(obj, LV_PART_MAIN)) & 0xffffff;
}

static void assert_agents_look(const char *icon, uint32_t color)
{
    TEST_ASSERT_EQUAL_STRING(icon, ds_ui_screen_icon(DS_SCR_AGENTS));
    TEST_ASSERT_EQUAL_HEX32(color, ds_ui_screen_color(DS_SCR_AGENTS));
    TEST_ASSERT_EQUAL_STRING(icon, lv_label_get_text(tab_icon(DS_SCR_AGENTS)));
    lv_obj_t *pill = lv_obj_get_parent(tab_icon(DS_SCR_AGENTS));
    TEST_ASSERT_EQUAL_HEX32(color, lv_color_to_u32(lv_obj_get_style_bg_color(pill, LV_PART_MAIN)) &
                                       0xffffff);
}

static void apply_disabled(const char *topic)
{
    char json[256];
    snprintf(json, sizeof(json),
             "{\"v\":1,\"type\":\"topic\",\"name\":\"%s\",\"state\":{\"status\":"
             "\"disabled\",\"updated_at\":null,\"error\":null,\"data\":null}}",
             topic);
    apply_json(json);
}

static void test_bar_look_follows_layout(void)
{
    /* Defaults from the screen table. */
    assert_agents_look(DS_ICON_CLAUDE_LOGO, DS_C_CLAUDE);
    ds_ui_register_screen(DS_SCR_AGENTS, ds_scr_agents_ops());
    assert_agents_look(DS_ICON_CLAUDE_LOGO, DS_C_CLAUDE);
    start_active();
    /* Grid: smart_toy in Claude's color. */
    TEST_ASSERT_EQUAL(DS_AGENTS_GRID, ds_scr_agents_layout());
    assert_agents_look(DS_ICON_CLAUDE, DS_C_CLAUDE);
    ds_ui_show_screen(DS_SCR_AGENTS, false);
    at_ms(100);
    TEST_ASSERT_EQUAL_HEX32(DS_C_CLAUDE, text_color(tab_icon(DS_SCR_AGENTS)));
    /* Codex off: Claude's logo. */
    apply_disabled("codex_usage");
    TEST_ASSERT_EQUAL(DS_AGENTS_CLAUDE, ds_scr_agents_layout());
    assert_agents_look(DS_ICON_CLAUDE_LOGO, DS_C_CLAUDE);
    TEST_ASSERT_EQUAL_HEX32(DS_C_CLAUDE, text_color(tab_icon(DS_SCR_AGENTS)));
    /* Only Codex: the OpenAI mark, always in DS_C_CODEX (never muted or tinted). */
    apply_sample("topic_codex_usage_ok.json");
    apply_disabled("claude_sessions");
    TEST_ASSERT_EQUAL(DS_AGENTS_CODEX, ds_scr_agents_layout());
    assert_agents_look(DS_ICON_OPENAI, DS_C_CODEX);
    TEST_ASSERT_EQUAL_HEX32(DS_C_CODEX, text_color(tab_icon(DS_SCR_AGENTS)));
    ds_ui_show_screen(DS_SCR_START, false);
    at_ms(200);
    TEST_ASSERT_FALSE(lv_obj_has_state(ds_carousel_tab(DS_SCR_AGENTS), LV_STATE_CHECKED));
    TEST_ASSERT_EQUAL_HEX32(DS_C_CODEX, text_color(tab_icon(DS_SCR_AGENTS)));
    TEST_ASSERT_EQUAL_HEX32(DS_C_MUTED, text_color(tab_icon(DS_SCR_COMM)));
    /* Lock keeps the layout and its look. */
    apply_sample("snapshot_locked.json");
    assert_agents_look(DS_ICON_OPENAI, DS_C_CODEX);

    /* Any screen's look can be set; ds_ui_init restores the defaults. */
    ds_ui_set_screen_look(DS_SCR_START, DS_ICON_BOLT, DS_C_MACROS);
    TEST_ASSERT_EQUAL_STRING(DS_ICON_BOLT, ds_ui_screen_icon(DS_SCR_START));
    TEST_ASSERT_EQUAL_HEX32(DS_C_MACROS, ds_ui_screen_color(DS_SCR_START));
    TEST_ASSERT_EQUAL_STRING(DS_ICON_BOLT, lv_label_get_text(tab_icon(DS_SCR_START)));
    TEST_ASSERT_EQUAL_HEX32(DS_C_MACROS, text_color(tab_icon(DS_SCR_START)));
    ds_ui_set_screen_look(DS_SCR__COUNT, DS_ICON_BOLT, DS_C_MACROS);
    ds_ui_init(lv_display_get_default(), &s_deps);
    TEST_ASSERT_EQUAL_STRING(DS_ICON_SCHEDULE, ds_ui_screen_icon(DS_SCR_START));
    TEST_ASSERT_EQUAL_HEX32(DS_C_ACCENT, ds_ui_screen_color(DS_SCR_START));
    TEST_ASSERT_EQUAL_STRING(DS_ICON_SCHEDULE, lv_label_get_text(tab_icon(DS_SCR_START)));
    assert_agents_look(DS_ICON_CLAUDE_LOGO, DS_C_CLAUDE);
    /* A re-registered tile starts from the default look too. */
    ds_ui_connection(true);
    apply_sample("hello.json");
    apply_sample("snapshot_active.json");
    assert_agents_look(DS_ICON_CLAUDE, DS_C_CLAUDE);
    ds_ui_register_screen(DS_SCR_AGENTS, NULL);
    assert_agents_look(DS_ICON_CLAUDE_LOGO, DS_C_CLAUDE);
}

/* --- Bar ----------------------------------------------------------------- */

static void test_bar_counts_from_model(void)
{
    start_active();
    TEST_ASSERT_EQUAL_STRING("27", lv_label_get_text(ds_bar_counter_badge(DS_BAR_MAIL)));
    /* Chat and Discord together: 6 + 5. */
    TEST_ASSERT_EQUAL_STRING("11", lv_label_get_text(ds_bar_counter_badge(DS_BAR_CHAT)));
    TEST_ASSERT_EQUAL_STRING("3", lv_label_get_text(ds_bar_counter_badge(DS_BAR_MESSENGERS)));
    TEST_ASSERT_FALSE(lv_obj_is_hidden(ds_bar_counter_badge(DS_BAR_MAIL)));
    TEST_ASSERT_EQUAL(1, count_visible_labels(lv_screen_active(), "09:41", false));
}

static lv_opa_t chat_icon_opa(void)
{
    return lv_obj_get_style_opa(lv_obj_get_child(ds_bar_counter(DS_BAR_CHAT), 0), LV_PART_MAIN);
}

#define DISCORD_UNREAD_7                                                                         \
    "{\"v\":1,\"type\":\"topic\",\"name\":\"discord\",\"state\":{\"status\":\"ok\","                \
    "\"data\":{\"running\":true,\"unread\":7,\"conversations\":[]}}}"
#define DISCORD_ERROR                                                                            \
    "{\"v\":1,\"type\":\"topic\",\"name\":\"discord\",\"state\":{\"status\":\"error\","             \
    "\"error\":{\"code\":\"failed\",\"message\":\"Discord: b\xc5\x82\xc4\x85" "d\"}}}"

static void test_bar_chat_counter_with_chat_error_shows_discord(void)
{
    start_active();
    apply_sample("topic_chat_error.json");
    TEST_ASSERT_EQUAL_STRING("5", lv_label_get_text(ds_bar_counter_badge(DS_BAR_CHAT)));
    TEST_ASSERT_FALSE(lv_obj_is_hidden(ds_bar_counter_badge(DS_BAR_CHAT)));
    TEST_ASSERT_EQUAL_UINT8(LV_OPA_COVER, chat_icon_opa());
}

static void test_bar_chat_counter_follows_discord_alone(void)
{
    start_active();
    /* Changing the discord topic alone refreshes the Chat counter. */
    apply_json(DISCORD_UNREAD_7);
    TEST_ASSERT_EQUAL_STRING("13", lv_label_get_text(ds_bar_counter_badge(DS_BAR_CHAT)));
    /* Other counters unchanged. */
    TEST_ASSERT_EQUAL_STRING("27", lv_label_get_text(ds_bar_counter_badge(DS_BAR_MAIL)));
    TEST_ASSERT_EQUAL_STRING("3", lv_label_get_text(ds_bar_counter_badge(DS_BAR_MESSENGERS)));
}

static void test_bar_chat_counter_dimmed_when_both_fail(void)
{
    start_active();
    apply_sample("topic_chat_error.json");
    apply_json(DISCORD_ERROR);
    TEST_ASSERT_EQUAL_INT(DS_ST_ERROR, ds_tm_meta(&s_model, "discord")->status);
    TEST_ASSERT_TRUE(lv_obj_is_hidden(ds_bar_counter_badge(DS_BAR_CHAT)));
    TEST_ASSERT_EQUAL_STRING("", lv_label_get_text(ds_bar_counter_badge(DS_BAR_CHAT)));
    TEST_ASSERT_EQUAL_UINT8(LV_OPA_40, chat_icon_opa());
}

#define DISCORD_NOT_RUNNING                                                                      \
    "{\"v\":1,\"type\":\"topic\",\"name\":\"discord\",\"state\":{\"status\":\"ok\","                \
    "\"data\":{\"running\":false,\"unread\":4,\"conversations\":[]}}}"

/* Chat error and closed Discord: dimmed icon as before the stage (decision 2026-10-07). */
static void test_bar_chat_counter_dimmed_with_chat_error_and_discord_closed(void)
{
    start_active();
    apply_sample("topic_chat_error.json");
    apply_json(DISCORD_NOT_RUNNING);
    TEST_ASSERT_EQUAL_INT(DS_ST_OK, ds_tm_meta(&s_model, "discord")->status);
    TEST_ASSERT_TRUE(lv_obj_is_hidden(ds_bar_counter_badge(DS_BAR_CHAT)));
    TEST_ASSERT_EQUAL_UINT8(LV_OPA_40, chat_icon_opa());
    /* Discord works again: full icon, number from Discord. */
    apply_json(DISCORD_UNREAD_7);
    TEST_ASSERT_EQUAL_STRING("7", lv_label_get_text(ds_bar_counter_badge(DS_BAR_CHAT)));
    TEST_ASSERT_EQUAL_UINT8(LV_OPA_COVER, chat_icon_opa());
}

static void test_tap_mail_counter_scrolls_to_comm(void)
{
    start_active();
    at_ms(100);
    tap(center_of(ds_bar_counter(DS_BAR_MAIL)));
    at_ms(200);
    TEST_ASSERT_EQUAL(DS_SCR_COMM, ds_ui_current_screen());
    tap(center_of(ds_bar_counter(DS_BAR_PRS)));
    at_ms(300);
    TEST_ASSERT_EQUAL(DS_SCR_WORK, ds_ui_current_screen());
}

static void test_tap_macros_icon_scrolls_to_macros(void)
{
    start_active();
    lv_obj_t *macros = ds_bar_macros_button();
    TEST_ASSERT_NOT_NULL(macros);
    /* The macros icon alone: no counter and no badge. */
    TEST_ASSERT_EQUAL(1, lv_obj_get_child_count(macros));
    TEST_ASSERT_EQUAL(1, count_visible_labels(macros, DS_ICON_BOLT, true));
    at_ms(100);
    tap(center_of(macros));
    at_ms(200);
    TEST_ASSERT_EQUAL(DS_SCR_MACROS, ds_ui_current_screen());
}

static void test_tap_mic_calls_toggle_mute_and_is_busy_until_result(void)
{
    start_active();
    at_ms(100);
    lv_obj_t *mic = ds_bar_mic_button();
    tap(center_of(mic));
    at_ms(200);
    TEST_ASSERT_EQUAL(1, s_fake.calls);
    TEST_ASSERT_EQUAL_STRING("mic.toggle_mute", s_fake.name);
    TEST_ASSERT_TRUE(lv_obj_has_state(mic, LV_STATE_DISABLED));

    /* While in progress, another tap does not send a second action. */
    tap(center_of(mic));
    at_ms(300);
    TEST_ASSERT_EQUAL(1, s_fake.calls);

    TEST_ASSERT_NOT_NULL(s_fake.cb);
    ds_action_result_t res = {.ok = true};
    strcpy(res.id, "a1");
    s_fake.cb(s_fake.user, &res);
    TEST_ASSERT_FALSE(lv_obj_has_state(mic, LV_STATE_DISABLED));
}

static void test_mic_error_result_shows_error_toast(void)
{
    start_active();
    at_ms(100);
    tap(center_of(ds_bar_mic_button()));
    at_ms(200);
    TEST_ASSERT_NOT_NULL(s_fake.cb);
    ds_action_result_t res = {.ok = false};
    strcpy(res.error_code, "internal");
    strcpy(res.error_message, "Mikrofon: brak urządzenia");
    s_fake.cb(s_fake.user, &res);
    at_ms(500);
    TEST_ASSERT_NOT_NULL(ds_toast_current());
    TEST_ASSERT_EQUAL(1, count_visible_labels(ds_toast_current(), "Mikrofon: brak urządzenia", true));
}

static uint32_t unavailable_action(const char *name, const char *params_json, ds_ui_action_cb_t cb,
                                   void *user)
{
    (void)name;
    (void)params_json;
    ds_action_result_t res = {.ok = false};
    strcpy(res.error_code, "unavailable");
    strcpy(res.error_message, "Brak połączenia z daemonem");
    cb(user, &res);
    return 0;
}

static void test_mic_not_busy_when_action_fails_immediately(void)
{
    lv_deinit();
    lv_display_t *disp = ds_test_display_create();
    ds_theme_init(disp);
    ds_ui_deps_t deps = {unavailable_action, fake_cancel, fake_fetch_art};
    ds_ui_init(disp, &deps);
    s_indev = lv_indev_create();
    lv_indev_set_type(s_indev, LV_INDEV_TYPE_POINTER);
    lv_indev_set_read_cb(s_indev, touch_read);
    start_active();
    at_ms(100);
    tap(center_of(ds_bar_mic_button()));
    at_ms(200);
    TEST_ASSERT_FALSE(lv_obj_has_state(ds_bar_mic_button(), LV_STATE_DISABLED));
}

static void test_mic_muted_uses_danger_color(void)
{
    start_active();
    DS_TM_MIC(&s_model)->muted = true;
    ds_ui_model_changed(&s_model, DS_TM_BIT(&s_model, DS_T_MIC));
    lv_color_t bg = lv_obj_get_style_bg_color(ds_bar_mic_button(), LV_PART_MAIN);
    TEST_ASSERT_EQUAL_HEX32(DS_C_DANGER, lv_color_to_u32(bg) & 0xffffff);
}

/* --- Screen updates ---------------------------------------------------------- */

static void test_update_only_screens_with_matching_topics(void)
{
    ds_ui_register_screen(DS_SCR_MUSIC, &s_music_ops);
    start_active();
    int after_snapshot = s_music_updates;
    TEST_ASSERT_GREATER_THAN(0, after_snapshot);
    TEST_ASSERT_EQUAL(1, count_visible_labels(ds_carousel_tile(DS_SCR_MUSIC), "Pod wiatr", true));

    apply_sample("topic_mail_ok.json");
    TEST_ASSERT_EQUAL(after_snapshot, s_music_updates);

    apply_sample("topic_media_ok.json");
    TEST_ASSERT_EQUAL(after_snapshot + 1, s_music_updates);
    ds_ui_register_screen(DS_SCR_MUSIC, NULL);
}

static void test_register_after_init_creates_and_updates_screen(void)
{
    start_active();
    ds_ui_register_screen(DS_SCR_MUSIC, &s_music_ops);
    TEST_ASSERT_EQUAL(1, s_music_updates);
    TEST_ASSERT_EQUAL(1, count_visible_labels(ds_carousel_tile(DS_SCR_MUSIC), "Pod wiatr", true));
    TEST_ASSERT_EQUAL(0, count_visible_labels(ds_carousel_tile(DS_SCR_MUSIC), "Muzyka", true));
    ds_ui_register_screen(DS_SCR_MUSIC, NULL);
}

/* --- Lock and privacy ---------------------------------------------------------- */

static const char *const k_private_text[] = {
    "Pod wiatr", "Zofia Żółkiewska", "Faktura do akceptacji", "Nowy błąd w eksporcie faktur",
};

/* The screen and the LVGL layers above it (top, sys). */
static int count_visible_everywhere(const char *needle, bool exact)
{
    return count_visible_labels(lv_screen_active(), needle, exact) +
           count_visible_labels(lv_layer_top(), needle, exact) +
           count_visible_labels(lv_layer_sys(), needle, exact);
}

static void assert_no_private_content_visible(void)
{
    for (size_t i = 0; i < sizeof(k_private_text) / sizeof(k_private_text[0]); i++) {
        TEST_ASSERT_EQUAL_MESSAGE(0, count_visible_everywhere(k_private_text[i], false),
                                  k_private_text[i]);
    }
    /* Counters from the sample: mail 27, Chat 6, messengers 3. */
    TEST_ASSERT_EQUAL(0, count_visible_everywhere("27", true));
    TEST_ASSERT_EQUAL(0, count_visible_everywhere("6", true));
    TEST_ASSERT_EQUAL(0, count_visible_everywhere("3", true));
    TEST_ASSERT_EQUAL(0, count_visible_everywhere("Standup", false));
    TEST_ASSERT_EQUAL(0, count_visible_everywhere("Poczta", false));
    TEST_ASSERT_EQUAL(0, count_visible_everywhere("Jira", false));
    TEST_ASSERT_EQUAL(0, count_visible_everywhere("nowe", false));
}

static void open_everything(void)
{
    ds_ui_register_screen(DS_SCR_MUSIC, &s_music_ops);
    ds_ui_register_screen(DS_SCR_COMM, &s_comm_ops);
    start_active();
    at_ms(100);
    apply_sample("event_new_item.json");
    apply_sample("event_new_item_count.json");
    TEST_ASSERT_NOT_NULL(ds_modal_open("Standup"));
    at_ms(400);
    /* Checking the fakes: content is visible before the lock. */
    lv_obj_t *scr = lv_screen_active();
    TEST_ASSERT_GREATER_THAN(0, count_visible_labels(scr, "Nowy błąd w eksporcie faktur", false));
    TEST_ASSERT_GREATER_THAN(0, count_visible_labels(scr, "27", true));
    ds_ui_show_screen(DS_SCR_COMM, false);
    at_ms(500);
    TEST_ASSERT_GREATER_THAN(0, count_visible_labels(scr, "Zofia Żółkiewska", false));
}

static void test_locked_hides_and_clears_everything(void)
{
    open_everything();
    apply_sample("snapshot_locked.json");
    at_ms(600);
    TEST_ASSERT_FALSE(ds_modal_is_open());
    TEST_ASSERT_NULL(ds_toast_current());
    TEST_ASSERT_EQUAL(0, ds_toast_queue_len());
    assert_no_private_content_visible();
    /* On the lock layer only the clock and date. */
    TEST_ASSERT_EQUAL(1, count_visible_labels(lv_screen_active(), "09:41", true));
    TEST_ASSERT_EQUAL(1, count_visible_labels(lv_screen_active(), "wtorek, 6 października", true));
    ds_ui_register_screen(DS_SCR_MUSIC, NULL);
    ds_ui_register_screen(DS_SCR_COMM, NULL);
}

static void test_session_changed_event_then_topic_locks(void)
{
    open_everything();
    /* The session.changed event alone (before the session topic) already locks. */
    apply_sample("event_session_changed.json");
    at_ms(600);
    TEST_ASSERT_EQUAL(DS_LOCKED_SESSION, ds_locked_mode());
    assert_no_private_content_visible();
    ds_ui_register_screen(DS_SCR_MUSIC, NULL);
    ds_ui_register_screen(DS_SCR_COMM, NULL);
}

static void test_disconnect_hides_and_clears_everything(void)
{
    open_everything();
    ds_model_clear_content(&s_model);
    ds_ui_connection(false);
    at_ms(600);
    TEST_ASSERT_FALSE(ds_modal_is_open());
    TEST_ASSERT_NULL(ds_toast_current());
    TEST_ASSERT_EQUAL(0, ds_toast_queue_len());
    assert_no_private_content_visible();
    TEST_ASSERT_EQUAL(1, count_visible_labels(lv_screen_active(), "Brak połączenia z daemonem", true));
    /* Carousel cleared also under the layer: screens got update. */
    TEST_ASSERT_EQUAL_STRING("", lv_label_get_text(s_music_label));
    TEST_ASSERT_EQUAL_STRING("", lv_label_get_text(s_comm_labels[0]));
    ds_ui_register_screen(DS_SCR_MUSIC, NULL);
    ds_ui_register_screen(DS_SCR_COMM, NULL);
}

static void test_unlock_removes_layer(void)
{
    start_active();
    apply_sample("snapshot_locked.json");
    TEST_ASSERT_EQUAL(DS_LOCKED_SESSION, ds_locked_mode());
    apply_sample("snapshot_active.json");
    TEST_ASSERT_EQUAL(DS_LOCKED_HIDDEN, ds_locked_mode());
    TEST_ASSERT_EQUAL(1, count_visible_labels(lv_screen_active(), "27", true));
}

static void test_starts_disconnected(void)
{
    at_ms(10);
    TEST_ASSERT_EQUAL(DS_LOCKED_DISCONNECTED, ds_locked_mode());
    TEST_ASSERT_EQUAL(1, count_visible_labels(lv_screen_active(), "09:41", true));
}

static void test_events_ignored_when_locked(void)
{
    start_active();
    apply_sample("snapshot_locked.json");
    apply_sample("event_meeting_soon_locked.json");
    ds_ui_error("Jira: HTTP 503");
    ds_toast_undo("Zadanie odhaczone", undo_cb, NULL);
    at_ms(300);
    TEST_ASSERT_NULL(ds_toast_current());
    TEST_ASSERT_EQUAL(0, ds_toast_queue_len());
    TEST_ASSERT_NULL(ds_modal_open("Standup"));
}

static void test_disconnected_clock_follows_platform_time(void)
{
    at_ms(10);
    ds_platform_host_set_epoch(EPOCH_0941 + 120);
    at_ms(2000);
    TEST_ASSERT_EQUAL(1, count_visible_labels(lv_screen_active(), "09:43", true));
}

/* --- Notifications ------------------------------------------------------------- */

static void assert_toast_has(const char *text)
{
    lv_obj_t *t = ds_toast_current();
    TEST_ASSERT_NOT_NULL_MESSAGE(t, text);
    TEST_ASSERT_EQUAL_MESSAGE(1, count_visible_labels(t, text, true), text);
}

/* The toast's icon tile has the color of the source. */
static bool has_bg(lv_obj_t *obj, uint32_t hex)
{
    if (lv_obj_get_style_bg_opa(obj, LV_PART_MAIN) == LV_OPA_COVER &&
        (lv_color_to_u32(lv_obj_get_style_bg_color(obj, LV_PART_MAIN)) & 0xffffff) == hex) {
        return true;
    }
    uint32_t cnt = lv_obj_get_child_count(obj);
    for (uint32_t i = 0; i < cnt; i++) {
        if (has_bg(lv_obj_get_child(obj, (int32_t)i), hex)) {
            return true;
        }
    }
    return false;
}

static void assert_toast_color(uint32_t hex)
{
    lv_obj_t *t = ds_toast_current();
    TEST_ASSERT_NOT_NULL(t);
    TEST_ASSERT_TRUE(has_bg(t, hex));
}

static void show_event(const char *sample, uint32_t at)
{
    ds_toast_clear();
    ds_event_t ev = load_event(sample);
    ds_ui_event(&ev);
    at_ms(at);
}

static void test_toast_texts(void)
{
    start_active();
    show_event("event_new_item_count.json", 100);
    assert_toast_has("Poczta: 7 nowe");
    show_event("event_new_item.json", 200);
    assert_toast_has("Jira");
    assert_toast_has("Nowy błąd w eksporcie faktur");
    show_event("event_meeting_soon.json", 300);
    assert_toast_has("Spotkanie za 5 min");
    assert_toast_has("Przegląd architektury");
    show_event("event_claude_finished.json", 400);
    assert_toast_has("Claude skończył");
    assert_toast_has("demo-api");
    show_event("event_claude_needs_input.json", 500);
    assert_toast_has("Claude czeka na odpowiedź");
    assert_toast_has("demo-ui");
    show_event("event_macro_finished.json", 600);
    assert_toast_has("Makro Startup: gotowe");
    show_event("event_meet_autojoin_failed.json", 700);
    assert_toast_has("Nie udało się dołączyć do spotkania");
    show_event("event_new_item_discord.json", 900);
    assert_toast_has("Discord");
    assert_toast_has("Marta Wi\xc5\x9bniewska");

    /* Aggregate Discord event. */
    ds_toast_clear();
    const char *json = "{\"v\":1,\"type\":\"event\",\"kind\":\"new_item\","
                       "\"data\":{\"topic\":\"discord\",\"count\":3}}";
    ds_event_t ev;
    TEST_ASSERT_EQUAL(DS_MSG_EVENT, ds_proto_apply(&s_model, json, strlen(json), NULL, &ev, NULL));
    ds_ui_event(&ev);
    at_ms(1000);
    assert_toast_has("Discord: 3 nowe");

    show_event("event_session_changed.json", 1100);
    TEST_ASSERT_NULL(ds_toast_current());
}

static void test_codex_toasts(void)
{
    start_active();
    show_event("event_codex_finished.json", 400);
    assert_toast_has("Codex skończył");
    assert_toast_has("demo-api");
    assert_toast_has(DS_ICON_DONE);
    assert_toast_color(DS_C_CODEX);
    show_event("event_codex_needs_input.json", 500);
    assert_toast_has("Codex czeka na odpowiedź");
    assert_toast_has("demo-cli");
    assert_toast_has(DS_ICON_HOURGLASS);
    assert_toast_color(DS_C_CODEX);
    /* Without a project the head is the title. */
    ds_toast_clear();
    ds_event_t ev = load_event("event_codex_finished.json");
    ev.project[0] = '\0';
    ds_ui_event(&ev);
    at_ms(600);
    assert_toast_has("Codex skończył");
    /* Claude's toasts keep Claude's color. */
    show_event("event_claude_finished.json", 700);
    assert_toast_color(DS_C_CLAUDE);
}

static void test_toast_macro_failed_and_unknown_macro_uses_id(void)
{
    start_active();
    ds_event_t ev = load_event("event_macro_finished.json");
    ev.ok = false;
    strcpy(ev.macro_id, "nieznane");
    ds_ui_event(&ev);
    at_ms(100);
    assert_toast_has("Makro nieznane: błąd");
}

static void test_toast_queue_max_10_drops_oldest(void)
{
    start_active();
    at_ms(100);
    ds_event_t ev = load_event("event_new_item_count.json");
    for (int i = 1; i <= 12; i++) {
        ev.count = i;
        ds_ui_event(&ev);
    }
    TEST_ASSERT_EQUAL(10, ds_toast_queue_len());
    at_ms(200);
    /* The first shown immediately; the oldest pending one (2) dropped out of the queue. */
    assert_toast_has("Poczta: 1 nowe");
    at_ms(100 + DS_TOAST_EVENT_MS + 10);
    assert_toast_has("Poczta: 3 nowe");
    TEST_ASSERT_EQUAL(9, ds_toast_queue_len());
}

static void test_toast_disappears_after_5s(void)
{
    start_active();
    at_ms(100);
    apply_sample("event_new_item.json");
    at_ms(100 + DS_TOAST_EVENT_MS - 10);
    TEST_ASSERT_NOT_NULL(ds_toast_current());
    at_ms(100 + DS_TOAST_EVENT_MS + 10);
    at_ms(100 + DS_TOAST_EVENT_MS + 400);
    TEST_ASSERT_NULL(ds_toast_current());
}

static void test_error_toast_preempts_and_event_returns(void)
{
    start_active();
    at_ms(100);
    apply_sample("event_new_item.json");
    at_ms(200);
    ds_ui_error("Jira: HTTP 503");
    at_ms(300);
    assert_toast_has("Jira: HTTP 503");
    TEST_ASSERT_EQUAL(1, ds_toast_queue_len());
    at_ms(200 + DS_TOAST_ERROR_MS + 10);
    at_ms(200 + DS_TOAST_ERROR_MS + 20);
    assert_toast_has("Nowy błąd w eksporcie faktur");
}

/* --- Window -------------------------------------------------------------------- */

static void test_modal_open_close(void)
{
    start_active();
    lv_obj_t *c1 = ds_modal_open("Pierwsze");
    TEST_ASSERT_NOT_NULL(c1);
    lv_obj_t *c2 = ds_modal_open("Drugie");
    TEST_ASSERT_NOT_NULL(c2);
    at_ms(100);
    TEST_ASSERT_EQUAL(0, count_visible_labels(lv_screen_active(), "Pierwsze", true));
    TEST_ASSERT_EQUAL(1, count_visible_labels(lv_screen_active(), "Drugie", true));
    ds_modal_close();
    TEST_ASSERT_FALSE(ds_modal_is_open());
    TEST_ASSERT_EQUAL(0, count_visible_labels(lv_screen_active(), "Drugie", true));
}

static void test_modal_close_button(void)
{
    start_active();
    at_ms(100);
    TEST_ASSERT_NOT_NULL(ds_modal_open("Standup"));
    at_ms(200);
    /* "Zamknij" button: the label inside the button. */
    lv_obj_t *scr = lv_screen_active();
    TEST_ASSERT_EQUAL(1, count_visible_labels(scr, "Zamknij", true));
    lv_obj_t *found = NULL;
    /* Looking for the "Zamknij" label and its button. */
    lv_obj_t *stack[256];
    int top = 0;
    stack[top++] = scr;
    while (top > 0 && found == NULL) {
        lv_obj_t *o = stack[--top];
        if (lv_obj_check_type(o, &lv_label_class) && strcmp(lv_label_get_text(o), "Zamknij") == 0) {
            found = lv_obj_get_parent(o);
        }
        for (uint32_t i = 0; i < lv_obj_get_child_count(o) && top < 256; i++) {
            stack[top++] = lv_obj_get_child(o, (int32_t)i);
        }
    }
    TEST_ASSERT_NOT_NULL(found);
    tap(center_of(found));
    at_ms(300);
    TEST_ASSERT_FALSE(ds_modal_is_open());
}

static void close_modal_cb(lv_event_t *e)
{
    (void)e;
    ds_modal_close();
}

static bool s_btn_deleted;

static void on_btn_deleted(lv_event_t *e)
{
    (void)e;
    s_btn_deleted = true;
}

static void test_modal_close_from_content_button(void)
{
    s_btn_deleted = false;
    start_active();
    at_ms(100);
    lv_obj_t *content = ds_modal_open("Standup");
    TEST_ASSERT_NOT_NULL(content);
    lv_obj_t *btn = lv_button_create(content);
    lv_obj_t *label = lv_label_create(btn);
    lv_label_set_text(label, "Treść okna");
    lv_obj_add_event_cb(btn, close_modal_cb, LV_EVENT_CLICKED, NULL);
    lv_obj_add_event_cb(btn, on_btn_deleted, LV_EVENT_DELETE, NULL);
    at_ms(200);
    tap(center_of(btn));
    TEST_ASSERT_FALSE(ds_modal_is_open());
    at_ms(300);
    /* Content removed from the tree (not just hidden). */
    TEST_ASSERT_TRUE(s_btn_deleted);
    TEST_ASSERT_NOT_NULL(ds_modal_open("Drugie"));
}

/* --- Topic unavailable --------------------------------------------------------- */

static void test_topic_view_and_unavailable_card(void)
{
    start_active();
    TEST_ASSERT_EQUAL(DS_VIEW_DATA, ds_ui_topic_view(&s_model, DS_T_MAIL));
    apply_sample("topic_mail_stale.json");
    TEST_ASSERT_EQUAL(DS_VIEW_STALE, ds_ui_topic_view(&s_model, DS_T_MAIL));
    apply_sample("topic_chat_error.json");
    TEST_ASSERT_EQUAL(DS_VIEW_UNAVAILABLE, ds_ui_topic_view(&s_model, DS_T_CHAT));
    apply_sample("topic_tasks_disabled.json");
    TEST_ASSERT_EQUAL(DS_VIEW_UNAVAILABLE, ds_ui_topic_view(&s_model, DS_T_TASKS));

    lv_obj_t *tile = ds_carousel_tile(DS_SCR_WORK);
    TEST_ASSERT_NULL(ds_ui_unavailable_card(tile, &s_model, DS_T_MAIL, "Poczta"));
    lv_obj_t *chat = ds_ui_unavailable_card(tile, &s_model, DS_T_CHAT, "Chat");
    TEST_ASSERT_NOT_NULL(chat);
    TEST_ASSERT_EQUAL(1, count_visible_labels(chat, "Google: HTTP 401", true));
    lv_obj_t *tasks = ds_ui_unavailable_card(tile, &s_model, DS_T_TASKS, "Zadania");
    TEST_ASSERT_NOT_NULL(tasks);
    TEST_ASSERT_EQUAL(1, count_visible_labels(tasks, "Wyłączone w configu", true));

    ds_model_t *empty = calloc(1, sizeof(*empty));
    TEST_ASSERT_NOT_NULL(empty);
    ds_tm_model_init_all(empty);
    TEST_ASSERT_EQUAL(DS_VIEW_EMPTY, ds_ui_topic_view(empty, DS_T_MAIL));
    ds_model_deinit(empty);
    free(empty);
}

static void test_format_date(void)
{
    ds_clock_t c = {0};
    strcpy(c.date, "2026-10-06");
    strcpy(c.weekday, "wtorek");
    char out[64];
    ds_ui_format_date(out, sizeof(out), &c);
    TEST_ASSERT_EQUAL_STRING("wtorek, 6 października", out);
    strcpy(c.date, "2026-02-28");
    strcpy(c.weekday, "sobota");
    ds_ui_format_date(out, sizeof(out), &c);
    TEST_ASSERT_EQUAL_STRING("sobota, 28 lutego", out);
    strcpy(c.date, "zła");
    ds_ui_format_date(out, sizeof(out), &c);
    TEST_ASSERT_EQUAL_STRING("sobota", out);
    c.weekday[0] = '\0';
    ds_ui_format_date(out, sizeof(out), &c);
    TEST_ASSERT_EQUAL_STRING("", out);
}

static void test_action_error_text(void)
{
    ds_action_result_t res = {.ok = false};
    strcpy(res.error_code, "locked");
    TEST_ASSERT_EQUAL_STRING("Akcja nie powiodła się", ds_ui_action_error_text(&res));
    strcpy(res.error_message, "Jira: HTTP 503");
    TEST_ASSERT_EQUAL_STRING("Jira: HTTP 503", ds_ui_action_error_text(&res));
}

/* --- Review fixes --------------------------------------------------------------- */

/* ds_app dependencies match ds_ui_deps_t (compile-time check). */
static const ds_ui_deps_t s_app_deps = {ds_app_action, ds_app_cancel, ds_app_fetch_art};

static void test_app_deps_match(void)
{
    /* Network fake from ds_test_support (for ds_app in ds_core at link time). */
    ds_fake_net_reset();
    TEST_ASSERT_NOT_NULL(s_app_deps.action);
    TEST_ASSERT_NOT_NULL(s_app_deps.cancel);
    TEST_ASSERT_NOT_NULL(s_app_deps.fetch_art);
}

static void set_counts(int32_t mail, int32_t chat, int32_t messengers, int32_t jira, int32_t prs)
{
    (*ds_tm_count(&s_model, "mail")) = mail;
    (*ds_tm_count(&s_model, "chat")) = chat;
    (*ds_tm_count(&s_model, "messengers")) = messengers;
    (*ds_tm_count(&s_model, "jira")) = jira;
    (*ds_tm_count(&s_model, "bitbucket")) = prs;
    ds_ui_model_changed(&s_model, DS_TM_BIT(&s_model, DS_T_MAIL) | DS_TM_BIT(&s_model, DS_T_CHAT) |
                                      DS_TM_BIT(&s_model, DS_T_MESSENGERS) | DS_TM_BIT(&s_model, DS_T_JIRA) |
                                      DS_TM_BIT(&s_model, DS_T_BITBUCKET));
}

static void test_bar_big_counts_keep_gap(void)
{
    start_active();
    set_counts(150, 120, 99, 100, 5);
    at_ms(1000);
    TEST_ASSERT_EQUAL_STRING("99+", lv_label_get_text(ds_bar_counter_badge(DS_BAR_MAIL)));
    TEST_ASSERT_EQUAL_STRING("99", lv_label_get_text(ds_bar_counter_badge(DS_BAR_MESSENGERS)));
    /* The badge ends at least 8 px before the next counter's icon. */
    for (int c = 0; c + 1 < DS_BAR__COUNT; c++) {
        lv_area_t badge;
        lv_area_t next;
        lv_obj_get_coords(ds_bar_counter_badge((ds_bar_counter_t)c), &badge);
        lv_obj_get_coords(lv_obj_get_child(ds_bar_counter((ds_bar_counter_t)(c + 1)), 0), &next);
        TEST_ASSERT_GREATER_OR_EQUAL_INT32(8, next.x1 - badge.x2 - 1);
    }
    TEST_ASSERT_TRUE(ds_test_snapshot_check(lv_screen_active(), "shell_bar_big_counts"));
}

static void test_bar_fits_with_macros_icon(void)
{
    start_active();
    set_counts(150, 120, 99, 100, 150);
    at_ms(1000);
    lv_area_t badge;
    lv_area_t macros;
    lv_area_t mic;
    lv_area_t last;
    lv_obj_get_coords(ds_bar_counter_badge(DS_BAR_PRS), &badge);
    lv_obj_get_coords(lv_obj_get_child(ds_bar_macros_button(), 0), &macros);
    lv_obj_get_coords(ds_bar_mic_button(), &mic);
    /* The macros icon after the last counter's badge with spacing like between counters. */
    TEST_ASSERT_GREATER_OR_EQUAL_INT32(8, macros.x1 - badge.x2 - 1);
    TEST_ASSERT_LESS_THAN_INT32(mic.x1, macros.x2);
    /* The last bar element (connection dot) before the 12 px right margin. */
    lv_obj_t *bar = lv_obj_get_parent(ds_bar_mic_button());
    lv_obj_get_coords(lv_obj_get_child(bar, -1), &last);
    TEST_ASSERT_LESS_OR_EQUAL_INT32(DS_UI_SCREEN_W - 1 - 12, last.x2);
    /* The sample date fits without an ellipsis. */
    TEST_ASSERT_EQUAL(1, count_visible_labels(bar, "wtorek, 6 października", true));
}

static int s_closed;

static void on_modal_closed(void *user)
{
    (void)user;
    s_closed++;
}

static lv_obj_t *find_label_parent(lv_obj_t *root, const char *text)
{
    if (lv_obj_check_type(root, &lv_label_class) && strcmp(lv_label_get_text(root), text) == 0) {
        return lv_obj_get_parent(root);
    }
    for (uint32_t i = 0; i < lv_obj_get_child_count(root); i++) {
        lv_obj_t *f = find_label_parent(lv_obj_get_child(root, (int32_t)i), text);
        if (f != NULL) {
            return f;
        }
    }
    return NULL;
}

static void test_modal_on_close_called_once(void)
{
    start_active();
    at_ms(100);

    /* Background outside the window. */
    s_closed = 0;
    TEST_ASSERT_NOT_NULL(ds_modal_open("A"));
    ds_modal_set_on_close(on_modal_closed, NULL);
    at_ms(200);
    tap((lv_point_t){20, 470});
    at_ms(300);
    TEST_ASSERT_FALSE(ds_modal_is_open());
    TEST_ASSERT_EQUAL(1, s_closed);
    ds_modal_close();
    TEST_ASSERT_EQUAL(1, s_closed);

    /* "Zamknij". */
    s_closed = 0;
    TEST_ASSERT_NOT_NULL(ds_modal_open("B"));
    ds_modal_set_on_close(on_modal_closed, NULL);
    at_ms(400);
    tap(center_of(find_label_parent(lv_screen_active(), "Zamknij")));
    at_ms(500);
    TEST_ASSERT_EQUAL(1, s_closed);

    /* Opening again closes the previous one; the new window without a callback. */
    s_closed = 0;
    TEST_ASSERT_NOT_NULL(ds_modal_open("C"));
    ds_modal_set_on_close(on_modal_closed, NULL);
    TEST_ASSERT_NOT_NULL(ds_modal_open("D"));
    TEST_ASSERT_EQUAL(1, s_closed);
    ds_modal_close();
    TEST_ASSERT_EQUAL(1, s_closed);

    /* Lock. */
    s_closed = 0;
    TEST_ASSERT_NOT_NULL(ds_modal_open("E"));
    ds_modal_set_on_close(on_modal_closed, NULL);
    apply_sample("snapshot_locked.json");
    TEST_ASSERT_EQUAL(1, s_closed);
    apply_sample("snapshot_active.json");
    at_ms(600);
    TEST_ASSERT_EQUAL(1, s_closed);

    /* Without an open window the callback is not stored. */
    ds_modal_set_on_close(on_modal_closed, NULL);
    TEST_ASSERT_NOT_NULL(ds_modal_open("F"));
    ds_modal_close();
    TEST_ASSERT_EQUAL(1, s_closed);
}

/* Full-screen window: content in the window, the window is the content's parent. */
static void assert_window(lv_obj_t *content, int32_t x, int32_t y, int32_t w, int32_t h)
{
    TEST_ASSERT_NOT_NULL(content);
    lv_obj_t *win = lv_obj_get_parent(content);
    lv_obj_update_layout(win);
    lv_area_t a;
    lv_obj_get_coords(win, &a);
    TEST_ASSERT_EQUAL_INT32(x, a.x1);
    TEST_ASSERT_EQUAL_INT32(y, a.y1);
    TEST_ASSERT_EQUAL_INT32(w, lv_area_get_width(&a));
    TEST_ASSERT_EQUAL_INT32(h, lv_area_get_height(&a));
}

static bool is_inside(lv_obj_t *obj, lv_obj_t *ancestor)
{
    for (lv_obj_t *o = obj; o != NULL; o = lv_obj_get_parent(o)) {
        if (o == ancestor) {
            return true;
        }
    }
    return false;
}

static void test_modal_open_full(void)
{
    start_active();
    at_ms(100);
    lv_obj_t *content = ds_modal_open_full("Makra");
    assert_window(content, 0, 0, DS_UI_SCREEN_W, DS_UI_SCREEN_H);
    lv_obj_t *win = lv_obj_get_parent(content);
    TEST_ASSERT_EQUAL_INT32(0, lv_obj_get_style_radius(win, LV_PART_MAIN));
    at_ms(200);
    TEST_ASSERT_EQUAL(1, count_visible_labels(win, "Makra", true));
    /* Above the top bar: a touch in the bar strip hits the window, not the bar. */
    lv_point_t in_bar = {DS_UI_SCREEN_W / 2, DS_UI_BAR_H / 2};
    TEST_ASSERT_TRUE(is_inside(lv_indev_search_obj(lv_screen_active(), &in_bar), win));

    /* "Zamknij". */
    s_closed = 0;
    ds_modal_set_on_close(on_modal_closed, NULL);
    tap(center_of(find_label_parent(lv_screen_active(), "Zamknij")));
    at_ms(300);
    TEST_ASSERT_FALSE(ds_modal_is_open());
    TEST_ASSERT_EQUAL(1, s_closed);
    ds_modal_close();
    TEST_ASSERT_EQUAL(1, s_closed);

    /* Next ds_modal_open: a regular 660×400 window in the center. */
    s_closed = 0;
    TEST_ASSERT_NOT_NULL(ds_modal_open_full("Makra"));
    ds_modal_set_on_close(on_modal_closed, NULL);
    content = ds_modal_open("Standup");
    TEST_ASSERT_EQUAL(1, s_closed);
    assert_window(content, (DS_UI_SCREEN_W - 660) / 2, (DS_UI_SCREEN_H - 400) / 2, 660, 400);
    TEST_ASSERT_NOT_EQUAL(0, lv_obj_get_style_radius(lv_obj_get_parent(content), LV_PART_MAIN));
    ds_modal_close();

    /* Lock; outside active NULL. */
    s_closed = 0;
    TEST_ASSERT_NOT_NULL(ds_modal_open_full("Makra"));
    ds_modal_set_on_close(on_modal_closed, NULL);
    apply_sample("snapshot_locked.json");
    TEST_ASSERT_FALSE(ds_modal_is_open());
    TEST_ASSERT_EQUAL(1, s_closed);
    TEST_ASSERT_NULL(ds_modal_open_full("Makra"));
    apply_sample("snapshot_active.json");
    at_ms(400);
    TEST_ASSERT_EQUAL(1, s_closed);

    /* Disconnect. */
    s_closed = 0;
    TEST_ASSERT_NOT_NULL(ds_modal_open_full("Makra"));
    ds_modal_set_on_close(on_modal_closed, NULL);
    ds_ui_connection(false);
    TEST_ASSERT_FALSE(ds_modal_is_open());
    TEST_ASSERT_EQUAL(1, s_closed);
    TEST_ASSERT_NULL(ds_modal_open_full("Makra"));
    start_active();
    at_ms(500);
    TEST_ASSERT_EQUAL(1, s_closed);

    /* Full-screen after a regular one: 800×480 again. */
    TEST_ASSERT_NOT_NULL(ds_modal_open("Standup"));
    assert_window(ds_modal_open_full("Makra"), 0, 0, DS_UI_SCREEN_W, DS_UI_SCREEN_H);
    ds_modal_close();
}

static int32_t s_inv_max;
static int s_inv_full;

static void on_invalidate(lv_event_t *e)
{
    const lv_area_t *a = lv_event_get_param(e);
    int32_t size = lv_area_get_width(a) * lv_area_get_height(a);
    if (size > s_inv_max) {
        s_inv_max = size;
    }
    if (size >= DS_UI_SCREEN_W * DS_UI_SCREEN_H) {
        s_inv_full++;
    }
}

static void test_mail_change_does_not_invalidate_whole_screen(void)
{
    start_active();
    at_ms(1000);
    at_ms(1100);
    lv_display_add_event_cb(lv_display_get_default(), on_invalidate, LV_EVENT_INVALIDATE_AREA,
                            NULL);
    s_inv_max = 0;
    s_inv_full = 0;
    apply_sample("topic_mail_ok.json");
    TEST_ASSERT_EQUAL(0, s_inv_full);
    TEST_ASSERT_LESS_THAN_INT32(DS_UI_SCREEN_W * DS_UI_BAR_H, s_inv_max);

    /* A clock change in lock mode refreshes the layer, not the whole screen again. */
    apply_sample("snapshot_locked.json");
    at_ms(1200);
    s_inv_max = 0;
    s_inv_full = 0;
    apply_sample("topic_mail_ok.json");
    TEST_ASSERT_EQUAL(0, s_inv_full);
}

static void test_init_twice_does_not_duplicate(void)
{
    start_active();
    lv_obj_t *scr = lv_screen_active();
    uint32_t children = lv_obj_get_child_count(scr);
    TEST_ASSERT_EQUAL(1, children);
    TEST_ASSERT_NOT_NULL(ds_modal_open("Standup"));
    ds_ui_init(lv_display_get_default(), &s_deps);
    TEST_ASSERT_EQUAL(children, lv_obj_get_child_count(scr));
    TEST_ASSERT_FALSE(ds_modal_is_open());
    start_active();
    at_ms(100);
    TEST_ASSERT_EQUAL(DS_LOCKED_HIDDEN, ds_locked_mode());
    TEST_ASSERT_EQUAL(1, count_visible_labels(scr, "27", true));
    TEST_ASSERT_EQUAL(1, count_visible_labels(scr, "09:41", false));
}

static void test_touch_while_locked_does_not_pause(void)
{
    start_active();
    apply_sample("snapshot_locked.json");
    at_ms(5000);
    ds_platform_host_set_ms(5500);
    tap((lv_point_t){400, 300});
    at_ms(5600);
    /* Unlock at 6000: transition 15 s later, without a pause from the lock touch. */
    ds_platform_host_set_ms(6000);
    apply_sample("snapshot_active.json");
    at_ms(6100);
    at_ms(20900);
    TEST_ASSERT_EQUAL(DS_SCR_START, ds_ui_current_screen());
    at_ms(21000);
    TEST_ASSERT_EQUAL(DS_SCR_COMM, ds_ui_current_screen());
}

static void test_disconnected_clock_refreshes_every_second(void)
{
    at_ms(100);
    TEST_ASSERT_EQUAL(1, count_visible_labels(lv_screen_active(), "09:41", true));
    ds_platform_host_set_epoch(EPOCH_0941 + 120);
    at_ms(500);
    TEST_ASSERT_EQUAL(1, count_visible_labels(lv_screen_active(), "09:41", true));
    at_ms(1100);
    TEST_ASSERT_EQUAL(1, count_visible_labels(lv_screen_active(), "09:43", true));
}

static void test_full_queue_drops_displaced_event(void)
{
    start_active();
    at_ms(100);
    ds_event_t ev = load_event("event_new_item_count.json");
    for (int i = 1; i <= 11; i++) {
        ev.count = i;
        ds_ui_event(&ev);
    }
    TEST_ASSERT_EQUAL(10, ds_toast_queue_len());
    assert_toast_has("Poczta: 1 nowe");
    ds_ui_error("Jira: HTTP 503");
    /* Queue full: the displaced (oldest) one drops out, pending ones stay. */
    TEST_ASSERT_EQUAL(10, ds_toast_queue_len());
    at_ms(200);
    at_ms(200 + DS_TOAST_ERROR_MS + 50);
    assert_toast_has("Poczta: 2 nowe");
}

static int s_undos;

static void count_undo(void *user)
{
    (void)user;
    s_undos++;
}

static void test_undo_returns_after_error(void)
{
    s_undos = 0;
    start_active();
    at_ms(1000);
    ds_toast_undo("Zadanie odhaczone", count_undo, NULL);
    at_ms(1500);
    ds_ui_error("Jira: HTTP 503");
    at_ms(1600);
    assert_toast_has("Jira: HTTP 503");
    /* Error until 5500, "Cofnij" until 6000: returns for the rest of the time. */
    at_ms(5550);
    assert_toast_has("Zadanie odhaczone");
    at_ms(5800);
    tap(center_of(find_label_parent(ds_toast_current(), "Cofnij")));
    at_ms(5850);
    TEST_ASSERT_EQUAL(1, s_undos);
    TEST_ASSERT_NULL(ds_toast_current());
}

static void test_undo_expired_during_error_is_dropped(void)
{
    s_undos = 0;
    start_active();
    at_ms(1000);
    ds_toast_undo("Zadanie odhaczone", count_undo, NULL);
    at_ms(3000);
    ds_ui_error("Jira: HTTP 503");
    at_ms(7050);
    TEST_ASSERT_NULL(ds_toast_current());
    TEST_ASSERT_EQUAL(0, s_undos);
}

static void test_public_api_safe_after_deinit(void)
{
    start_active();
    at_ms(100);
    tap(center_of(ds_bar_mic_button()));
    at_ms(200);
    TEST_ASSERT_NOT_NULL(s_fake.cb);
    ds_ui_action_cb_t old_cb = s_fake.cb;
    void *old_user = s_fake.user;
    TEST_ASSERT_NOT_NULL(ds_modal_open("Standup"));
    ds_modal_set_on_close(on_modal_closed, NULL);
    s_closed = 0;

    lv_deinit();
    TEST_ASSERT_FALSE(ds_ui_alive());
    TEST_ASSERT_NULL(ds_modal_open("Po"));
    TEST_ASSERT_FALSE(ds_modal_is_open());
    ds_modal_close();
    ds_modal_set_on_close(on_modal_closed, NULL);
    ds_modal_set_enabled(false);
    ds_toast_error("x");
    ds_toast_undo("x", count_undo, NULL);
    ds_toast_event(&(ds_event_t){.kind = DS_EV_MEET_AUTOJOIN_FAILED});
    ds_toast_clear();
    ds_toast_tick(1000);
    TEST_ASSERT_NULL(ds_toast_current());
    TEST_ASSERT_EQUAL(0, ds_toast_queue_len());
    ds_action_result_t res = {.ok = false};
    s_fake.cb(s_fake.user, &res);
    ds_ui_model_changed(&s_model, ds_tm_known_mask(&s_model));
    ds_ui_connection(false);
    ds_ui_error("x");
    TEST_ASSERT_EQUAL(0, s_closed);

    /* New display for tearDown; the old microphone result does not touch the new button. */
    lv_display_t *disp = ds_test_display_create();
    ds_theme_init(disp);
    ds_ui_init(disp, &s_deps);
    s_indev = lv_indev_create();
    lv_indev_set_type(s_indev, LV_INDEV_TYPE_POINTER);
    lv_indev_set_read_cb(s_indev, touch_read);
    start_active();
    at_ms(300);
    tap(center_of(ds_bar_mic_button()));
    TEST_ASSERT_TRUE(lv_obj_has_state(ds_bar_mic_button(), LV_STATE_DISABLED));
    old_cb(old_user, &res);
    TEST_ASSERT_TRUE(lv_obj_has_state(ds_bar_mic_button(), LV_STATE_DISABLED));
    s_fake.cb(s_fake.user, &res);
    TEST_ASSERT_FALSE(lv_obj_has_state(ds_bar_mic_button(), LV_STATE_DISABLED));
}

/* Review probe: clearing on lock during an animation and returning without old notifications. */
static void test_lock_during_toast_anim_and_unlock_without_old_toasts(void)
{
    start_active();
    at_ms(1000);
    apply_sample("event_new_item.json");
    at_ms(1050);
    apply_sample("event_new_item_count.json");
    TEST_ASSERT_EQUAL(1, ds_toast_queue_len());
    apply_sample("snapshot_locked.json");
    TEST_ASSERT_NULL(ds_toast_current());
    TEST_ASSERT_EQUAL(0, ds_toast_queue_len());
    at_ms(1100);
    at_ms(1300);
    at_ms(7000);
    at_ms(8000);
    assert_no_private_content_visible();
    apply_sample("snapshot_active.json");
    at_ms(8100);
    at_ms(8300);
    TEST_ASSERT_NULL(ds_toast_current());
    TEST_ASSERT_EQUAL(0, ds_toast_queue_len());
    TEST_ASSERT_EQUAL(0, count_visible_everywhere("nowe", false));
    TEST_ASSERT_EQUAL(0, count_visible_everywhere("Nowy błąd", false));
}

/* Pixels after lock and disconnect identical to the layer references. */
static void test_pixels_lock_after_everything_open(void)
{
    open_everything();
    apply_sample("snapshot_locked.json");
    at_ms(1000);
    TEST_ASSERT_TRUE(ds_test_snapshot_check(lv_screen_active(), "shell_locked"));
    ds_ui_register_screen(DS_SCR_MUSIC, NULL);
    ds_ui_register_screen(DS_SCR_COMM, NULL);
}

static void test_pixels_lock_during_toast_anim(void)
{
    start_active();
    at_ms(1000);
    apply_sample("event_new_item.json");
    at_ms(1060);
    apply_sample("snapshot_locked.json");
    at_ms(1100);
    TEST_ASSERT_TRUE(ds_test_snapshot_check(lv_screen_active(), "shell_locked"));
    at_ms(7000);
    TEST_ASSERT_TRUE(ds_test_snapshot_check(lv_screen_active(), "shell_locked"));
}

static void test_pixels_disconnect_after_everything_open(void)
{
    open_everything();
    ds_model_clear_content(&s_model);
    ds_ui_connection(false);
    at_ms(1000);
    TEST_ASSERT_TRUE(ds_test_snapshot_check(lv_screen_active(), "shell_disconnected"));
    ds_ui_register_screen(DS_SCR_MUSIC, NULL);
    ds_ui_register_screen(DS_SCR_COMM, NULL);
}

static void test_pixels_session_changed_event(void)
{
    open_everything();
    apply_sample("event_session_changed.json");
    at_ms(1000);
    TEST_ASSERT_TRUE(ds_test_snapshot_check(lv_screen_active(), "shell_locked"));
    ds_ui_register_screen(DS_SCR_MUSIC, NULL);
    ds_ui_register_screen(DS_SCR_COMM, NULL);
}

int main(void)
{
    UNITY_BEGIN();
    RUN_TEST(test_snapshot_start_tile);
    RUN_TEST(test_snapshot_locked);
    RUN_TEST(test_snapshot_disconnected);
    RUN_TEST(test_offline_text_no_token);
    RUN_TEST(test_snapshot_toast_new_item);
    RUN_TEST(test_snapshot_toast_discord);
    RUN_TEST(test_snapshot_toast_error);
    RUN_TEST(test_snapshot_toast_undo_and_undo_tap);
    RUN_TEST(test_snapshot_modal);
    RUN_TEST(test_carousel_auto_advance_every_15s);
    RUN_TEST(test_carousel_system_between_agents_and_music);
    RUN_TEST(test_carousel_wraps_to_start);
    RUN_TEST(test_touch_pauses_carousel_for_60s);
    RUN_TEST(test_carousel_swipe_always_enabled);
    RUN_TEST(test_nav_tabs_span_full_width_with_screen_icons);
    RUN_TEST(test_nav_marks_only_current_screen);
    RUN_TEST(test_tap_nav_tab_scrolls_to_screen);
    RUN_TEST(test_tap_nav_tab_pauses_carousel);
    RUN_TEST(test_placeholder_tiles_show_screen_names);
    RUN_TEST(test_bar_look_follows_layout);
    RUN_TEST(test_bar_counts_from_model);
    RUN_TEST(test_bar_chat_counter_with_chat_error_shows_discord);
    RUN_TEST(test_bar_chat_counter_follows_discord_alone);
    RUN_TEST(test_bar_chat_counter_dimmed_when_both_fail);
    RUN_TEST(test_bar_chat_counter_dimmed_with_chat_error_and_discord_closed);
    RUN_TEST(test_tap_mail_counter_scrolls_to_comm);
    RUN_TEST(test_tap_macros_icon_scrolls_to_macros);
    RUN_TEST(test_tap_mic_calls_toggle_mute_and_is_busy_until_result);
    RUN_TEST(test_mic_error_result_shows_error_toast);
    RUN_TEST(test_mic_not_busy_when_action_fails_immediately);
    RUN_TEST(test_mic_muted_uses_danger_color);
    RUN_TEST(test_update_only_screens_with_matching_topics);
    RUN_TEST(test_register_after_init_creates_and_updates_screen);
    RUN_TEST(test_locked_hides_and_clears_everything);
    RUN_TEST(test_session_changed_event_then_topic_locks);
    RUN_TEST(test_disconnect_hides_and_clears_everything);
    RUN_TEST(test_unlock_removes_layer);
    RUN_TEST(test_starts_disconnected);
    RUN_TEST(test_events_ignored_when_locked);
    RUN_TEST(test_disconnected_clock_follows_platform_time);
    RUN_TEST(test_toast_texts);
    RUN_TEST(test_codex_toasts);
    RUN_TEST(test_toast_macro_failed_and_unknown_macro_uses_id);
    RUN_TEST(test_toast_queue_max_10_drops_oldest);
    RUN_TEST(test_toast_disappears_after_5s);
    RUN_TEST(test_error_toast_preempts_and_event_returns);
    RUN_TEST(test_modal_open_close);
    RUN_TEST(test_modal_close_button);
    RUN_TEST(test_modal_close_from_content_button);
    RUN_TEST(test_topic_view_and_unavailable_card);
    RUN_TEST(test_format_date);
    RUN_TEST(test_action_error_text);
    RUN_TEST(test_app_deps_match);
    RUN_TEST(test_bar_big_counts_keep_gap);
    RUN_TEST(test_bar_fits_with_macros_icon);
    RUN_TEST(test_modal_on_close_called_once);
    RUN_TEST(test_modal_open_full);
    RUN_TEST(test_mail_change_does_not_invalidate_whole_screen);
    RUN_TEST(test_init_twice_does_not_duplicate);
    RUN_TEST(test_touch_while_locked_does_not_pause);
    RUN_TEST(test_disconnected_clock_refreshes_every_second);
    RUN_TEST(test_full_queue_drops_displaced_event);
    RUN_TEST(test_undo_returns_after_error);
    RUN_TEST(test_undo_expired_during_error_is_dropped);
    RUN_TEST(test_public_api_safe_after_deinit);
    RUN_TEST(test_lock_during_toast_anim_and_unlock_without_old_toasts);
    RUN_TEST(test_pixels_lock_after_everything_open);
    RUN_TEST(test_pixels_lock_during_toast_anim);
    RUN_TEST(test_pixels_disconnect_after_everything_open);
    RUN_TEST(test_pixels_session_changed_event);
    return UNITY_END();
}
