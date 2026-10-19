/*
 * State of the daemon's topics in the program's memory (no LVGL).
 *
 * The model is changed only by ds_proto_apply and the functions below. Outside the
 * active session state the model holds no topic content (Review Focus 2).
 */
#ifndef DS_MODEL_H
#define DS_MODEL_H

#include <stdbool.h>
#include <stdint.h>

#include "model/ds_topics.h"

/* Topic bits without content, left by ds_model_clear_content. */
#define DS_TOPIC_BIT(t) (1u << (unsigned)(t))
#define DS_KEPT_MASK (DS_TOPIC_BIT(DS_T_CLOCK) | DS_TOPIC_BIT(DS_T_SESSION) | DS_TOPIC_BIT(DS_T_WEATHER))
#define DS_ALL_MASK ((1u << (unsigned)DS_T__COUNT) - 1u)
#define DS_CONTENT_MASK (DS_ALL_MASK & ~DS_KEPT_MASK)

typedef struct ds_model {
    ds_topic_meta_t meta[DS_T__COUNT];
    /* Daemon gate counter computed from the data when the topic was loaded (-1: none). */
    int32_t data_count[DS_T__COUNT];

    ds_session_t session;
    ds_clock_t clock;
    ds_weather_t weather;
    ds_jira_t jira;
    ds_bitbucket_t bitbucket;
    ds_calendar_t calendar;
    ds_chat_t chat;
    ds_tasks_t tasks;
    ds_agent_sessions_t claude_sessions;
    ds_agent_usage_t claude_usage;
    ds_messengers_t messengers;
    ds_mail_t mail;
    ds_media_t media;
    ds_mic_t mic;
    ds_macros_t macros;
    ds_health_t health;
    ds_system_t system;
    ds_discord_t discord;
    ds_agent_sessions_t codex_sessions;
    ds_agent_usage_t codex_usage;

    bool connected;
} ds_model_t;

/* Empty model: all topics DS_ST_NONE, redacted_count -1, no connection. */
void ds_model_init(ds_model_t *m);

/* Zeroes the data and state (meta) of one topic. */
void ds_model_reset_topic(ds_model_t *m, ds_topic_t t);

/* Zeroes the data and states of all topics except clock, session and weather. */
void ds_model_clear_content(ds_model_t *m);

/* The session has status ok and state "active" (like is_active in the daemon's gate). */
bool ds_model_active(const ds_model_t *m);

/*
 * Counter as in the daemon's gate (daemon spec §6): for redacted it is
 * redacted_count, for ok and stale the value computed from the data, otherwise
 * and for topics without a counter -1.
 */
int32_t ds_model_count(const ds_model_t *m, ds_topic_t t);

#endif /* DS_MODEL_H */
