/*
 * Widget "bitbucket" (layouts plan E6): pull requests waiting for review, a card with a
 * header and a list (the former Work screen's middle column). A row opens the PR on the
 * computer (bitbucket.open); a long press refreshes the topic.
 */
#include "ui/w_bitbucket.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "assets/ds_fonts.h"
#include "assets/ds_icons.h"
#include "cJSON.h"
#include "model/ds_text.h"
#include "ui/ds_theme.h"
#include "ui/w_work_util.h"

typedef struct {
    w_col_t col;
} bitbucket_t;

static void on_pr_clicked(lv_event_t *e)
{
    lv_obj_t *row = lv_event_get_current_target(e);
    uint32_t i = (uint32_t)(uintptr_t)lv_event_get_user_data(e);
    bitbucket_t *st = lv_obj_get_user_data(lv_obj_get_parent(row));
    const ds_model_t *m = ds_ui_model();
    const ds_bitbucket_t *bb =
        m != NULL && st != NULL && st->col.topic != NULL ? ds_model_bitbucket(m, st->col.topic)
                                                          : NULL;
    if (bb == NULL || i >= bb->n_reviews || bb->reviews[i].id[0] == '\0') {
        return;
    }
    char *params = ds_scr_params1("id", bb->reviews[i].id);
    ds_scr_action(row, DS_SCR_BUSY_DISABLE, "bitbucket.open", params, NULL);
    cJSON_free(params);
}

static void add_pr_row(lv_obj_t *list, const ds_bitbucket_review_t *pr, uint32_t i)
{
    lv_obj_t *row = ds_scr_action_row(list, pr->id[0] != '\0', on_pr_clicked, i);
    lv_obj_t *top = ds_scr_box(row);
    lv_obj_set_width(top, LV_PCT(100));
    lv_obj_set_flex_flow(top, LV_FLEX_FLOW_ROW);
    lv_obj_set_flex_align(top, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_column(top, 6, 0);
    char ref[DS_STR_NAME + 16];
    snprintf(ref, sizeof(ref), "%s#%d", pr->repo, (int)pr->number);
    char text[DS_STR_NAME];
    ds_text_copy(text, sizeof(text), pr->repo[0] != '\0' ? ref : pr->id);
    lv_obj_t *l = ds_scr_label(top, &ds_font_16, DS_C_BITBUCKET, text);
    lv_obj_set_flex_grow(l, 1);
    ds_scr_one_line(l);
    if (strcmp(pr->my_state, "approved") == 0) {
        ds_scr_pill(top, "zatwierdzony", DS_C_OK_BG, DS_C_OK_TEXT);
    } else if (strcmp(pr->my_state, "changes_requested") == 0) {
        ds_scr_pill(top, "zmiany", DS_C_DANGER_BG, DS_C_DANGER_TEXT);
    } else if (pr->draft) {
        ds_scr_pill(top, "szkic", DS_C_CHIP, DS_C_MUTED);
    }
    w_label_2lines(row, pr->title);
    if (pr->author[0] != '\0') {
        ds_scr_label_dots(row, &ds_font_16, DS_C_MUTED, pr->author);
    }
}

static void fill(bitbucket_t *st, const ds_bitbucket_t *bb)
{
    lv_obj_t *list = st->col.list;
    int32_t scroll_y = ds_scr_list_begin(list);
    for (uint8_t i = 0; i < bb->n_reviews; i++) {
        add_pr_row(list, &bb->reviews[i], i);
    }
    if (bb->n_reviews == 0) {
        ds_scr_empty(list, DS_ICON_DONE, "Brak PR-ów do przeglądu");
    }
    ds_scr_list_end(list, scroll_y);
}

static void *create(lv_obj_t *parent, const ds_layout_t *l, const ds_layout_widget_t *cfg)
{
    bitbucket_t *st = calloc(1, sizeof(*st));
    if (st == NULL) {
        return NULL;
    }
    w_col_create(&st->col, parent, ds_layout_widget_topic(l, cfg, 0), "Bitbucket",
                 DS_ICON_BITBUCKET, DS_C_BITBUCKET, st);
    return st;
}

static void update(void *state, const ds_model_t *m, ds_slot_mask_t changed)
{
    bitbucket_t *st = state;
    if (st == NULL || m == NULL || !w_col_touched(&st->col, m, changed)) {
        return;
    }
    const ds_bitbucket_t *bb = st->col.topic != NULL ? ds_model_bitbucket(m, st->col.topic) : NULL;
    ds_topic_view_t view = w_col_show(&st->col, m, bb != NULL ? bb->n_reviews : 0);
    if (w_view_has_data(view) && bb != NULL) {
        fill(st, bb);
    }
}

static void destroy(void *state)
{
    free(state);
}

static const ds_widget_type_t k_type = {"bitbucket", 2, 3, create, update, destroy, NULL};

const ds_widget_type_t *ds_w_bitbucket_type(void)
{
    return &k_type;
}
