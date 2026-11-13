/* Lock and no-connection layer: a dimmed clock across the whole screen. */
#include "ds_locked.h"

#include <string.h>

#include "assets/ds_fonts.h"
#include "assets/ds_icons.h"
#include "ds_platform.h"
#include "ui/ds_ui.h"

#define DS_LOCKED_OFFLINE_TEXT "Brak połączenia z daemonem"
#define DS_LOCKED_NO_LAYOUT_TEXT "Brak układu: zaktualizuj daemona"

/* Part of the ds_ui singleton. */
static struct {
    lv_obj_t *layer;
    lv_obj_t *clock;
    lv_obj_t *date;
    lv_obj_t *offline;
    lv_obj_t *offline_msg;
    lv_obj_t *no_layout;
    ds_locked_mode_t mode;
    bool platform_clock; /* time from the platform, refreshed in ds_locked_tick */
    uint32_t clock_refresh_ms; /* last refresh of the time from the platform */
} s_locked;

static lv_obj_t *plain_box(lv_obj_t *parent)
{
    lv_obj_t *o = lv_obj_create(parent);
    lv_obj_remove_style_all(o);
    lv_obj_set_scrollable(o, false);
    lv_obj_set_clickable(o, false);
    return o;
}

/* A row with an icon and a message under the clock (hidden). */
static lv_obj_t *notice_create(lv_obj_t *parent, const char *icon_text, const char *text,
                               lv_obj_t **msg_out)
{
    lv_color_t color = lv_color_hex(DS_C_LOCKED_TEXT);
    lv_obj_t *row = plain_box(parent);
    lv_obj_set_size(row, LV_SIZE_CONTENT, LV_SIZE_CONTENT);
    lv_obj_set_flex_flow(row, LV_FLEX_FLOW_ROW);
    lv_obj_set_flex_align(row, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_column(row, 10, 0);
    lv_obj_set_style_pad_top(row, 10, 0);
    lv_obj_t *icon = lv_label_create(row);
    lv_obj_set_style_text_font(icon, &ds_icons_32, 0);
    lv_obj_set_style_text_color(icon, color, 0);
    lv_label_set_text(icon, icon_text);
    lv_obj_t *msg = lv_label_create(row);
    lv_obj_set_style_text_font(msg, &ds_font_20, 0);
    lv_obj_set_style_text_color(msg, color, 0);
    lv_label_set_text(msg, text);
    if (msg_out != NULL) {
        *msg_out = msg;
    }
    lv_obj_set_hidden(row, true);
    return row;
}

lv_obj_t *ds_locked_create(lv_obj_t *parent)
{
    memset(&s_locked, 0, sizeof(s_locked));
    lv_color_t text = lv_color_hex(DS_C_LOCKED_TEXT);

    /* The whole layer stops touch (clickable), so that nothing underneath reacts. */
    lv_obj_t *layer = lv_obj_create(parent);
    lv_obj_remove_style_all(layer);
    lv_obj_set_size(layer, DS_UI_SCREEN_W, DS_UI_SCREEN_H);
    lv_obj_set_pos(layer, 0, 0);
    lv_obj_set_scrollable(layer, false);
    lv_obj_set_style_bg_color(layer, lv_color_hex(DS_C_LOCKED_BG), 0);
    lv_obj_set_style_bg_opa(layer, LV_OPA_COVER, 0);
    lv_obj_set_flex_flow(layer, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_flex_align(layer, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_row(layer, 14, 0);
    s_locked.layer = layer;

    s_locked.clock = lv_label_create(layer);
    lv_obj_set_style_text_font(s_locked.clock, &ds_font_72, 0);
    lv_obj_set_style_text_color(s_locked.clock, text, 0);
    lv_label_set_text(s_locked.clock, "");

    s_locked.date = lv_label_create(layer);
    lv_obj_set_style_text_font(s_locked.date, &ds_font_20, 0);
    lv_obj_set_style_text_color(s_locked.date, text, 0);
    lv_obj_set_style_text_opa(s_locked.date, LV_OPA_80, 0);
    lv_label_set_text(s_locked.date, "");

    s_locked.offline =
        notice_create(layer, DS_ICON_CLOUD_OFF, DS_LOCKED_OFFLINE_TEXT, &s_locked.offline_msg);
    s_locked.no_layout = notice_create(layer, DS_ICON_DASHBOARD, DS_LOCKED_NO_LAYOUT_TEXT, NULL);

    lv_obj_set_hidden(layer, true);
    s_locked.mode = DS_LOCKED_HIDDEN;
    return layer;
}

static void set_platform_clock(void)
{
    s_locked.clock_refresh_ms = lv_tick_get();
    char hhmm[6];
    ds_platform_local_hhmm(hhmm);
    /* No unnecessary text change (no redraw every frame). */
    if (strcmp(lv_label_get_text(s_locked.clock), hhmm) != 0) {
        lv_label_set_text(s_locked.clock, hhmm);
    }
}

void ds_locked_set(ds_locked_mode_t mode, const ds_model_t *m)
{
    if (!ds_ui_alive() || s_locked.layer == NULL) {
        return;
    }
    s_locked.mode = mode;
    lv_obj_set_hidden(s_locked.layer, mode == DS_LOCKED_HIDDEN);
    if (mode == DS_LOCKED_HIDDEN) {
        return;
    }

    bool offline = mode == DS_LOCKED_DISCONNECTED;
    lv_obj_set_hidden(s_locked.offline, !offline);
    lv_obj_set_hidden(s_locked.no_layout, mode != DS_LOCKED_NO_LAYOUT);

    /* From the model only the time and date (clock); without a connection the time from the platform. */
    char date[96] = "";
    const ds_clock_t *clock = m != NULL ? ds_model_clock(m, "clock") : NULL;
    if (!offline && clock != NULL && clock->time[0] != '\0') {
        s_locked.platform_clock = false;
        lv_label_set_text(s_locked.clock, clock->time);
        ds_ui_format_date(date, sizeof(date), clock);
    } else {
        s_locked.platform_clock = true;
        set_platform_clock();
    }
    lv_label_set_text(s_locked.date, date);
    lv_obj_set_hidden(s_locked.date, date[0] == '\0');
}

ds_locked_mode_t ds_locked_mode(void)
{
    return s_locked.mode;
}

void ds_locked_tick(uint32_t now_ms)
{
    if (!ds_ui_alive() || s_locked.layer == NULL || s_locked.mode == DS_LOCKED_HIDDEN ||
        !s_locked.platform_clock) {
        return;
    }
    if (now_ms - s_locked.clock_refresh_ms >= DS_LOCKED_CLOCK_REFRESH_MS) {
        set_platform_clock();
    }
}

void ds_locked_set_offline_text(const char *text)
{
    if (!ds_ui_alive() || s_locked.offline_msg == NULL) {
        return;
    }
    lv_label_set_text(s_locked.offline_msg, text != NULL ? text : DS_LOCKED_OFFLINE_TEXT);
}

void ds_locked_raise(void)
{
    if (ds_ui_alive() && s_locked.layer != NULL) {
        lv_obj_move_foreground(s_locked.layer);
    }
}
