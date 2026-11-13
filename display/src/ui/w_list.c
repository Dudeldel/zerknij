/*
 * Generic list widget "list" (layouts spec §8): the data of a view.<source>.list topic.
 *
 * A card with the view's header (title, stale mark, count) and a scrollable list of rows:
 * an icon from the macro vocabulary (ds_macro_icon_glyph; none for an unknown name), the
 * title (two lines at most), the subtitle and a badge. A row with an action runs it on a
 * tap (the busy look and the error toast as on the other screens); the action is attached
 * to the list object, so it survives the rebuild of the rows on every update, and the row
 * it was started from stays dimmed. Locked (the view redacted): the count only, no items.
 */
#include "ui/w_list.h"

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "assets/ds_fonts.h"
#include "assets/ds_icons.h"
#include "ui/ds_macro_look.h"
#include "ui/ds_theme.h"
#include "ui/ds_ui.h"
#include "ui/ds_widgets.h"
#include "ui/scr_util.h"
#include "ui/w_generic.h"

typedef struct {
    char topic[DS_STR_TOPIC];
    lv_obj_t *box;
    lv_obj_t *card;
    lv_obj_t *header;
    lv_obj_t *title;
    lv_obj_t *stale;
    lv_obj_t *spacer;
    lv_obj_t *count;
    lv_obj_t *list;
    lv_obj_t *unavailable;
    /* Row whose action is in progress; -1: none. */
    int32_t pending;
} w_list_t;

/* --- Actions ----------------------------------------------------------------------- */

static void on_action_done(lv_obj_t *owner, const ds_action_result_t *res)
{
    /* The list object owns the action, so its state is alive. */
    w_list_t *st = lv_obj_get_user_data(owner);
    st->pending = -1;
    uint32_t n = lv_obj_get_child_count(owner);
    for (uint32_t i = 0; i < n; i++) {
        lv_obj_remove_state(lv_obj_get_child(owner, (int32_t)i), LV_STATE_DISABLED);
    }
    ds_scr_check_result(res);
}

static void on_row_clicked(lv_event_t *e)
{
    lv_obj_t *row = lv_event_get_current_target(e);
    lv_obj_t *list = lv_obj_get_parent(row);
    w_list_t *st = lv_obj_get_user_data(list);
    int32_t i = (int32_t)(uintptr_t)lv_event_get_user_data(e);
    const ds_model_t *m = ds_ui_model();
    const ds_view_list_t *v = m != NULL ? ds_model_view_list(m, st->topic) : NULL;
    if (v == NULL || st->pending >= 0 || !ds_view_item_has_action(v, i)) {
        return;
    }
    const char *params = ds_view_item_params(v, i);
    /*
     * The view's strings live in the model, which a rebuild (or a result delivered
     * synchronously) may replace, so keep a copy of the name; the params are only read by
     * ds_scr_action before it returns.
     */
    char name[DS_VIEW_ACTION_NAME];
    snprintf(name, sizeof(name), "%s", ds_view_item_action(v, i));
    st->pending = i;
    if (!ds_scr_action(list, DS_SCR_BUSY_NONE, name, params[0] != '\0' ? params : "{}",
                       on_action_done)) {
        st->pending = -1;
        return;
    }
    /* The result may have arrived already. */
    if (st->pending == i) {
        lv_obj_add_state(row, LV_STATE_DISABLED);
    }
}

/* --- Rows -------------------------------------------------------------------------- */

