/*
 * weather_now: the weather card of the Start screen: icon, temperature, description,
 * feels-like and the min/max, precipitation and wind chips.
 *
 * What fits depends on the box height (the widget is 3×2 to 6×4 cells):
 * - up to 2 rows (3×2, the default): the 64 px icon, so the chips fit under the text;
 * - from 3 rows: the 128 px icon;
 * - from 4 rows (like today's 3×4 right column): also the "Najbliższe godziny" strip.
 * Wider boxes only stretch the text column and the chips.
 */
#include "ui/w_weather_now.h"

#include <stdlib.h>
#include <string.h>

#include "assets/ds_fonts.h"
#include "assets/ds_weather_icons.h"
#include "ui/ds_theme.h"
#include "ui/ds_widgets.h"
#include "ui/scr_util.h"
#include "ui/w_start_util.h"

/* Box heights (px) where the larger icon and the hour strip start (3 and 4 rows). */
#define BIG_ICON_H 258
#define HOURS_H 352

typedef struct {
    const char *topic; /* the layout's, valid until destroy; NULL: off */
    ds_scr_panel_t panel;
    bool big_icon;
    lv_obj_t *body;
    lv_obj_t *stale;
    lv_obj_t *icon;
    lv_obj_t *temp;
    lv_obj_t *desc;
    lv_obj_t *feels;
    lv_obj_t *range;
    lv_obj_t *precip;
    lv_obj_t *wind;
    lv_obj_t *hours; /* NULL below HOURS_H */
} wx_t;

