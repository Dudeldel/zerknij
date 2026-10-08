/*
 * Okno na środku ekranu (albo na całym ekranie) z tytułem, przyciskiem
 * „Zamknij” i przewijaną zawartością.
 */
#include "ds_modal.h"

#include <string.h>

#include "assets/ds_fonts.h"
#include "ui/ds_theme.h"
#include "ui/ds_ui.h"

#define DS_MODAL_WIN_W 660
#define DS_MODAL_WIN_H 400
#define DS_MODAL_PAD 20
#define DS_MODAL_SHADOW 40
/*
 * Okno pełnoekranowe: margines 16 px, więc zawartość ma 768 px szerokości
 * (popup makr liczy z tego szerokość kafli); pasek przewijania w pasie 8 px
 * po prawej, w marginesie okna.
 */
#define DS_MODAL_FULL_PAD 16
#define DS_MODAL_FULL_SCROLL_GAP 8
#define DS_C_MODAL_BUTTON 0xf1e8dd

/* Część singletonu ds_ui. */
static struct {
    lv_obj_t *backdrop;
    lv_obj_t *win;
    lv_obj_t *title;
    lv_obj_t *content;
    bool enabled;
    void (*on_close)(void *user);
    void *on_close_user;
} s_modal;

static void on_backdrop_clicked(lv_event_t *e)
{
    /* Tylko dotknięcie tła poza oknem. */
    if (lv_event_get_target(e) == s_modal.backdrop) {
        ds_modal_close();
    }
}

static void on_close_clicked(lv_event_t *e)
{
    (void)e;
    ds_modal_close();
}

