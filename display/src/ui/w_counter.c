/*
 * Generic counter widget "counter" (layouts spec §8): the data of a view.<source>.counter
 * topic, from 1×1 to 2×2.
 *
 * A card with the count (ds_font_72 from two rows up when it fits, otherwise ds_font_28; a
 * count over 999 reads "999+") and the label below it (ds_font_16, ds_font_20 from two rows
 * up, one line with an ellipsis), both left-aligned and centered vertically. Locked
 * (redacted): the count only. Stale: the stale mark in the top right corner.
 */
#include "ui/w_counter.h"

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
} w_counter_t;

static const lv_font_t *const k_fonts_tall[] = {&ds_font_72, &ds_font_28, &ds_font_20, &ds_font_16};

#define PAD_SMALL 8
#define PAD_BIG 14

static void build(w_counter_t *st, int32_t count, const char *label, bool stale)
{
    bool tall = st->h >= 2 * 82;
    int32_t pad = st->h < 100 ? PAD_SMALL : PAD_BIG;
    int32_t inner_w = st->w - 2 * pad;
    lv_obj_set_style_pad_all(st->card, pad, 0);
    lv_obj_set_style_pad_row(st->card, 2, 0);
    lv_obj_set_flex_flow(st->card, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_flex_align(st->card, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_START);

    char text[16];
    if (count > 999) {
        snprintf(text, sizeof(text), "999+");
    } else {
        snprintf(text, sizeof(text), "%d", (int)(count < 0 ? 0 : count));
    }
    const lv_font_t *f = ds_wg_fit_font(text, inner_w, tall ? k_fonts_tall : k_fonts_tall + 1,
                                        tall ? 4 : 3);
    lv_obj_t *num = ds_scr_label(st->card, f, DS_C_TEXT, text);
    lv_obj_set_width(num, LV_PCT(100));
    ds_scr_one_line(num);
    if (label != NULL && label[0] != '\0') {
        ds_scr_label_dots(st->card, tall ? &ds_font_20 : &ds_font_16, DS_C_MUTED, label);
    }
    if (stale) {
        lv_obj_t *mark = ds_stale_mark_create(st->card);
        lv_obj_set_ignore_layout(mark, true);
        lv_obj_align(mark, LV_ALIGN_TOP_RIGHT, 0, 0);
    }
}

static void rebuild(w_counter_t *st, const ds_model_t *m)
{
    if (st->unavailable != NULL) {
        lv_obj_delete(st->unavailable);
        st->unavailable = NULL;
    }
    lv_obj_clean(st->card);
    ds_wg_state_t state = ds_wg_state(m, st->topic);
    lv_obj_set_hidden(st->card, state == DS_WG_UNAVAILABLE);
    if (state == DS_WG_UNAVAILABLE) {
        st->unavailable = ds_wg_unavailable_create(st->box, m, st->topic, "Licznik");
    } else if (state == DS_WG_DATA || state == DS_WG_STALE) {
        const ds_view_counter_t *v = ds_model_view_counter(m, st->topic);
        if (v != NULL) {
            build(st, v->count, v->label, state == DS_WG_STALE);
        }
    } else if (state == DS_WG_LOCKED && ds_wg_locked_count(m, st->topic) >= 0) {
        build(st, ds_wg_locked_count(m, st->topic), NULL, false);
    }
}

static void *counter_create(lv_obj_t *parent, const ds_layout_t *l, const ds_layout_widget_t *cfg)
{
    w_counter_t *st = calloc(1, sizeof(*st));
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

static void counter_update(void *state, const ds_model_t *m, ds_slot_mask_t changed)
{
    w_counter_t *st = state;
    if (st == NULL || !ds_model_changed(m, changed, st->topic)) {
        return;
    }
    rebuild(st, m);
}

static void counter_destroy(void *state)
{
    free(state);
}

static const ds_widget_type_t k_counter = {"counter", 1, 1, counter_create, counter_update,
                                           counter_destroy, NULL};

const ds_widget_type_t *ds_w_counter_type(void)
{
    return &k_counter;
}
