/*
 * Widget "macros": favourite macros and the "Wszystkie" tile with a full-screen popup of all
 * macros (ported from the Macros screen). The grid and the popup are rebuilt when the topic
 * changes; with only running and last_run changed the state is updated in place.
 *
 * Pending actions are kept by macro id in the widget's state, so they survive a rebuild and
 * closing the popup; only destroying the widget cancels them. Results come back with the
 * request number in user: live widgets are listed in s_macros (several may be placed) and a
 * result is taken by the one holding that number. The popup is the one window (ds_modal):
 * its tiles' handlers carry the state and are detached by the window's close callback, which
 * runs for every close reason (a tap, a lock, a new layout, the widget's destroy).
 */
#include "ui/w_macros.h"

#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "assets/ds_fonts.h"
#include "assets/ds_icons.h"
#include "cJSON.h"
#include "model/ds_text.h"
#include "model/ds_topics.h"
#include "ui/ds_fmt.h"
#include "ui/ds_macro_look.h"
#include "ui/ds_modal.h"
#include "ui/ds_theme.h"
#include "ui/ds_ui.h"
#include "ui/ds_widgets.h"
#include "ui/scr_util.h"
#include "ui/w_generic.h"

/* Grid of favourites: gap, tile height limits, two columns from this width. */
#define W_MACROS_GAP 16
#define W_MACROS_ROW_MIN 72
#define W_MACROS_ROW_MAX 120
#define W_MACROS_TWO_COLS_W 500
/* Tile look: the former screen's, compact below this height or width. */
#define W_MACROS_ICON 56
#define W_MACROS_GO 44
#define W_MACROS_C_ICON 40
#define W_MACROS_C_GO 32
#define W_MACROS_C_MAX_H 84
#define W_MACROS_C_MAX_W 300
/* Background of a pressed button. */
#define W_MACROS_C_PRESSED 0xf1e8dd

/* "Wszystkie" popup: 6 columns in a full-screen window with a 16 px margin (118 px). */
#define W_MACROS_BOARD_COLS 6
#define W_MACROS_BOARD_GAP 12
#define W_MACROS_BOARD_TILE_W                                                                      \
    ((DS_UI_SCREEN_W - 2 * 16 - (W_MACROS_BOARD_COLS - 1) * W_MACROS_BOARD_GAP) /                  \
     W_MACROS_BOARD_COLS)
#define W_MACROS_BOARD_TILE_H 120
#define W_MACROS_BOARD_ICON 64
#define W_MACROS_BOARD_NAME_LINES 2

typedef struct {
    char id[DS_STR_MACRO_ID]; /* empty: free */
    uint32_t token;
    uint32_t action_id;
} pending_t;

/* Macro tile: id, name and look (a change of any of them is a rebuild) plus running. */
typedef struct {
    char id[DS_STR_MACRO_ID];
    char label[DS_STR_NAME];
    const char *glyph;
    uint32_t color;
    bool running;
} tile_t;

typedef struct w_macros {
    struct w_macros *next; /* the list of live widgets (action results) */
    char topic[DS_STR_TOPIC];
    /* Geometry from the box: columns, favourites that fit, tile metrics. */
    int32_t w, h;
    int32_t cols;
    uint8_t max_favs;
    lv_obj_t *root; /* the box's only child, user data: this state */
    lv_obj_t *grid;
    lv_obj_t *buttons[DS_MAX_FAVORITES];
    tile_t favs[DS_MAX_FAVORITES];
    /* State row other than "in progress": text and colors from the last run. */
    char status[DS_MAX_FAVORITES][DS_STR_SHORT + 32];
    uint32_t status_color[DS_MAX_FAVORITES];
    uint32_t dot_color[DS_MAX_FAVORITES];
    int32_t go_size[DS_MAX_FAVORITES];
    uint8_t n;
    /* "Wszystkie" tile (NULL: no macros) and the number of macros in the topic. */
    lv_obj_t *all;
    uint8_t total;
    /* The popup: content NULL when closed (zeroed by the window's close callback). */
    struct {
        lv_obj_t *content;
        lv_obj_t *grid;
        lv_obj_t *tiles[DS_MAX_MACROS];
        tile_t look[DS_MAX_MACROS];
        uint8_t n;
    } board;
    pending_t pending[DS_MAX_MACROS];
} w_macros_t;

/* Live widgets (part of the ds_ui singleton's widgets) and request numbers. */
static w_macros_t *s_macros;
static uint32_t s_macro_tokens;

/* --- Helpers ---------------------------------------------------------------------------- */

