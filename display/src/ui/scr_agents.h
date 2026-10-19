/*
 * Agents screen (claude_usage, claude_sessions, codex_usage, codex_sessions): usage limit
 * arcs with the reset time and the open sessions of Claude Code and Codex. Three layouts:
 * a 2×2 grid when both agents are on, or one agent's full layout.
 */
#ifndef DS_SCR_AGENTS_H
#define DS_SCR_AGENTS_H

#include <stdint.h>

#include "lvgl.h"
#include "model/ds_model.h"
#include "ui/ds_ui.h"

typedef enum { DS_AGENT_CLAUDE, DS_AGENT_CODEX, DS_AGENT__COUNT } ds_agent_t;

typedef enum { DS_SCR_AGENTS_5H, DS_SCR_AGENTS_WEEKLY } ds_scr_agents_window_t;

/* Grid: both agents in quadrants; Claude, Codex: that agent's full layout. */
typedef enum { DS_AGENTS_GRID, DS_AGENTS_CLAUDE, DS_AGENTS_CODEX } ds_agents_layout_t;

/* Screen for ds_ui_register_screen(DS_SCR_AGENTS, …). */
const ds_screen_ops_t *ds_scr_agents_ops(void);

/*
 * Layout for the model. An agent is off when either of its topics is disabled, on when
 * one of them is ok, stale or error, and unknown otherwise (no state, redacted). Both on:
 * grid; one on: that agent (an unknown agent counts as off when the other is known); both
 * off: Claude; both unknown (lock, disconnect, start) or m NULL: previous.
 */
ds_agents_layout_t ds_agents_layout_for(const ds_model_t *m, ds_agents_layout_t previous);

/* Current layout (for tests); Claude without a screen. */
ds_agents_layout_t ds_scr_agents_layout(void);

/*
 * Arc color (0xRRGGBB) for a percentage rounded as in the label: DS_C_OK
 * below 70%, DS_C_ACCENT 70–89%, DS_C_DANGER from 90%.
 */
uint32_t ds_scr_agents_arc_color(int32_t pct);

/* Window arc of an agent (for tests); NULL without a screen, without data or when not drawn. */
lv_obj_t *ds_scr_agents_arc(ds_agent_t agent, ds_scr_agents_window_t w);

#endif /* DS_SCR_AGENTS_H */
