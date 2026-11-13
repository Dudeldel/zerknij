/*
 * Widget "player": cover art on the left; on the right the source line, title, artist, album
 * and the playback buttons (ported from the Music screen, without the microphone card, which
 * is the widget "mic" now).
 *
 * Actions: each button owns its action (ds_scr_action), so it has its own "in progress"
 * state and deleting the widget cancels it. Cover art: the request number in the user of
 * ds_ui_fetch_art; live players are listed in s_players (several may be placed), and a
 * result is taken by the one waiting for that number, so the result of an older request,
 * one after a lock or a disconnect or one for a destroyed player goes nowhere.
 */
#include "ui/w_player.h"

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "assets/ds_fonts.h"
#include "assets/ds_icons.h"
#include "model/ds_text.h"
#include "model/ds_topics.h"
#include "ui/ds_art.h"
#include "ui/ds_theme.h"
#include "ui/ds_ui.h"
#include "ui/ds_widgets.h"
#include "ui/scr_util.h"
#include "ui/w_generic.h"

/* From five grid columns: the former Music screen's 240 px cover with its margins. */
#define W_PLAYER_WIDE_W 600
#define W_PLAYER_ART 240
#define W_PLAYER_ART_X 24
#define W_PLAYER_GAP 40
/* Below: a compact arrangement. */
#define W_PLAYER_C_ART 180
#define W_PLAYER_C_GAP 20

#define W_PLAYER_BTN 60
#define W_PLAYER_BTN_PLAY 84
/* Background of the small buttons (like the window buttons). */
#define W_PLAYER_C_BUTTON 0xf1e8dd

typedef struct w_player {
    struct w_player *next; /* the list of live players (cover results) */
    char topic[DS_STR_TOPIC];
    int32_t art_size;
    lv_obj_t *root; /* the box's only child, user data: this state */
    lv_obj_t *art_img;
    lv_obj_t *status;
    lv_obj_t *stale;
    lv_obj_t *notice; /* holder of the unavailable-topic card */
    lv_obj_t *controls;
    lv_obj_t *title;
    lv_obj_t *artist;
    lv_obj_t *album;
    lv_obj_t *buttons[3];
    lv_obj_t *glyphs[3];
    bool media_ok; /* playback buttons active */
    bool playing;
    lv_image_dsc_t *art;
    bool art_waiting;
    uint32_t art_token;
    char art_url[DS_STR_ART_URL];
} w_player_t;

/* Live players (part of the ds_ui singleton's widgets) and cover request numbers. */
static w_player_t *s_players;
static uint32_t s_art_tokens;

/* --- Helpers ------------------------------------------------------------------------------ */

static lv_obj_t *line_label(lv_obj_t *parent, const lv_font_t *font, uint32_t color)
{
    lv_obj_t *l = ds_scr_label(parent, font, color, "");
    lv_obj_set_width(l, LV_PCT(100));
    ds_scr_one_line(l);
    return l;
}

static void set_text_or_hide(lv_obj_t *l, const char *text)
{
    bool empty = text == NULL || text[0] == '\0';
    lv_label_set_text(l, empty ? "" : text);
    lv_obj_set_hidden(l, empty);
}

/* --- Cover art ---------------------------------------------------------------------------- */

static void drop_art(w_player_t *st)
{
    if (st->art != NULL) {
        lv_image_set_src(st->art_img, NULL);
        ds_art_free(st->art);
        st->art = NULL;
    }
    lv_obj_set_hidden(st->art_img, true);
}

/* End of waiting for the cover and the forgotten address (no cover, lock, disconnect). */
static void forget_art(w_player_t *st)
{
    st->art_url[0] = '\0';
    st->art_waiting = false;
    drop_art(st);
}

