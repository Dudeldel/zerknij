/* Shared parts of the agent widgets: logo and card header. */
#include "ui/w_agent.h"

#include "assets/ds_fonts.h"
#include "assets/ds_icons.h"
#include "ui/ds_theme.h"
#include "ui/ds_widgets.h"
#include "ui/scr_util.h"

bool ds_w_agent_is_codex(const ds_layout_widget_t *cfg)
{
    return cfg != NULL && cfg->agent == DS_LAYOUT_AGENT_CODEX;
}

void ds_w_agent_icon(lv_obj_t *parent, bool codex, int32_t size)
{
    if (!codex) {
        ds_source_icon_create(parent, DS_ICON_CLAUDE_LOGO, DS_C_CLAUDE, size);
        return;
    }
    lv_obj_t *box = ds_scr_box(parent);
    lv_obj_set_size(box, size, size);
    lv_obj_set_style_radius(box, size * 2 / 7, 0);
    lv_obj_set_style_bg_opa(box, LV_OPA_COVER, 0);
    lv_obj_set_style_bg_color(box, lv_color_hex(DS_C_WHITE), 0);
    lv_obj_set_style_border_width(box, 1, 0);
    lv_obj_set_style_border_color(box, lv_color_hex(DS_C_CHIP), 0);
    lv_obj_t *glyph = ds_scr_label(box, &ds_icons_24, DS_C_CODEX, DS_ICON_OPENAI);
    lv_obj_center(glyph);
}

void ds_w_agent_header(lv_obj_t *card, bool codex, int32_t icon, const char *title, bool stale)
{
    lv_obj_t *row = ds_scr_box(card);
    lv_obj_set_size(row, LV_PCT(100), LV_SIZE_CONTENT);
    lv_obj_set_flex_flow(row, LV_FLEX_FLOW_ROW);
    lv_obj_set_flex_align(row, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_column(row, 10, 0);
    ds_w_agent_icon(row, codex, icon);
    ds_scr_label(row, &ds_font_20, DS_C_TEXT, title);
    if (stale) {
        ds_stale_mark_create(row);
    }
}