static uint8_t macro_count(const ds_macros_t *ms)
{
    return ms->n_macros < DS_MAX_MACROS ? ms->n_macros : DS_MAX_MACROS;
}

static const ds_macro_t *find_macro(const ds_macros_t *ms, const char *id)
{
    uint8_t n = macro_count(ms);
    for (uint8_t i = 0; i < n; i++) {
        if (strcmp(ms->macros[i].id, id) == 0) {
            return &ms->macros[i];
        }
    }
    return NULL;
}

static void tile_from(tile_t *t, const ds_macro_t *mac)
{
    ds_text_copy(t->id, sizeof(t->id), mac->id);
    ds_text_copy(t->label, sizeof(t->label), mac->label);
    ds_macro_look(mac, &t->glyph, &t->color);
    t->running = mac->running;
}

static bool same_look(const tile_t *a, const tile_t *b)
{
    return strcmp(a->id, b->id) == 0 && strcmp(a->label, b->label) == 0 &&
           strcmp(a->glyph, b->glyph) == 0 && a->color == b->color;
}

static const char *title_of(const tile_t *t)
{
    return t->label[0] != '\0' ? t->label : t->id;
}

static pending_t *find_pending(w_macros_t *st, const char *id)
{
    for (int i = 0; i < DS_MAX_MACROS; i++) {
        if (st->pending[i].id[0] != '\0' && strcmp(st->pending[i].id, id) == 0) {
            return &st->pending[i];
        }
    }
    return NULL;
}

/* Macro name from the current topic; without a name or without the macro, the id. */
static const char *label_of(const w_macros_t *st, const char *id)
{
    const ds_model_t *m = ds_ui_model();
    const ds_macros_t *ms = m != NULL ? ds_model_macros(m, st->topic) : NULL;
    const ds_macro_t *mac = ms != NULL ? find_macro(ms, id) : NULL;
    return mac != NULL && mac->label[0] != '\0' ? mac->label : id;
}

/*
 * Favourites from the topic: with favorites_present the ids from the list that are present
 * in macros (in list order, without empty ones and repeats), otherwise (older daemon) the
 * first macros; at most max of them.
 */
static uint8_t resolve_favorites(const ds_macros_t *ms, uint8_t max,
                                 const ds_macro_t *out[DS_MAX_FAVORITES])
{
    uint8_t k = 0;
    if (!ms->favorites_present) {
        uint8_t n = macro_count(ms);
        for (uint8_t i = 0; i < n && k < max; i++) {
            out[k++] = &ms->macros[i];
        }
        return k;
    }
    uint8_t nf = ms->n_favorites < DS_MAX_FAVORITES ? ms->n_favorites : DS_MAX_FAVORITES;
    for (uint8_t f = 0; f < nf && k < max; f++) {
        const char *id = ms->favorites[f];
        const ds_macro_t *mac = id[0] != '\0' ? find_macro(ms, id) : NULL;
        bool dup = false;
        for (uint8_t j = 0; j < k && mac != NULL; j++) {
            dup = dup || out[j] == mac;
        }
        if (mac != NULL && !dup) {
            out[k++] = mac;
        }
    }
    return k;
}

/* --- "In progress" state ----------------------------------------------------------------- */

/*
 * Icon slot (child 0): while in progress the icon is hidden and in its place a loading
 * spinner in the macro color (child 1).
 */
static void slot_busy(lv_obj_t *slot, bool busy, uint32_t color, int32_t size, int32_t arc)
{
    lv_obj_t *icon = lv_obj_get_child(slot, 0);
    lv_obj_t *spinner = lv_obj_get_child(slot, 1);
    lv_obj_set_hidden(icon, busy);
    if (busy && spinner == NULL) {
        lv_color_t c = lv_color_hex(color);
        spinner = lv_spinner_create(slot);
        lv_obj_set_size(spinner, size, size);
        lv_obj_center(spinner);
        lv_obj_set_style_arc_width(spinner, arc, LV_PART_MAIN);
        lv_obj_set_style_arc_width(spinner, arc, LV_PART_INDICATOR);
        lv_obj_set_style_arc_color(spinner, c, LV_PART_MAIN);
        lv_obj_set_style_arc_opa(spinner, LV_OPA_20, LV_PART_MAIN);
        lv_obj_set_style_arc_color(spinner, c, LV_PART_INDICATOR);
    } else if (!busy && spinner != NULL) {
        lv_obj_delete(spinner);
    }
}

static void set_disabled(lv_obj_t *obj, bool disabled)
{
    if (disabled) {
        lv_obj_add_state(obj, LV_STATE_DISABLED);
    } else {
        lv_obj_remove_state(obj, LV_STATE_DISABLED);
    }
}

