/*
 * Music screen: cover art on the left, on the right title, artist, album,
 * playback buttons and the microphone card.
 *
 * Actions: every button and toggle has its own "in progress" state (request
 * number in the result's user, so a result for a removed screen or a stale
 * request is skipped); removing the screen cancels pending actions.
 * Cover art: request number in the user of ds_ui_fetch_art (nothing to keep
 * alive); a result after an address change or after the topic is cleared is
 * skipped.
 */
#include "scr_music.h"

#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "assets/ds_fonts.h"
#include "assets/ds_icons.h"
#include "cJSON.h"
#include "model/ds_text.h"
#include "ui/ds_art.h"
#include "ui/ds_theme.h"
#include "ui/ds_widgets.h"

#define DS_SCR_MUSIC_PAD 16
#define DS_SCR_MUSIC_ART_X 40
#define DS_SCR_MUSIC_INFO_X 320
#define DS_SCR_MUSIC_INFO_W 440
#define DS_SCR_MUSIC_BTN 60
#define DS_SCR_MUSIC_BTN_PLAY 84
/* Background of the small buttons (like the window buttons). */
#define DS_SCR_MUSIC_C_BUTTON 0xf1e8dd

static const char *const k_topics[] = {"media", "mic", "session", NULL};

/* Action slots: three buttons and the microphone toggle. */
enum { SLOT_PREV, SLOT_PLAY, SLOT_NEXT, SLOT_MIC, SLOT__COUNT };

typedef struct {
    bool busy;
    uint32_t token; /* request number in the result's user */
    uint32_t id;    /* action number from ds_ui_action (0 when the result arrived immediately) */
} pending_t;

/* Part of the ds_ui singleton: objects and state of the current tile. */
static struct {
    lv_obj_t *root;
    lv_obj_t *art_img;
    lv_obj_t *status;
    lv_obj_t *title;
    lv_obj_t *artist;
    lv_obj_t *album;
    lv_obj_t *notice; /* unavailable-topic card */
    lv_obj_t *buttons[3];
    lv_obj_t *glyphs[3];
    lv_obj_t *mic_switch;
    lv_obj_t *mic_icon;
    lv_obj_t *mic_state;
    pending_t pending[SLOT__COUNT];
    bool mic_prev_checked; /* toggle position before the tap */
    bool media_ok;         /* playback buttons active */
    bool mic_ok;           /* toggle active */
    bool playing;
    lv_image_dsc_t *art;
    bool art_waiting;
    uint32_t art_token;
    char art_url[DS_STR_ART_URL];
} s_music;

/* Request numbers grow throughout the program (also across successive screens). */
static uint32_t s_music_tokens;

/* --- Helpers ------------------------------------------------------------------------------ */

static lv_obj_t *plain_box(lv_obj_t *parent)
{
    lv_obj_t *box = lv_obj_create(parent);
    lv_obj_remove_style_all(box);
    lv_obj_set_scrollable(box, false);
    lv_obj_set_clickable(box, false);
    return box;
}

static lv_obj_t *label(lv_obj_t *parent, const lv_font_t *font, uint32_t color, const char *text)
{
    lv_obj_t *l = lv_label_create(parent);
    lv_obj_set_style_text_font(l, font, 0);
    lv_obj_set_style_text_color(l, lv_color_hex(color), 0);
    lv_label_set_text(l, text);
    return l;
}

static lv_obj_t *line_label(lv_obj_t *parent, const lv_font_t *font, uint32_t color)
{
    lv_obj_t *l = label(parent, font, color, "");
    lv_obj_set_width(l, LV_PCT(100));
    lv_label_set_long_mode(l, LV_LABEL_LONG_MODE_DOTS);
    return l;
}

static void set_text_or_hide(lv_obj_t *l, const char *text)
{
    bool empty = text == NULL || text[0] == '\0';
    lv_label_set_text(l, empty ? "" : text);
    lv_obj_set_hidden(l, empty);
}

/* --- Cover art ------------------------------------------------------------------------- */

