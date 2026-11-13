/* Topic and status names from the daemon protocol. */
#define _POSIX_C_SOURCE 200809L

#include "model/ds_topics.h"

#include <stddef.h>
#include <string.h>

/* Order as in ds_topic_t (the daemon's hello may list topics in another order). */
static const char *const k_topic_names[DS_T__COUNT] = {
    "session", "clock",           "weather",      "jira",       "bitbucket", "calendar",
    "chat",    "tasks",           "claude_sessions", "claude_usage", "messengers", "mail",
    "media",   "mic",             "macros",       "health",
    "system",  "discord",         "codex_sessions", "codex_usage",
};

/* Data kind of each known topic (index: ds_topic_t). */
static const ds_topic_kind_t k_topic_kinds[DS_T__COUNT] = {
    [DS_T_SESSION] = DS_TK_SESSION,
    [DS_T_CLOCK] = DS_TK_CLOCK,
    [DS_T_WEATHER] = DS_TK_WEATHER,
    [DS_T_JIRA] = DS_TK_JIRA,
    [DS_T_BITBUCKET] = DS_TK_BITBUCKET,
    [DS_T_CALENDAR] = DS_TK_CALENDAR,
    [DS_T_CHAT] = DS_TK_CHAT,
    [DS_T_TASKS] = DS_TK_TASKS,
    [DS_T_CLAUDE_SESSIONS] = DS_TK_AGENT_SESSIONS,
    [DS_T_CLAUDE_USAGE] = DS_TK_CLAUDE_USAGE,
    [DS_T_MESSENGERS] = DS_TK_MESSENGERS,
    [DS_T_MAIL] = DS_TK_MAIL,
    [DS_T_MEDIA] = DS_TK_MEDIA,
    [DS_T_MIC] = DS_TK_MIC,
    [DS_T_MACROS] = DS_TK_MACROS,
    [DS_T_HEALTH] = DS_TK_HEALTH,
    [DS_T_SYSTEM] = DS_TK_SYSTEM,
    [DS_T_DISCORD] = DS_TK_DISCORD,
    [DS_T_CODEX_SESSIONS] = DS_TK_AGENT_SESSIONS,
    [DS_T_CODEX_USAGE] = DS_TK_CODEX_USAGE,
};

static const struct {
    const char *suffix;
    ds_topic_kind_t kind;
} k_view_shapes[] = {
    {".list", DS_TK_VIEW_LIST},
    {".value", DS_TK_VIEW_VALUE},
    {".counter", DS_TK_VIEW_COUNTER},
};

#define VIEW_PREFIX "view."

static const struct {
    const char *name;
    ds_status_t status;
} k_statuses[] = {
    {"ok", DS_ST_OK},
    {"stale", DS_ST_STALE},
    {"error", DS_ST_ERROR},
    {"disabled", DS_ST_DISABLED},
    {"redacted", DS_ST_REDACTED},
};

const char *ds_topic_name(ds_topic_t t)
{
    if ((unsigned)t >= (unsigned)DS_T__COUNT) {
        return NULL;
    }
    return k_topic_names[t];
}

bool ds_topic_from_name(const char *name, ds_topic_t *out)
{
    if (name == NULL) {
        return false;
    }
    for (int t = 0; t < DS_T__COUNT; t++) {
        if (strcmp(name, k_topic_names[t]) == 0) {
            *out = (ds_topic_t)t;
            return true;
        }
    }
    return false;
}

bool ds_topic_kind_of(const char *name, ds_topic_kind_t *out)
{
    if (name == NULL) {
        return false;
    }
    size_t len = strnlen(name, DS_STR_TOPIC);
    if (len >= DS_STR_TOPIC) {
        return false;
    }
    ds_topic_t t;
    if (ds_topic_from_name(name, &t)) {
        *out = k_topic_kinds[t];
        return true;
    }
    if (strcmp(name, "layout") == 0) {
        *out = DS_TK_LAYOUT;
        return true;
    }
    size_t prefix = strlen(VIEW_PREFIX);
    if (strncmp(name, VIEW_PREFIX, prefix) != 0) {
        return false;
    }
    for (size_t i = 0; i < sizeof(k_view_shapes) / sizeof(k_view_shapes[0]); i++) {
        size_t n = strlen(k_view_shapes[i].suffix);
        /* A non-empty source topic between the prefix and the shape. */
        if (len > prefix + n && strcmp(name + len - n, k_view_shapes[i].suffix) == 0) {
            *out = k_view_shapes[i].kind;
            return true;
        }
    }
    return false;
}

bool ds_status_from_name(const char *name, ds_status_t *out)
{
    if (name == NULL) {
        return false;
    }
    for (size_t i = 0; i < sizeof(k_statuses) / sizeof(k_statuses[0]); i++) {
        if (strcmp(name, k_statuses[i].name) == 0) {
            *out = k_statuses[i].status;
            return true;
        }
    }
    return false;
}
