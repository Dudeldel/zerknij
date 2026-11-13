/* Shared widgets: only objects' local styles and styles from ds_theme. */
#include "ds_widgets.h"

#include "assets/ds_fonts.h"
#include "assets/ds_icons.h"
#include "ds_theme.h"

/* Gradient darkening of the source icon: 15% (38/255). */
#define DS_SOURCE_DARKEN ((lv_opa_t)38)
/* From this size the source icon gets a 32 px glyph, below 24 px. */
#define DS_SOURCE_ICON_LARGE_MIN 44

/* Action button: child 0 is the icon slot (icon, spinner while in progress), 1 is the text. */
#define DS_BTN_SLOT_SIZE 24

lv_obj_t *ds_card_create(lv_obj_t *parent)
{
    lv_obj_t *card = lv_obj_create(parent);
    lv_obj_add_style(card, &ds_style_card, 0);
    lv_obj_set_size(card, LV_SIZE_CONTENT, LV_SIZE_CONTENT);
    lv_obj_set_scrollable(card, false);
    return card;
}

lv_obj_t *ds_source_icon_create(lv_obj_t *parent, const char *icon, uint32_t color, int32_t size)
{
    lv_color_t base = lv_color_hex(color);

    lv_obj_t *box = lv_obj_create(parent);
    lv_obj_remove_style_all(box);
    lv_obj_set_size(box, size, size);
    lv_obj_set_scrollable(box, false);
    lv_obj_set_clickable(box, false);
    lv_obj_set_overflow_visible(box, true);
    lv_obj_set_style_radius(box, size * 2 / 7, 0);
    lv_obj_set_style_bg_opa(box, LV_OPA_COVER, 0);
    lv_obj_set_style_bg_color(box, base, 0);
    lv_obj_set_style_bg_grad_color(box, lv_color_darken(base, DS_SOURCE_DARKEN), 0);
    lv_obj_set_style_bg_grad_dir(box, LV_GRAD_DIR_VER, 0);
    /* Soft glow in the source color. */
    lv_obj_set_style_shadow_width(box, size / 4, 0);
    lv_obj_set_style_shadow_offset_y(box, size / 16, 0);
    lv_obj_set_style_shadow_color(box, base, 0);
    lv_obj_set_style_shadow_opa(box, LV_OPA_30, 0);

    lv_obj_t *glyph = lv_label_create(box);
    const lv_font_t *font = size >= DS_SOURCE_ICON_LARGE_MIN ? &ds_icons_32 : &ds_icons_24;
    lv_obj_set_style_text_font(glyph, font, 0);
    lv_obj_set_style_text_color(glyph, lv_color_white(), 0);
    lv_label_set_text(glyph, icon != NULL ? icon : "");
    lv_obj_center(glyph);
    return box;
}

lv_obj_t *ds_badge_create(lv_obj_t *parent)
{
    lv_obj_t *badge = lv_label_create(parent);
    lv_obj_set_style_text_font(badge, &ds_font_16, 0);
    lv_obj_set_style_text_color(badge, lv_color_white(), 0);
    lv_obj_set_style_text_align(badge, LV_TEXT_ALIGN_CENTER, 0);
    lv_obj_set_style_bg_color(badge, lv_color_hex(DS_C_ACCENT), 0);
    lv_obj_set_style_bg_opa(badge, LV_OPA_COVER, 0);
    lv_obj_set_style_radius(badge, LV_RADIUS_CIRCLE, 0);
    /* Outline in the card color separates the badge from the icon underneath. */
    lv_obj_set_style_border_color(badge, lv_color_hex(DS_C_CARD), 0);
    lv_obj_set_style_border_width(badge, 2, 0);
    lv_obj_set_style_pad_hor(badge, 7, 0);
    lv_obj_set_style_pad_ver(badge, 1, 0);
    lv_obj_set_style_min_width(badge, 26, 0);
    lv_label_set_text(badge, "");
    lv_obj_set_hidden(badge, true);
    return badge;
}