static void drop_art(void)
{
    if (s_music.art != NULL) {
        lv_image_set_src(s_music.art_img, NULL);
        ds_art_free(s_music.art);
        s_music.art = NULL;
    }
    if (s_music.art_img != NULL) {
        lv_obj_set_hidden(s_music.art_img, true);
    }
}

/* End of waiting for cover art and the forgotten address (topic without cover art, lock). */
static void forget_art(void)
{
    s_music.art_url[0] = '\0';
    s_music.art_waiting = false;
    drop_art();
}

static void on_art(void *user, int status, const uint8_t *data, size_t len,
                   const char *content_type)
{
    (void)content_type;
    if (s_music.root == NULL || !s_music.art_waiting ||
        (uint32_t)(uintptr_t)user != s_music.art_token) {
        return;
    }
    s_music.art_waiting = false;
    /* Format by data signature (JPG or PNG), not by Content-Type. */
    lv_image_dsc_t *art =
        status == 200 && data != NULL ? ds_art_decode(data, len, DS_SCR_MUSIC_ART_SIZE) : NULL;
    if (art == NULL) {
        drop_art();
        return;
    }
    lv_image_dsc_t *old = s_music.art;
    s_music.art = art;
    lv_image_set_src(s_music.art_img, art);
    lv_obj_set_hidden(s_music.art_img, false);
    /* Old cover art after switching the widget's source. */
    ds_art_free(old);
}

static void update_art(const ds_model_t *m, bool media_data)
{
    const ds_media_t *md = ds_model_media(m, "media");
    const char *url = md != NULL ? md->art_url : "";
    if (!ds_model_active(m) || !media_data || md == NULL || !md->available || url[0] == '\0') {
        forget_art();
        return;
    }
    if (strcmp(url, s_music.art_url) == 0) {
        return;
    }
    ds_text_copy(s_music.art_url, sizeof(s_music.art_url), url);
    s_music.art_token = ++s_music_tokens;
    s_music.art_waiting = true;
    /* Until the result the previous cover art stays (no flash of the placeholder tile). */
    if (!ds_ui_fetch_art(on_art, (void *)(uintptr_t)s_music.art_token)) {
        /* Not sent (without a connection): the next topic update will try again. */
        forget_art();
    }
}

/* --- Buttons and actions ---------------------------------------------------------------- */

