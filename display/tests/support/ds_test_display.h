/*
 * Wyświetlacz testowy w pamięci i zrzuty ekranów porównywane ze wzorcami.
 *
 * Wzorce: tests/snapshots/<name>.png. DS_UPDATE_SNAPSHOTS=1 zapisuje wzorzec
 * zamiast porównywać. Przy różnicy zrzut trafia do
 * build-host/snapshots-actual/<name>.png.
 */
#ifndef DS_TEST_DISPLAY_H
#define DS_TEST_DISPLAY_H

#include <stdbool.h>

#include "lvgl.h"

#define DS_TEST_HOR_RES 800
#define DS_TEST_VER_RES 480

/* lv_init (jeśli trzeba), tick z ds_platform_ms i wyświetlacz 800×480, 32 bity.
 * Wołać raz na lv_init (np. w setUp, z lv_deinit w tearDown): drugie wywołanie
 * utworzyłoby drugi wyświetlacz na tym samym buforze. */
lv_display_t *ds_test_display_create(void);

/* Odświeżenie ekranu i jeden przebieg lv_timer_handler, bez czekania. */
void ds_test_render(void);

/* Zrzut obiektu porównany piksel w piksel ze wzorcem <name>.png. */
bool ds_test_snapshot_check(lv_obj_t *obj, const char *name);

#endif /* DS_TEST_DISPLAY_H */
