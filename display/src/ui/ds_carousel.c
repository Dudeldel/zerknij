/* Screen carousel: horizontal tileview, screen strip with icons and automatic advance. */
#include "ds_carousel.h"

#include <string.h>

#include "assets/ds_fonts.h"
#include "assets/ds_icons.h"
#include "ui/ds_theme.h"

/* Highlight of the current screen: rounded background under the icon in the screen's color. */
#define DS_NAV_PILL_W 64
#define DS_NAV_PILL_H 30
#define DS_NAV_PILL_OPA LV_OPA_20

/* Part of the ds_ui singleton. */
static struct {
    lv_obj_t *root;
    lv_obj_t *view;
    lv_obj_t *row;
    int count;
    lv_obj_t *tiles[DS_UI_MAX_SCREENS];
    lv_obj_t *tabs[DS_UI_MAX_SCREENS];
    lv_obj_t *pills[DS_UI_MAX_SCREENS];
    lv_obj_t *icons[DS_UI_MAX_SCREENS];
    int shown; /* last tile set from code or by finger */
    uint32_t last_change_ms;
} s_car;

/*
 * Icon color of a tab: the screen's color on the current one, muted on the others. The
 * OpenAI mark is always DS_C_CODEX: its guidelines allow no other colour
 * (assets-src/LICENSES.md).
 */
static uint32_t tab_icon_color(int s, bool active)
{
    if (strcmp(ds_ui_screen_icon(s), DS_ICON_OPENAI) == 0) {
        return DS_C_CODEX;
    }
    return active ? ds_ui_screen_color(s) : DS_C_MUTED;
}

static void update_tabs(void)
{
    int cur = ds_carousel_current();
    for (int i = 0; i < s_car.count; i++) {
        bool active = i == cur;
        uint32_t color = tab_icon_color(i, active);
        lv_obj_set_state(s_car.tabs[i], LV_STATE_CHECKED, active);
        lv_obj_set_style_bg_opa(s_car.pills[i], active ? DS_NAV_PILL_OPA : LV_OPA_TRANSP, 0);
        lv_obj_set_style_text_color(s_car.icons[i], lv_color_hex(color), 0);
    }
}

static void on_tab_clicked(lv_event_t *e)
{
    int s = (int)(intptr_t)lv_event_get_user_data(e);
    ds_carousel_show(s, true);
}

/* Screen strip tile: full strip height and 1/n of the width, icon in the middle. */
static void create_tab(lv_obj_t *row, int s)
{
    lv_obj_t *tab = lv_obj_create(row);
    lv_obj_remove_style_all(tab);
    lv_obj_set_height(tab, LV_PCT(100));
    lv_obj_set_flex_grow(tab, 1);
    lv_obj_set_scrollable(tab, false);
    lv_obj_set_style_bg_color(tab, lv_color_hex(DS_C_PRESSED), LV_STATE_PRESSED);
    lv_obj_set_style_bg_opa(tab, LV_OPA_COVER, LV_STATE_PRESSED);
    lv_obj_add_event_cb(tab, on_tab_clicked, LV_EVENT_CLICKED, (void *)(intptr_t)s);

    lv_obj_t *pill = lv_obj_create(tab);
    lv_obj_remove_style_all(pill);
    lv_obj_set_size(pill, DS_NAV_PILL_W, DS_NAV_PILL_H);
    lv_obj_set_scrollable(pill, false);
    lv_obj_set_clickable(pill, false);
    lv_obj_set_style_radius(pill, LV_RADIUS_CIRCLE, 0);
    lv_obj_set_style_bg_color(pill, lv_color_hex(ds_ui_screen_color(s)), 0);
    lv_obj_center(pill);

    lv_obj_t *icon = lv_label_create(pill);
    lv_obj_set_style_text_font(icon, &ds_icons_24, 0);
    lv_label_set_text(icon, ds_ui_screen_icon(s));
    lv_obj_center(icon);

    s_car.tabs[s] = tab;
    s_car.pills[s] = pill;
    s_car.icons[s] = icon;
}

static void on_tile_changed(lv_event_t *e)
{
    (void)e;
    /* End of scrolling: after a finger swipe a different tile, countdown restarts. */
    int cur = ds_carousel_current();
    if (cur != s_car.shown) {
        s_car.shown = cur;
        s_car.last_change_ms = lv_tick_get();
    }
    update_tabs();
}

lv_obj_t *ds_carousel_create(lv_obj_t *parent, uint32_t now_ms)
{
    memset(&s_car, 0, sizeof(s_car));
    s_car.last_change_ms = now_ms;

    lv_obj_t *root = lv_obj_create(parent);
    lv_obj_remove_style_all(root);
    lv_obj_set_size(root, DS_UI_SCREEN_W, DS_UI_SCREEN_H - DS_UI_BAR_H);
    lv_obj_set_pos(root, 0, DS_UI_BAR_H);
    lv_obj_set_scrollable(root, false);
    lv_obj_set_clickable(root, false);
    s_car.root = root;

    /* Screen strip under the tiles, full width (shadow upward like the top bar's downward). */
    lv_obj_t *row = lv_obj_create(root);
    lv_obj_remove_style_all(row);
    lv_obj_set_size(row, DS_UI_SCREEN_W, DS_UI_NAV_H);
    lv_obj_set_pos(row, 0, DS_UI_TILE_H);
    lv_obj_set_scrollable(row, false);
    lv_obj_set_clickable(row, false);
    lv_obj_set_style_bg_color(row, lv_color_hex(DS_C_CARD), 0);
    lv_obj_set_style_bg_opa(row, LV_OPA_COVER, 0);
    lv_obj_set_style_shadow_color(row, lv_color_hex(DS_C_SHADOW), 0);
    lv_obj_set_style_shadow_width(row, 12, 0);
    lv_obj_set_style_shadow_offset_y(row, -2, 0);
    lv_obj_set_style_shadow_opa(row, (lv_opa_t)(255 * 10 / 100), 0);
    lv_obj_set_flex_flow(row, LV_FLEX_FLOW_ROW);
    s_car.row = row;

    ds_carousel_set_count(0, 0);
    return root;
}