static void set_round_busy(int slot, bool busy, bool enabled)
{
    lv_obj_t *btn = s_music.buttons[slot];
    if (enabled && !busy) {
        lv_obj_remove_state(btn, LV_STATE_DISABLED);
    } else {
        lv_obj_add_state(btn, LV_STATE_DISABLED);
    }
    lv_obj_t *spinner = lv_obj_get_child(btn, 1);
    if (busy && spinner == NULL) {
        bool play = slot == SLOT_PLAY;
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
    lv_obj_set_hidden(s_music.glyphs[slot], busy);
}

static void refresh_controls(void)
{
    if (s_music.root == NULL) {
        return;
    }
    for (int i = SLOT_PREV; i <= SLOT_NEXT; i++) {
        set_round_busy(i, s_music.pending[i].busy, s_music.media_ok);
    }
    lv_label_set_text(s_music.glyphs[SLOT_PLAY], s_music.playing ? DS_ICON_PAUSE : DS_ICON_PLAY);
    if (s_music.mic_ok && !s_music.pending[SLOT_MIC].busy) {
        lv_obj_remove_state(s_music.mic_switch, LV_STATE_DISABLED);
    } else {
        lv_obj_add_state(s_music.mic_switch, LV_STATE_DISABLED);
    }
}

/* Microphone icon and description by toggle position (on = the microphone works). */
static void refresh_mic_text(void)
{
    bool on = lv_obj_has_state(s_music.mic_switch, LV_STATE_CHECKED);
    lv_obj_t *glyph = lv_obj_get_child(s_music.mic_icon, 0);
    uint32_t color = !s_music.mic_ok ? DS_C_MUTED : (on ? DS_C_OK : DS_C_DANGER);
    lv_color_t c = lv_color_hex(color);
    lv_obj_set_style_bg_color(s_music.mic_icon, c, 0);
    lv_obj_set_style_bg_grad_color(s_music.mic_icon, lv_color_darken(c, 38), 0);
    lv_obj_set_style_shadow_color(s_music.mic_icon, c, 0);
    lv_label_set_text(glyph, on || !s_music.mic_ok ? DS_ICON_MIC : DS_ICON_MIC_OFF);
    const char *text = !s_music.mic_ok ? "niedostępny" : (on ? "włączony" : "wyciszony");
    lv_label_set_text(s_music.mic_state, text);
}

static void set_mic_checked(bool checked)
{
    if (checked) {
        lv_obj_add_state(s_music.mic_switch, LV_STATE_CHECKED);
    } else {
        lv_obj_remove_state(s_music.mic_switch, LV_STATE_CHECKED);
    }
}

/* Position from the mic.set_mute result ({"muted": bool}); false when the result cannot be read. */
static bool result_muted(const ds_action_result_t *res, bool *muted)
{
    if (res->result_json == NULL) {
        return false;
    }
    cJSON *root = cJSON_Parse(res->result_json);
    cJSON *v = cJSON_GetObjectItemCaseSensitive(root, "muted");
    bool ok = cJSON_IsBool(v);
    if (ok) {
        *muted = cJSON_IsTrue(v);
    }
    cJSON_Delete(root);
    return ok;
}

static void on_action_result(void *user, const ds_action_result_t *res)
{
    uint32_t token = (uint32_t)(uintptr_t)user;
    int slot = -1;
    for (int i = 0; i < SLOT__COUNT; i++) {
        if (s_music.pending[i].busy && s_music.pending[i].token == token) {
            slot = i;
        }
    }
    if (slot < 0 || s_music.root == NULL) {
        return; /* removed screen or a stale request */
    }
    s_music.pending[slot] = (pending_t){0};
    if (slot == SLOT_MIC) {
        bool muted = false;
        if (res->ok && result_muted(res, &muted)) {
            set_mic_checked(!muted);
        } else if (!res->ok) {
            set_mic_checked(s_music.mic_prev_checked);
        }
        refresh_mic_text();
    }
    refresh_controls();
    if (!res->ok) {
        ds_ui_error(ds_ui_action_error_text(res));
    }
}

static void start_action(int slot, const char *name, const char *params)
{
    pending_t *p = &s_music.pending[slot];
    /* "In progress" state before sending: the result may arrive immediately (without a connection). */
    p->busy = true;
    p->token = ++s_music_tokens;
    p->id = 0;
    uint32_t token = p->token;
    refresh_controls();
    uint32_t id = ds_ui_action(name, params, on_action_result, (void *)(uintptr_t)token);
    if (s_music.pending[slot].busy && s_music.pending[slot].token == token) {
        s_music.pending[slot].id = id;
    }
}

static void on_button_clicked(lv_event_t *e)
{
    static const char *const k_names[3] = {"media.previous", "media.play_pause", "media.next"};
    int slot = (int)(intptr_t)lv_event_get_user_data(e);
    if (slot < SLOT_PREV || slot > SLOT_NEXT || s_music.pending[slot].busy || !s_music.media_ok) {
        return;
    }
    start_action(slot, k_names[slot], NULL);
}

static void on_mic_changed(lv_event_t *e)
{
    (void)e;
    if (s_music.pending[SLOT_MIC].busy || !s_music.mic_ok) {
        return;
    }
    bool on = lv_obj_has_state(s_music.mic_switch, LV_STATE_CHECKED);
    s_music.mic_prev_checked = !on;
    refresh_mic_text();
    start_action(SLOT_MIC, "mic.set_mute", on ? "{\"muted\":false}" : "{\"muted\":true}");
}

/* --- Build ------------------------------------------------------------------------------- */

static lv_obj_t *round_button(lv_obj_t *parent, int slot, const char *icon)
{
    bool play = slot == SLOT_PLAY;
    int32_t size = play ? DS_SCR_MUSIC_BTN_PLAY : DS_SCR_MUSIC_BTN;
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
        lv_obj_set_style_bg_color(btn, lv_color_hex(DS_SCR_MUSIC_C_BUTTON), 0);
        lv_obj_set_style_bg_grad_dir(btn, LV_GRAD_DIR_NONE, 0);
        lv_obj_set_style_shadow_width(btn, 0, 0);
    }
    /* Inactive: dimmed instead of the theme's grey filter. */
    lv_obj_set_style_recolor_opa(btn, LV_OPA_TRANSP, LV_STATE_DISABLED);
    lv_obj_set_style_opa(btn, LV_OPA_40, LV_STATE_DISABLED);
    lv_obj_set_style_shadow_opa(btn, LV_OPA_TRANSP, LV_STATE_DISABLED);
    lv_obj_add_event_cb(btn, on_button_clicked, LV_EVENT_CLICKED, (void *)(intptr_t)slot);

    lv_obj_t *glyph = label(btn, &ds_icons_32, play ? 0xffffff : DS_C_TEXT, icon);
    lv_obj_center(glyph);
    s_music.buttons[slot] = btn;
    s_music.glyphs[slot] = glyph;
    return btn;
}

