/*
 * Macros screen: favorite macros in a two-column grid and a "Wszystkie" (All) tile
 * that opens a full-screen popup with tiles of all macros. The screen
 * and popup are rebuilt when the macros topic changes (on running
 * and last_run alone only the state in place). Pending actions are kept by macro id
 * in a shared array, so they survive a rebuild and closing the popup;
 * only removing the screen cancels them.
 */
#include "scr_macros.h"

#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "assets/ds_fonts.h"
#include "assets/ds_icons.h"
#include "cJSON.h"
#include "model/ds_text.h"
#include "ui/ds_fmt.h"
#include "ui/ds_macro_look.h"
#include "ui/ds_modal.h"
#include "ui/ds_theme.h"
#include "ui/ds_widgets.h"

#define DS_SCR_MACROS_PAD 16
#define DS_SCR_MACROS_GAP 16
#define DS_SCR_MACROS_COLS 2
#define DS_SCR_MACROS_ROW_MIN 84
#define DS_SCR_MACROS_ROW_MAX 120
#define DS_SCR_MACROS_ICON 56
#define DS_SCR_MACROS_GO 44
/* Background of a pressed button. */
#define DS_SCR_MACROS_C_PRESSED 0xf1e8dd

/* "Wszystkie" popup: 6 columns in a full-screen window with a 16 px margin (118 px). */
#define DS_SCR_MACROS_BOARD_COLS 6
#define DS_SCR_MACROS_BOARD_GAP 12
#define DS_SCR_MACROS_BOARD_TILE_W                                                                 \
    ((DS_UI_SCREEN_W - 2 * 16 - (DS_SCR_MACROS_BOARD_COLS - 1) * DS_SCR_MACROS_BOARD_GAP) /        \
     DS_SCR_MACROS_BOARD_COLS)
#define DS_SCR_MACROS_BOARD_TILE_H 120
#define DS_SCR_MACROS_BOARD_ICON 64
#define DS_SCR_MACROS_BOARD_NAME_LINES 2

static const char *const k_topics[] = {"macros", "session", NULL};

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

/* Part of the ds_ui singleton: objects and state of the current tile. */
static struct {
    lv_obj_t *root;
    lv_obj_t *grid;
    /* Favorites. */
    lv_obj_t *buttons[DS_MAX_FAVORITES];
    tile_t favs[DS_MAX_FAVORITES];
    /* State row other than "in progress": text and colors from the last run. */
    char status[DS_MAX_FAVORITES][DS_STR_SHORT + 32];
    uint32_t status_color[DS_MAX_FAVORITES];
    uint32_t dot_color[DS_MAX_FAVORITES];
    uint8_t n;
    /* "Wszystkie" tile (NULL: no macros) and the number of macros in the topic. */
    lv_obj_t *all;
    uint8_t total;
    /* "Wszystkie" popup: content NULL when closed (zeroed by the window close callback). */
    struct {
        lv_obj_t *content;
        lv_obj_t *grid;
        lv_obj_t *tiles[DS_MAX_MACROS];
        tile_t look[DS_MAX_MACROS];
        uint8_t n;
    } board;
    pending_t pending[DS_MAX_MACROS];
} s_macros;

/* Request numbers grow throughout the program (also across successive screens). */
static uint32_t s_macros_tokens;

/* --- Helpers ---------------------------------------------------------------------------- */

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

static pending_t *find_pending(const char *id)
{
    for (int i = 0; i < DS_MAX_MACROS; i++) {
        if (s_macros.pending[i].id[0] != '\0' && strcmp(s_macros.pending[i].id, id) == 0) {
            return &s_macros.pending[i];
        }
    }
    return NULL;
}

/* Macro name from the current topic; without a name or without the macro, id. */
static const char *label_of(const char *id)
{
    const ds_model_t *m = ds_ui_model();
    const ds_macros_t *ms = m != NULL ? ds_model_macros(m, "macros") : NULL;
    const ds_macro_t *mac = ms != NULL ? find_macro(ms, id) : NULL;
    return mac != NULL && mac->label[0] != '\0' ? mac->label : id;
}

