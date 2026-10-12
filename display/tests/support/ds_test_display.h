/*
 * In-memory test display and screenshots compared with references.
 *
 * References: tests/snapshots/<name>.png. DS_UPDATE_SNAPSHOTS=1 writes a reference
 * instead of comparing. On a difference the snapshot goes to
 * build-host/snapshots-actual/<name>.png.
 */
#ifndef DS_TEST_DISPLAY_H
#define DS_TEST_DISPLAY_H

#include <stdbool.h>

#include "lvgl.h"

#define DS_TEST_HOR_RES 800
#define DS_TEST_VER_RES 480

/* lv_init (if needed), tick from ds_platform_ms and an 800×480 display, 32 bits.
 * Call once per lv_init (e.g. in setUp, with lv_deinit in tearDown): a second call
 * would create a second display on the same buffer. */
lv_display_t *ds_test_display_create(void);

/* Screen refresh and one lv_timer_handler pass, without waiting. */
void ds_test_render(void);

/* Object snapshot compared pixel by pixel with the <name>.png reference. */
bool ds_test_snapshot_check(lv_obj_t *obj, const char *name);

#endif /* DS_TEST_DISPLAY_H */