/* Placeholder cover art tile: Spotify green, discs and a note. */
static void art_placeholder(lv_obj_t *box)
{
    lv_color_t green = lv_color_hex(DS_C_SPOTIFY);
    lv_obj_set_style_bg_opa(box, LV_OPA_COVER, 0);
    lv_obj_set_style_bg_color(box, green, 0);
    lv_obj_set_style_bg_grad_color(box, lv_color_darken(green, 70), 0);
    lv_obj_set_style_bg_grad_dir(box, LV_GRAD_DIR_VER, 0);

    static const int32_t k_rings[3] = {176, 128, 80};
    static const lv_opa_t k_opa[3] = {LV_OPA_10, LV_OPA_20, LV_OPA_30};
    for (int i = 0; i < 3; i++) {
        lv_obj_t *ring = plain_box(box);
        lv_obj_set_size(ring, k_rings[i], k_rings[i]);
        lv_obj_set_style_radius(ring, LV_RADIUS_CIRCLE, 0);
        lv_obj_set_style_bg_opa(ring, k_opa[i], 0);
        lv_obj_set_style_bg_color(ring, lv_color_white(), 0);
        lv_obj_center(ring);
    }
    lv_obj_t *note = label(box, &ds_icons_32, 0xffffff, DS_ICON_MUSIC);
    lv_obj_center(note);
}

static void build_art(lv_obj_t *root)
{
    lv_obj_t *box = plain_box(root);
    lv_obj_set_size(box, DS_SCR_MUSIC_ART_SIZE, DS_SCR_MUSIC_ART_SIZE);
    lv_obj_align(box, LV_ALIGN_LEFT_MID, DS_SCR_MUSIC_ART_X - DS_SCR_MUSIC_PAD, 0);
    lv_obj_set_style_radius(box, 16, 0);
    lv_obj_set_style_clip_corner(box, true, 0);
    lv_obj_set_style_shadow_width(box, 28, 0);
    lv_obj_set_style_shadow_offset_y(box, 8, 0);
    lv_obj_set_style_shadow_color(box, lv_color_hex(DS_C_SHADOW), 0);
    lv_obj_set_style_shadow_opa(box, LV_OPA_20, 0);
    art_placeholder(box);

    /* Cover art above the placeholder tile, with the same rounding. */
    lv_obj_t *img = lv_image_create(box);
    lv_obj_set_size(img, DS_SCR_MUSIC_ART_SIZE, DS_SCR_MUSIC_ART_SIZE);
    lv_obj_set_style_radius(img, 16, 0);
    lv_obj_center(img);
    lv_obj_set_hidden(img, true);
    s_music.art_img = img;
}

