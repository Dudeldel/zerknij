/*
 * Shared parts of the agent widgets (agent_usage, agent_sessions; layouts plan E7): the
 * agent from the widget's option, its logo and the card header.
 */
#ifndef DS_W_AGENT_H
#define DS_W_AGENT_H

#include <stdbool.h>
#include <stdint.h>

#include "lvgl.h"
#include "model/ds_layout.h"

/* Option agent: Codex only for DS_LAYOUT_AGENT_CODEX, Claude otherwise. */
bool ds_w_agent_is_codex(const ds_layout_widget_t *cfg);

/*
 * Agent logo of size px: Claude's in white on its colored tile like the other sources; the
 * OpenAI mark in its own DS_C_CODEX on a white tile, because its guidelines allow no other
 * colour (a white mark on a dark tile would recolour it; assets-src/LICENSES.md).
 */
void ds_w_agent_icon(lv_obj_t *parent, bool codex, int32_t size);

/* Card header: the agent's logo (icon px), title and the "stale" mark when stale. */
void ds_w_agent_header(lv_obj_t *card, bool codex, int32_t icon, const char *title, bool stale);

#endif /* DS_W_AGENT_H */