/* Children of a favourite: 0 icon, 1 column (name, state row), 2 "run" slot. */
static void set_button_busy(w_macros_t *st, uint8_t i, bool busy)
{
    lv_obj_t *btn = st->buttons[i];
    if (btn == NULL) {
        return;
    }
    set_disabled(btn, busy);
    /* State row: dot and text ("w trakcie…" or the last run). */
    lv_obj_t *row = lv_obj_get_child(lv_obj_get_child(btn, 1), 1);
    lv_obj_set_style_bg_color(lv_obj_get_child(row, 0),
                              lv_color_hex(busy ? DS_C_ACCENT : st->dot_color[i]), 0);
    lv_obj_t *text = lv_obj_get_child(row, 1);
    lv_label_set_text(text, busy ? "w trakcie…" : st->status[i]);
    lv_obj_set_style_text_color(text,
                                lv_color_hex(busy ? DS_C_ACCENT_DARK : st->status_color[i]), 0);
    slot_busy(lv_obj_get_child(btn, 2), busy, st->favs[i].color, st->go_size[i] - 8, 4);
}

/* Children of a popup tile: 0 icon slot, 1 name. */
static void set_tile_busy(w_macros_t *st, uint8_t i, bool busy)
{
    lv_obj_t *t = st->board.tiles[i];
    if (t == NULL) {
        return;
    }
    set_disabled(t, busy);
    slot_busy(lv_obj_get_child(t, 0), busy, st->board.look[i].color, W_MACROS_BOARD_ICON - 8,
              6);
}

static void refresh_busy(w_macros_t *st)
{
    for (uint8_t i = 0; i < st->n; i++) {
        const tile_t *t = &st->favs[i];
        set_button_busy(st, i, t->running || find_pending(st, t->id) != NULL);
    }
    for (uint8_t i = 0; i < st->board.n; i++) {
        const tile_t *t = &st->board.look[i];
        set_tile_busy(st, i, t->running || find_pending(st, t->id) != NULL);
    }
}

/* --- Action result ------------------------------------------------------------------------ */

/* Result with a text field (standup) in a window titled with the macro name. */
static void show_text(const char *title, const char *text)
{
    lv_obj_t *content = ds_modal_open(title);
    if (content == NULL) {
        return;
    }
    lv_obj_t *l = ds_scr_label(content, &ds_font_16, DS_C_TEXT, text);
    lv_obj_set_width(l, LV_PCT(100));
    lv_label_set_long_mode(l, LV_LABEL_LONG_MODE_WRAP);
    lv_obj_set_style_text_line_space(l, 4, 0);
}

/* First step error from the macro result {"ok": false, "steps": [...]} as a notification. */
static void report_failed_steps(const char *title, const cJSON *result)
{
    const cJSON *steps = cJSON_GetObjectItemCaseSensitive(result, "steps");
    const char *message = NULL;
    const cJSON *step = NULL;
    cJSON_ArrayForEach(step, steps)
    {
        const cJSON *err = cJSON_GetObjectItemCaseSensitive(step, "error");
        if (!cJSON_IsObject(err)) {
            continue;
        }
        const cJSON *msg = cJSON_GetObjectItemCaseSensitive(err, "message");
        const cJSON *code = cJSON_GetObjectItemCaseSensitive(err, "code");
        if (cJSON_IsString(msg) && msg->valuestring[0] != '\0') {
            message = msg->valuestring;
        } else if (cJSON_IsString(code)) {
            message = code->valuestring;
        }
        if (message != NULL) {
            break;
        }
    }
    char buf[DS_STR_NAME + DS_STR_TEXT + 2];
    char text[DS_STR_TEXT];
    ds_text_copy(text, sizeof(text), message != NULL ? message : "błąd kroku");
    snprintf(buf, sizeof(buf), "%s: %s", title, text);
    ds_ui_error(buf);
}

static void handle_result(const char *title, const ds_action_result_t *res)
{
    if (!res->ok) {
        ds_ui_error(ds_ui_action_error_text(res));
        return;
    }
    if (res->result_json == NULL) {
        return;
    }
    cJSON *result = cJSON_Parse(res->result_json);
    if (!cJSON_IsObject(result)) {
        cJSON_Delete(result);
        return;
    }
    const cJSON *text = cJSON_GetObjectItemCaseSensitive(result, "text");
    const cJSON *ok = cJSON_GetObjectItemCaseSensitive(result, "ok");
    if (cJSON_IsString(text)) {
        /* Standup: text into the window (results of other macros have no text field). */
        show_text(title, text->valuestring);
    } else if (cJSON_IsFalse(ok)) {
        report_failed_steps(title, result);
    }
    cJSON_Delete(result);
}