static void build_mic(lv_obj_t *parent)
{
    lv_obj_t *card = ds_card_create(parent);
    lv_obj_set_width(card, LV_PCT(100));
    lv_obj_set_flex_flow(card, LV_FLEX_FLOW_ROW);
    lv_obj_set_flex_align(card, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_column(card, 12, 0);
    lv_obj_set_style_pad_ver(card, 10, 0);

    s_music.mic_icon = ds_source_icon_create(card, DS_ICON_MIC, DS_C_OK, 40);
    lv_obj_t *col = plain_box(card);
    lv_obj_set_height(col, LV_SIZE_CONTENT);
    lv_obj_set_flex_grow(col, 1);
    lv_obj_set_flex_flow(col, LV_FLEX_FLOW_COLUMN);
    label(col, &ds_font_20, DS_C_TEXT, "Mikrofon");
    s_music.mic_state = label(col, &ds_font_16, DS_C_MUTED, "");

    lv_obj_t *sw = lv_switch_create(card);
    lv_obj_set_size(sw, 64, 34);
    lv_obj_set_style_bg_color(sw, lv_color_hex(DS_C_OK), LV_PART_INDICATOR | LV_STATE_CHECKED);
    lv_obj_set_style_recolor_opa(sw, LV_OPA_TRANSP, LV_STATE_DISABLED);
    lv_obj_set_style_opa(sw, LV_OPA_50, LV_STATE_DISABLED);
    lv_obj_add_event_cb(sw, on_mic_changed, LV_EVENT_VALUE_CHANGED, NULL);
    s_music.mic_switch = sw;
}

static void build_info(lv_obj_t *root)
{
    lv_obj_t *col = plain_box(root);
    lv_obj_set_size(col, DS_SCR_MUSIC_INFO_W, LV_SIZE_CONTENT);
    lv_obj_align(col, LV_ALIGN_LEFT_MID, DS_SCR_MUSIC_INFO_X - DS_SCR_MUSIC_PAD, 0);
    lv_obj_set_flex_flow(col, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_style_pad_row(col, 6, 0);

    lv_obj_t *head = plain_box(col);
    lv_obj_set_size(head, LV_PCT(100), LV_SIZE_CONTENT);
    lv_obj_set_flex_flow(head, LV_FLEX_FLOW_ROW);
    lv_obj_set_flex_align(head, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_column(head, 10, 0);
    lv_obj_set_style_pad_bottom(head, 6, 0);
    ds_source_icon_create(head, DS_ICON_SPOTIFY, DS_C_SPOTIFY, 32);
    s_music.status = label(head, &ds_font_16, DS_C_MUTED, "Spotify");

    s_music.notice = plain_box(col);
    lv_obj_set_size(s_music.notice, LV_PCT(100), LV_SIZE_CONTENT);
    lv_obj_set_hidden(s_music.notice, true);

    s_music.title = line_label(col, &ds_font_28, DS_C_TEXT);
    s_music.artist = line_label(col, &ds_font_20, DS_C_TEXT);
    s_music.album = line_label(col, &ds_font_16, DS_C_MUTED);

    lv_obj_t *controls = plain_box(col);
    lv_obj_set_size(controls, LV_PCT(100), LV_SIZE_CONTENT);
    lv_obj_set_flex_flow(controls, LV_FLEX_FLOW_ROW);
    lv_obj_set_flex_align(controls, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER,
                          LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_column(controls, 22, 0);
    lv_obj_set_style_pad_ver(controls, 14, 0);
    /* Room for the shadow of the large button. */
    lv_obj_set_overflow_visible(controls, true);
    round_button(controls, SLOT_PREV, DS_ICON_PREV);
    round_button(controls, SLOT_PLAY, DS_ICON_PLAY);
    round_button(controls, SLOT_NEXT, DS_ICON_NEXT);

    build_mic(col);
}

/* --- Update ---------------------------------------------------------------------------- */

static void update_media(const ds_model_t *m)
{
    ds_topic_view_t view = ds_ui_topic_view(m, DS_T_MEDIA);
    const ds_media_t *md = ds_model_media(m, "media");
    bool data = md != NULL && (view == DS_VIEW_DATA || view == DS_VIEW_STALE);

    lv_obj_clean(s_music.notice);
    lv_obj_set_hidden(s_music.notice, true);
    s_music.media_ok = data && md->available;
    s_music.playing = s_music.media_ok && strcmp(md->status, "playing") == 0;

    if (view == DS_VIEW_UNAVAILABLE) {
        lv_obj_set_hidden(s_music.notice, false);
        ds_ui_unavailable_card(s_music.notice, m, DS_T_MEDIA, "Muzyka");
    }
    if (s_music.media_ok) {
        const char *st = s_music.playing ? "Spotify · teraz gra"
                                         : (strcmp(md->status, "paused") == 0 ? "Spotify · pauza"
                                                                              : "Spotify");
        lv_label_set_text(s_music.status, st);
        set_text_or_hide(s_music.title, md->title[0] != '\0' ? md->title : "Bez tytułu");
        set_text_or_hide(s_music.artist, md->artist);
        set_text_or_hide(s_music.album, md->album);
    } else {
        lv_label_set_text(s_music.status, "Spotify");
        set_text_or_hide(s_music.title, data ? "Spotify nie gra" : NULL);
        set_text_or_hide(s_music.artist, NULL);
        set_text_or_hide(s_music.album, NULL);
    }
    /* "Stale" mark when stale: next to the source name. */
    lv_obj_t *head = lv_obj_get_parent(s_music.status);
    lv_obj_t *mark = lv_obj_get_child(head, 2);
    if (view == DS_VIEW_STALE && mark == NULL) {
        ds_stale_mark_create(head);
    } else if (view != DS_VIEW_STALE && mark != NULL) {
        lv_obj_delete(mark);
    }
    update_art(m, data);
}

static void update_mic(const ds_model_t *m)
{
    ds_topic_view_t view = ds_ui_topic_view(m, DS_T_MIC);
    const ds_mic_t *mic = ds_model_mic(m, "mic");
    s_music.mic_ok = mic != NULL && (view == DS_VIEW_DATA || view == DS_VIEW_STALE);
    /* While an action is in progress its result sets the position, not the topic. */
    if (!s_music.pending[SLOT_MIC].busy) {
        set_mic_checked(s_music.mic_ok && !mic->muted);
    }
    refresh_mic_text();
}

static void on_root_delete(lv_event_t *e)
{
    (void)e;
    /* Pending actions cancelled: the result will not reach the removed screen. */
    for (int i = 0; i < SLOT__COUNT; i++) {
        if (s_music.pending[i].busy && s_music.pending[i].id != 0) {
            ds_ui_cancel(s_music.pending[i].id);
        }
    }
    drop_art();
    memset(&s_music, 0, sizeof(s_music));
}

static void create(lv_obj_t *tile)
{
    memset(&s_music, 0, sizeof(s_music));
    lv_obj_t *root = plain_box(tile);
    lv_obj_set_size(root, LV_PCT(100), LV_PCT(100));
    lv_obj_set_style_pad_all(root, DS_SCR_MUSIC_PAD, 0);
    lv_obj_set_overflow_visible(root, true);
    lv_obj_add_event_cb(root, on_root_delete, LV_EVENT_DELETE, NULL);
    s_music.root = root;

    build_art(root);
    build_info(root);
    set_text_or_hide(s_music.title, NULL);
    set_text_or_hide(s_music.artist, NULL);
    set_text_or_hide(s_music.album, NULL);
    refresh_mic_text();
    refresh_controls();
}

static void update(const ds_model_t *m, ds_slot_mask_t changed)
{
    if (s_music.root == NULL || m == NULL) {
        return;
    }
    bool session = (changed & ds_model_mask(m, "session")) != 0;
    if (session || (changed & ds_model_mask(m, "media")) != 0) {
        update_media(m);
    }
    if (session || (changed & ds_model_mask(m, "mic")) != 0) {
        update_mic(m);
    }
    refresh_controls();
}

static const ds_screen_ops_t s_ops = {create, update, k_topics};

const ds_screen_ops_t *ds_scr_music_ops(void)
{
    return &s_ops;
}

lv_obj_t *ds_scr_music_button(ds_scr_music_button_t b)
{
    if ((unsigned)b > (unsigned)DS_SCR_MUSIC_NEXT) {
        return NULL;
    }
    return s_music.buttons[b];
}

lv_obj_t *ds_scr_music_mic_switch(void)
{
    return s_music.mic_switch;
}

bool ds_scr_music_has_art(void)
{
    return s_music.art != NULL;
}

lv_obj_t *ds_scr_music_art_image(void)
{
    return s_music.art_img;
}
