/* Wybór ikony pogody według grup kodów WMO. */
#include "ds_weather_icons.h"

#include "weather/ds_weather_images.h"

/* Para rozmiarów jednej ikony. */
typedef struct {
    const lv_image_dsc_t *small;
    const lv_image_dsc_t *large;
} ds_weather_pair_t;

static ds_weather_pair_t pair_for(int code, bool is_day)
{
#define DS_WI_PAIR(name) ((ds_weather_pair_t){&ds_wi_##name##_64, &ds_wi_##name##_128})
    if (code == 0) {
        return is_day ? DS_WI_PAIR(clear_day) : DS_WI_PAIR(clear_night);
    }
    if (code == 1 || code == 2) {
        return is_day ? DS_WI_PAIR(partly_cloudy_day) : DS_WI_PAIR(partly_cloudy_night);
    }
    if (code == 3) {
        return DS_WI_PAIR(overcast);
    }
    if (code == 45 || code == 48) {
        return DS_WI_PAIR(fog);
    }
    if (code >= 51 && code <= 57) {
        return DS_WI_PAIR(drizzle);
    }
    if ((code >= 61 && code <= 67) || (code >= 80 && code <= 82)) {
        return DS_WI_PAIR(rain);
    }
    if ((code >= 71 && code <= 77) || code == 85 || code == 86) {
        return DS_WI_PAIR(snow);
    }
    if (code >= 95 && code <= 99) {
        return DS_WI_PAIR(thunderstorms_rain);
    }
    return DS_WI_PAIR(not_available);
#undef DS_WI_PAIR
}

const lv_image_dsc_t *ds_weather_icon(int wmo_code, bool is_day, bool large)
{
    ds_weather_pair_t pair = pair_for(wmo_code, is_day);
    return large ? pair.large : pair.small;
}
