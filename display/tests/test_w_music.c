/* Music widgets (layouts plan E7): player (cover art, track, playback buttons) and mic. */
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "assets/ds_icons.h"
#include "src/libs/lodepng/lodepng.h"
#include "ui/ds_toast.h"
#include "ui/w_mic.h"
#include "ui/w_player.h"
#include "w_e7_support.h"

static void register_types(void)
{
    ds_widget_register(ds_w_player_type());
    ds_widget_register(ds_w_mic_type());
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

#define W_PLAYER 0
#define W_MIC 1

static lv_obj_t *player_box(void)
{
    return box_of(E7_SCR_MUSIC, W_PLAYER);
}

static lv_obj_t *mic_box(void)
{
    return box_of(E7_SCR_MUSIC, W_MIC);
}

static bool has_art(void)
{
    return ds_w_player_has_art(player_box());
}

static lv_obj_t *button(ds_w_player_button_t b)
{
    lv_obj_t *btn = ds_w_player_button(player_box(), b);
    TEST_ASSERT_NOT_NULL(btn);
    return btn;
}

static lv_obj_t *mic_switch(void)
{
    lv_obj_t *sw = ds_w_mic_switch(mic_box());
    TEST_ASSERT_NOT_NULL(sw);
    return sw;
}

static bool read_fixture(const char *name, uint8_t **out, size_t *len)
{
    char path[512];
    snprintf(path, sizeof(path), "%s/%s", DS_FIXTURE_DIR, name);
    FILE *f = fopen(path, "rb");
    if (f == NULL) {
        return false;
    }
    fseek(f, 0, SEEK_END);
    long n = ftell(f);
    fseek(f, 0, SEEK_SET);
    *out = malloc((size_t)n);
    *len = (size_t)n;
    bool ok = *out != NULL && fread(*out, 1, (size_t)n, f) == (size_t)n;
    fclose(f);
    return ok;
}

/* The fake fetch_art's answer to request i (the last one for -1). */
static void deliver_art_to(int i, int status, const uint8_t *data, size_t len)
{
    if (i < 0) {
        i = s_fake.fetches - 1;
    }
    TEST_ASSERT_TRUE(i >= 0 && i < s_fake.fetches);
    TEST_ASSERT_NOT_NULL(s_fake.fetch[i].cb);
    ds_ui_http_cb_t cb = s_fake.fetch[i].cb;
    s_fake.fetch[i].cb = NULL;
    cb(s_fake.fetch[i].user, status, data, len, "image/jpeg");
}

static void deliver_art(int status, const uint8_t *data, size_t len)
{
    deliver_art_to(-1, status, data, len);
}

static void deliver_fixture_art_to(int i)
{
    uint8_t *jpg = NULL;
    size_t len = 0;
    TEST_ASSERT_TRUE(read_fixture("art_baseline.jpg", &jpg, &len));
    deliver_art_to(i, 200, jpg, len);
    free(jpg);
}

static void deliver_fixture_art(void)
{
    deliver_fixture_art_to(-1);
}

/* topic_media_ok.json with the character c in "cover/42.jpg" (a new address). */
static void apply_media_url(char c)
{
    char *json = ds_samples_load("topic_media_ok.json");
    TEST_ASSERT_NOT_NULL(json);
    char *p = strstr(json, "cover/42.jpg");
    TEST_ASSERT_NOT_NULL(p);
    p[6] = c;
    apply_json(json);
    free(json);
}

/* --- Types ------------------------------------------------------------------------------- */

static void test_types(void)
{
    TEST_ASSERT_EQUAL_STRING("player", ds_w_player_type()->name);
    TEST_ASSERT_EQUAL_UINT8(4, ds_w_player_type()->min_w);
    TEST_ASSERT_EQUAL_UINT8(3, ds_w_player_type()->min_h);
    TEST_ASSERT_EQUAL_STRING("mic", ds_w_mic_type()->name);
    TEST_ASSERT_EQUAL_UINT8(2, ds_w_mic_type()->min_w);
    TEST_ASSERT_EQUAL_UINT8(1, ds_w_mic_type()->min_h);
}

/* --- Track ---------------------------------------------------------------------------- */

static void test_track_texts(void)
{
    start_active();
    lv_obj_t *box = player_box();
    TEST_ASSERT_EQUAL(1, count_labels(box, "Spotify · teraz gra", true));
    TEST_ASSERT_EQUAL(1, count_labels(box, "Pod wiatr", true));
    TEST_ASSERT_EQUAL(1, count_labels(box, "Zespół Przykładowy", true));
    TEST_ASSERT_EQUAL(1, count_labels(mic_box(), "Mikrofon", true));
    TEST_ASSERT_EQUAL(1, count_labels(mic_box(), "włączony", true));
    /* Not playing. */
    apply_sample("topic_media_unavailable.json");
    TEST_ASSERT_EQUAL(1, count_labels(box, "Spotify nie gra", true));
    TEST_ASSERT_EQUAL(0, count_labels(box, "Pod wiatr", true));
    /* Error: the grey card titled "Muzyka". */
    apply_error("media", "playerctl: brak odtwarzacza");
    TEST_ASSERT_EQUAL(1, count_labels(box, "Muzyka", true));
    TEST_ASSERT_EQUAL(1, count_labels(box, "playerctl: brak odtwarzacza", true));
    TEST_ASSERT_TRUE(lv_obj_has_state(button(DS_W_PLAYER_PLAY), LV_STATE_DISABLED));
}

static void test_no_content_after_lock(void)
{
    start_active();
    TEST_ASSERT_EQUAL(1, count_all_labels(player_box(), "Pod wiatr"));
    TEST_ASSERT_EQUAL(1, count_all_labels(player_box(), "Zespół Przykładowy"));
    apply_sample("snapshot_locked.json");
    TEST_ASSERT_EQUAL(0, count_all_labels(player_box(), "Pod wiatr"));
    TEST_ASSERT_EQUAL(0, count_all_labels(player_box(), "Zespół Przykładowy"));
    TEST_ASSERT_EQUAL(0, count_all_labels(mic_box(), "włączony"));
    TEST_ASSERT_FALSE(lv_obj_has_state(mic_switch(), LV_STATE_CHECKED));
}

/* --- Cover art --------------------------------------------------------------------------- */

static void test_art_fetched_once_per_url(void)
{
    start_active();
    TEST_ASSERT_EQUAL(1, s_fake.fetches);
    apply_sample("topic_media_ok.json");
    TEST_ASSERT_EQUAL(1, s_fake.fetches);
    deliver_fixture_art();
    TEST_ASSERT_TRUE(has_art());
    TEST_ASSERT_FALSE(lv_obj_is_hidden(ds_w_player_art_image(player_box())));
    apply_sample("topic_media_ok.json");
    TEST_ASSERT_EQUAL(1, s_fake.fetches);
    /* New address: a new fetch, the old cover stays until the result. */
    apply_media_url('7');
    TEST_ASSERT_EQUAL(2, s_fake.fetches);
    TEST_ASSERT_TRUE(has_art());
    deliver_fixture_art();
    TEST_ASSERT_TRUE(has_art());
    /* No cover (not playing): the placeholder, no fetch. */
    apply_sample("topic_media_unavailable.json");
    TEST_ASSERT_EQUAL(2, s_fake.fetches);
    TEST_ASSERT_FALSE(has_art());
    TEST_ASSERT_TRUE(lv_obj_is_hidden(ds_w_player_art_image(player_box())));
}

static void test_art_retried_when_fetch_not_started(void)
{
    s_fake.fetch_ret = false;
    start_active();
    TEST_ASSERT_EQUAL(1, s_fake.fetches);
    TEST_ASSERT_FALSE(has_art());
    s_fake.fetch_ret = true;
    apply_sample("topic_media_ok.json");
    TEST_ASSERT_EQUAL(2, s_fake.fetches);
    deliver_fixture_art();
    TEST_ASSERT_TRUE(has_art());
}

static void test_stale_art_result_ignored(void)
{
    start_active();
    apply_media_url('7');
    TEST_ASSERT_EQUAL(2, s_fake.fetches);
    /* The first request's result after the address change: skipped. */
    deliver_fixture_art_to(0);
    TEST_ASSERT_FALSE(has_art());
    deliver_fixture_art_to(1);
    TEST_ASSERT_TRUE(has_art());
}

static void test_bad_art_gives_placeholder(void)
{
    start_active();
    uint8_t *jpg = NULL;
    size_t len = 0;
    TEST_ASSERT_TRUE(read_fixture("art_baseline.jpg", &jpg, &len));
    deliver_art(404, NULL, 0);
    TEST_ASSERT_FALSE(has_art());
    const struct {
        int status;
        size_t len;
    } cases[] = {{0, 0}, {200, 600}, {200, 3}, {200, 0}};
    for (size_t i = 0; i < sizeof(cases) / sizeof(cases[0]); i++) {
        apply_media_url((char)('a' + i));
        deliver_art(cases[i].status, cases[i].len > 0 ? jpg : NULL, cases[i].len);
        TEST_ASSERT_FALSE_MESSAGE(has_art(), "cover art case");
        at_ms(200 + (uint32_t)i * 50);
    }
    /* A bad one after a good one: the placeholder again. */
    apply_media_url('x');
    deliver_fixture_art();
    TEST_ASSERT_TRUE(has_art());
    apply_media_url('y');
    TEST_ASSERT_FALSE(lv_obj_is_hidden(ds_w_player_art_image(player_box())));
    deliver_art(200, jpg, len / 2);
    TEST_ASSERT_FALSE(has_art());
    TEST_ASSERT_TRUE(lv_obj_is_hidden(ds_w_player_art_image(player_box())));
    TEST_ASSERT_NULL(lv_image_get_src(ds_w_player_art_image(player_box())));
    free(jpg);
}

static void test_png_art(void)
{
    start_active();
    uint8_t rgba[16 * 8 * 4];
    for (size_t i = 0; i < 16 * 8; i++) {
        rgba[i * 4 + 0] = (uint8_t)(i % 16 < 8 ? 0x1d : 0xe0);
        rgba[i * 4 + 1] = (uint8_t)(i % 16 < 8 ? 0xb9 : 0x66);
        rgba[i * 4 + 2] = (uint8_t)(i % 16 < 8 ? 0x54 : 0x2b);
        rgba[i * 4 + 3] = 0xff;
    }
    unsigned char *png = NULL;
    size_t png_len = 0;
    TEST_ASSERT_EQUAL(0, lodepng_encode32(&png, &png_len, rgba, 16, 8));
    deliver_art(200, png, png_len);
    lv_free(png);
    TEST_ASSERT_TRUE(has_art());
}

static void test_art_dropped_on_lock_and_disconnect(void)
{
    start_active();
    deliver_fixture_art();
    TEST_ASSERT_TRUE(has_art());
    apply_sample("snapshot_locked.json");
    TEST_ASSERT_FALSE(has_art());
    apply_sample("snapshot_active.json");
    TEST_ASSERT_EQUAL(2, s_fake.fetches);
    deliver_fixture_art();
    TEST_ASSERT_TRUE(has_art());
    disconnect();
    TEST_ASSERT_FALSE(has_art());
}

static void test_art_result_after_lock_or_disconnect_ignored(void)
{
    start_active();
    apply_sample("snapshot_locked.json");
    deliver_fixture_art();
    TEST_ASSERT_FALSE(has_art());
    TEST_ASSERT_TRUE(lv_obj_is_hidden(ds_w_player_art_image(player_box())));
    apply_sample("snapshot_active.json");
    TEST_ASSERT_EQUAL(2, s_fake.fetches);
    disconnect();
    deliver_fixture_art();
    TEST_ASSERT_FALSE(has_art());
}

static void test_two_players_fetch_their_own_art(void)
{
    start_active();
    /* Two screens with a player each (a type can be placed several times). */
    char buf[2048];
    snprintf(buf, sizeof(buf),
             "{'v':1,'type':'topic','name':'layout','state':{'status':'ok',"
             "'updated_at':'2026-10-06T09:41:00+02:00','error':null,'data':"
             "{'version':1,'grid':{'cols':6,'rows':4},'bar':[],'macros_screen':null,"
             "'screens':[{'name':'A','icon':'home','color':'green','widgets':["
             "{'type':'player','at':[0,0],'size':[6,3],'options':{},'topics':['media'],"
             "'available':true,'reason':null}]},"
             "{'name':'B','icon':'home','color':'green','widgets':["
             "{'type':'player','at':[0,0],'size':[4,3],'options':{},'topics':['media'],"
             "'available':true,'reason':null}]}],'topics':['media']}}}");
    unquote(buf);
    apply_json(buf);
    apply_sample("topic_media_ok.json");
    int n = s_fake.fetches;
    TEST_ASSERT_GREATER_OR_EQUAL_INT(2, n);
    /* Each instance takes only its own request's result. */
    deliver_fixture_art_to(n - 1);
    TEST_ASSERT_TRUE(ds_w_player_has_art(box_of(0, 0)) != ds_w_player_has_art(box_of(1, 0)));
    deliver_fixture_art_to(n - 2);
    TEST_ASSERT_TRUE(ds_w_player_has_art(box_of(0, 0)));
    TEST_ASSERT_TRUE(ds_w_player_has_art(box_of(1, 0)));
    /* A new address, then a new layout destroys both: their late results go nowhere. */
    apply_media_url('7');
    int m = s_fake.fetches;
    TEST_ASSERT_EQUAL_INT(n + 2, m);
    apply_empty_layout();
    deliver_fixture_art_to(m - 1);
    deliver_fixture_art_to(m - 2);
    TEST_ASSERT_NULL(ds_scr_layout_box(0, 0));
}

static void test_compact_at_four_columns(void)
{
    start_active();
    deliver_fixture_art();
    lv_obj_t *wide = ds_w_player_art_image(player_box());
    lv_obj_update_layout(wide);
    TEST_ASSERT_EQUAL_INT32(240, lv_obj_get_width(wide));
    apply_layout_with("player", 4, 3, "{}", "media");
    apply_sample("topic_media_ok.json");
    deliver_fixture_art();
    lv_obj_t *img = ds_w_player_art_image(widget_box());
    lv_obj_update_layout(img);
    TEST_ASSERT_LESS_THAN_INT32(240, lv_obj_get_width(img));
    TEST_ASSERT_TRUE(ds_w_player_has_art(widget_box()));
    TEST_ASSERT_EQUAL(1, count_labels(widget_box(), "Pod wiatr", true));
}

/* --- Buttons and the toggle ------------------------------------------------------------- */

static void test_buttons_send_actions(void)
{
    start_active();
    show(E7_SCR_MUSIC);
    const char *names[] = {"media.previous", "media.play_pause", "media.next"};
    const ds_w_player_button_t btns[] = {DS_W_PLAYER_PREV, DS_W_PLAYER_PLAY, DS_W_PLAYER_NEXT};
    for (int i = 0; i < 3; i++) {
        lv_obj_t *b = button(btns[i]);
        tap(b);
        TEST_ASSERT_EQUAL(i + 1, s_fake.n);
        TEST_ASSERT_EQUAL_STRING(names[i], s_fake.calls[i].name);
        TEST_ASSERT_FALSE(s_fake.calls[i].has_params && s_fake.calls[i].params[0] != '\0' &&
                          strcmp(s_fake.calls[i].params, "{}") != 0);
        /* In progress: inactive with a spinner, a second tap sends nothing. */
        TEST_ASSERT_TRUE(lv_obj_has_state(b, LV_STATE_DISABLED));
        TEST_ASSERT_TRUE(has_spinner(b));
        tap(b);
        TEST_ASSERT_EQUAL(i + 1, s_fake.n);
    }
    /* A topic update keeps the in-progress state. */
    apply_sample("topic_media_ok.json");
    TEST_ASSERT_TRUE(lv_obj_has_state(button(DS_W_PLAYER_PLAY), LV_STATE_DISABLED));
    ds_action_result_t ok = result_ok("{}");
    deliver(1, &ok);
    TEST_ASSERT_FALSE(lv_obj_has_state(button(DS_W_PLAYER_PLAY), LV_STATE_DISABLED));
    TEST_ASSERT_FALSE(has_spinner(button(DS_W_PLAYER_PLAY)));
    TEST_ASSERT_TRUE(lv_obj_has_state(button(DS_W_PLAYER_NEXT), LV_STATE_DISABLED));
    ds_action_result_t err = result_error("unavailable", "Spotify nie działa");
    deliver(2, &err);
    TEST_ASSERT_FALSE(lv_obj_has_state(button(DS_W_PLAYER_NEXT), LV_STATE_DISABLED));
    at_ms(1300);
    TEST_ASSERT_EQUAL(1, count_labels(lv_screen_active(), "Spotify nie działa", true));
    /* The play glyph follows the status: pause while playing. */
    TEST_ASSERT_EQUAL(1, count_labels(button(DS_W_PLAYER_PLAY), DS_ICON_PAUSE, true));
}

static void test_buttons_disabled_when_unavailable(void)
{
    start_active();
    apply_sample("topic_media_unavailable.json");
    show(E7_SCR_MUSIC);
    lv_obj_t *play = button(DS_W_PLAYER_PLAY);
    TEST_ASSERT_TRUE(lv_obj_has_state(play, LV_STATE_DISABLED));
    tap(play);
    TEST_ASSERT_EQUAL(0, s_fake.n);
}

static void test_mic_switch(void)
{
    start_active();
    show(E7_SCR_MUSIC);
    lv_obj_t *sw = mic_switch();
    TEST_ASSERT_TRUE(lv_obj_has_state(sw, LV_STATE_CHECKED));

    /* Turning off: mic.set_mute {"muted": true}, inactive while in progress. */
    tap(sw);
    TEST_ASSERT_EQUAL(1, s_fake.n);
    TEST_ASSERT_EQUAL_STRING("mic.set_mute", s_fake.calls[0].name);
    TEST_ASSERT_EQUAL_STRING("{\"muted\":true}", s_fake.calls[0].params);
    TEST_ASSERT_FALSE(lv_obj_has_state(sw, LV_STATE_CHECKED));
    TEST_ASSERT_TRUE(lv_obj_has_state(sw, LV_STATE_DISABLED));
    TEST_ASSERT_EQUAL(1, count_labels(mic_box(), "wyciszony", true));
    /* The mic topic in progress does not move the switch. */
    apply_sample("topic_mic_ok.json");
    TEST_ASSERT_FALSE(lv_obj_has_state(sw, LV_STATE_CHECKED));

    /* Error: the previous position. */
    ds_action_result_t err = result_error("failed", "pactl: błąd");
    deliver(0, &err);
    TEST_ASSERT_TRUE(lv_obj_has_state(sw, LV_STATE_CHECKED));
    TEST_ASSERT_FALSE(lv_obj_has_state(sw, LV_STATE_DISABLED));
    TEST_ASSERT_EQUAL(1, count_labels(mic_box(), "włączony", true));

    /* Success: the position from the result. */
    tap(sw);
    TEST_ASSERT_EQUAL(2, s_fake.n);
    TEST_ASSERT_EQUAL_STRING("{\"muted\":true}", s_fake.calls[1].params);
    ds_action_result_t ok = result_ok("{\"muted\":true}");
    deliver(1, &ok);
    TEST_ASSERT_FALSE(lv_obj_has_state(sw, LV_STATE_CHECKED));
    TEST_ASSERT_FALSE(lv_obj_has_state(sw, LV_STATE_DISABLED));

    /* Turning back on: {"muted": false}. */
    tap(sw);
    TEST_ASSERT_EQUAL_STRING("{\"muted\":false}", s_fake.calls[2].params);

    /* Unavailable: "niedostępny", inactive. */
    ds_action_result_t ok2 = result_ok("{\"muted\":false}");
    deliver(2, &ok2);
    apply_error("mic", "pactl: brak");
    TEST_ASSERT_EQUAL(1, count_labels(mic_box(), "niedostępny", true));
    TEST_ASSERT_TRUE(lv_obj_has_state(sw, LV_STATE_DISABLED));
}

static void test_layout_change_cancels_pending(void)
{
    start_active();
    show(E7_SCR_MUSIC);
    tap(button(DS_W_PLAYER_NEXT));
    tap(mic_switch());
    TEST_ASSERT_EQUAL(2, s_fake.n);
    /* A new layout while both run and a cover is awaited: both cancelled. */
    apply_layout_with("mic", 2, 1, "{}", "mic");
    TEST_ASSERT_EQUAL(2, s_fake.cancels);
    apply_sample("topic_mic_ok.json");
    /* Late results and the cover do not touch the new widget. */
    ds_action_result_t ok = result_ok("{\"muted\":true}");
    deliver(1, &ok);
    deliver_fixture_art();
    TEST_ASSERT_TRUE(lv_obj_has_state(ds_w_mic_switch(widget_box()), LV_STATE_CHECKED));
    TEST_ASSERT_FALSE(lv_obj_has_state(ds_w_mic_switch(widget_box()), LV_STATE_DISABLED));
}

/* --- Every size draws within its box ------------------------------------------------- */

static void test_within_box_at_every_size(void)
{
    start_active();
    for (int w = 4; w <= 6; w++) {
        for (int h = 3; h <= 4; h++) {
            apply_layout_with("player", w, h, "{}", "media");
            apply_sample("topic_media_ok.json");
            deliver_fixture_art();
            char what[32];
            snprintf(what, sizeof(what), "player %d×%d", w, h);
            assert_within_box(widget_box(), what);
            apply_error("media", "playerctl: brak odtwarzacza w systemie, sprawdź konfigurację");
            snprintf(what, sizeof(what), "player error %d×%d", w, h);
            assert_within_box(widget_box(), what);
        }
    }
    for (int w = 2; w <= 6; w++) {
        apply_layout_with("mic", w, 1, "{}", "mic");
        apply_sample("topic_mic_ok.json");
        char what[32];
        snprintf(what, sizeof(what), "mic %d×1", w);
        assert_within_box(widget_box(), what);
        apply_error("mic", "pactl: brak");
        snprintf(what, sizeof(what), "mic error %d×1", w);
        assert_within_box(widget_box(), what);
    }
}

/* --- Snapshots ------------------------------------------------------------------------- */

static void test_snapshots_player(void)
{
    start_active();
    deliver_fixture_art();
    snap(player_box(), "w_player");
    apply_layout_with("player", 4, 3, "{}", "media");
    apply_sample("topic_media_ok.json");
    deliver_fixture_art();
    snap(widget_box(), "w_player_min");
    apply_layout_with("player", 6, 4, "{}", "media");
    apply_sample("topic_media_ok.json");
    deliver_fixture_art();
    snap(widget_box(), "w_player_max");
    apply_layout_with("player", 6, 3, "{}", "media");
    apply_sample("topic_media_ok.json");
    deliver_art(404, NULL, 0);
    snap(widget_box(), "w_player_no_art");
    apply_sample("topic_media_unavailable.json");
    snap(widget_box(), "w_player_not_playing");
}

/*
 * The media topic in error: the grey card takes the buttons' place (the former Music screen
 * showed the card above disabled buttons; a deliberate change, layouts plan E7).
 */
static void test_snapshot_player_unavailable(void)
{
    start_active();
    deliver_fixture_art();
    apply_error("media", "Spotify nie odpowiada");
    show(E7_SCR_MUSIC);
    TEST_ASSERT_EQUAL(1, count_labels(player_box(), "Spotify nie odpowiada", true));
    TEST_ASSERT_FALSE(has_art());
    snap(player_box(), "w_player_unavailable");
}

static void test_snapshots_mic(void)
{
    start_active();
    snap(mic_box(), "w_mic");
    apply_layout_with("mic", 2, 1, "{}", "mic");
    apply_sample("topic_mic_ok.json");
    snap(widget_box(), "w_mic_min");
}

static void test_snapshot_music_screen(void)
{
    start_active();
    deliver_fixture_art();
    show(E7_SCR_MUSIC);
    snap(lv_screen_active(), "w_screen_music");
}

int main(void)
{
    UNITY_BEGIN();
    RUN_TEST(test_types);
    RUN_TEST(test_track_texts);
    RUN_TEST(test_no_content_after_lock);
    RUN_TEST(test_art_fetched_once_per_url);
    RUN_TEST(test_art_retried_when_fetch_not_started);
    RUN_TEST(test_stale_art_result_ignored);
    RUN_TEST(test_bad_art_gives_placeholder);
    RUN_TEST(test_png_art);
    RUN_TEST(test_art_dropped_on_lock_and_disconnect);
    RUN_TEST(test_art_result_after_lock_or_disconnect_ignored);
    RUN_TEST(test_two_players_fetch_their_own_art);
    RUN_TEST(test_compact_at_four_columns);
    RUN_TEST(test_buttons_send_actions);
    RUN_TEST(test_buttons_disabled_when_unavailable);
    RUN_TEST(test_mic_switch);
    RUN_TEST(test_layout_change_cancels_pending);
    RUN_TEST(test_within_box_at_every_size);
    RUN_TEST(test_snapshots_player);
    RUN_TEST(test_snapshot_player_unavailable);
    RUN_TEST(test_snapshots_mic);
    RUN_TEST(test_snapshot_music_screen);
    return UNITY_END();
}
