/*
 * Application (singleton): daemon connection, retries, topic model,
 * actions with timeouts and cover art. No LVGL; the UI listens through a listener.
 *
 * Privacy (Review Focus 2): every connection close (including 4001)
 * and failed open immediately clears the model content and the session, so
 * ds_model_active stays false until the first snapshot of the new connection.
 *
 * Subscription (layouts spec §7): after a hello that lists `layout` the app sends
 * subscribe with session, clock, health and layout; after a layout whose topic set
 * differs from the last subscribe of this connection, subscribe with those four plus
 * layout.topics. The daemon answers each with a snapshot. A hello without `layout`
 * (older daemon): no subscribe, on_no_layout(true).
 */
#ifndef DS_APP_H
#define DS_APP_H

#include <stdbool.h>
#include <stdint.h>

#include "app/ds_actions.h"
#include "model/ds_model.h"
#include "model/ds_proto.h"
#include "ds_net.h"

/* Action timeouts (ms) and connection retries (ms since close). */
#define DS_ACTION_TIMEOUT_MS 35000u
#define DS_ACTION_MACRO_TIMEOUT_MS 600000u

/* Largest cover art (like ART_MAX_BYTES in the daemon, api/media_art.py). */
#define DS_ART_MAX_BYTES (2u * 1024u * 1024u)

typedef struct {
    /* Changed topics (slot mask, ds_model.h), also after the content was cleared. */
    void (*on_model)(ds_slot_mask_t changed);
    /* Transient event; ev is valid only during the call. */
    void (*on_event)(const ds_event_t *ev);
    /*
     * Connection state change: only transitions relative to the last report.
     * The first failed attempt since start reports false, subsequent failed
     * retries do not.
     */
    void (*on_connection)(bool connected);
    /*
     * After every hello: true when the daemon has no `layout` topic (an older daemon:
     * no subscription, the UI explains with the "Brak układu" layer), false otherwise.
     */
    void (*on_no_layout)(bool no_layout);
} ds_app_listener_t;

/*
 * Start (or restart in tests): empty model, first connection attempt.
 * A listener set earlier is kept (also across a restart), so
 * ds_app_set_listener before ds_app_init also receives the report from the very
 * start. Empty token (ds_platform_token): no connecting and no retries,
 * on_connection(false) and one log line; applies only to networks with a token
 * (ds_net_needs_token). USB connects without a token, with the address "usb".
 */
void ds_app_init(void);

/* Every frame: ds_net_poll (USB: link events), connection retries
 * and action timeouts. */
void ds_app_tick(void);

const ds_model_t *ds_app_model(void);

bool ds_app_connected(void);

/*
 * Sends an action. Returns the action number (> 0) or 0 when nothing was sent: then cb
 * is called immediately with an error (unavailable without a connection, busy with
 * DS_PENDING_MAX pending, invalid_params for bad parameters).
 * The result reaches cb exactly once: from the daemon, timeout after the limit
 * (35 s, macro.run 600 s) or unavailable after a disconnect.
 *
 * Note: cb may arrive synchronously, before ds_app_action has returned
 * (in which case 0 is returned), so the caller must not assume it
 * already has the action number. Inside cb the same action must not be retried
 * (without a connection the retry would call cb again immediately, endlessly).
 */
uint32_t ds_app_action(const char *name, const char *params_json, ds_action_cb cb, void *user);

/* Cancels the wait: the result of this action will not reach cb. */
void ds_app_cancel(uint32_t action_id);

/* The listener is copied; NULL disables notifications. */
void ds_app_set_listener(const ds_app_listener_t *listener);

/*
 * Fetches cover art (GET /api/v1/media/art with the token, over USB ds_http_get
 * with the address "usb", i.e. the link's art_request). false without a connection
 * or outside active (cb not called). A response that arrives after a
 * disconnect or outside active is discarded without calling cb, so user
 * must live until the result or until disconnect or lock (on_connection(false),
 * on_model with the session bit). A response larger than DS_ART_MAX_BYTES gives cb a
 * status of 0 with no data.
 */
bool ds_app_fetch_art(ds_http_cb cb, void *user);

#endif /* DS_APP_H */
