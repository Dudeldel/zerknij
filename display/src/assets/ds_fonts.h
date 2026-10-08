/*
 * Czcionki programu: Inter (tekst) i Material Symbols Rounded (ikony).
 * Pliki font_*.c generuje tools/gen-fonts.sh; znaki ikon w ds_icons.h.
 */
#ifndef DS_FONTS_H
#define DS_FONTS_H

#include "lvgl.h"

/* Inter 16, 20 i 28 px: ASCII i polskie znaki; 72 px: tylko cyfry, „:” i spacja. */
extern const lv_font_t ds_font_16, ds_font_20, ds_font_28, ds_font_72;

/* Ikony 24 i 32 px: tylko znaki z ds_icons.h. */
extern const lv_font_t ds_icons_24, ds_icons_32;

#endif /* DS_FONTS_H */