static void add_row(w_list_t *st, const ds_view_list_t *v, int i)
{
    bool active = ds_view_item_has_action(v, i);
    lv_obj_t *row;
    if (active) {
        row = ds_scr_action_row(st->list, true, on_row_clicked, (uint32_t)i);
    } else {
        row = ds_scr_row(st->list);
        lv_obj_set_clickable(row, false);
    }
    lv_obj_set_flex_flow(row, LV_FLEX_FLOW_ROW);
    lv_obj_set_flex_align(row, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_column(row, 10, 0);
    if (st->pending == i) {
        lv_obj_add_state(row, LV_STATE_DISABLED);
    }

    /* A row without a (known) icon keeps its place, so the titles line up. */
    const char *glyph = ds_macro_icon_glyph(ds_view_item_icon(v, i));
    if (glyph != NULL) {
        ds_scr_label(row, &ds_icons_24, DS_C_ACCENT, glyph);
    } else {
        lv_obj_t *sp = ds_scr_box(row);
        lv_obj_set_size(sp, ds_wg_text_width(DS_ICON_DONE, &ds_icons_24), 1);
    }
    lv_obj_t *col = ds_scr_box(row);
    lv_obj_set_flex_grow(col, 1);
    lv_obj_set_flex_flow(col, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_style_pad_row(col, 1, 0);
    lv_obj_t *title = ds_scr_label(col, &ds_font_16, DS_C_TEXT, ds_view_item_title(v, i));
    lv_obj_set_width(title, LV_PCT(100));
    lv_label_set_long_mode(title, LV_LABEL_LONG_MODE_DOTS);
    lv_obj_set_style_max_height(title, 2 * lv_font_get_line_height(&ds_font_16), 0);
    const char *subtitle = ds_view_item_subtitle(v, i);
    if (subtitle[0] != '\0') {
        ds_scr_label_dots(col, &ds_font_16, DS_C_MUTED, subtitle);
    }
    const char *badge = ds_view_item_badge(v, i);
    if (badge[0] != '\0') {
        ds_scr_pill(row, badge, DS_C_CHIP, DS_C_MUTED);
    }
}

/* --- Card -------------------------------------------------------------------------- */

static void set_count(w_list_t *st, int32_t count, bool show)
{
    show = show && count > 0;
    if (!show) {
        lv_label_set_text(st->count, "");
    } else if (count > 99) {
        lv_label_set_text(st->count, "99+");
    } else {
        lv_label_set_text_fmt(st->count, "%d", (int)count);
    }
    lv_obj_set_hidden(st->count, !show);
}

static void rebuild(w_list_t *st, const ds_model_t *m)
{
    if (st->unavailable != NULL) {
        lv_obj_delete(st->unavailable);
        st->unavailable = NULL;
    }
    ds_wg_state_t state = ds_wg_state(m, st->topic);
    lv_obj_set_hidden(st->card, state == DS_WG_UNAVAILABLE);
    int32_t scroll_y = ds_scr_list_begin(st->list);
    if (state == DS_WG_UNAVAILABLE) {
        st->unavailable = ds_wg_unavailable_create(st->box, m, st->topic, "Lista");
        return;
    }
    const ds_view_list_t *v = (state == DS_WG_DATA || state == DS_WG_STALE)
                                  ? ds_model_view_list(m, st->topic)
                                  : NULL;
    int32_t locked_count = ds_wg_locked_count(m, st->topic);
    bool locked = locked_count > 0;
    lv_label_set_text(st->title, v != NULL ? ds_view_list_header(v) : "");
    lv_obj_set_hidden(st->title, v == NULL);
    lv_obj_set_hidden(st->stale, state != DS_WG_STALE);
    /* Locked: only the badge, from the left (no title to push it right). */
    lv_obj_set_hidden(st->spacer, locked);
    set_count(st, v != NULL ? ds_model_count(m, st->topic) : locked_count, v != NULL || locked);
    lv_obj_set_hidden(st->header, v == NULL && !locked);
    if (v == NULL) {
        ds_scr_list_end(st->list, 0);
        return;
    }
    for (int i = 0; i < v->n_items; i++) {
        add_row(st, v, i);
    }
    if (v->n_items == 0) {
        ds_scr_empty(st->list, DS_ICON_DONE, "Brak pozycji");
    }
    ds_scr_list_end(st->list, scroll_y);
}

static void *list_create(lv_obj_t *parent, const ds_layout_t *l, const ds_layout_widget_t *cfg)
{
    w_list_t *st = calloc(1, sizeof(*st));
    if (st == NULL) {
        return NULL;
    }
    const char *topic = ds_layout_widget_topic(l, cfg, 0);
    snprintf(st->topic, sizeof(st->topic), "%s", topic != NULL ? topic : "");
    st->pending = -1;
    st->box = parent;

    st->card = ds_card_create(parent);
    lv_obj_set_size(st->card, LV_PCT(100), LV_PCT(100));
    lv_obj_set_flex_flow(st->card, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_style_pad_all(st->card, 12, 0);
    lv_obj_set_style_pad_row(st->card, 8, 0);

    st->header = ds_scr_box(st->card);
    lv_obj_set_width(st->header, LV_PCT(100));
    lv_obj_set_flex_flow(st->header, LV_FLEX_FLOW_ROW);
    lv_obj_set_flex_align(st->header, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER,
                          LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_column(st->header, 8, 0);
    st->title = ds_scr_label(st->header, &ds_font_20, DS_C_TEXT, "");
    lv_label_set_long_mode(st->title, LV_LABEL_LONG_MODE_DOTS);
    lv_obj_set_style_max_width(st->title, LV_PCT(70), 0);
    lv_obj_set_height(st->title, lv_font_get_line_height(&ds_font_20));
    st->stale = ds_stale_mark_create(st->header);
    lv_obj_set_hidden(st->stale, true);
    st->spacer = ds_scr_box(st->header);
    lv_obj_set_flex_grow(st->spacer, 1);
    st->count = ds_scr_pill(st->header, "", DS_C_ACCENT, DS_C_WHITE);
    lv_obj_set_hidden(st->count, true);

    st->list = ds_scr_list(st->card);
    lv_obj_set_user_data(st->list, st);
    return st;
}

static void list_update(void *state, const ds_model_t *m, ds_slot_mask_t changed)
{
    w_list_t *st = state;
    if (st == NULL || !ds_model_changed(m, changed, st->topic)) {
        return;
    }
    rebuild(st, m);
}

static void list_destroy(void *state)
{
    free(state);
}

static const ds_widget_type_t k_list = {"list", 2, 2, list_create, list_update, list_destroy,
                                        NULL};

const ds_widget_type_t *ds_w_list_type(void)
{
    return &k_list;
}
