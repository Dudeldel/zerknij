/* Chart data of the Computer widgets (description in ds_system_view.h). */
#include "ui/ds_system_view.h"

#include <stddef.h>

#include "lvgl.h"

#define MIB 1048576

/* Network scale steps in MiB/s. */
static const int32_t k_net_steps_mib[] = {1, 2, 5, 10, 20, 50, 100, 200, 500, 1000, 2000};

/* Number of valid series samples (no more than the buffer, even with a corrupted n). */
static int series_len(const ds_series_t *s)
{
    return s->n > DS_SYSTEM_POINTS ? DS_SYSTEM_POINTS : s->n;
}

static void take_max(int32_t *max, int32_t v)
{
    if (v != DS_SYSTEM_NONE && v > *max) {
        *max = v;
    }
}

static void take_series_max(int32_t *max, const ds_series_t *s)
{
    for (int i = 0; i < series_len(s); i++) {
        take_max(max, s->v[i]);
    }
}

int32_t ds_system_net_scale(const ds_system_t *s)
{
    int32_t max = 0;
    if (s != NULL) {
        take_series_max(&max, &s->net_down_history);
        take_series_max(&max, &s->net_up_history);
        take_max(&max, s->net_down);
        take_max(&max, s->net_up);
    }
    size_t last = sizeof(k_net_steps_mib) / sizeof(k_net_steps_mib[0]) - 1;
    for (size_t i = 0; i < last; i++) {
        if ((int64_t)max <= (int64_t)k_net_steps_mib[i] * MIB) {
            return k_net_steps_mib[i] * MIB;
        }
    }
    return k_net_steps_mib[last] * MIB;
}

void ds_system_points(const ds_series_t *s, int32_t lo, int32_t hi, int32_t out[DS_SYSTEM_POINTS])
{
    if (hi < lo) {
        hi = lo;
    }
    int n = s != NULL ? series_len(s) : 0;
    int pad = DS_SYSTEM_POINTS - n;
    for (int i = 0; i < pad; i++) {
        out[i] = LV_CHART_POINT_NONE;
    }
    for (int i = 0; i < n; i++) {
        int32_t v = s->v[i];
        if (v == DS_SYSTEM_NONE) {
            out[pad + i] = LV_CHART_POINT_NONE;
        } else {
            out[pad + i] = v < lo ? lo : (v > hi ? hi : v);
        }
    }
}
