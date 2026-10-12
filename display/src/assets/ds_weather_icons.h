/* Weather icons (Meteocons) for WMO codes from Open-Meteo. */
#ifndef DS_WEATHER_ICONS_H
#define DS_WEATHER_ICONS_H

#include <stdbool.h>

#include "lvgl.h"

/*
 * Icon for a WMO code: 64 px PNG, and with large 128 px. Codes 0 and 1–2 have
 * day and night variants (is_day), an unknown code gives the "not-available" icon.
 * The result is never NULL.
 */
const lv_image_dsc_t *ds_weather_icon(int wmo_code, bool is_day, bool large);

#endif /* DS_WEATHER_ICONS_H */
