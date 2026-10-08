/*
 * Ekran Komputer: dane wykresów niezależne od rysowania (E1), żeby dało się je
 * testować bez ekranu. Ekran (scr_system.c) korzysta z tych funkcji.
 */
#ifndef DS_SYSTEM_VIEW_H
#define DS_SYSTEM_VIEW_H

#include <stdint.h>

#include "model/ds_topics.h"

/*
 * Górna granica wykresu sieci w B/s: najmniejszy stopień z 1, 2, 5, 10, 20, 50,
 * 100, 200, 500, 1000, 2000 MiB/s, nie mniejszy niż maksimum z obu historii
 * i bieżących wartości (DS_SYSTEM_NONE pomijane). Bez danych 1 MiB/s, powyżej
 * 2000 MiB/s także 2000 MiB/s. NULL daje 1 MiB/s.
 */
int32_t ds_system_net_scale(const ds_system_t *s);

/*
 * Punkty dla lv_chart_set_series_values: DS_SYSTEM_POINTS wartości wyrównanych
 * do prawej (pierwsze DS_SYSTEM_POINTS − n to LV_CHART_POINT_NONE, dalej
 * historia). DS_SYSTEM_NONE daje LV_CHART_POINT_NONE, inne wartości są
 * przycinane do [lo, hi]. NULL daje same puste punkty.
 */
void ds_system_points(const ds_series_t *s, int32_t lo, int32_t hi, int32_t out[DS_SYSTEM_POINTS]);

#endif /* DS_SYSTEM_VIEW_H */