/*
 * Favorites from the topic: with favorites_present the ids from the list that are present in macros
 * (in list order, without empty ones and repeats), otherwise (older daemon)
 * the first three macros.
 */
static uint8_t resolve_favorites(const ds_macros_t *ms, const ds_macro_t *out[DS_MAX_FAVORITES])
{
    uint8_t k = 0;
    if (!ms->favorites_present) {
        uint8_t n = macro_count(ms);
        for (uint8_t i = 0; i < n && k < DS_MAX_FAVORITES; i++) {
            out[k++] = &ms->macros[i];
        }
        return k;
    }
    uint8_t nf = ms->n_favorites < DS_MAX_FAVORITES ? ms->n_favorites : DS_MAX_FAVORITES;
    for (uint8_t f = 0; f < nf; f++) {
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
 * Icon slot (child 0): while in progress the icon is hidden and in its place
 * a loading spinner in the macro color (child 1).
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

/* Children of a favorite: 0 icon, 1 column (name, state row), 2 "run" slot. */
static void set_button_busy(uint8_t i, bool busy)
{
    lv_obj_t *btn = s_macros.buttons[i];
    if (btn == NULL) {
        return;
    }
    set_disabled(btn, busy);
    /* State row: dot and text ("w trakcie…" or the last run). */
    lv_obj_t *row = lv_obj_get_child(lv_obj_get_child(btn, 1), 1);
    lv_obj_set_style_bg_color(lv_obj_get_child(row, 0),
                              lv_color_hex(busy ? DS_C_ACCENT : s_macros.dot_color[i]), 0);
    lv_obj_t *text = lv_obj_get_child(row, 1);
    lv_label_set_text(text, busy ? "w trakcie…" : s_macros.status[i]);
    lv_obj_set_style_text_color(
        text, lv_color_hex(busy ? DS_C_ACCENT_DARK : s_macros.status_color[i]), 0);
    slot_busy(lv_obj_get_child(btn, 2), busy, s_macros.favs[i].color, DS_SCR_MACROS_GO - 8, 4);
}

/* Children of a popup tile: 0 icon slot, 1 name. */
static void set_tile_busy(uint8_t i, bool busy)
{
    lv_obj_t *t = s_macros.board.tiles[i];
    if (t == NULL) {
        return;
    }
    set_disabled(t, busy);
    slot_busy(lv_obj_get_child(t, 0), busy, s_macros.board.look[i].color,
              DS_SCR_MACROS_BOARD_ICON - 8, 6);
}

static void refresh_busy(void)
{
    for (uint8_t i = 0; i < s_macros.n; i++) {
        const tile_t *t = &s_macros.favs[i];
        set_button_busy(i, t->running || find_pending(t->id) != NULL);
    }
    for (uint8_t i = 0; i < s_macros.board.n; i++) {
        const tile_t *t = &s_macros.board.look[i];
        set_tile_busy(i, t->running || find_pending(t->id) != NULL);
    }
}

/* --- Action result ------------------------------------------------------------------------ */

/* Result with a text field (standup) in a window with the macro name. */
static void show_text(const char *id, const char *text)
{
    lv_obj_t *content = ds_modal_open(label_of(id));
    if (content == NULL) {
        return;
    }
    lv_obj_t *l = label(content, &ds_font_16, DS_C_TEXT, text);
    lv_obj_set_width(l, LV_PCT(100));
    lv_label_set_long_mode(l, LV_LABEL_LONG_MODE_WRAP);
    lv_obj_set_style_text_line_space(l, 4, 0);
}

/* First step error from the macro result {"ok": false, "steps": [...]} as a notification. */
static void report_failed_steps(const char *id, const cJSON *result)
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
    char buf[DS_STR_NAME + DS_STR_TEXT];
    char text[DS_STR_TEXT];
    ds_text_copy(text, sizeof(text), message != NULL ? message : "błąd kroku");
    snprintf(buf, sizeof(buf), "%s: %s", label_of(id), text);
    ds_ui_error(buf);
}

static void handle_result(const char *id, const ds_action_result_t *res)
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
        show_text(id, text->valuestring);
    } else if (cJSON_IsFalse(ok)) {
        report_failed_steps(id, result);
    }
    cJSON_Delete(result);
}

