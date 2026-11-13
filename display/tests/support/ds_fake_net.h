/*
 * Fake of ds_net.h for host tests: remembers addresses and sent frames;
 * the test triggers connection events and HTTP responses.
 */
#ifndef DS_FAKE_NET_H
#define DS_FAKE_NET_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "ds_net.h"

#define DS_FAKE_NET_MAX_SENT 64
#define DS_FAKE_NET_MAX_HTTP 8

/* Resets the fake's state (frees remembered frames, drops HTTP requests). */
void ds_fake_net_reset(void);

/* Number of ds_net_connect calls and the address of the last one. */
int ds_fake_net_connect_count(void);
const char *ds_fake_net_last_url(void);
/* Subsequent ds_net_connect calls return false (without on_close). */
void ds_fake_net_set_connect_fails(bool fails);
/* Connection open (after on_open, before close). */
bool ds_fake_net_is_open(void);
/* Number of ds_net_close calls. */
int ds_fake_net_close_count(void);

/* Events from the "server" for the current connection. */
void ds_fake_net_open(void);
void ds_fake_net_message(const char *text);
void ds_fake_net_closed(int code);

/* Raw handlers of the last ds_net_connect, callable in any state
 * (late or duplicate events); without changing the fake's state. */
void ds_fake_net_raw_open(void);
void ds_fake_net_raw_message(const char *text);
void ds_fake_net_raw_close(int code);

/* Result of ds_net_needs_token (true by default and after reset). */
void ds_fake_net_set_needs_token(bool needs);
/* Number of ds_net_poll calls. */
int ds_fake_net_poll_count(void);

/* Forgets the sent frames (e.g. the subscriptions after hello), the connection stays. */
void ds_fake_net_clear_sent(void);

/* Sent frames (NUL-terminated copies), oldest first. */
int ds_fake_net_sent_count(void);
const char *ds_fake_net_sent(int i);

/* HTTP requests awaiting a response. */
int ds_fake_net_http_count(void);
const char *ds_fake_net_http_url(int i);
/* Answers the oldest request (cb called once). */
void ds_fake_net_http_respond(int status, const uint8_t *data, size_t len,
                              const char *content_type);

#endif /* DS_FAKE_NET_H */
