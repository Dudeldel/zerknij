/*
 * Generic value widget "value" (layouts spec §8): the data of a view.<source>.value topic,
 * from 1×1 to 3×2.
 *
 * A card with the label (small, muted), the value (the largest font of ds_font_72/28/20/16
 * in which it fits on one line; ds_font_72 only for digits and the symbols it has and only
 * from two rows up) and the detail:
 *   - 1 row, one column (118×82): label and value, no detail;
 *   - 1 row, wider: label above, the value with the detail next to it on one line;
 *   - 2 rows: label, the big value in the middle, the detail (ds_font_20, two lines at most)
 *     at the bottom.
 * Locked (redacted): the count only when the view has one. Stale: the stale mark next to the
 * label.
 */
#include "ui/w_value.h"

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "assets/ds_fonts.h"
#include "ui/ds_theme.h"
#include "ui/ds_widgets.h"
#include "ui/scr_util.h"
#include "ui/w_generic.h"

typedef struct {
    char topic[DS_STR_TOPIC];
    lv_obj_t *box;
    lv_obj_t *card;
    lv_obj_t *unavailable;
    int32_t w, h;
} w_value_t;

static const lv_font_t *const k_fonts_tall[] = {&ds_font_72, &ds_font_28, &ds_font_20, &ds_font_16};
static const lv_font_t *const k_fonts_flat[] = {&ds_font_28, &ds_font_20, &ds_font_16};

#define PAD_SMALL 8
#define PAD_BIG 14

/* A label of one line with an ellipsis, as wide as its text but at most max_w. */
static lv_obj_t *line(lv_obj_t *parent, const lv_font_t *font, uint32_t color, const char *text,
                      int32_t max_w)
{
    lv_obj_t *l = ds_scr_label(parent, font, color, text);
    int32_t tw = ds_wg_text_width(text, font) + 1;
    lv_obj_set_width(l, tw < max_w ? tw : max_w);
    ds_scr_one_line(l);
    return l;
}

