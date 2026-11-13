/*
 * Widget "agent_sessions" (layouts spec §8): the sessions card of one agent (option agent:
 * Claude reads claude_sessions, Codex codex_sessions; the topic is the layout's): a
 * scrollable list of sessions with their state and start time.
 */
#ifndef DS_W_AGENT_SESSIONS_H
#define DS_W_AGENT_SESSIONS_H

#include "ui/ds_widget.h"

const ds_widget_type_t *ds_w_agent_sessions_type(void);

#endif /* DS_W_AGENT_SESSIONS_H */
