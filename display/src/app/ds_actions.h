/*
 * Daemon actions: building the `action` message and the queue of requests
 * awaiting a result (timeouts, cancellation). No network, no LVGL.
 */
#ifndef DS_ACTIONS_H
#define DS_ACTIONS_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "model/ds_proto.h"

/* Maximum number of actions waiting for a result at the same time. */
#define DS_PENDING_MAX 32
/* Buffer for the action id ("a<number>"). */
#define DS_ACTION_ID_CAP 16
/* Buffer for the action name (e.g. "calendar.join"). */
#define DS_ACTION_NAME_CAP 48

/*
 * Builds {"v":1,"type":"action","id":…,"name":…,"params":…} into buf.
 * params_json NULL gives {}; otherwise it must be a JSON object (inserted
 * unchanged). id and name only from [A-Za-z0-9._-]. Returns the length without NUL or -1
 * (buffer too small or bad input; buf is then empty if cap > 0).
 */
int ds_action_build(char *buf, size_t cap, const char *id, const char *name,
                    const char *params_json);

/*
 * Action result for the caller: res is valid only during the call
 * (res->result_json is freed by the result owner, not by cb).
 */
typedef void (*ds_action_cb)(void *user, const ds_action_result_t *res);

typedef struct {
    bool used;
    char id[DS_ACTION_ID_CAP];
    char name[DS_ACTION_NAME_CAP];
    uint32_t deadline_ms;
    ds_action_cb cb;
    void *user;
} ds_pending_entry_t;

/* Queue of pending requests; a zeroed struct (or ds_pending_init) is empty. */
typedef struct {
    ds_pending_entry_t items[DS_PENDING_MAX];
} ds_pending_t;

void ds_pending_init(ds_pending_t *q);

/* Number of pending requests. */
size_t ds_pending_count(const ds_pending_t *q);

/*
 * Adds a pending action. false: queue full, id empty, too long or already
 * pending, name too long. cb may be NULL (result with no recipient).
 */
bool ds_pending_add(ds_pending_t *q, const char *id, const char *name, uint32_t deadline_ms,
                    ds_action_cb cb, void *user);

/*
 * Result from the daemon: the entry with res->id is removed, then cb is called. false: unknown id
 * (result ignored, including a second result with the same id).
 */
bool ds_pending_resolve(ds_pending_t *q, const ds_action_result_t *res);

/* Removes the entry without calling cb. false: unknown id. */
bool ds_pending_cancel(ds_pending_t *q, const char *id);

/*
 * Entries past their deadline at now_ms (now_ms > deadline_ms, robust against counter
 * wraparound) get the timeout error „Brak odpowiedzi daemona” (Polish: no daemon response). Returns the count.
 */
size_t ds_pending_expire(ds_pending_t *q, uint32_t now_ms);

/* All entries get the error code/message (constants). */
void ds_pending_fail_all(ds_pending_t *q, const char *code, const char *message);

/*
 * Fills res with an error: id, ok = false, code, message, no result_json.
 * Helper for errors raised by the program itself (not by the daemon).
 */
void ds_action_result_error(ds_action_result_t *res, const char *id, const char *code,
                            const char *message);

#endif /* DS_ACTIONS_H */
