/* Motyw: motyw domyślny LVGL z naszymi kolorami i czcionką oraz wspólne style. */
#include "ds_theme.h"

#include <stdbool.h>
#include <string.h>

#include "assets/ds_fonts.h"
/* Pełny typ lv_theme_t (motyw w pamięci statycznej zamiast lv_theme_create). */
#include "src/themes/lv_theme_private.h"

lv_style_t ds_style_card;
lv_style_t ds_style_title;
lv_style_t ds_style_muted;

/* Tło i tekst ekranów; dokładany przez motyw potomny do każdego ekranu. */
static lv_style_t s_style_screen;
static bool s_styles_ready;

/*
 * Motyw potomny nad motywem domyślnym w pamięci statycznej: bez alokacji
 * i bez zależności od alokatora LVGL. Przy każdym ds_theme_init wypełniany
 * od nowa kopią motywu domyślnego (także po lv_deinit w testach).
 */
static lv_theme_t s_theme_storage;

static void init_styles(void)
{
    if (s_styles_ready) {
        /* Ponowna inicjalizacja (po lv_deinit w testach): zwolnienie starych wartości. */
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
    /* Kopia czcionek i kolorów motywu domyślnego (lv_theme_get_font_* itp.). */
    memset(&s_theme_storage, 0, sizeof(s_theme_storage));
    lv_theme_copy(&s_theme_storage, base);
    lv_theme_set_parent(&s_theme_storage, base);
    lv_theme_set_apply_cb(&s_theme_storage, apply_cb);
    lv_display_set_theme(disp, &s_theme_storage);

    /* Ekran utworzony razem z wyświetlaczem dostaje motyw dopiero teraz. */
    lv_obj_t *scr = lv_display_get_screen_active(disp);
    if (scr != NULL) {
        lv_theme_apply(scr);
    }
}