static lv_obj_t *stat(lv_obj_t *parent, const char *caption)
{
    lv_obj_t *box = ds_scr_box(parent);
    lv_obj_set_flex_grow(box, 1);
    lv_obj_set_flex_flow(box, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_style_pad_row(box, 0, 0);
    lv_obj_set_style_bg_color(box, lv_color_hex(DS_C_BG), 0);
    lv_obj_set_style_bg_opa(box, LV_OPA_COVER, 0);
    lv_obj_set_style_radius(box, 12, 0);
    lv_obj_set_style_pad_hor(box, 10, 0);
    lv_obj_set_style_pad_ver(box, 6, 0);
    ds_scr_label(box, &ds_font_16, DS_C_MUTED, caption);
    return ds_scr_label(box, &ds_font_20, DS_C_TEXT, "");
}

static void *create(lv_obj_t *parent, const ds_layout_t *l, const ds_layout_widget_t *cfg)
{
    wx_t *st = calloc(1, sizeof(*st));
    if (st == NULL) {
        return NULL;
    }
    st->topic = ds_wstart_topic(l, cfg);
    /* The box got its size just now: its height is known after a layout pass. */
    lv_obj_update_layout(parent);
    int32_t h = lv_obj_get_height(parent);
    st->big_icon = h >= BIG_ICON_H;

    ds_scr_panel_create(&st->panel, parent, DS_T_WEATHER, "Pogoda");
    lv_obj_set_size(st->panel.slot, LV_PCT(100), LV_PCT(100));
    lv_obj_t *card = st->panel.card;
    /* Subtle warm gradient from the top of the card. */
    lv_obj_set_style_bg_color(card, lv_color_hex(DS_C_WEATHER_TOP), 0);
    lv_obj_set_style_bg_grad_color(card, lv_color_hex(DS_C_CARD), 0);
    lv_obj_set_style_bg_grad_dir(card, LV_GRAD_DIR_VER, 0);

    lv_obj_t *body = ds_scr_box(card);
    lv_obj_set_size(body, LV_PCT(100), LV_PCT(100));
    lv_obj_set_flex_flow(body, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_style_pad_row(body, st->big_icon ? 10 : 8, 0);
    st->body = body;

    /* "Stale" mark in the top right corner of the card. */
    st->stale = ds_stale_mark_create(card);
    lv_obj_set_floating(st->stale, true);
    lv_obj_align(st->stale, LV_ALIGN_TOP_RIGHT, 0, 0);
    lv_obj_set_hidden(st->stale, true);

    lv_obj_t *now = ds_scr_box(body);
    lv_obj_set_width(now, LV_PCT(100));
    lv_obj_set_flex_flow(now, LV_FLEX_FLOW_ROW);
    lv_obj_set_flex_align(now, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_column(now, 6, 0);
    st->icon = lv_image_create(now);
    lv_image_set_src(st->icon, ds_weather_icon(-1, true, st->big_icon));

    lv_obj_t *col = ds_scr_box(now);
    lv_obj_set_flex_grow(col, 1);
    lv_obj_set_flex_flow(col, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_style_pad_row(col, 2, 0);
    st->temp = ds_scr_label(col, &ds_font_28, DS_C_TEXT, "");
    st->desc = ds_scr_label_dots(col, &ds_font_20, DS_C_TEXT, "");
    st->feels = ds_scr_label_dots(col, &ds_font_16, DS_C_MUTED, "");

    lv_obj_t *stats = ds_scr_box(body);
    lv_obj_set_width(stats, LV_PCT(100));
    lv_obj_set_flex_flow(stats, LV_FLEX_FLOW_ROW);
    lv_obj_set_style_pad_column(stats, 8, 0);
    st->range = stat(stats, "Min / maks");
    st->precip = stat(stats, "Opady");
    st->wind = stat(stats, "Wiatr");

    if (h >= HOURS_H) {
        lv_obj_t *spacer = ds_scr_box(body);
        lv_obj_set_flex_grow(spacer, 1);
        ds_scr_label(body, &ds_font_16, DS_C_MUTED, "Najbliższe godziny");
        st->hours = ds_wstart_hours_create(body);
    }
    return st;
}

static void update(void *state, const ds_model_t *m, ds_slot_mask_t changed)
{
    wx_t *st = state;
    (void)changed;
    if (st == NULL || m == NULL) {
        return;
    }
    /* An off topic (NULL) shows nothing. */
    ds_topic_view_t view = ds_wstart_view(m, st->topic);
    ds_scr_panel_show(&st->panel, m, view, DS_T_WEATHER);
    if (st->hours != NULL) {
        lv_obj_clean(st->hours);
    }
    bool data = view == DS_VIEW_DATA || view == DS_VIEW_STALE;
    lv_obj_set_hidden(st->body, !data);
    lv_obj_set_hidden(st->stale, view != DS_VIEW_STALE);
    const ds_weather_t *w = data ? ds_model_weather(m, st->topic) : NULL;
    if (w == NULL) {
        return;
    }
    char a[16];
    char b[16];
    lv_image_set_src(st->icon, ds_weather_icon(w->weather_code, w->is_day, st->big_icon));
    ds_scr_temp(a, sizeof(a), w->temp_c);
    lv_label_set_text(st->temp, a);
    lv_label_set_text(st->desc, w->description);
    ds_scr_temp(a, sizeof(a), w->apparent_c);
    lv_label_set_text_fmt(st->feels, "Odczuwalna %s", a);
    ds_scr_temp(a, sizeof(a), w->today.min_c);
    ds_scr_temp(b, sizeof(b), w->today.max_c);
    lv_label_set_text_fmt(st->range, "%s / %s", a, b);
    if (w->today.has_precip_prob_pct) {
        int32_t pct = w->today.precip_prob_pct;
        lv_label_set_text_fmt(st->precip, "%d%%", (int)(pct < 0 ? 0 : pct > 100 ? 100 : pct));
    } else {
        lv_label_set_text(st->precip, "–");
    }
    lv_label_set_text_fmt(st->wind, "%d km/h", (int)ds_scr_round(w->wind_kmh, 0, 999));
    if (st->hours != NULL) {
        ds_wstart_hours_fill(st->hours, m, w);
    }
}

static void destroy(void *state)
{
    free(state);
}

static const ds_widget_type_t k_type = {
    "weather_now", 3, 2, create, update, destroy, NULL,
};

const ds_widget_type_t *ds_w_weather_now_type(void)
{
    return &k_type;
}
