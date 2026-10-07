/*
 * Stan tematów daemona w pamięci programu (bez LVGL).
 *
 * Model zmienia tylko ds_proto_apply i funkcje poniżej. Poza stanem sesji
 * active model nie trzyma treści tematów (Review Focus 2).
 */
#ifndef DS_MODEL_H
#define DS_MODEL_H

#include <stdbool.h>
#include <stdint.h>

#include "model/ds_topics.h"

/* Bity tematów bez treści, zostawianych przez ds_model_clear_content. */
#define DS_TOPIC_BIT(t) (1u << (unsigned)(t))
#define DS_KEPT_MASK (DS_TOPIC_BIT(DS_T_CLOCK) | DS_TOPIC_BIT(DS_T_SESSION) | DS_TOPIC_BIT(DS_T_WEATHER))
#define DS_ALL_MASK ((1u << (unsigned)DS_T__COUNT) - 1u)
#define DS_CONTENT_MASK (DS_ALL_MASK & ~DS_KEPT_MASK)

typedef struct ds_model {
    ds_topic_meta_t meta[DS_T__COUNT];
    /* Licznik bramki daemona policzony z danych przy wczytaniu tematu (-1: brak). */
    int32_t data_count[DS_T__COUNT];

    ds_session_t session;
    ds_clock_t clock;
    ds_weather_t weather;
    ds_jira_t jira;
    ds_bitbucket_t bitbucket;
    ds_calendar_t calendar;
    ds_chat_t chat;
    ds_tasks_t tasks;
    ds_claude_sessions_t claude_sessions;
    ds_claude_usage_t claude_usage;
    ds_messengers_t messengers;
    ds_mail_t mail;
    ds_media_t media;
    ds_mic_t mic;
    ds_macros_t macros;
    ds_health_t health;
    ds_system_t system;
    ds_discord_t discord;

    bool connected;
} ds_model_t;

/* Pusty model: wszystkie tematy DS_ST_NONE, redacted_count -1, bez połączenia. */
void ds_model_init(ds_model_t *m);

/* Zeruje dane i stan (meta) jednego tematu. */
void ds_model_reset_topic(ds_model_t *m, ds_topic_t t);

/* Zeruje dane i stany wszystkich tematów poza clock, session i weather. */
void ds_model_clear_content(ds_model_t *m);

/* Sesja ma status ok i stan "active" (jak is_active w bramce daemona). */
bool ds_model_active(const ds_model_t *m);

/*
 * Licznik jak w bramce daemona (spec daemona §6): przy redacted to
 * redacted_count, przy ok i stale wartość policzona z danych, poza tym
 * i dla tematów bez licznika -1.
 */
int32_t ds_model_count(const ds_model_t *m, ds_topic_t t);

#endif /* DS_MODEL_H */