static void on_result(void *user, const ds_action_result_t *res)
{
    uint32_t token = (uint32_t)(uintptr_t)user;
    pending_t *p = NULL;
    for (int i = 0; i < DS_MAX_MACROS; i++) {
        if (s_macros.pending[i].id[0] != '\0' && s_macros.pending[i].token == token) {
            p = &s_macros.pending[i];
        }
    }
    if (p == NULL || s_macros.root == NULL) {
        return; /* removed screen or a stale request */
    }
    char id[DS_STR_MACRO_ID];
    ds_text_copy(id, sizeof(id), p->id);
    *p = (pending_t){0};
    refresh_busy();
    handle_result(id, res);
}

/* macro.run {id} for favorites and the popup; macro already queued or queue full: nothing. */
static void run_macro(const char *id)
{
    if (find_pending(id) != NULL) {
        return;
    }
    pending_t *p = NULL;
    for (int k = 0; k < DS_MAX_MACROS && p == NULL; k++) {
        if (s_macros.pending[k].id[0] == '\0') {
            p = &s_macros.pending[k];
        }
    }
    if (p == NULL) {
        return;
    }
    cJSON *params = cJSON_CreateObject();
    char *json = NULL;
    if (params != NULL && cJSON_AddStringToObject(params, "id", id) != NULL) {
        json = cJSON_PrintUnformatted(params);
    }
    cJSON_Delete(params);
    if (json == NULL) {
        return;
    }
    /* "In progress" state before sending: the result may arrive immediately (without a connection). */
    ds_text_copy(p->id, sizeof(p->id), id);
    p->token = ++s_macros_tokens;
    p->action_id = 0;
    uint32_t token = p->token;
    refresh_busy();
    uint32_t action_id = ds_ui_action("macro.run", json, on_result, (void *)(uintptr_t)token);
    cJSON_free(json);
    if (p->id[0] != '\0' && p->token == token) {
        p->action_id = action_id;
    }
}

static void on_clicked(lv_event_t *e)
{
    uint8_t i = (uint8_t)(uintptr_t)lv_event_get_user_data(e);
    if (i >= s_macros.n || s_macros.buttons[i] != lv_event_get_current_target_obj(e) ||
        s_macros.favs[i].running) {
        return;
    }
    char id[DS_STR_MACRO_ID];
    ds_text_copy(id, sizeof(id), s_macros.favs[i].id);
    run_macro(id);
}

/* --- "Wszystkie" popup ------------------------------------------------------------------- */

/* Window close callback (any reason): the popup content is already invalid. */
static void on_board_closed(void *user)
{
    (void)user;
    memset(&s_macros.board, 0, sizeof(s_macros.board));
}

static void on_board_clicked(lv_event_t *e)
{
    uint8_t i = (uint8_t)(uintptr_t)lv_event_get_user_data(e);
    /* Only a tile of the current popup (an index after a rebuild may point to a different macro). */
    if (i >= s_macros.board.n || s_macros.board.tiles[i] != lv_event_get_current_target_obj(e)) {
        return;
    }
    const tile_t *t = &s_macros.board.look[i];
    if (t->running || find_pending(t->id) != NULL) {
        return;
    }
    char id[DS_STR_MACRO_ID];
    ds_text_copy(id, sizeof(id), t->id);
    /* First close (zeroes the popup, content removed asynchronously), then the action. */
    ds_modal_close();
    run_macro(id);
}