static void on_result(void *user, const ds_action_result_t *res)
{
    uint32_t token = (uint32_t)(uintptr_t)user;
    w_macros_t *st = NULL;
    pending_t *p = NULL;
    for (w_macros_t *w = s_macros; w != NULL && p == NULL; w = w->next) {
        for (int i = 0; i < DS_MAX_MACROS; i++) {
            if (w->pending[i].id[0] != '\0' && w->pending[i].token == token) {
                st = w;
                p = &w->pending[i];
                break;
            }
        }
    }
    if (p == NULL) {
        return; /* the widget is gone (its actions were cancelled) */
    }
    char id[DS_STR_MACRO_ID];
    ds_text_copy(id, sizeof(id), p->id);
    *p = (pending_t){0};
    refresh_busy(st);
    char title[DS_STR_NAME];
    ds_text_copy(title, sizeof(title), label_of(st, id));
    handle_result(title, res);
}

/* macro.run {id} for favourites and the popup; already queued or the queue full: nothing. */
static void run_macro(w_macros_t *st, const char *id)
{
    if (find_pending(st, id) != NULL) {
        return;
    }
    pending_t *p = NULL;
    for (int k = 0; k < DS_MAX_MACROS && p == NULL; k++) {
        if (st->pending[k].id[0] == '\0') {
            p = &st->pending[k];
        }
    }
    char *json = p != NULL ? ds_scr_params1("id", id) : NULL;
    if (json == NULL) {
        return;
    }
    /* "In progress" before sending: the result may arrive at once (without a connection). */
    ds_text_copy(p->id, sizeof(p->id), id);
    p->token = ++s_macro_tokens;
    p->action_id = 0;
    uint32_t token = p->token;
    refresh_busy(st);
    uint32_t action_id = ds_ui_action("macro.run", json, on_result, (void *)(uintptr_t)token);
    cJSON_free(json);
    if (p->id[0] != '\0' && p->token == token) {
        p->action_id = action_id;
    }
}

static void on_fav_clicked(lv_event_t *e)
{
    w_macros_t *st = lv_event_get_user_data(e);
    lv_obj_t *btn = lv_event_get_current_target_obj(e);
    uint8_t i = (uint8_t)(uintptr_t)lv_obj_get_user_data(btn);
    if (i >= st->n || st->buttons[i] != btn || st->favs[i].running) {
        return;
    }
    char id[DS_STR_MACRO_ID];
    ds_text_copy(id, sizeof(id), st->favs[i].id);
    run_macro(st, id);
}

/* --- "Wszystkie" popup ------------------------------------------------------------------- */

static void on_board_clicked(lv_event_t *e);

/* Window close callback (any reason): the tiles are deleted asynchronously, so they lose
 * their handlers (which carry the state) now, and the popup is forgotten. */
static void on_board_closed(void *user)
{
    w_macros_t *st = user;
    for (uint8_t i = 0; i < st->board.n; i++) {
        if (st->board.tiles[i] != NULL) {
            lv_obj_remove_event_cb_with_user_data(st->board.tiles[i], on_board_clicked, st);
        }
    }
    memset(&st->board, 0, sizeof(st->board));
}

static void on_board_clicked(lv_event_t *e)
{
    w_macros_t *st = lv_event_get_user_data(e);
    lv_obj_t *tile = lv_event_get_current_target_obj(e);
    uint8_t i = (uint8_t)(uintptr_t)lv_obj_get_user_data(tile);
    /* Only a tile of the current popup (an index after a rebuild may be another macro). */
    if (i >= st->board.n || st->board.tiles[i] != tile) {
        return;
    }
    const tile_t *t = &st->board.look[i];
    if (t->running || find_pending(st, t->id) != NULL) {
        return;
    }
    char id[DS_STR_MACRO_ID];
    ds_text_copy(id, sizeof(id), t->id);
    /* First close (forgets the popup, content removed asynchronously), then the action. */
    ds_modal_close();
    run_macro(st, id);
}