static void on_art(void *user, int status, const uint8_t *data, size_t len,
                   const char *content_type)
{
    (void)content_type;
    uint32_t token = (uint32_t)(uintptr_t)user;
    w_player_t *st = s_players;
    while (st != NULL && !(st->art_waiting && st->art_token == token)) {
        st = st->next;
    }
    if (st == NULL) {
        return; /* an older request, or the player is gone */
    }
    st->art_waiting = false;
    /* Format by data signature (JPG or PNG), not by Content-Type. */
    lv_image_dsc_t *art = status == 200 && data != NULL
                              ? ds_art_decode(data, len, (uint32_t)st->art_size)
                              : NULL;
    if (art == NULL) {
        drop_art(st);
        return;
    }
    lv_image_dsc_t *old = st->art;
    st->art = art;
    lv_image_set_src(st->art_img, art);
    lv_obj_set_hidden(st->art_img, false);
    /* The old cover after switching the image's source. */
    ds_art_free(old);
}

static void update_art(w_player_t *st, const ds_model_t *m, const ds_media_t *md)
{
    const char *url = md != NULL ? md->art_url : "";
    if (!ds_model_active(m) || md == NULL || !md->available || url[0] == '\0') {
        forget_art(st);
        return;
    }
    if (strcmp(url, st->art_url) == 0) {
        return;
    }
    ds_text_copy(st->art_url, sizeof(st->art_url), url);
    st->art_token = ++s_art_tokens;
    st->art_waiting = true;
    /* Until the result the previous cover stays (no flash of the placeholder tile). */
    if (!ds_ui_fetch_art(on_art, (void *)(uintptr_t)st->art_token)) {
        /* Not sent (no connection): the next topic update tries again. */
        forget_art(st);
    }
}

/* --- Buttons ------------------------------------------------------------------------------ */

static void set_round_busy(w_player_t *st, int slot, bool busy)
{
    lv_obj_t *btn = st->buttons[slot];
    if (st->media_ok && !busy) {
        lv_obj_remove_state(btn, LV_STATE_DISABLED);
    } else {
        lv_obj_add_state(btn, LV_STATE_DISABLED);
    }
    lv_obj_t *spinner = lv_obj_get_child(btn, 1);
    if (busy && spinner == NULL) {
        bool play = slot == DS_W_PLAYER_PLAY;
        spinner = lv_spinner_create(btn);
        int32_t sz = play ? 40 : 28;
        lv_obj_set_size(spinner, sz, sz);
        lv_obj_center(spinner);
        lv_obj_set_style_arc_width(spinner, 4, LV_PART_MAIN);
        lv_obj_set_style_arc_width(spinner, 4, LV_PART_INDICATOR);
        lv_color_t c = play ? lv_color_white() : lv_color_hex(DS_C_TEXT);
        lv_obj_set_style_arc_color(spinner, c, LV_PART_MAIN);
        lv_obj_set_style_arc_opa(spinner, LV_OPA_30, LV_PART_MAIN);
        lv_obj_set_style_arc_color(spinner, c, LV_PART_INDICATOR);
    } else if (!busy && spinner != NULL) {
        lv_obj_delete(spinner);
    }
    lv_obj_set_hidden(st->glyphs[slot], busy);
}

static void refresh_controls(w_player_t *st)
{
    for (int i = DS_W_PLAYER_PREV; i <= DS_W_PLAYER_NEXT; i++) {
        set_round_busy(st, i, ds_scr_action_pending(st->buttons[i]));
    }
    lv_label_set_text(st->glyphs[DS_W_PLAYER_PLAY], st->playing ? DS_ICON_PAUSE : DS_ICON_PLAY);
}

static void on_button_done(lv_obj_t *owner, const ds_action_result_t *res)
{
    /* The button owns the action, so the widget is alive. */
    refresh_controls(lv_obj_get_user_data(owner));
    if (!res->ok) {
        ds_ui_error(ds_ui_action_error_text(res));
    }
}

static void on_button_clicked(lv_event_t *e)
{
    static const char *const k_names[3] = {"media.previous", "media.play_pause", "media.next"};
    lv_obj_t *btn = lv_event_get_current_target_obj(e);
    w_player_t *st = lv_obj_get_user_data(btn);
    int slot = (int)(intptr_t)lv_event_get_user_data(e);
    if (slot < DS_W_PLAYER_PREV || slot > DS_W_PLAYER_NEXT || !st->media_ok ||
        ds_scr_action_pending(btn)) {
        return;
    }
    /* "In progress" before sending (the result may arrive at once and clear it). */
    set_round_busy(st, slot, true);
    ds_scr_action(btn, DS_SCR_BUSY_NONE, k_names[slot], "{}", on_button_done);
    refresh_controls(st);
}