/* Popup tile: 64 px icon (spinner while in progress), name below it on two lines. */
static void board_tile(uint8_t i)
{
    const tile_t *look = &s_macros.board.look[i];
    lv_obj_t *t = lv_button_create(s_macros.board.grid);
    lv_obj_remove_style_all(t);
    lv_obj_add_style(t, &ds_style_card, 0);
    lv_obj_set_size(t, DS_SCR_MACROS_BOARD_TILE_W, DS_SCR_MACROS_BOARD_TILE_H);
    /* Name across the full tile width: 10 + icon 64 + 6 + two lines 40 = 120. */
    lv_obj_set_style_pad_hor(t, 0, 0);
    lv_obj_set_style_pad_top(t, 10, 0);
    lv_obj_set_style_pad_bottom(t, 0, 0);
    lv_obj_set_style_pad_row(t, 6, 0);
    lv_obj_set_style_bg_color(t, lv_color_hex(DS_SCR_MACROS_C_PRESSED), LV_STATE_PRESSED);
    lv_obj_set_scrollable(t, false);
    lv_obj_set_flex_flow(t, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_flex_align(t, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_add_event_cb(t, on_board_clicked, LV_EVENT_CLICKED, (void *)(uintptr_t)i);
    s_macros.board.tiles[i] = t;

    lv_obj_t *slot = plain_box(t);
    lv_obj_set_size(slot, DS_SCR_MACROS_BOARD_ICON, DS_SCR_MACROS_BOARD_ICON);
    lv_obj_set_overflow_visible(slot, true);
    ds_source_icon_create(slot, look->glyph, look->color, DS_SCR_MACROS_BOARD_ICON);

    /* At most two lines, then an ellipsis (DOTS needs a fixed height). */
    lv_obj_t *name = label(t, &ds_font_16, DS_C_TEXT, title_of(look));
    lv_obj_set_size(name, LV_PCT(100),
                    DS_SCR_MACROS_BOARD_NAME_LINES * lv_font_get_line_height(&ds_font_16));
    lv_obj_set_style_text_align(name, LV_TEXT_ALIGN_CENTER, 0);
    lv_label_set_long_mode(name, LV_LABEL_LONG_MODE_DOTS);
}

static bool board_same_layout(const ds_macros_t *ms)
{
    uint8_t n = macro_count(ms);
    if (s_macros.board.grid == NULL || n != s_macros.board.n) {
        return false;
    }
    for (uint8_t i = 0; i < n; i++) {
        tile_t t;
        tile_from(&t, &ms->macros[i]);
        if (!same_look(&t, &s_macros.board.look[i])) {
            return false;
        }
    }
    return true;
}

/* Content of the open popup from the topic; without an open popup it does nothing. */
static void build_board(const ds_model_t *m)
{
    lv_obj_t *content = s_macros.board.content;
    if (content == NULL || m == NULL) {
        return;
    }
    ds_topic_view_t view = ds_ui_topic_view(m, DS_T_MACROS);
    const ds_macros_t *ms = ds_model_macros(m, "macros");
    bool data = ms != NULL && (view == DS_VIEW_DATA || view == DS_VIEW_STALE);
    if (data && board_same_layout(ms)) {
        for (uint8_t i = 0; i < s_macros.board.n; i++) {
            s_macros.board.look[i].running = ms->macros[i].running;
        }
        refresh_busy();
        return;
    }

    /* A rebuild keeps the scroll position. */
    int32_t scroll_y = lv_obj_get_scroll_y(content);
    lv_obj_clean(content);
    s_macros.board.grid = NULL;
    memset(s_macros.board.tiles, 0, sizeof(s_macros.board.tiles));
    s_macros.board.n = 0;

    if (view == DS_VIEW_UNAVAILABLE) {
        ds_ui_unavailable_card(content, m, DS_T_MACROS, "Makra");
        return;
    }
    if (!data) {
        return;
    }
    if (ms->n_macros == 0) {
        label(content, &ds_font_20, DS_C_MUTED, "Brak makr w configu");
        return;
    }

    lv_obj_t *grid = plain_box(content);
    lv_obj_set_size(grid, LV_PCT(100), LV_SIZE_CONTENT);
    lv_obj_set_flex_flow(grid, LV_FLEX_FLOW_ROW_WRAP);
    lv_obj_set_style_pad_column(grid, DS_SCR_MACROS_BOARD_GAP, 0);
    lv_obj_set_style_pad_row(grid, DS_SCR_MACROS_BOARD_GAP, 0);
    s_macros.board.grid = grid;

    uint8_t n = macro_count(ms);
    for (uint8_t i = 0; i < n; i++) {
        tile_from(&s_macros.board.look[i], &ms->macros[i]);
        s_macros.board.n = (uint8_t)(i + 1);
        board_tile(i);
    }
    refresh_busy();
    if (scroll_y > 0) {
        lv_obj_update_layout(content);
        lv_obj_scroll_to_y(content, scroll_y, LV_ANIM_OFF);
    }
}

static void open_board(void)
{
    lv_obj_t *content = ds_modal_open_full("Makra");
    if (content == NULL) {
        return;
    }
    ds_modal_set_on_close(on_board_closed, NULL);
    s_macros.board.content = content;
    build_board(ds_ui_model());
}

static void on_all_clicked(lv_event_t *e)
{
    (void)e;
    open_board();
}

/* --- Favorites --------------------------------------------------------------------------- */

/* Text and colors of the state row from the last run (without "in progress"). */
static void remember_status(uint8_t i, const ds_macro_t *mac, int32_t off)
{
    const ds_macro_last_run_t *lr = &mac->last_run;
    char *text = s_macros.status[i];
    size_t cap = sizeof(s_macros.status[i]);
    s_macros.dot_color[i] = DS_C_MUTED;
    s_macros.status_color[i] = DS_C_MUTED;
    if (!lr->present) {
        snprintf(text, cap, "%s", "nie uruchamiano");
    } else if (lr->ok) {
        char when[24];
        ds_fmt_when(lr->at, off, when, sizeof(when));
        s_macros.dot_color[i] = DS_C_OK;
        snprintf(text, cap, "ok %s", when);
    } else {
        s_macros.dot_color[i] = DS_C_DANGER;
        s_macros.status_color[i] = DS_C_DANGER;
        snprintf(text, cap, "błąd: %s",
                 lr->error.present && lr->error.code[0] != '\0' ? lr->error.code : "failed");
    }
}

/* State row: dot and text; the content is set by set_button_busy. */
static void status_line(lv_obj_t *col)
{
    lv_obj_t *row = plain_box(col);
    lv_obj_set_size(row, LV_PCT(100), LV_SIZE_CONTENT);
    lv_obj_set_flex_flow(row, LV_FLEX_FLOW_ROW);
    lv_obj_set_flex_align(row, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_column(row, 6, 0);
    lv_obj_t *dot = plain_box(row);
    lv_obj_set_size(dot, 8, 8);
    lv_obj_set_style_radius(dot, LV_RADIUS_CIRCLE, 0);
    lv_obj_set_style_bg_opa(dot, LV_OPA_COVER, 0);
    lv_obj_t *l = label(row, &ds_font_16, DS_C_MUTED, "");
    lv_obj_set_flex_grow(l, 1);
    lv_label_set_long_mode(l, LV_LABEL_LONG_MODE_DOTS);
}

/*
 * Screen grid tile: icon (child 0), column with the title (1) and a slot
 * on the right (2: a colored circle with a glyph). Returns the button, the column in *col.
 */
static lv_obj_t *grid_button(lv_obj_t **col_out, const char *icon, uint32_t color,
                             const char *title, const char *slot_glyph, int32_t w, int32_t h)
{
    lv_obj_t *btn = lv_button_create(s_macros.grid);
    lv_obj_remove_style_all(btn);
    lv_obj_add_style(btn, &ds_style_card, 0);
    lv_obj_set_size(btn, w, h);
    lv_obj_set_style_pad_hor(btn, 16, 0);
    lv_obj_set_style_bg_color(btn, lv_color_hex(DS_SCR_MACROS_C_PRESSED), LV_STATE_PRESSED);
    lv_obj_set_scrollable(btn, false);
    lv_obj_set_flex_flow(btn, LV_FLEX_FLOW_ROW);
    lv_obj_set_flex_align(btn, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_column(btn, 14, 0);

    ds_source_icon_create(btn, icon, color, DS_SCR_MACROS_ICON);

    lv_obj_t *col = plain_box(btn);
    lv_obj_set_height(col, LV_SIZE_CONTENT);
    lv_obj_set_flex_grow(col, 1);
    lv_obj_set_flex_flow(col, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_style_pad_row(col, 4, 0);
    lv_obj_t *name = label(col, &ds_font_20, DS_C_TEXT, title);
    lv_obj_set_width(name, LV_PCT(100));
    lv_label_set_long_mode(name, LV_LABEL_LONG_MODE_DOTS);
    *col_out = col;

    lv_obj_t *go = plain_box(btn);
    lv_obj_set_size(go, DS_SCR_MACROS_GO, DS_SCR_MACROS_GO);
    lv_obj_set_style_radius(go, LV_RADIUS_CIRCLE, 0);
    lv_obj_set_style_bg_opa(go, LV_OPA_10, 0);
    lv_obj_set_style_bg_color(go, lv_color_hex(color), 0);
    lv_obj_t *glyph = label(go, &ds_icons_24, color, slot_glyph);
    lv_obj_center(glyph);
    return btn;
}

/* Favorites: name, state row and the "run" slot (spinner while in progress). */
static void favorite_button(uint8_t i, int32_t w, int32_t h)
{
    const tile_t *t = &s_macros.favs[i];
    lv_obj_t *col = NULL;
    lv_obj_t *btn = grid_button(&col, t->glyph, t->color, title_of(t), DS_ICON_PLAY, w, h);
    status_line(col);
    lv_obj_add_event_cb(btn, on_clicked, LV_EVENT_CLICKED, (void *)(uintptr_t)i);
    s_macros.buttons[i] = btn;
}

/* "Wszystkie": number of macros on the second row, arrow in the slot. */
static void all_button(int32_t w, int32_t h)
{
    lv_obj_t *col = NULL;
    lv_obj_t *btn =
        grid_button(&col, DS_ICON_APPS, DS_C_MUTED, "Wszystkie", DS_ICON_CHEVRON, w, h);
    char text[32];
    snprintf(text, sizeof(text), "%u %s", (unsigned)s_macros.total,
             ds_fmt_plural(s_macros.total, "makro", "makra", "makr"));
    lv_obj_t *count = label(col, &ds_font_16, DS_C_MUTED, text);
    lv_obj_set_width(count, LV_PCT(100));
    lv_label_set_long_mode(count, LV_LABEL_LONG_MODE_DOTS);
    lv_obj_add_event_cb(btn, on_all_clicked, LV_EVENT_CLICKED, NULL);
    s_macros.all = btn;
}

/* The same favorites (look in this order) and the same number of macros: state in place is enough. */
static bool same_layout(const ds_macros_t *ms, const ds_macro_t *const *favs, uint8_t n)
{
    if (s_macros.grid == NULL || n != s_macros.n || macro_count(ms) != s_macros.total) {
        return false;
    }
    for (uint8_t i = 0; i < n; i++) {
        tile_t t;
        tile_from(&t, favs[i]);
        if (!same_look(&t, &s_macros.favs[i])) {
            return false;
        }
    }
    return true;
}

static void build(const ds_model_t *m)
{
    ds_topic_view_t view = ds_ui_topic_view(m, DS_T_MACROS);
    const ds_macros_t *ms = ds_model_macros(m, "macros");
    bool data = ms != NULL && (view == DS_VIEW_DATA || view == DS_VIEW_STALE);
    int32_t off = ds_fmt_offset_s(m);
    const ds_macro_t *favs[DS_MAX_FAVORITES] = {0};
    uint8_t n = data ? resolve_favorites(ms, favs) : 0;
    if (data && same_layout(ms, favs, n)) {
        /* Change of only running and last_run: state rows and "in progress" without a rebuild. */
        for (uint8_t i = 0; i < n; i++) {
            s_macros.favs[i].running = favs[i]->running;
            remember_status(i, favs[i], off);
        }
        refresh_busy();
        return;
    }

    lv_obj_clean(s_macros.root);
    s_macros.grid = NULL;
    s_macros.all = NULL;
    memset(s_macros.buttons, 0, sizeof(s_macros.buttons));
    s_macros.n = 0;
    s_macros.total = 0;

    if (view == DS_VIEW_UNAVAILABLE) {
        ds_ui_unavailable_card(s_macros.root, m, DS_T_MACROS, "Makra");
        return;
    }
    if (!data) {
        return;
    }
    if (ms->n_macros == 0) {
        lv_obj_t *l = label(s_macros.root, &ds_font_20, DS_C_MUTED, "Brak makr w configu");
        lv_obj_center(l);
        return;
    }

    lv_obj_t *grid = plain_box(s_macros.root);
    lv_obj_set_size(grid, LV_PCT(100), LV_PCT(100));
    lv_obj_set_flex_flow(grid, LV_FLEX_FLOW_ROW_WRAP);
    lv_obj_set_style_pad_column(grid, DS_SCR_MACROS_GAP, 0);
    lv_obj_set_style_pad_row(grid, DS_SCR_MACROS_GAP, 0);
    lv_obj_set_overflow_visible(grid, false);
    s_macros.grid = grid;
    s_macros.total = macro_count(ms);

    /* Favorites and "Wszystkie" (at most two rows) in the vertical middle. */
    int32_t tiles = n + 1;
    int32_t inner_w = DS_UI_SCREEN_W - 2 * DS_SCR_MACROS_PAD;
    int32_t inner_h = DS_UI_TILE_H - 2 * DS_SCR_MACROS_PAD;
    int32_t rows = (tiles + DS_SCR_MACROS_COLS - 1) / DS_SCR_MACROS_COLS;
    int32_t h = (inner_h - DS_SCR_MACROS_GAP * (rows - 1)) / rows;
    if (h < DS_SCR_MACROS_ROW_MIN) {
        h = DS_SCR_MACROS_ROW_MIN;
    } else if (h > DS_SCR_MACROS_ROW_MAX) {
        h = DS_SCR_MACROS_ROW_MAX;
    }
    int32_t w = (inner_w - DS_SCR_MACROS_GAP * (DS_SCR_MACROS_COLS - 1)) / DS_SCR_MACROS_COLS;
    lv_obj_set_flex_align(grid, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);

    for (uint8_t i = 0; i < n; i++) {
        tile_from(&s_macros.favs[i], favs[i]);
        remember_status(i, favs[i], off);
        s_macros.n = (uint8_t)(i + 1);
        favorite_button(i, w, h);
    }
    all_button(w, h);
    refresh_busy();
}

/* --- Screen -------------------------------------------------------------------------- */

static void on_root_delete(lv_event_t *e)
{
    (void)e;
    /* Popup closed together with the screen (the close callback zeroes its pointers). */
    if (s_macros.board.content != NULL) {
        ds_modal_close();
    }
    /* Pending actions cancelled: the result will not reach the removed screen. */
    for (int i = 0; i < DS_MAX_MACROS; i++) {
        if (s_macros.pending[i].id[0] != '\0' && s_macros.pending[i].action_id != 0) {
            ds_ui_cancel(s_macros.pending[i].action_id);
        }
    }
    memset(&s_macros, 0, sizeof(s_macros));
}

static void create(lv_obj_t *tile)
{
    memset(&s_macros, 0, sizeof(s_macros));
    lv_obj_t *root = plain_box(tile);
    lv_obj_set_size(root, LV_PCT(100), LV_PCT(100));
    lv_obj_set_style_pad_all(root, DS_SCR_MACROS_PAD, 0);
    lv_obj_add_event_cb(root, on_root_delete, LV_EVENT_DELETE, NULL);
    s_macros.root = root;
}

static void update(const ds_model_t *m, ds_slot_mask_t changed)
{
    if (s_macros.root == NULL || m == NULL) {
        return;
    }
    if (ds_model_changed(m, changed, "macros") || ds_model_changed(m, changed, "session")) {
        build(m);
        build_board(m);
    }
}

static const ds_screen_ops_t s_ops = {create, update, k_topics};

const ds_screen_ops_t *ds_scr_macros_ops(void)
{
    return &s_ops;
}

lv_obj_t *ds_scr_macros_button(const char *id)
{
    if (id == NULL) {
        return NULL;
    }
    for (uint8_t i = 0; i < s_macros.n; i++) {
        if (strcmp(s_macros.favs[i].id, id) == 0) {
            return s_macros.buttons[i];
        }
    }
    return NULL;
}

lv_obj_t *ds_scr_macros_all_button(void)
{
    return s_macros.all;
}

lv_obj_t *ds_scr_macros_board_tile(const char *id)
{
    if (id == NULL || s_macros.board.content == NULL) {
        return NULL;
    }
    for (uint8_t i = 0; i < s_macros.board.n; i++) {
        if (strcmp(s_macros.board.look[i].id, id) == 0) {
            return s_macros.board.tiles[i];
        }
    }
    return NULL;
}
