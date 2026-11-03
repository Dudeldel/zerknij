/*
 * Computer screen (system topic): charts of CPU load, RAM usage,
 * CPU temperature and network traffic over the last 2 minutes, disk usage
 * and two top-3 process lists. Updated every 2 s in place, without creating
 * and removing LVGL objects.
 */
#ifndef DS_SCR_SYSTEM_H
#define DS_SCR_SYSTEM_H

#include "lvgl.h"
#include "ui/ds_ui.h"

typedef enum {
    DS_SCR_SYSTEM_CPU,
    DS_SCR_SYSTEM_RAM,
    DS_SCR_SYSTEM_TEMP,
    DS_SCR_SYSTEM_NET
} ds_scr_system_chart_t;

/* Screen for ds_ui_register_screen(DS_SCR_SYSTEM, …); system and session topics. */
const ds_screen_ops_t *ds_scr_system_ops(void);

/* Card chart (for tests); NULL when there are no cards (UNAVAILABLE or EMPTY view). */
lv_obj_t *ds_scr_system_chart(ds_scr_system_chart_t which);

/* Image of a card chart (for tests); NULL when there are no cards. */
lv_obj_t *ds_scr_system_chart_image(ds_scr_system_chart_t which);

#endif /* DS_SCR_SYSTEM_H */