static void round_button(w_player_t *st, lv_obj_t *parent, int slot, const char *icon)
{
    bool play = slot == DS_W_PLAYER_PLAY;
    int32_t size = play ? W_PLAYER_BTN_PLAY : W_PLAYER_BTN;
    lv_obj_t *btn = lv_button_create(parent);
    lv_obj_set_size(btn, size, size);
    lv_obj_set_style_radius(btn, LV_RADIUS_CIRCLE, 0);
    lv_obj_set_style_pad_all(btn, 0, 0);
    if (play) {
        lv_color_t green = lv_color_hex(DS_C_SPOTIFY);
        lv_obj_set_style_bg_color(btn, green, 0);
        lv_obj_set_style_bg_grad_color(btn, lv_color_darken(green, 50), 0);
        lv_obj_set_style_bg_grad_dir(btn, LV_GRAD_DIR_VER, 0);
        lv_obj_set_style_shadow_color(btn, green, 0);
        lv_obj_set_style_shadow_width(btn, 20, 0);
        lv_obj_set_style_shadow_offset_y(btn, 4, 0);
        lv_obj_set_style_shadow_opa(btn, LV_OPA_40, 0);
    } else {
        lv_obj_set_style_bg_color(btn, lv_color_hex(W_PLAYER_C_BUTTON), 0);
        lv_obj_set_style_bg_grad_dir(btn, LV_GRAD_DIR_NONE, 0);
        lv_obj_set_style_shadow_width(btn, 0, 0);
    }
    /* Inactive: dimmed instead of the theme's grey filter. */
    lv_obj_set_style_recolor_opa(btn, LV_OPA_TRANSP, LV_STATE_DISABLED);
    lv_obj_set_style_opa(btn, LV_OPA_40, LV_STATE_DISABLED);
    lv_obj_set_style_shadow_opa(btn, LV_OPA_TRANSP, LV_STATE_DISABLED);
    lv_obj_set_user_data(btn, st);
    lv_obj_add_event_cb(btn, on_button_clicked, LV_EVENT_CLICKED, (void *)(intptr_t)slot);

    lv_obj_t *glyph = ds_scr_label(btn, &ds_icons_32, play ? 0xffffff : DS_C_TEXT, icon);
    lv_obj_center(glyph);
    st->buttons[slot] = btn;
    st->glyphs[slot] = glyph;
}

/* --- Build -------------------------------------------------------------------------------- */

/* Placeholder cover tile: Spotify green, discs and a note. */
static void art_placeholder(lv_obj_t *box, int32_t size)
{
    lv_color_t green = lv_color_hex(DS_C_SPOTIFY);
    lv_obj_set_style_bg_opa(box, LV_OPA_COVER, 0);
    lv_obj_set_style_bg_color(box, green, 0);
    lv_obj_set_style_bg_grad_color(box, lv_color_darken(green, 70), 0);
    lv_obj_set_style_bg_grad_dir(box, LV_GRAD_DIR_VER, 0);

    /* Discs of the 240 px tile (176, 128, 80), scaled. */
    static const int32_t k_rings[3] = {176, 128, 80};
    static const lv_opa_t k_opa[3] = {LV_OPA_10, LV_OPA_20, LV_OPA_30};
    for (int i = 0; i < 3; i++) {
        lv_obj_t *ring = ds_scr_box(box);
        int32_t d = k_rings[i] * size / W_PLAYER_ART;
        lv_obj_set_size(ring, d, d);
        lv_obj_set_style_radius(ring, LV_RADIUS_CIRCLE, 0);
        lv_obj_set_style_bg_opa(ring, k_opa[i], 0);
        lv_obj_set_style_bg_color(ring, lv_color_white(), 0);
        lv_obj_center(ring);
    }
    lv_obj_t *note = ds_scr_label(box, &ds_icons_32, 0xffffff, DS_ICON_MUSIC);
    lv_obj_center(note);
}