static void build_data(w_value_t *st, const ds_view_value_t *v, bool stale)
{
    int32_t pad = st->h < 100 ? PAD_SMALL : PAD_BIG;
    int32_t inner_w = st->w - 2 * pad;
    bool tall = st->h >= 2 * 82;
    lv_obj_set_style_pad_all(st->card, pad, 0);
    lv_obj_set_style_pad_row(st->card, tall ? 6 : 2, 0);
    lv_obj_set_flex_flow(st->card, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_flex_align(st->card, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_START);

    /* Label (and the stale mark). */
    int32_t mark_w = stale ? 28 : 0;
    if (v->label[0] != '\0' || stale) {
        lv_obj_t *top = ds_scr_box(st->card);
        lv_obj_set_width(top, LV_PCT(100));
        lv_obj_set_flex_flow(top, LV_FLEX_FLOW_ROW);
        lv_obj_set_flex_align(top, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER,
                              LV_FLEX_ALIGN_CENTER);
        lv_obj_set_style_pad_column(top, 6, 0);
        if (v->label[0] != '\0') {
            line(top, &ds_font_16, DS_C_MUTED, v->label, inner_w - mark_w);
        }
        if (stale) {
            lv_obj_t *sp = ds_scr_box(top);
            lv_obj_set_flex_grow(sp, 1);
            ds_stale_mark_create(top);
        }
    }

    bool has_detail = v->detail[0] != '\0';
    if (st->h < 100) {
        /* One row: the value, and the detail next to it when there is room. */
        bool beside = has_detail && st->w >= 2 * 118;
        lv_obj_t *row = ds_scr_box(st->card);
        lv_obj_set_width(row, LV_PCT(100));
        lv_obj_set_flex_flow(row, LV_FLEX_FLOW_ROW);
        lv_obj_set_flex_align(row, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_END, LV_FLEX_ALIGN_END);
        lv_obj_set_style_pad_column(row, 10, 0);
        int32_t vmax = beside ? inner_w * 6 / 10 : inner_w;
        const lv_font_t *f = ds_wg_fit_font(v->value, vmax, k_fonts_flat, 3);
        lv_obj_t *val = line(row, f, DS_C_TEXT, v->value, vmax);
        if (beside) {
            int32_t room = inner_w - lv_obj_get_style_width(val, LV_PART_MAIN) - 10;
            lv_obj_t *d = line(row, &ds_font_16, DS_C_MUTED, v->detail, room);
            lv_obj_set_style_pad_bottom(d, 3, 0);
        }
        return;
    }

    /* Two rows or more: the big value in the middle, the detail at the bottom. */
    lv_obj_t *mid = ds_scr_box(st->card);
    lv_obj_set_width(mid, LV_PCT(100));
    lv_obj_set_flex_grow(mid, 1);
    lv_obj_set_flex_flow(mid, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_flex_align(mid, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_START);
    const lv_font_t *f = ds_wg_fit_font(v->value, inner_w, k_fonts_tall, 4);
    line(mid, f, DS_C_TEXT, v->value, inner_w);
    if (has_detail) {
        lv_obj_t *d = ds_scr_label(st->card, &ds_font_20, DS_C_MUTED, v->detail);
        lv_obj_set_width(d, LV_PCT(100));
        lv_label_set_long_mode(d, LV_LABEL_LONG_MODE_DOTS);
        lv_obj_set_style_max_height(d, 2 * lv_font_get_line_height(&ds_font_20), 0);
    }
}

/* Locked: the count in the value's place. */
static void build_locked(w_value_t *st, int32_t count)
{
    int32_t pad = st->h < 100 ? PAD_SMALL : PAD_BIG;
    lv_obj_set_style_pad_all(st->card, pad, 0);
    lv_obj_set_flex_flow(st->card, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_flex_align(st->card, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_START);
    char text[16];
    snprintf(text, sizeof(text), "%d", (int)count);
    const lv_font_t *f = ds_wg_fit_font(text, st->w - 2 * pad,
                                        st->h >= 2 * 82 ? k_fonts_tall : k_fonts_tall + 1,
                                        st->h >= 2 * 82 ? 4 : 3);
    line(st->card, f, DS_C_TEXT, text, st->w - 2 * pad);
}

static void rebuild(w_value_t *st, const ds_model_t *m)
{
    if (st->unavailable != NULL) {
        lv_obj_delete(st->unavailable);
        st->unavailable = NULL;
    }
    lv_obj_clean(st->card);
    ds_wg_state_t state = ds_wg_state(m, st->topic);
    lv_obj_set_hidden(st->card, state == DS_WG_UNAVAILABLE);
    if (state == DS_WG_UNAVAILABLE) {
        st->unavailable = ds_wg_unavailable_create(st->box, m, st->topic, "Wartość");
    } else if (state == DS_WG_DATA || state == DS_WG_STALE) {
        const ds_view_value_t *v = ds_model_view_value(m, st->topic);
        if (v != NULL) {
            build_data(st, v, state == DS_WG_STALE);
        }
    } else if (state == DS_WG_LOCKED && ds_wg_locked_count(m, st->topic) >= 0) {
        build_locked(st, ds_wg_locked_count(m, st->topic));
    }
}

static void *value_create(lv_obj_t *parent, const ds_layout_t *l, const ds_layout_widget_t *cfg)
{
    w_value_t *st = calloc(1, sizeof(*st));
    if (st == NULL) {
        return NULL;
    }
    const char *topic = ds_layout_widget_topic(l, cfg, 0);
    snprintf(st->topic, sizeof(st->topic), "%s", topic != NULL ? topic : "");
    st->box = parent;
    st->w = ds_wg_box_w(parent);
    st->h = ds_wg_box_h(parent);
    st->card = ds_card_create(parent);
    lv_obj_set_size(st->card, LV_PCT(100), LV_PCT(100));
    return st;
}

static void value_update(void *state, const ds_model_t *m, ds_slot_mask_t changed)
{
    w_value_t *st = state;
    if (st == NULL || !ds_model_changed(m, changed, st->topic)) {
        return;
    }
    rebuild(st, m);
}

static void value_destroy(void *state)
{
    free(state);
}

static const ds_widget_type_t k_value = {"value", 1, 1, value_create, value_update, value_destroy,
                                         NULL};

const ds_widget_type_t *ds_w_value_type(void)
{
    return &k_value;
}