/* Popup tile: 64 px icon (spinner while in progress), name below it on two lines. */
static void board_tile(w_macros_t *st, uint8_t i)
{
    const tile_t *look = &st->board.look[i];
    lv_obj_t *t = lv_button_create(st->board.grid);
    lv_obj_remove_style_all(t);
    lv_obj_add_style(t, &ds_style_card, 0);
    lv_obj_set_size(t, W_MACROS_BOARD_TILE_W, W_MACROS_BOARD_TILE_H);
    /* Name across the full tile width: 10 + icon 64 + 6 + two lines 40 = 120. */
    lv_obj_set_style_pad_hor(t, 0, 0);
    lv_obj_set_style_pad_top(t, 10, 0);
    lv_obj_set_style_pad_bottom(t, 0, 0);
    lv_obj_set_style_pad_row(t, 6, 0);
    lv_obj_set_style_bg_color(t, lv_color_hex(W_MACROS_C_PRESSED), LV_STATE_PRESSED);
    lv_obj_set_scrollable(t, false);
    lv_obj_set_flex_flow(t, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_flex_align(t, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_set_user_data(t, (void *)(uintptr_t)i);
    lv_obj_add_event_cb(t, on_board_clicked, LV_EVENT_CLICKED, st);
    st->board.tiles[i] = t;

    lv_obj_t *slot = ds_scr_box(t);
    lv_obj_set_size(slot, W_MACROS_BOARD_ICON, W_MACROS_BOARD_ICON);
    lv_obj_set_overflow_visible(slot, true);
    ds_source_icon_create(slot, look->glyph, look->color, W_MACROS_BOARD_ICON);

    /* At most two lines, then an ellipsis (DOTS needs a fixed height). */
    lv_obj_t *name = ds_scr_label(t, &ds_font_16, DS_C_TEXT, title_of(look));
    lv_obj_set_size(name, LV_PCT(100),
                    W_MACROS_BOARD_NAME_LINES * lv_font_get_line_height(&ds_font_16));
    lv_obj_set_style_text_align(name, LV_TEXT_ALIGN_CENTER, 0);
    lv_label_set_long_mode(name, LV_LABEL_LONG_MODE_DOTS);
}

static bool board_same_layout(const w_macros_t *st, const ds_macros_t *ms)
{
    uint8_t n = macro_count(ms);
    if (st->board.grid == NULL || n != st->board.n) {
        return false;
    }
    for (uint8_t i = 0; i < n; i++) {
        tile_t t;
        tile_from(&t, &ms->macros[i]);
        if (!same_look(&t, &st->board.look[i])) {
            return false;
        }
    }
    return true;
}

/* Content of the open popup from the topic; without an open popup it does nothing. */
static void build_board(w_macros_t *st, const ds_model_t *m)
{
    lv_obj_t *content = st->board.content;
    if (content == NULL || m == NULL) {
        return;
    }
    ds_wg_state_t state = ds_wg_state(m, st->topic);
    const ds_macros_t *ms = ds_model_macros(m, st->topic);
    bool data = ms != NULL && (state == DS_WG_DATA || state == DS_WG_STALE);
    if (data && board_same_layout(st, ms)) {
        for (uint8_t i = 0; i < st->board.n; i++) {
            st->board.look[i].running = ms->macros[i].running;
        }
        refresh_busy(st);
        return;
    }

    /* A rebuild keeps the scroll position. */
    int32_t scroll_y = lv_obj_get_scroll_y(content);
    lv_obj_clean(content);
    st->board.grid = NULL;
    memset(st->board.tiles, 0, sizeof(st->board.tiles));
    st->board.n = 0;

    ds_topic_t t;
    if (state == DS_WG_UNAVAILABLE && ds_topic_from_name(st->topic, &t)) {
        ds_ui_unavailable_card(content, m, t, "Makra");
        return;
    }
    if (!data) {
        return;
    }
    if (ms->n_macros == 0) {
        ds_scr_label(content, &ds_font_20, DS_C_MUTED, "Brak makr w configu");
        return;
    }

    lv_obj_t *grid = ds_scr_box(content);
    lv_obj_set_width(grid, LV_PCT(100));
    lv_obj_set_flex_flow(grid, LV_FLEX_FLOW_ROW_WRAP);
    lv_obj_set_style_pad_column(grid, W_MACROS_BOARD_GAP, 0);
    lv_obj_set_style_pad_row(grid, W_MACROS_BOARD_GAP, 0);
    st->board.grid = grid;

    uint8_t n = macro_count(ms);
    for (uint8_t i = 0; i < n; i++) {
        tile_from(&st->board.look[i], &ms->macros[i]);
        st->board.n = (uint8_t)(i + 1);
        board_tile(st, i);
    }
    refresh_busy(st);
    if (scroll_y > 0) {
        lv_obj_update_layout(content);
        lv_obj_scroll_to_y(content, scroll_y, LV_ANIM_OFF);
    }
}

static void on_all_clicked(lv_event_t *e)
{
    w_macros_t *st = lv_event_get_user_data(e);
    lv_obj_t *content = ds_modal_open_full("Makra");
    if (content == NULL) {
        return;
    }
    ds_modal_set_on_close(on_board_closed, st);
    st->board.content = content;
    build_board(st, ds_ui_model());
}

/* --- Favourites --------------------------------------------------------------------------- */

/* Text and colors of the state row from the last run (without "in progress"). */
static void remember_status(w_macros_t *st, uint8_t i, const ds_macro_t *mac, int32_t off)
{
    const ds_macro_last_run_t *lr = &mac->last_run;
    char *text = st->status[i];
    size_t cap = sizeof(st->status[i]);
    st->dot_color[i] = DS_C_MUTED;
    st->status_color[i] = DS_C_MUTED;
    if (!lr->present) {
        snprintf(text, cap, "%s", "nie uruchamiano");
    } else if (lr->ok) {
        char when[24];
        ds_fmt_when(lr->at, off, when, sizeof(when));
        st->dot_color[i] = DS_C_OK;
        snprintf(text, cap, "ok %s", when);
    } else {
        st->dot_color[i] = DS_C_DANGER;
        st->status_color[i] = DS_C_DANGER;
        snprintf(text, cap, "błąd: %s",
                 lr->error.present && lr->error.code[0] != '\0' ? lr->error.code : "failed");
    }
}

/* State row: dot and text; the content is set by set_button_busy. */
static void status_line(lv_obj_t *col)
{
    lv_obj_t *row = ds_scr_box(col);
    lv_obj_set_width(row, LV_PCT(100));
    lv_obj_set_flex_flow(row, LV_FLEX_FLOW_ROW);
    lv_obj_set_flex_align(row, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_column(row, 6, 0);
    lv_obj_t *dot = ds_scr_box(row);
    lv_obj_set_size(dot, 8, 8);
    lv_obj_set_style_radius(dot, LV_RADIUS_CIRCLE, 0);
    lv_obj_set_style_bg_opa(dot, LV_OPA_COVER, 0);
    lv_obj_t *l = ds_scr_label(row, &ds_font_16, DS_C_MUTED, "");
    lv_obj_set_flex_grow(l, 1);
    ds_scr_one_line(l);
}

/*
 * Grid tile: icon (child 0), column with the title (1) and a slot on the right (2: a colored
 * circle with a glyph). Returns the button, the column in *col_out, the slot's size in *go.
 */
static lv_obj_t *grid_button(w_macros_t *st, lv_obj_t **col_out, int32_t *go, const char *icon,
                             uint32_t color, const char *title, const char *slot_glyph,
                             int32_t w, int32_t h)
{
    bool compact = h < W_MACROS_C_MAX_H || w < W_MACROS_C_MAX_W;
    lv_obj_t *btn = lv_button_create(st->grid);
    lv_obj_remove_style_all(btn);
    lv_obj_add_style(btn, &ds_style_card, 0);
    lv_obj_set_size(btn, w, h);
    lv_obj_set_style_pad_hor(btn, compact ? 10 : 16, 0);
    lv_obj_set_style_pad_ver(btn, compact ? 6 : 14, 0);
    lv_obj_set_style_bg_color(btn, lv_color_hex(W_MACROS_C_PRESSED), LV_STATE_PRESSED);
    lv_obj_set_scrollable(btn, false);
    lv_obj_set_flex_flow(btn, LV_FLEX_FLOW_ROW);
    lv_obj_set_flex_align(btn, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_column(btn, compact ? 10 : 14, 0);

    ds_source_icon_create(btn, icon, color, compact ? W_MACROS_C_ICON : W_MACROS_ICON);

    lv_obj_t *col = ds_scr_box(btn);
    lv_obj_set_flex_grow(col, 1);
    lv_obj_set_flex_flow(col, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_style_pad_row(col, compact ? 2 : 4, 0);
    lv_obj_t *name = ds_scr_label(col, &ds_font_20, DS_C_TEXT, title);
    lv_obj_set_width(name, LV_PCT(100));
    lv_label_set_long_mode(name, LV_LABEL_LONG_MODE_DOTS);
    if (compact) {
        /* One line: a second one would not fit the tile. */
        ds_scr_one_line(name);
    }
    *col_out = col;

    *go = compact ? W_MACROS_C_GO : W_MACROS_GO;
    lv_obj_t *slot = ds_scr_box(btn);
    lv_obj_set_size(slot, *go, *go);
    lv_obj_set_style_radius(slot, LV_RADIUS_CIRCLE, 0);
    lv_obj_set_style_bg_opa(slot, LV_OPA_10, 0);
    lv_obj_set_style_bg_color(slot, lv_color_hex(color), 0);
    lv_obj_t *glyph = ds_scr_label(slot, &ds_icons_24, color, slot_glyph);
    lv_obj_center(glyph);
    return btn;
}

/* Favourites: name, state row and the "run" slot (spinner while in progress). */
static void favorite_button(w_macros_t *st, uint8_t i, int32_t w, int32_t h)
{
    const tile_t *t = &st->favs[i];
    lv_obj_t *col = NULL;
    lv_obj_t *btn = grid_button(st, &col, &st->go_size[i], t->glyph, t->color, title_of(t),
                                DS_ICON_PLAY, w, h);
    status_line(col);
    lv_obj_set_user_data(btn, (void *)(uintptr_t)i);
    lv_obj_add_event_cb(btn, on_fav_clicked, LV_EVENT_CLICKED, st);
    st->buttons[i] = btn;
}

/* "Wszystkie": number of macros on the second row, arrow in the slot. */
static void all_button(w_macros_t *st, int32_t w, int32_t h)
{
    lv_obj_t *col = NULL;
    int32_t go = 0;
    lv_obj_t *btn = grid_button(st, &col, &go, DS_ICON_APPS, DS_C_MUTED, "Wszystkie",
                                DS_ICON_CHEVRON, w, h);
    char text[32];
    snprintf(text, sizeof(text), "%u %s", (unsigned)st->total,
             ds_fmt_plural(st->total, "makro", "makra", "makr"));
    ds_scr_label_dots(col, &ds_font_16, DS_C_MUTED, text);
    lv_obj_add_event_cb(btn, on_all_clicked, LV_EVENT_CLICKED, st);
    st->all = btn;
}

/* The same favourites (look in this order) and number of macros: state in place is enough. */
static bool same_layout(const w_macros_t *st, const ds_macros_t *ms,
                        const ds_macro_t *const *favs, uint8_t n)
{
    if (st->grid == NULL || n != st->n || macro_count(ms) != st->total) {
        return false;
    }
    for (uint8_t i = 0; i < n; i++) {
        tile_t t;
        tile_from(&t, favs[i]);
        if (!same_look(&t, &st->favs[i])) {
            return false;
        }
    }
    return true;
}

static void build(w_macros_t *st, const ds_model_t *m)
{
    ds_wg_state_t state = ds_wg_state(m, st->topic);
    const ds_macros_t *ms = ds_model_macros(m, st->topic);
    bool data = ms != NULL && (state == DS_WG_DATA || state == DS_WG_STALE);
    int32_t off = ds_fmt_offset_s(m);
    const ds_macro_t *favs[DS_MAX_FAVORITES] = {0};
    uint8_t n = data ? resolve_favorites(ms, st->max_favs, favs) : 0;
    if (data && same_layout(st, ms, favs, n)) {
        /* Only running and last_run changed: state rows and "in progress" in place. */
        for (uint8_t i = 0; i < n; i++) {
            st->favs[i].running = favs[i]->running;
            remember_status(st, i, favs[i], off);
        }
        refresh_busy(st);
        return;
    }

    lv_obj_clean(st->root);
    st->grid = NULL;
    st->all = NULL;
    memset(st->buttons, 0, sizeof(st->buttons));
    st->n = 0;
    st->total = 0;

    if (state == DS_WG_UNAVAILABLE) {
        ds_wg_unavailable_create(st->root, m, st->topic, "Makra");
        return;
    }
    if (!data) {
        return;
    }
    if (ms->n_macros == 0) {
        lv_obj_t *l = ds_scr_label(st->root, &ds_font_20, DS_C_MUTED, "Brak makr w configu");
        lv_obj_set_width(l, LV_PCT(100));
        lv_obj_set_style_text_align(l, LV_TEXT_ALIGN_CENTER, 0);
        lv_label_set_long_mode(l, LV_LABEL_LONG_MODE_WRAP);
        lv_obj_center(l);
        return;
    }

    lv_obj_t *grid = ds_scr_box(st->root);
    lv_obj_set_size(grid, LV_PCT(100), LV_PCT(100));
    lv_obj_set_flex_flow(grid, LV_FLEX_FLOW_ROW_WRAP);
    lv_obj_set_style_pad_column(grid, W_MACROS_GAP, 0);
    lv_obj_set_style_pad_row(grid, W_MACROS_GAP, 0);
    /* Favourites and "Wszystkie" in the vertical middle. */
    lv_obj_set_flex_align(grid, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    st->grid = grid;
    st->total = macro_count(ms);

    int32_t tiles = n + 1;
    int32_t rows = (tiles + st->cols - 1) / st->cols;
    int32_t h = (st->h - W_MACROS_GAP * (rows - 1)) / rows;
    if (h > W_MACROS_ROW_MAX) {
        h = W_MACROS_ROW_MAX;
    }
    int32_t w = (st->w - W_MACROS_GAP * (st->cols - 1)) / st->cols;

    for (uint8_t i = 0; i < n; i++) {
        tile_from(&st->favs[i], favs[i]);
        remember_status(st, i, favs[i], off);
        st->n = (uint8_t)(i + 1);
        favorite_button(st, i, w, h);
    }
    all_button(st, w, h);
    refresh_busy(st);
}

/* --- Widget -------------------------------------------------------------------------- */

static void *macros_create(lv_obj_t *parent, const ds_layout_t *l, const ds_layout_widget_t *cfg)
{
    w_macros_t *st = calloc(1, sizeof(*st));
    if (st == NULL) {
        return NULL;
    }
    const char *topic = ds_layout_widget_topic(l, cfg, 0);
    snprintf(st->topic, sizeof(st->topic), "%s", topic != NULL ? topic : "");
    st->w = ds_wg_box_w(parent);
    st->h = ds_wg_box_h(parent);
    st->cols = st->w >= W_MACROS_TWO_COLS_W ? 2 : 1;
    int32_t rows = (st->h + W_MACROS_GAP) / (W_MACROS_ROW_MIN + W_MACROS_GAP);
    int32_t slots = (rows > 0 ? rows : 1) * st->cols;
    st->max_favs = (uint8_t)(slots - 1 < DS_MAX_FAVORITES ? slots - 1 : DS_MAX_FAVORITES);

    st->root = ds_scr_box(parent);
    lv_obj_set_size(st->root, st->w, st->h);
    lv_obj_set_user_data(st->root, st);
    st->next = s_macros;
    s_macros = st;
    return st;
}

static void macros_update(void *state, const ds_model_t *m, ds_slot_mask_t changed)
{
    w_macros_t *st = state;
    if (st == NULL || !ds_model_changed(m, changed, st->topic)) {
        return;
    }
    build(st, m);
    build_board(st, m);
}

static void macros_destroy(void *state)
{
    w_macros_t *st = state;
    if (st == NULL) {
        return;
    }
    /* The popup goes with the widget (its close callback detaches the tiles). */
    if (st->board.content != NULL) {
        ds_modal_close();
    }
    for (w_macros_t **p = &s_macros; *p != NULL; p = &(*p)->next) {
        if (*p == st) {
            *p = st->next;
            break;
        }
    }
    /* Pending actions cancelled: their results will not come. */
    for (int i = 0; i < DS_MAX_MACROS; i++) {
        if (st->pending[i].id[0] != '\0' && st->pending[i].action_id != 0) {
            ds_ui_cancel(st->pending[i].action_id);
        }
    }
    free(st);
}

static const ds_widget_type_t k_type = {"macros", 2, 2, macros_create, macros_update,
                                        macros_destroy, NULL};

const ds_widget_type_t *ds_w_macros_type(void)
{
    return &k_type;
}

/* --- For tests ---------------------------------------------------------------------- */

static w_macros_t *state_of(lv_obj_t *box)
{
    lv_obj_t *root = box != NULL ? lv_obj_get_child(box, 0) : NULL;
    return root != NULL ? lv_obj_get_user_data(root) : NULL;
}

lv_obj_t *ds_w_macros_button(lv_obj_t *box, const char *id)
{
    w_macros_t *st = state_of(box);
    if (st == NULL || id == NULL) {
        return NULL;
    }
    for (uint8_t i = 0; i < st->n; i++) {
        if (strcmp(st->favs[i].id, id) == 0) {
            return st->buttons[i];
        }
    }
    return NULL;
}

lv_obj_t *ds_w_macros_all_button(lv_obj_t *box)
{
    w_macros_t *st = state_of(box);
    return st != NULL ? st->all : NULL;
}

lv_obj_t *ds_w_macros_board_tile(lv_obj_t *box, const char *id)
{
    w_macros_t *st = state_of(box);
    if (st == NULL || id == NULL || st->board.content == NULL) {
        return NULL;
    }
    for (uint8_t i = 0; i < st->board.n; i++) {
        if (strcmp(st->board.look[i].id, id) == 0) {
            return st->board.tiles[i];
        }
    }
    return NULL;
}