static void build_art(w_player_t *st, int32_t x)
{
    int32_t size = st->art_size;
    lv_obj_t *box = ds_scr_box(st->root);
    lv_obj_set_size(box, size, size);
    lv_obj_align(box, LV_ALIGN_LEFT_MID, x, 0);
    lv_obj_set_style_radius(box, 16, 0);
    lv_obj_set_style_clip_corner(box, true, 0);
    lv_obj_set_style_shadow_width(box, 28, 0);
    lv_obj_set_style_shadow_offset_y(box, 8, 0);
    lv_obj_set_style_shadow_color(box, lv_color_hex(DS_C_SHADOW), 0);
    lv_obj_set_style_shadow_opa(box, LV_OPA_20, 0);
    art_placeholder(box, size);

    /* The cover above the placeholder, with the same rounding. */
    lv_obj_t *img = lv_image_create(box);
    lv_obj_set_size(img, size, size);
    lv_obj_set_style_radius(img, 16, 0);
    lv_obj_center(img);
    lv_obj_set_hidden(img, true);
    st->art_img = img;
}

static void build_info(w_player_t *st, int32_t x, int32_t w)
{
    lv_obj_t *col = ds_scr_box(st->root);
    lv_obj_set_size(col, w, LV_SIZE_CONTENT);
    lv_obj_align(col, LV_ALIGN_LEFT_MID, x, 0);
    lv_obj_set_flex_flow(col, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_style_pad_row(col, 6, 0);
    lv_obj_set_overflow_visible(col, true);

    lv_obj_t *head = ds_scr_box(col);
    lv_obj_set_width(head, LV_PCT(100));
    lv_obj_set_flex_flow(head, LV_FLEX_FLOW_ROW);
    lv_obj_set_flex_align(head, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_column(head, 10, 0);
    lv_obj_set_style_pad_bottom(head, 6, 0);
    lv_obj_set_overflow_visible(head, true);
    ds_source_icon_create(head, DS_ICON_SPOTIFY, DS_C_SPOTIFY, 32);
    st->status = ds_scr_label(head, &ds_font_16, DS_C_MUTED, "Spotify");
    st->stale = ds_stale_mark_create(head);
    lv_obj_set_hidden(st->stale, true);

    st->notice = ds_scr_box(col);
    lv_obj_set_width(st->notice, LV_PCT(100));
    lv_obj_set_hidden(st->notice, true);

    st->title = line_label(col, &ds_font_28, DS_C_TEXT);
    st->artist = line_label(col, &ds_font_20, DS_C_TEXT);
    st->album = line_label(col, &ds_font_16, DS_C_MUTED);

    lv_obj_t *controls = ds_scr_box(col);
    st->controls = controls;
    lv_obj_set_width(controls, LV_PCT(100));
    lv_obj_set_flex_flow(controls, LV_FLEX_FLOW_ROW);
    lv_obj_set_flex_align(controls, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER,
                          LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_column(controls, 22, 0);
    lv_obj_set_style_pad_ver(controls, 14, 0);
    /* Room for the shadow of the large button. */
    lv_obj_set_overflow_visible(controls, true);
    round_button(st, controls, DS_W_PLAYER_PREV, DS_ICON_PREV);
    round_button(st, controls, DS_W_PLAYER_PLAY, DS_ICON_PLAY);
    round_button(st, controls, DS_W_PLAYER_NEXT, DS_ICON_NEXT);
}

/* --- Update ------------------------------------------------------------------------------- */

static void update_media(w_player_t *st, const ds_model_t *m)
{
    ds_wg_state_t state = ds_wg_state(m, st->topic);
    const ds_media_t *md = ds_model_media(m, st->topic);
    bool data = md != NULL && (state == DS_WG_DATA || state == DS_WG_STALE);

    lv_obj_clean(st->notice);
    lv_obj_set_hidden(st->notice, true);
    st->media_ok = data && md->available;
    st->playing = st->media_ok && strcmp(md->status, "playing") == 0;

    ds_topic_t t;
    bool unavailable = state == DS_WG_UNAVAILABLE && ds_topic_from_name(st->topic, &t);
    if (unavailable) {
        lv_obj_set_hidden(st->notice, false);
        ds_ui_unavailable_card(st->notice, m, t, "Muzyka");
    }
    /* The grey card takes the buttons' place (they could do nothing; the box stays filled). */
    lv_obj_set_hidden(st->controls, unavailable);
    if (st->media_ok) {
        const char *s = st->playing ? "Spotify · teraz gra"
                                    : (strcmp(md->status, "paused") == 0 ? "Spotify · pauza"
                                                                         : "Spotify");
        lv_label_set_text(st->status, s);
        set_text_or_hide(st->title, md->title[0] != '\0' ? md->title : "Bez tytułu");
        set_text_or_hide(st->artist, md->artist);
        set_text_or_hide(st->album, md->album);
    } else {
        lv_label_set_text(st->status, "Spotify");
        set_text_or_hide(st->title, data ? "Spotify nie gra" : NULL);
        set_text_or_hide(st->artist, NULL);
        set_text_or_hide(st->album, NULL);
    }
    lv_obj_set_hidden(st->stale, state != DS_WG_STALE);
    update_art(st, m, data ? md : NULL);
    refresh_controls(st);
}

/* --- Widget ------------------------------------------------------------------------------- */

static void *player_create(lv_obj_t *parent, const ds_layout_t *l, const ds_layout_widget_t *cfg)
{
    w_player_t *st = calloc(1, sizeof(*st));
    if (st == NULL) {
        return NULL;
    }
    const char *topic = ds_layout_widget_topic(l, cfg, 0);
    snprintf(st->topic, sizeof(st->topic), "%s", topic != NULL ? topic : "");
    int32_t w = ds_wg_box_w(parent);
    int32_t h = ds_wg_box_h(parent);
    bool wide = w >= W_PLAYER_WIDE_W;
    int32_t art = wide ? W_PLAYER_ART : W_PLAYER_C_ART;
    if (art > h - 24) {
        art = h - 24;
    }
    st->art_size = art;
    int32_t art_x = wide ? W_PLAYER_ART_X : 0;
    int32_t info_x = art_x + art + (wide ? W_PLAYER_GAP : W_PLAYER_C_GAP);

    st->root = ds_scr_box(parent);
    lv_obj_set_size(st->root, w, h);
    lv_obj_set_overflow_visible(st->root, true);
    lv_obj_set_user_data(st->root, st);
    build_art(st, art_x);
    build_info(st, info_x, w - info_x - art_x);
    set_text_or_hide(st->title, NULL);
    set_text_or_hide(st->artist, NULL);
    set_text_or_hide(st->album, NULL);
    refresh_controls(st);

    st->next = s_players;
    s_players = st;
    return st;
}

static void player_update(void *state, const ds_model_t *m, ds_slot_mask_t changed)
{
    w_player_t *st = state;
    if (st == NULL || !ds_model_changed(m, changed, st->topic)) {
        return;
    }
    update_media(st, m);
}

static void player_destroy(void *state)
{
    w_player_t *st = state;
    if (st == NULL) {
        return;
    }
    for (w_player_t **p = &s_players; *p != NULL; p = &(*p)->next) {
        if (*p == st) {
            *p = st->next;
            break;
        }
    }
    /* The image is deleted already: only the decoded cover is left to free. */
    ds_art_free(st->art);
    free(st);
}

static const ds_widget_type_t k_type = {"player", 4, 3, player_create, player_update,
                                        player_destroy, NULL};

const ds_widget_type_t *ds_w_player_type(void)
{
    return &k_type;
}

static w_player_t *state_of(lv_obj_t *box)
{
    lv_obj_t *root = box != NULL ? lv_obj_get_child(box, 0) : NULL;
    return root != NULL ? lv_obj_get_user_data(root) : NULL;
}

lv_obj_t *ds_w_player_button(lv_obj_t *box, ds_w_player_button_t b)
{
    w_player_t *st = state_of(box);
    if (st == NULL || (unsigned)b > (unsigned)DS_W_PLAYER_NEXT) {
        return NULL;
    }
    return st->buttons[b];
}

bool ds_w_player_has_art(lv_obj_t *box)
{
    w_player_t *st = state_of(box);
    return st != NULL && st->art != NULL;
}

lv_obj_t *ds_w_player_art_image(lv_obj_t *box)
{
    w_player_t *st = state_of(box);
    return st != NULL ? st->art_img : NULL;
}
