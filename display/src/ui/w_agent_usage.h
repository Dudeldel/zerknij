/*
 * Widget "agent_usage" (layouts spec §8): the usage limits card of one agent (option agent:
 * Claude reads claude_usage, Codex codex_usage; the topic is the layout's), with the 5-hour
 * and the weekly arc. Compact arcs while the box is too low for the large ones (3×2, as in
 * the Agents screen's 2×2 grid), large ones from about three rows (at 3×4 the full
 * single-agent look). A missing window draws only the other arc, centred; stats (Claude's
 * cost) are not shown.
 */
#ifndef DS_W_AGENT_USAGE_H
#define DS_W_AGENT_USAGE_H

#include <stdbool.h>

#include "lvgl.h"
#include "ui/ds_widget.h"

typedef enum { DS_W_AGENT_5H, DS_W_AGENT_WEEKLY } ds_w_agent_window_t;

const ds_widget_type_t *ds_w_agent_usage_type(void);

/* For tests: the arc of a window in the widget drawn in box (NULL when not drawn). */
lv_obj_t *ds_w_agent_usage_arc(lv_obj_t *box, ds_w_agent_window_t w);

/* For tests: the widget in box draws the large arcs. */
bool ds_w_agent_usage_large(lv_obj_t *box);

#endif /* DS_W_AGENT_USAGE_H */