/* Pusty kontener na zawartość: kolumna przewijana w pionie. */
static void create_content(void)
{
    lv_obj_t *content = lv_obj_create(s_modal.win);
    lv_obj_remove_style_all(content);
    lv_obj_set_width(content, LV_PCT(100));
    lv_obj_set_flex_grow(content, 1);
    lv_obj_set_flex_flow(content, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_style_pad_row(content, 8, 0);
    lv_obj_set_style_pad_right(content, 8, 0);
    lv_obj_set_scroll_dir(content, LV_DIR_VER);
    lv_obj_set_scrollbar_mode(content, LV_SCROLLBAR_MODE_AUTO);
    lv_obj_set_style_text_color(content, lv_color_hex(DS_C_TEXT), 0);
    lv_obj_set_style_text_font(content, &ds_font_20, 0);
    /* Pasek przewijania w kolorze tekstu drugorzędnego. */
    lv_obj_set_style_bg_color(content, lv_color_hex(DS_C_MUTED), LV_PART_SCROLLBAR);
    lv_obj_set_style_bg_opa(content, LV_OPA_40, LV_PART_SCROLLBAR);
    lv_obj_set_style_width(content, 4, LV_PART_SCROLLBAR);
    lv_obj_set_style_radius(content, 2, LV_PART_SCROLLBAR);
    s_modal.content = content;
}

void ds_modal_init(lv_obj_t *parent)
{
    memset(&s_modal, 0, sizeof(s_modal));

    /* Przyciemnione tło na całym ekranie; zatrzymuje dotyk pod oknem. */
    lv_obj_t *bd = lv_obj_create(parent);
    lv_obj_remove_style_all(bd);
    lv_obj_set_size(bd, DS_UI_SCREEN_W, DS_UI_SCREEN_H);
    lv_obj_set_pos(bd, 0, 0);
    lv_obj_set_style_bg_color(bd, lv_color_hex(0x2b2622), 0);
    lv_obj_set_style_bg_opa(bd, LV_OPA_40, 0);
    lv_obj_set_scrollable(bd, false);
    lv_obj_add_event_cb(bd, on_backdrop_clicked, LV_EVENT_CLICKED, NULL);
    s_modal.backdrop = bd;

    lv_obj_t *win = lv_obj_create(bd);
    lv_obj_remove_style_all(win);
    lv_obj_add_style(win, &ds_style_card, 0);
    lv_obj_set_size(win, DS_MODAL_WIN_W, DS_MODAL_WIN_H);
    lv_obj_center(win);
    lv_obj_set_style_pad_all(win, DS_MODAL_PAD, 0);
    lv_obj_set_style_pad_row(win, 12, 0);
    lv_obj_set_style_shadow_width(win, DS_MODAL_SHADOW, 0);
    lv_obj_set_style_shadow_offset_y(win, 10, 0);
    lv_obj_set_style_shadow_opa(win, LV_OPA_30, 0);
    lv_obj_set_scrollable(win, false);
    lv_obj_set_flex_flow(win, LV_FLEX_FLOW_COLUMN);

    lv_obj_t *head = lv_obj_create(win);
    lv_obj_remove_style_all(head);
    lv_obj_set_size(head, LV_PCT(100), LV_SIZE_CONTENT);
    lv_obj_set_scrollable(head, false);
    lv_obj_set_clickable(head, false);
    lv_obj_set_flex_flow(head, LV_FLEX_FLOW_ROW);
    lv_obj_set_flex_align(head, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_column(head, 12, 0);

    s_modal.title = lv_label_create(head);
    lv_obj_add_style(s_modal.title, &ds_style_title, 0);
    lv_obj_set_flex_grow(s_modal.title, 1);
    lv_label_set_long_mode(s_modal.title, LV_LABEL_LONG_MODE_DOTS);
    lv_label_set_text(s_modal.title, "");

    lv_obj_t *close = lv_button_create(head);
    lv_obj_set_height(close, 44);
    lv_obj_set_style_radius(close, 14, 0);
    lv_obj_set_style_pad_hor(close, 18, 0);
    lv_obj_set_style_shadow_width(close, 0, 0);
    lv_obj_set_style_bg_color(close, lv_color_hex(DS_C_MODAL_BUTTON), 0);
    lv_obj_set_style_text_color(close, lv_color_hex(DS_C_TEXT), 0);
    lv_obj_add_event_cb(close, on_close_clicked, LV_EVENT_CLICKED, NULL);
    lv_obj_t *close_label = lv_label_create(close);
    lv_obj_set_style_text_font(close_label, &ds_font_20, 0);
    lv_label_set_text(close_label, "Zamknij");
    lv_obj_center(close_label);

    /* Delikatna kreska pod nagłówkiem. */
    lv_obj_t *line = lv_obj_create(win);
    lv_obj_remove_style_all(line);
    lv_obj_set_size(line, LV_PCT(100), 1);
    lv_obj_set_style_bg_color(line, lv_color_hex(0xece3d8), 0);
    lv_obj_set_style_bg_opa(line, LV_OPA_COVER, 0);

    s_modal.win = win;
    create_content();

    lv_obj_set_hidden(bd, true);
}

/* Wymiary okna: zwykłe na środku albo na całym ekranie (nad paskiem, bez zaokrągleń). */
static void set_layout(bool full)
{
    lv_obj_t *win = s_modal.win;
    lv_obj_t *content = s_modal.content;
    if (full) {
        lv_obj_set_size(win, DS_UI_SCREEN_W, DS_UI_SCREEN_H);
        lv_obj_align(win, LV_ALIGN_TOP_LEFT, 0, 0);
        lv_obj_set_style_radius(win, 0, 0);
        /* Tło ekranu: karty w zawartości (kafle) odcinają się od niego. */
        lv_obj_set_style_bg_color(win, lv_color_hex(DS_C_BG), 0);
        lv_obj_set_style_pad_all(win, DS_MODAL_FULL_PAD, 0);
        lv_obj_set_style_shadow_width(win, 0, 0);
        lv_obj_set_width(content, DS_UI_SCREEN_W - DS_MODAL_FULL_PAD - DS_MODAL_FULL_SCROLL_GAP);
        lv_obj_set_style_pad_right(content, DS_MODAL_FULL_SCROLL_GAP, 0);
    } else {
        lv_obj_set_size(win, DS_MODAL_WIN_W, DS_MODAL_WIN_H);
        lv_obj_center(win);
        /* Zaokrąglenie i tło z ds_style_card. */
        lv_obj_remove_local_style_prop(win, LV_STYLE_RADIUS, LV_PART_MAIN);
        lv_obj_remove_local_style_prop(win, LV_STYLE_BG_COLOR, LV_PART_MAIN);
        lv_obj_set_style_pad_all(win, DS_MODAL_PAD, 0);
        lv_obj_set_style_shadow_width(win, DS_MODAL_SHADOW, 0);
        lv_obj_set_width(content, LV_PCT(100));
        lv_obj_set_style_pad_right(content, 8, 0);
    }
}

static lv_obj_t *open_window(const char *title, bool full)
{
    if (!ds_ui_alive() || !s_modal.enabled || s_modal.backdrop == NULL) {
        return NULL;
    }
    ds_modal_close();
    set_layout(full);
    lv_label_set_text(s_modal.title, title != NULL ? title : "");
    lv_obj_scroll_to_y(s_modal.content, 0, LV_ANIM_OFF);
    lv_obj_set_hidden(s_modal.backdrop, false);
    return s_modal.content;
}

lv_obj_t *ds_modal_open(const char *title)
{
    return open_window(title, false);
}

lv_obj_t *ds_modal_open_full(const char *title)
{
    return open_window(title, true);
}

void ds_modal_set_on_close(void (*on_close)(void *user), void *user)
{
    if (!ds_modal_is_open()) {
        return;
    }
    s_modal.on_close = on_close;
    s_modal.on_close_user = user;
}

void ds_modal_close(void)
{
    if (!ds_modal_is_open()) {
        return;
    }
    /*
     * Zawartość usuwana asynchronicznie: ds_modal_close może być wołane
     * z obsługi zdarzenia przycisku w tej zawartości. Ukryta od razu,
     * a nowy pusty kontener gotowy do następnego otwarcia.
     */
    if (lv_obj_get_child_count(s_modal.content) > 0) {
        lv_obj_set_hidden(s_modal.content, true);
        lv_obj_delete_async(s_modal.content);
        create_content();
    }
    lv_label_set_text(s_modal.title, "");
    lv_obj_set_hidden(s_modal.backdrop, true);

    /* Powiadomienie ekranu na końcu: callback może od razu otworzyć nowe okno. */
    void (*cb)(void *) = s_modal.on_close;
    void *user = s_modal.on_close_user;
    s_modal.on_close = NULL;
    s_modal.on_close_user = NULL;
    if (cb != NULL) {
        cb(user);
    }
}

bool ds_modal_is_open(void)
{
    return ds_ui_alive() && s_modal.backdrop != NULL && !lv_obj_is_hidden(s_modal.backdrop);
}

void ds_modal_set_enabled(bool enabled)
{
    if (!ds_ui_alive()) {
        return;
    }
    s_modal.enabled = enabled;
    if (!enabled) {
        ds_modal_close();
    }
}
