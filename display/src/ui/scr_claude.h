/*
 * Claude screen (claude_usage, claude_sessions): arcs of the 5 h limit
 * and the weekly one with the reset time, cost today and this month, Claude Code sessions.
 */
#ifndef DS_SCR_CLAUDE_H
#define DS_SCR_CLAUDE_H

#include <stdint.h>

#include "lvgl.h"
#include "ui/ds_ui.h"

typedef enum { DS_SCR_CLAUDE_5H, DS_SCR_CLAUDE_WEEKLY } ds_scr_claude_window_t;

/* Screen for ds_ui_register_screen(DS_SCR_CLAUDE, …). */
const ds_screen_ops_t *ds_scr_claude_ops(void);

/*
 * Arc color (0xRRGGBB) for a percentage rounded as in the label: DS_C_OK
 * below 70%, DS_C_ACCENT 70–89%, DS_C_DANGER from 90%.
 */
uint32_t ds_scr_claude_arc_color(int32_t pct);

/* Window arc (for tests); NULL without a screen or without data. */
lv_obj_t *ds_scr_claude_arc(ds_scr_claude_window_t w);

#endif /* DS_SCR_CLAUDE_H */