void ds_badge_set(lv_obj_t *badge, int32_t count)
{
    if (count <= 0) {
        /* Hidden without text (no content beyond the view). */
        lv_label_set_text(badge, "");
        lv_obj_set_hidden(badge, true);
        return;
    }
    if (count > 99) {
        lv_label_set_text(badge, "99+");
    } else {
        lv_label_set_text_fmt(badge, "%d", (int)count);
    }
    lv_obj_set_hidden(badge, false);
}

lv_obj_t *ds_action_button_create(lv_obj_t *parent, const char *icon, const char *text)
{
    lv_color_t accent = lv_color_hex(DS_C_ACCENT);

    lv_obj_t *btn = lv_button_create(parent);
    lv_obj_set_size(btn, LV_SIZE_CONTENT, 48);
    lv_obj_set_style_radius(btn, 14, 0);
    lv_obj_set_style_pad_hor(btn, 18, 0);
    lv_obj_set_style_pad_ver(btn, 0, 0);
    lv_obj_set_style_bg_color(btn, accent, 0);
    lv_obj_set_style_bg_grad_color(btn, lv_color_hex(DS_C_ACCENT_DARK), 0);
    lv_obj_set_style_bg_grad_dir(btn, LV_GRAD_DIR_VER, 0);
    lv_obj_set_style_shadow_color(btn, accent, 0);
    lv_obj_set_style_shadow_width(btn, 12, 0);
    lv_obj_set_style_shadow_offset_y(btn, 3, 0);
    lv_obj_set_style_shadow_opa(btn, LV_OPA_30, 0);
    lv_obj_set_style_text_color(btn, lv_color_white(), 0);
    lv_obj_set_flex_flow(btn, LV_FLEX_FLOW_ROW);
    lv_obj_set_flex_align(btn, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_column(btn, 8, 0);
    /* In progress: dimmed instead of the default theme's grey filter. */
    lv_obj_set_style_recolor_opa(btn, LV_OPA_TRANSP, LV_STATE_DISABLED);
    lv_obj_set_style_opa(btn, LV_OPA_70, LV_STATE_DISABLED);
    lv_obj_set_style_shadow_opa(btn, LV_OPA_TRANSP, LV_STATE_DISABLED);

    lv_obj_t *slot = lv_obj_create(btn);
    lv_obj_remove_style_all(slot);
    lv_obj_set_size(slot, DS_BTN_SLOT_SIZE, DS_BTN_SLOT_SIZE);
    lv_obj_set_scrollable(slot, false);
    lv_obj_set_clickable(slot, false);
    lv_obj_t *glyph = lv_label_create(slot);
    lv_obj_set_style_text_font(glyph, &ds_icons_24, 0);
    lv_label_set_text(glyph, icon != NULL ? icon : "");
    lv_obj_center(glyph);
    if (icon == NULL) {
        lv_obj_set_hidden(slot, true);
    }

    lv_obj_t *label = lv_label_create(btn);
    lv_obj_set_style_text_font(label, &ds_font_20, 0);
    lv_label_set_text(label, text != NULL ? text : "");
    return btn;
}

void ds_action_button_set_busy(lv_obj_t *btn, bool busy)
{
    lv_obj_t *slot = lv_obj_get_child(btn, 0);
    if (slot == NULL) {
        return;
    }
    lv_obj_t *glyph = lv_obj_get_child(slot, 0);
    lv_obj_t *spinner = lv_obj_get_child(slot, 1);
    bool has_icon = glyph != NULL && lv_label_get_text(glyph)[0] != '\0';

    if (busy) {
        lv_obj_add_state(btn, LV_STATE_DISABLED);
        lv_obj_set_hidden(slot, false);
        if (glyph != NULL) {
            lv_obj_set_hidden(glyph, true);
        }
        if (spinner == NULL) {
            spinner = lv_spinner_create(slot);
            lv_obj_set_size(spinner, DS_BTN_SLOT_SIZE, DS_BTN_SLOT_SIZE);
            lv_obj_center(spinner);
            lv_obj_set_style_arc_width(spinner, 3, LV_PART_MAIN);
            lv_obj_set_style_arc_width(spinner, 3, LV_PART_INDICATOR);
            lv_obj_set_style_arc_color(spinner, lv_color_white(), LV_PART_MAIN);
            lv_obj_set_style_arc_opa(spinner, LV_OPA_30, LV_PART_MAIN);
            lv_obj_set_style_arc_color(spinner, lv_color_white(), LV_PART_INDICATOR);
        }
    } else {
        lv_obj_remove_state(btn, LV_STATE_DISABLED);
        if (spinner != NULL) {
            lv_obj_delete(spinner);
        }
        if (glyph != NULL) {
            lv_obj_set_hidden(glyph, false);
        }
        if (!has_icon) {
            lv_obj_set_hidden(slot, true);
        }
    }
}

lv_obj_t *ds_stale_mark_create(lv_obj_t *parent)
{
    lv_obj_t *mark = lv_label_create(parent);
    lv_obj_set_style_text_font(mark, &ds_icons_24, 0);
    lv_obj_set_style_text_color(mark, lv_color_hex(DS_C_MUTED), 0);
    lv_label_set_text(mark, DS_ICON_HISTORY);
    return mark;
}

/*
 * The grey card; narrow: only the title, wrapped, with a smaller padding (no icon, no
 * message: they do not fit one grid column).
 */
static lv_obj_t *unavailable_card(lv_obj_t *parent, const char *title, const char *message,
                                  bool narrow)
{
    lv_obj_t *card = ds_card_create(parent);
    lv_obj_set_width(card, LV_PCT(100));
    lv_obj_set_style_bg_color(card, lv_color_hex(DS_C_UNAVAILABLE), 0);
    lv_obj_set_style_shadow_opa(card, LV_OPA_TRANSP, 0);
    lv_obj_set_flex_flow(card, LV_FLEX_FLOW_ROW);
    lv_obj_set_flex_align(card, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_column(card, 12, 0);
    if (narrow) {
        lv_obj_set_style_pad_all(card, 10, 0);
    } else {
        lv_obj_t *icon = lv_label_create(card);
        lv_obj_set_style_text_font(icon, &ds_icons_32, 0);
        lv_obj_set_style_text_color(icon, lv_color_hex(DS_C_MUTED), 0);
        lv_label_set_text(icon, DS_ICON_CLOUD_OFF);
    }

    lv_obj_t *col = lv_obj_create(card);
    lv_obj_remove_style_all(col);
    lv_obj_set_height(col, LV_SIZE_CONTENT);
    lv_obj_set_flex_grow(col, 1);
    lv_obj_set_flex_flow(col, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_style_pad_row(col, 2, 0);

    lv_obj_t *head = lv_label_create(col);
    lv_obj_set_style_text_font(head, &ds_font_20, 0);
    lv_obj_set_style_text_color(head, lv_color_hex(DS_C_MUTED), 0);
    lv_label_set_text(head, title != NULL ? title : "");
    if (narrow) {
        lv_obj_set_width(head, LV_PCT(100));
        lv_label_set_long_mode(head, LV_LABEL_LONG_MODE_WRAP);
        return card;
    }

    lv_obj_t *body = lv_label_create(col);
    lv_obj_add_style(body, &ds_style_muted, 0);
    lv_obj_set_width(body, LV_PCT(100));
    lv_label_set_long_mode(body, LV_LABEL_LONG_MODE_WRAP);
    lv_label_set_text(body, message != NULL ? message : "");
    return card;
}

lv_obj_t *ds_unavailable_card_create(lv_obj_t *parent, const char *title, const char *message)
{
    return unavailable_card(parent, title, message, false);
}

lv_obj_t *ds_unavailable_card_create_narrow(lv_obj_t *parent, const char *title)
{
    return unavailable_card(parent, title, NULL, true);
}
