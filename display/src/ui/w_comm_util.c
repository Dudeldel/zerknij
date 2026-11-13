#include "ui/w_comm_util.h"

#include "assets/ds_fonts.h"
#include "assets/ds_icons.h"
#include "ui/ds_modal.h"
#include "ui/ds_theme.h"
#include "ui/ds_widget.h"

/* Card padding 12 on both sides, the header (icon 34 and the row gap 6), one row and its gap. */
#define CARD_CHROME 64
#define ROW_PITCH 61

uint32_t ds_wc_tile_rows(int32_t box_h)
{
    int32_t room = box_h - CARD_CHROME;
    int32_t rows = room <= 0 ? 1 : (room + ROW_PITCH - 1) / ROW_PITCH;
    return (uint32_t)(rows > DS_MAX_ITEMS ? DS_MAX_ITEMS : rows);
}

int32_t ds_wc_box_height(const ds_layout_t *l, const ds_layout_widget_t *cfg)
{
    lv_area_t a = ds_widget_rect(l->cols, l->rows, cfg->at, cfg->size);
    return lv_area_get_height(&a);
}

void ds_wc_panel_fill(ds_scr_panel_t *p)
{
    lv_obj_set_size(p->slot, LV_PCT(100), LV_PCT(100));
}

lv_obj_t *ds_wc_row_top(lv_obj_t *row, const char *icon, uint32_t icon_color, const char *text)
{
    lv_obj_t *top = ds_scr_box(row);
    lv_obj_set_width(top, LV_PCT(100));
    lv_obj_set_flex_flow(top, LV_FLEX_FLOW_ROW);
    lv_obj_set_flex_align(top, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_column(top, 8, 0);
    if (icon != NULL) {
        ds_scr_label(top, &ds_icons_24, icon_color, icon);
    }
    lv_obj_t *l = ds_scr_label(top, &ds_font_20, DS_C_TEXT, text);
    lv_obj_set_flex_grow(l, 1);
    ds_scr_one_line(l);
    return top;
}

void ds_wc_cancel_children(lv_obj_t *list)
{
    if (list == NULL) {
        return;
    }
    uint32_t n = lv_obj_get_child_count(list);
    for (uint32_t i = 0; i < n; i++) {
        ds_scr_action_cancel(lv_obj_get_child(list, (int32_t)i));
    }
}

void ds_wc_modal_row_done(lv_obj_t *owner, const ds_action_result_t *res)
{
    (void)owner;
    if (ds_scr_check_result(res)) {
        ds_modal_close();
    }
}

lv_obj_t *ds_wc_modal_open(const char *title, lv_obj_t **note, lv_obj_t **list)
{
    lv_obj_t *content = ds_modal_open(title);
    if (content == NULL) {
        return NULL;
    }
    *note = ds_scr_box(content);
    lv_obj_set_size(*note, LV_PCT(100), LV_SIZE_CONTENT);
    *list = ds_scr_box(content);
    lv_obj_set_size(*list, LV_PCT(100), LV_SIZE_CONTENT);
    lv_obj_set_flex_flow(*list, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_style_pad_row(*list, 2, 0);
    return content;
}

void ds_wc_modal_note(lv_obj_t *note, const ds_model_t *m, ds_topic_t t, bool stale)
{
    lv_obj_clean(note);
    lv_obj_set_hidden(note, !stale);
    if (stale) {
        const ds_topic_meta_t *meta = ds_model_meta(m, ds_topic_name(t));
        const char *msg = meta->error[0] != '\0' ? meta->error : "Brak szczegółów";
        ds_scr_note(note, DS_ICON_HISTORY, "Dane nieaktualne", msg);
    }
}
