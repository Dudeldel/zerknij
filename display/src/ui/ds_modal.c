/*
 * Window in the middle of the screen (or full screen) with a title, a "Zamknij"
 * (Close) button and scrollable content.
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
 * Full-screen window: 16 px margin, so the content is 768 px wide
 * (the macro popup derives the tile width from it); the scrollbar in an 8 px strip
 * on the right, in the window margin.
 */
#define DS_MODAL_FULL_PAD 16
#define DS_MODAL_FULL_SCROLL_GAP 8
#define DS_C_MODAL_BUTTON 0xf1e8dd

/* Part of the ds_ui singleton. */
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
    /* Only a tap on the background outside the window. */
    if (lv_event_get_target(e) == s_modal.backdrop) {
        ds_modal_close();
    }
}

static void on_close_clicked(lv_event_t *e)
{
    (void)e;
    ds_modal_close();
}

/* Empty container for the content: a vertically scrollable column. */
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
    /* Scrollbar in the secondary text color. */
    lv_obj_set_style_bg_color(content, lv_color_hex(DS_C_MUTED), LV_PART_SCROLLBAR);
    lv_obj_set_style_bg_opa(content, LV_OPA_40, LV_PART_SCROLLBAR);
    lv_obj_set_style_width(content, 4, LV_PART_SCROLLBAR);
    lv_obj_set_style_radius(content, 2, LV_PART_SCROLLBAR);
    s_modal.content = content;
}

void ds_modal_init(lv_obj_t *parent)
{
    memset(&s_modal, 0, sizeof(s_modal));

    /* Dimmed background across the whole screen; stops touch under the window. */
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

    /* Subtle line under the header. */
    lv_obj_t *line = lv_obj_create(win);
    lv_obj_remove_style_all(line);
    lv_obj_set_size(line, LV_PCT(100), 1);
    lv_obj_set_style_bg_color(line, lv_color_hex(0xece3d8), 0);
    lv_obj_set_style_bg_opa(line, LV_OPA_COVER, 0);

    s_modal.win = win;
    create_content();

    lv_obj_set_hidden(bd, true);
}

/* Window dimensions: normal in the middle or full screen (above the bar, no rounding). */
static void set_layout(bool full)
{
    lv_obj_t *win = s_modal.win;
    lv_obj_t *content = s_modal.content;
    if (full) {
        lv_obj_set_size(win, DS_UI_SCREEN_W, DS_UI_SCREEN_H);
        lv_obj_align(win, LV_ALIGN_TOP_LEFT, 0, 0);
        lv_obj_set_style_radius(win, 0, 0);
        /* Screen background: cards in the content (tiles) stand out from it. */
        lv_obj_set_style_bg_color(win, lv_color_hex(DS_C_BG), 0);
        lv_obj_set_style_pad_all(win, DS_MODAL_FULL_PAD, 0);
        lv_obj_set_style_shadow_width(win, 0, 0);
        lv_obj_set_width(content, DS_UI_SCREEN_W - DS_MODAL_FULL_PAD - DS_MODAL_FULL_SCROLL_GAP);
        lv_obj_set_style_pad_right(content, DS_MODAL_FULL_SCROLL_GAP, 0);
    } else {
        lv_obj_set_size(win, DS_MODAL_WIN_W, DS_MODAL_WIN_H);
        lv_obj_center(win);
        /* Rounding and background from ds_style_card. */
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
     * Content is removed asynchronously: ds_modal_close may be called
     * from the event handler of a button in that content. Hidden immediately,
     * and a new empty container is ready for the next open.
     */
    if (lv_obj_get_child_count(s_modal.content) > 0) {
        lv_obj_set_hidden(s_modal.content, true);
        lv_obj_delete_async(s_modal.content);
        create_content();
    }
    lv_label_set_text(s_modal.title, "");
    lv_obj_set_hidden(s_modal.backdrop, true);

    /* Screen notification last: the callback may open a new window right away. */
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
