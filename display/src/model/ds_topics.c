/* Topic and status names from the daemon protocol. */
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
