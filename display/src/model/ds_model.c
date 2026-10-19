/* Topic state in memory (description in ds_model.h). */
#include "model/ds_model.h"

#include <stddef.h>
#include <string.h>

/* Location and size of each topic's data in ds_model_t. */
#define TOPIC_DATA(field) {offsetof(ds_model_t, field), sizeof(((ds_model_t *)0)->field)}

static const struct {
    size_t offset;
    size_t size;
} k_topic_data[DS_T__COUNT] = {
    [DS_T_SESSION] = TOPIC_DATA(session),
    [DS_T_CLOCK] = TOPIC_DATA(clock),
    [DS_T_WEATHER] = TOPIC_DATA(weather),
    [DS_T_JIRA] = TOPIC_DATA(jira),
    [DS_T_BITBUCKET] = TOPIC_DATA(bitbucket),
    [DS_T_CALENDAR] = TOPIC_DATA(calendar),
    [DS_T_CHAT] = TOPIC_DATA(chat),
    [DS_T_TASKS] = TOPIC_DATA(tasks),
    [DS_T_CLAUDE_SESSIONS] = TOPIC_DATA(claude_sessions),
    [DS_T_CLAUDE_USAGE] = TOPIC_DATA(claude_usage),
    [DS_T_MESSENGERS] = TOPIC_DATA(messengers),
    [DS_T_MAIL] = TOPIC_DATA(mail),
    [DS_T_MEDIA] = TOPIC_DATA(media),
    [DS_T_MIC] = TOPIC_DATA(mic),
    [DS_T_MACROS] = TOPIC_DATA(macros),
    [DS_T_HEALTH] = TOPIC_DATA(health),
    [DS_T_SYSTEM] = TOPIC_DATA(system),
    [DS_T_DISCORD] = TOPIC_DATA(discord),
    [DS_T_CODEX_SESSIONS] = TOPIC_DATA(codex_sessions),
    [DS_T_CODEX_USAGE] = TOPIC_DATA(codex_usage),
};

void ds_model_init(ds_model_t *m)
{
    memset(m, 0, sizeof(*m));
    for (int t = 0; t < DS_T__COUNT; t++) {
        m->meta[t].redacted_count = -1;
        m->data_count[t] = -1;
    }
}

void ds_model_reset_topic(ds_model_t *m, ds_topic_t t)
{
    if ((unsigned)t >= (unsigned)DS_T__COUNT) {
        return;
    }
    memset((char *)m + k_topic_data[t].offset, 0, k_topic_data[t].size);
    memset(&m->meta[t], 0, sizeof(m->meta[t]));
    m->meta[t].status = DS_ST_NONE;
    m->meta[t].redacted_count = -1;
    m->data_count[t] = -1;
}

void ds_model_clear_content(ds_model_t *m)
{
    for (int t = 0; t < DS_T__COUNT; t++) {
        if ((DS_CONTENT_MASK & DS_TOPIC_BIT(t)) != 0) {
            ds_model_reset_topic(m, (ds_topic_t)t);
        }
    }
}

bool ds_model_active(const ds_model_t *m)
{
    return m->meta[DS_T_SESSION].status == DS_ST_OK && strcmp(m->session.state, "active") == 0;
}

int32_t ds_model_count(const ds_model_t *m, ds_topic_t t)
{
    if ((unsigned)t >= (unsigned)DS_T__COUNT) {
        return -1;
    }
    switch (m->meta[t].status) {
    case DS_ST_REDACTED:
        return m->meta[t].redacted_count;
    case DS_ST_OK:
    case DS_ST_STALE:
        return m->data_count[t];
    default:
        return -1;
    }
}
