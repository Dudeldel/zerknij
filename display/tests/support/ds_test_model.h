/*
 * Model access for tests: mutable slot data and state by topic name (the model's
 * accessors are const), checks of zeroed data and of text left in slot memory.
 * A missing slot fails the test.
 */
#ifndef DS_TEST_MODEL_H
#define DS_TEST_MODEL_H

#include <stdbool.h>
#include <stdint.h>

#include "model/ds_model.h"

/* Slot data (the model's struct for its kind). */
void *ds_tm_data(const ds_model_t *m, const char *name);
ds_topic_meta_t *ds_tm_meta(const ds_model_t *m, const char *name);
/* The slot's data_count. */
int32_t *ds_tm_count(const ds_model_t *m, const char *name);

/* Every byte of the slot's data is 0. */
bool ds_tm_is_zero(const ds_model_t *m, const char *name);

/* The text occurs in the state or data of any slot. */
bool ds_tm_contains(const ds_model_t *m, const char *needle);

/*
 * A model as before layouts (task E2): a slot for every known topic in ds_topic_t order
 * (the same indices as before), then `layout`. For tests of screens and parsers that feed
 * topics without a layout message; the previous content of *m is not read.
 */
void ds_tm_model_init_all(ds_model_t *m);

/* Mask of the slots of every known topic (ds_topic_t). */
ds_slot_mask_t ds_tm_known_mask(const ds_model_t *m);

/* Slot bit of a known topic. */
#define DS_TM_BIT(m, t) ds_model_mask((m), ds_topic_name(t))

#define DS_TM_SESSION(m) ((ds_session_t *)ds_tm_data((m), "session"))
#define DS_TM_CLOCK(m) ((ds_clock_t *)ds_tm_data((m), "clock"))
#define DS_TM_WEATHER(m) ((ds_weather_t *)ds_tm_data((m), "weather"))
#define DS_TM_JIRA(m) ((ds_jira_t *)ds_tm_data((m), "jira"))
#define DS_TM_BITBUCKET(m) ((ds_bitbucket_t *)ds_tm_data((m), "bitbucket"))
#define DS_TM_CALENDAR(m) ((ds_calendar_t *)ds_tm_data((m), "calendar"))
#define DS_TM_CHAT(m) ((ds_chat_t *)ds_tm_data((m), "chat"))
#define DS_TM_TASKS(m) ((ds_tasks_t *)ds_tm_data((m), "tasks"))
#define DS_TM_CLAUDE_SESSIONS(m) ((ds_agent_sessions_t *)ds_tm_data((m), "claude_sessions"))
#define DS_TM_CLAUDE_USAGE(m) ((ds_agent_usage_t *)ds_tm_data((m), "claude_usage"))
#define DS_TM_MESSENGERS(m) ((ds_messengers_t *)ds_tm_data((m), "messengers"))
#define DS_TM_MAIL(m) ((ds_mail_t *)ds_tm_data((m), "mail"))
#define DS_TM_MEDIA(m) ((ds_media_t *)ds_tm_data((m), "media"))
#define DS_TM_MIC(m) ((ds_mic_t *)ds_tm_data((m), "mic"))
#define DS_TM_MACROS(m) ((ds_macros_t *)ds_tm_data((m), "macros"))
#define DS_TM_HEALTH(m) ((ds_health_t *)ds_tm_data((m), "health"))
#define DS_TM_SYSTEM(m) ((ds_system_t *)ds_tm_data((m), "system"))
#define DS_TM_DISCORD(m) ((ds_discord_t *)ds_tm_data((m), "discord"))
#define DS_TM_CODEX_SESSIONS(m) ((ds_agent_sessions_t *)ds_tm_data((m), "codex_sessions"))
#define DS_TM_CODEX_USAGE(m) ((ds_agent_usage_t *)ds_tm_data((m), "codex_usage"))

#endif /* DS_TEST_MODEL_H */
