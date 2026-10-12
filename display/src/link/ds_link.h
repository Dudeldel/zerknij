/*
 * USB link to the daemon on the display side (ESP display plan, task E2;
 * "USB link contract (version 1)"). Singleton without threads: everything happens
 * in ds_link_poll, which the main loop calls (through ds_net_poll from ds_app_tick).
 *
 * Model as in ds_net.h (WebSocket): ds_link_connect starts connecting (greetings
 * every 1 s with no time limit), then on_open or on_close; in the open state
 * text frames go to on_message, and cover art through ds_link_art_get. Callbacks
 * only from ds_link_poll, never from inside the other ds_link_* functions.
 *
 * Callbacks may call ds_link_send_text, ds_link_art_get, ds_link_close
 * and ds_link_connect. After ds_link_close or ds_link_connect from inside a callback
 * the rest of the bytes read in this ds_link_poll is skipped.
 *
 * Logs only from constants (event, codes, numbers), never with frame content.
 */
#ifndef DS_LINK_H
#define DS_LINK_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "ds_net.h"
#include "link/ds_link_port.h"

/* Times (ms) and counters from the contract. */
#define DS_LINK_HELLO_INTERVAL_MS 1000u
#define DS_LINK_IDLE_TIMEOUT_MS 5000u
#define DS_LINK_BAD_FRAMES_MAX 5u
#define DS_LINK_BAD_FRAMES_WINDOW_MS 10000u
/* Output queue (encoded frames waiting for the port). */
#define DS_LINK_OUT_MAX (64u * 1024u)
#define DS_LINK_ART_PENDING_MAX 4u
/* Time limit for a cover art request, from being put into the queue (status 0 after it). */
#define DS_LINK_ART_TIMEOUT_MS 60000u
/* Maximum bytes read from the port in one ds_link_poll. */
#define DS_LINK_POLL_READ_MAX (256u * 1024u)

/* Close codes (on_close). A code from an end frame passes through unchanged. */
#define DS_LINK_CLOSE_IDLE 1006
#define DS_LINK_CLOSE_PROTOCOL 1002
#define DS_LINK_CLOSE_OVERFLOW 1011
#define DS_LINK_CLOSE_BUSY 4002
#define DS_LINK_CLOSE_VERSION 4003

/*
 * Port (copied), firmware version for hello_device (ASCII 0x20–0x7E, 1–32 B;
 * copied) and the attempt number seed (random after power-on). A repeated call
 * starts over: the connection and pending cover art are dropped without callbacks.
 * Heap memory: DS_LINK_OUT_MAX queue, read buffer and frame decoder.
 */
void ds_link_init(const ds_link_port_t *port, const char *firmware, uint32_t attempt_seed);

/*
 * Starts connecting (closes the previous connection without on_close): new attempt
 * number, byte 0x00 and hello_device right away, then every DS_LINK_HELLO_INTERVAL_MS
 * until hello_reply with this number (ok: on_open, busy: on_close(4002),
 * version: on_close(4003)) or ds_link_close. false without ds_link_init or with
 * a firmware version that cannot be sent (then no on_close).
 */
bool ds_link_connect(const ds_net_handlers_t *h);

/* Text frame; false outside the open state or on queue overflow
 * (then on_close(1011) in the nearest ds_link_poll). */
bool ds_link_send_text(const char *text, size_t len);

/* Closes without on_close. Pending cover art gets status 0 in the nearest ds_link_poll. */
void ds_link_close(void);

/*
 * Cover art request (art_request with an increasing number). false outside the open
 * state, with DS_LINK_ART_PENDING_MAX pending or on queue overflow
 * (then cb is not called). After true, cb exactly once: art_reply with this
 * number (data and type only with 200, valid during the call), or status
 * 0 with no data in the nearest ds_link_poll after a close (any; after on_close),
 * after a broken frame in the open state (the oldest pending request: the lost
 * frame could have been its reply, because the daemon replies in order) or after
 * DS_LINK_ART_TIMEOUT_MS from the request being queued. A late reply is skipped.
 */
bool ds_link_art_get(ds_http_cb cb, void *user);

/*
 * Callbacks deferred from earlier events (on_close first, then
 * cover art with status 0, also after a timeout), reading from the port (up to
 * DS_LINK_POLL_READ_MAX), times (ds_platform_ms) and writing the queue to the port,
 * as much as it accepts. When the port reports lost receive bytes (port.overflowed),
 * connecting or the connection ends with on_close(1011), and the rest of the bytes from the port
 * in this poll is skipped. Without ds_link_init it does nothing.
 */
void ds_link_poll(void);

#endif /* DS_LINK_H */
