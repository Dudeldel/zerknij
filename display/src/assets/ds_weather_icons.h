/* Ikony pogody (Meteocons) dla kodów WMO z Open-Meteo. */
#ifndef DS_WEATHER_ICONS_H
#define DS_WEATHER_ICONS_H

#include <stdbool.h>

#include "lvgl.h"

/*
 * Ikona dla kodu WMO: PNG 64 px, a przy large 128 px. Kody 0 oraz 1–2 mają
 * warianty dnia i nocy (is_day), nieznany kod daje ikonę „not-available”.
 * Wynik nigdy nie jest NULL.
 */
const lv_image_dsc_t *ds_weather_icon(int wmo_code, bool is_day, bool large);

#endif /* DS_WEATHER_ICONS_H */
