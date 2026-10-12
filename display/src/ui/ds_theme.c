/* Theme: the LVGL default theme with our colors and font, and shared styles. */
#include "ds_theme.h"

#include <stdbool.h>
#include <string.h>

#include "assets/ds_fonts.h"
/* Full lv_theme_t type (the theme in static memory instead of lv_theme_create). */
#include "src/themes/lv_theme_private.h"

lv_style_t ds_style_card;
lv_style_t ds_style_title;
lv_style_t ds_style_muted;

/* Background and text of the screens; added by the child theme to every screen. */
static lv_style_t s_style_screen;
static bool s_styles_ready;

/*
 * Child theme over the default theme in static memory: without allocation
 * and without depending on the LVGL allocator. On every ds_theme_init it is filled
 * anew with a copy of the default theme (also after lv_deinit in tests).
 */
static lv_theme_t s_theme_storage;

static void init_styles(void)
{
    if (s_styles_ready) {
        /* Re-initialization (after lv_deinit in tests): releasing the old values. */
        lv_style_reset(&s_style_screen);
        lv_style_reset(&ds_style_card);
        lv_style_reset(&ds_style_title);
        lv_style_reset(&ds_style_muted);
    }

    lv_style_init(&s_style_screen);
    lv_style_set_bg_color(&s_style_screen, lv_color_hex(DS_C_BG));
    lv_style_set_bg_opa(&s_style_screen, LV_OPA_COVER);
    lv_style_set_text_color(&s_style_screen, lv_color_hex(DS_C_TEXT));
    lv_style_set_text_font(&s_style_screen, &ds_font_20);

    lv_style_init(&ds_style_card);
    lv_style_set_bg_color(&ds_style_card, lv_color_hex(DS_C_CARD));
    lv_style_set_bg_opa(&ds_style_card, LV_OPA_COVER);
    lv_style_set_radius(&ds_style_card, 16);
    lv_style_set_border_width(&ds_style_card, 0);
    lv_style_set_shadow_width(&ds_style_card, 14);
    lv_style_set_shadow_offset_y(&ds_style_card, 3);
    lv_style_set_shadow_color(&ds_style_card, lv_color_hex(DS_C_SHADOW));
    lv_style_set_shadow_opa(&ds_style_card, (lv_opa_t)(255 * 12 / 100));
    lv_style_set_pad_all(&ds_style_card, 14);
    lv_style_set_text_color(&ds_style_card, lv_color_hex(DS_C_TEXT));

    lv_style_init(&ds_style_title);
    lv_style_set_text_font(&ds_style_title, &ds_font_28);
    lv_style_set_text_color(&ds_style_title, lv_color_hex(DS_C_TEXT));

    lv_style_init(&ds_style_muted);
    lv_style_set_text_font(&ds_style_muted, &ds_font_16);
    lv_style_set_text_color(&ds_style_muted, lv_color_hex(DS_C_MUTED));

    s_styles_ready = true;
}

static void apply_cb(lv_theme_t *theme, lv_obj_t *obj)
{
    (void)theme;
    if (lv_obj_get_parent(obj) == NULL) {
        lv_obj_add_style(obj, &s_style_screen, 0);
    }
}

void ds_theme_init(lv_display_t *disp)
{
    init_styles();

    lv_theme_t *base = lv_theme_default_init(disp, lv_color_hex(DS_C_ACCENT),
                                             lv_color_hex(DS_C_OK), false, &ds_font_20);
    if (base == NULL) {
        LV_LOG_WARN("ds_theme: brak motywu");
        return;
    }
    /* Copy of the default theme's fonts and colors (lv_theme_get_font_* etc.). */
    memset(&s_theme_storage, 0, sizeof(s_theme_storage));
    lv_theme_copy(&s_theme_storage, base);
    lv_theme_set_parent(&s_theme_storage, base);
    lv_theme_set_apply_cb(&s_theme_storage, apply_cb);
    lv_display_set_theme(disp, &s_theme_storage);

    /* A screen created together with the display gets the theme only now. */
    lv_obj_t *scr = lv_display_get_screen_active(disp);
    if (scr != NULL) {
        lv_theme_apply(scr);
    }
}
