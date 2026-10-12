/*
 * Daemon actions: the `action` message and the queue of requests awaiting a result.
 */
#define _POSIX_C_SOURCE 200809L

#include "app/ds_actions.h"

#include <stdio.h>
#include <string.h>

#include "cJSON.h"

/* id and name go into the JSON unescaped, so only safe characters are allowed. */
static bool safe_token(const char *s)
{
    if (s == NULL || s[0] == '\0') {
        return false;
    }
    for (const char *p = s; *p != '\0'; p++) {
        char c = *p;
        bool ok = (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') ||
                  c == '.' || c == '_' || c == '-';
        if (!ok) {
            return false;
        }
    }
    return true;
}

/* params_json must be a single JSON object (no trailing garbage). */
static bool valid_params(const char *params_json)
{
    const char *end = NULL;
    cJSON *p = cJSON_ParseWithOpts(params_json, &end, 1);
    bool ok = p != NULL && cJSON_IsObject(p);
    cJSON_Delete(p);
    return ok;
}

int ds_action_build(char *buf, size_t cap, const char *id, const char *name,
                    const char *params_json)
{
    if (buf == NULL || cap == 0) {
        return -1;
    }
    buf[0] = '\0';
    if (!safe_token(id) || !safe_token(name)) {
        return -1;
    }
    if (params_json == NULL) {
        params_json = "{}";
    } else if (!valid_params(params_json)) {
        return -1;
    }
    int n = snprintf(buf, cap,
                     "{\"v\":1,\"type\":\"action\",\"id\":\"%s\",\"name\":\"%s\",\"params\":%s}",
                     id, name, params_json);
    if (n < 0 || (size_t)n >= cap) {
        buf[0] = '\0';
        return -1;
    }
    return n;
}

void ds_action_result_error(ds_action_result_t *res, const char *id, const char *code,
                            const char *message)
{
    memset(res, 0, sizeof(*res));
    snprintf(res->id, sizeof(res->id), "%s", id != NULL ? id : "");
    res->ok = false;
    snprintf(res->error_code, sizeof(res->error_code), "%s", code != NULL ? code : "");
    snprintf(res->error_message, sizeof(res->error_message), "%s",
             message != NULL ? message : "");
}

void ds_pending_init(ds_pending_t *q)
{
    memset(q, 0, sizeof(*q));
}

size_t ds_pending_count(const ds_pending_t *q)
{
    size_t n = 0;
    for (size_t i = 0; i < DS_PENDING_MAX; i++) {
        n += q->items[i].used ? 1u : 0u;
    }
    return n;
}

static ds_pending_entry_t *find(ds_pending_t *q, const char *id)
{
    if (id == NULL || id[0] == '\0') {
        return NULL;
    }
    for (size_t i = 0; i < DS_PENDING_MAX; i++) {
        if (q->items[i].used && strcmp(q->items[i].id, id) == 0) {
            return &q->items[i];
        }
    }
    return NULL;
}

bool ds_pending_add(ds_pending_t *q, const char *id, const char *name, uint32_t deadline_ms,
                    ds_action_cb cb, void *user)
{
    if (id == NULL || name == NULL || id[0] == '\0' || strlen(id) >= DS_ACTION_ID_CAP ||
        strlen(name) >= DS_ACTION_NAME_CAP || find(q, id) != NULL) {
        return false;
    }
    for (size_t i = 0; i < DS_PENDING_MAX; i++) {
        ds_pending_entry_t *e = &q->items[i];
        if (!e->used) {
            memset(e, 0, sizeof(*e));
            e->used = true;
            memcpy(e->id, id, strlen(id) + 1);
            memcpy(e->name, name, strlen(name) + 1);
            e->deadline_ms = deadline_ms;
            e->cb = cb;
            e->user = user;
            return true;
        }
    }
    return false;
}

/*
 * Removes the entry from the queue before calling cb: cb may add and cancel
 * actions, and a second result with the same id will find nothing.
 */
static ds_pending_entry_t take(ds_pending_entry_t *e)
{
    ds_pending_entry_t copy = *e;
    memset(e, 0, sizeof(*e));
    return copy;
}

bool ds_pending_resolve(ds_pending_t *q, const ds_action_result_t *res)
{
    if (res == NULL) {
        return false;
    }
    ds_pending_entry_t *e = find(q, res->id);
    if (e == NULL) {
        return false;
    }
    ds_pending_entry_t done = take(e);
    if (done.cb != NULL) {
        done.cb(done.user, res);
    }
    return true;
}

bool ds_pending_cancel(ds_pending_t *q, const char *id)
{
    ds_pending_entry_t *e = find(q, id);
    if (e == NULL) {
        return false;
    }
    take(e);
    return true;
}

/*
 * Deadline passed: the signed difference survives ms counter wraparound
 * (about 49 days), provided that the deadline and now are less than 2^31 ms
 * apart (about 24.8 days). The action limits (35 s, 600 s) fit with room to spare;
 * an entry not polled for more than 2^31 ms past its deadline would look like it is in the future.
 */
static bool overdue(uint32_t now_ms, uint32_t deadline_ms)
{
    return (int32_t)(now_ms - deadline_ms) > 0;
}

/*
 * Collects the ids of entries to finish before calling cb, so that an action added
 * in cb (even into a freed slot) does not receive someone else's error.
 */
static size_t finish_matching(ds_pending_t *q, bool all, uint32_t now_ms, const char *code,
                              const char *message)
{
    char ids[DS_PENDING_MAX][DS_ACTION_ID_CAP];
    size_t n = 0;
    for (size_t i = 0; i < DS_PENDING_MAX; i++) {
        const ds_pending_entry_t *e = &q->items[i];
        if (e->used && (all || overdue(now_ms, e->deadline_ms))) {
            memcpy(ids[n++], e->id, sizeof(e->id));
        }
    }
    size_t done = 0;
    for (size_t i = 0; i < n; i++) {
        /* cb of an earlier entry may have cancelled this one. */
        ds_pending_entry_t *e = find(q, ids[i]);
        if (e == NULL) {
            continue;
        }
        ds_pending_entry_t entry = take(e);
        done++;
        if (entry.cb != NULL) {
            ds_action_result_t res;
            ds_action_result_error(&res, entry.id, code, message);
            entry.cb(entry.user, &res);
        }
    }
    return done;
}

size_t ds_pending_expire(ds_pending_t *q, uint32_t now_ms)
{
    return finish_matching(q, false, now_ms, "timeout", "Brak odpowiedzi daemona");
}

void ds_pending_fail_all(ds_pending_t *q, const char *code, const char *message)
{
    finish_matching(q, true, 0, code, message);
}
