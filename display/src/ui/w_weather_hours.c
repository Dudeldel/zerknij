/*
 * weather_hours: the "Najbliższe godziny" strip: for every hour of the forecast its time, icon
 * and temperature, scrolling sideways when more hours than fit (3×2 to 6×2 cells).
 */
#include "ui/w_weather_hours.h"

#include <stdlib.h>

#include "assets/ds_fonts.h"
#include "ui/ds_theme.h"
#include "ui/ds_widgets.h"
#include "ui/scr_util.h"
#include "ui/w_start_util.h"

typedef struct {
    const char *topic; /* the layout's, valid until destroy; NULL: off */
    ds_scr_panel_t panel;
    lv_obj_t *body;
    lv_obj_t *stale;
    lv_obj_t *hours;
} hours_t;

static void *create(lv_obj_t *parent, const ds_layout_t *l, const ds_layout_widget_t *cfg)
{
    hours_t *st = calloc(1, sizeof(*st));
    if (st == NULL) {
        return NULL;
    }
    st->topic = ds_wstart_topic(l, cfg);

    ds_scr_panel_create(&st->panel, parent, DS_T_WEATHER, "Pogoda");
    lv_obj_set_size(st->panel.slot, LV_PCT(100), LV_PCT(100));
    lv_obj_t *card = st->panel.card;
    /* The same warm gradient as weather_now. */
    lv_obj_set_style_bg_color(card, lv_color_hex(DS_C_WEATHER_TOP), 0);
    lv_obj_set_style_bg_grad_color(card, lv_color_hex(DS_C_CARD), 0);
    lv_obj_set_style_bg_grad_dir(card, LV_GRAD_DIR_VER, 0);

    lv_obj_t *body = ds_scr_box(card);
    lv_obj_set_size(body, LV_PCT(100), LV_PCT(100));
    lv_obj_set_flex_flow(body, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_style_pad_row(body, 4, 0);
    st->body = body;

    /* "Stale" mark in the top right corner of the card. */
    st->stale = ds_stale_mark_create(card);
    lv_obj_set_floating(st->stale, true);
    lv_obj_align(st->stale, LV_ALIGN_TOP_RIGHT, 0, 0);
    lv_obj_set_hidden(st->stale, true);

    ds_scr_label(body, &ds_font_16, DS_C_MUTED, "Najbliższe godziny");
    /* The strip takes the rest of the height, its hours centred in it. */
    st->hours = ds_wstart_hours_create(body);
    lv_obj_set_height(st->hours, LV_PCT(100));
    lv_obj_set_flex_grow(st->hours, 1);
    lv_obj_set_flex_align(st->hours, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER,
                          LV_FLEX_ALIGN_CENTER);
    return st;
}

static void update(void *state, const ds_model_t *m, ds_slot_mask_t changed)
{
    hours_t *st = state;
    (void)changed;
    if (st == NULL || m == NULL) {
        return;
    }
    /* An off topic (NULL) shows nothing. */
    ds_topic_view_t view = ds_wstart_view(m, st->topic);
    ds_scr_panel_show(&st->panel, m, view, DS_T_WEATHER);
    lv_obj_clean(st->hours);
    bool data = view == DS_VIEW_DATA || view == DS_VIEW_STALE;
    lv_obj_set_hidden(st->body, !data);
    lv_obj_set_hidden(st->stale, view != DS_VIEW_STALE);
    if (data) {
        ds_wstart_hours_fill(st->hours, m, ds_model_weather(m, st->topic));
    }
}

static void destroy(void *state)
{
    free(state);
}

static const ds_widget_type_t k_type = {
    "weather_hours", 3, 2, create, update, destroy, NULL,
};

const ds_widget_type_t *ds_w_weather_hours_type(void)
{
    return &k_type;
}