void ds_carousel_set_count(int n, int current)
{
    if (s_car.root == NULL) {
        return;
    }
    n = n < 0 ? 0 : (n > DS_UI_MAX_SCREENS ? DS_UI_MAX_SCREENS : n);

    /*
     * A new tileview instead of deleting tiles: the old one keeps a pointer to its active
     * tile. Tiles (and the widgets on them) are deleted before the view.
     */
    if (s_car.view != NULL) {
        lv_obj_stop_scroll_anim(s_car.view);
        lv_obj_clean(s_car.view);
        lv_obj_delete(s_car.view);
    }
    lv_obj_clean(s_car.row);
    memset(s_car.tiles, 0, sizeof(s_car.tiles));
    memset(s_car.tabs, 0, sizeof(s_car.tabs));
    memset(s_car.pills, 0, sizeof(s_car.pills));
    memset(s_car.icons, 0, sizeof(s_car.icons));
    s_car.count = n;

    lv_obj_t *view = lv_tileview_create(s_car.root);
    /* Under the screen strip, whose shadow falls on the tiles. */
    lv_obj_move_to_index(view, 0);
    lv_obj_set_size(view, DS_UI_SCREEN_W, DS_UI_TILE_H);
    lv_obj_set_pos(view, 0, 0);
    lv_obj_set_style_bg_opa(view, LV_OPA_TRANSP, 0);
    lv_obj_set_scrollbar_mode(view, LV_SCROLLBAR_MODE_OFF);
    lv_obj_add_event_cb(view, on_tile_changed, LV_EVENT_VALUE_CHANGED, NULL);
    s_car.view = view;
    for (int i = 0; i < n; i++) {
        s_car.tiles[i] = lv_tileview_add_tile(view, (uint8_t)i, 0, LV_DIR_HOR);
        lv_obj_set_scrollbar_mode(s_car.tiles[i], LV_SCROLLBAR_MODE_OFF);
    }
    for (int i = 0; i < n; i++) {
        create_tab(s_car.row, i);
    }

    s_car.shown = n > 0 ? 0 : -1;
    if (n > 0) {
        int cur = current >= 0 && current < n ? current : 0;
        lv_tileview_set_tile_by_index(view, (uint32_t)cur, 0, LV_ANIM_OFF);
        s_car.shown = cur;
    }
    s_car.last_change_ms = lv_tick_get();
    update_tabs();
}

int ds_carousel_count(void)
{
    return s_car.count;
}

lv_obj_t *ds_carousel_tile(int s)
{
    return s >= 0 && s < s_car.count ? s_car.tiles[s] : NULL;
}

lv_obj_t *ds_carousel_tab(int s)
{
    return s >= 0 && s < s_car.count ? s_car.tabs[s] : NULL;
}

void ds_carousel_refresh_tab(int s)
{
    if (s < 0 || s >= s_car.count || s_car.icons[s] == NULL) {
        return;
    }
    lv_obj_set_style_bg_color(s_car.pills[s], lv_color_hex(ds_ui_screen_color(s)), 0);
    lv_label_set_text(s_car.icons[s], ds_ui_screen_icon(s));
    update_tabs();
}

lv_obj_t *ds_carousel_view(void)
{
    return s_car.view;
}

void ds_carousel_show(int s, bool anim)
{
    if (s < 0 || s >= s_car.count) {
        return;
    }
    /*
     * Interrupting a scroll in progress sends SCROLL_END and the tileview sets
     * the tile nearest the current position; hence before setting the new one, not
     * during (lv_obj_scroll_to interrupts the animation only after the tile is set).
     */
    lv_obj_stop_scroll_anim(s_car.view);
    lv_tileview_set_tile_by_index(s_car.view, (uint32_t)s, 0, anim ? LV_ANIM_ON : LV_ANIM_OFF);
    s_car.shown = s;
    s_car.last_change_ms = lv_tick_get();
    update_tabs();
}

int ds_carousel_current(void)
{
    if (s_car.count == 0) {
        return -1;
    }
    lv_obj_t *act = lv_tileview_get_tile_active(s_car.view);
    for (int i = 0; i < s_car.count; i++) {
        if (s_car.tiles[i] == act) {
            return i;
        }
    }
    return 0;
}

void ds_carousel_tick(uint32_t now_ms, bool paused)
{
    if (s_car.count == 0 || paused || now_ms - s_car.last_change_ms < DS_UI_AUTO_ADVANCE_MS) {
        return;
    }
    int next = (ds_carousel_current() + 1) % s_car.count;
    ds_carousel_show(next, true);
    s_car.last_change_ms = now_ms;
}
