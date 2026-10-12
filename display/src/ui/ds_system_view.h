/*
 * Computer screen: chart data independent of drawing (E1), so that it can be
 * tested without a screen. The screen (scr_system.c) uses these functions.
 */
#ifndef DS_SYSTEM_VIEW_H
#define DS_SYSTEM_VIEW_H

#include <stdint.h>

#include "model/ds_topics.h"

/*
 * Upper bound of the network chart in B/s: the smallest step out of 1, 2, 5, 10, 20, 50,
 * 100, 200, 500, 1000, 2000 MiB/s, not smaller than the maximum of both histories
 * and the current values (DS_SYSTEM_NONE skipped). Without data 1 MiB/s, above
 * 2000 MiB/s also 2000 MiB/s. NULL gives 1 MiB/s.
 */
int32_t ds_system_net_scale(const ds_system_t *s);

/*
 * Points for lv_chart_set_series_values: DS_SYSTEM_POINTS values right-aligned
 * (the first DS_SYSTEM_POINTS − n are LV_CHART_POINT_NONE, then the
 * history). DS_SYSTEM_NONE gives LV_CHART_POINT_NONE, other values are
 * clamped to [lo, hi]. NULL gives all empty points.
 */
void ds_system_points(const ds_series_t *s, int32_t lo, int32_t hi, int32_t out[DS_SYSTEM_POINTS]);

#endif /* DS_SYSTEM_VIEW_H */
