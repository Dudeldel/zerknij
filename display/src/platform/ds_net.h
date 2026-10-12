/*
 * Network: one WebSocket to the daemon and HTTP GET requests.
 *
 * Implementations: web (ds_net_web.c, emscripten_websocket_* and emscripten_fetch),
 * USB on ESP (src/link/ds_net_usb.c through ds_link_*, addresses ignored),
 * host (fake tests/support/ds_fake_net.c driven from tests). All
 * callbacks come from the main loop (web: browser events,
 * USB: ds_net_poll), never from inside the other ds_net_* functions or
 * ds_http_get (no threads).
 */
#ifndef DS_NET_H
#define DS_NET_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef struct {
    void (*on_open)(void *user);
    /* Text frame; text need not be NUL-terminated. */
    void (*on_message)(void *user, const char *text, size_t len);
    /* Close or failed open (code as in WebSocket, e.g. 1006, 4001). */
    void (*on_close)(void *user, int code);
    void *user;
} ds_net_handlers_t;

/*
 * Opens a connection (closes the previous one without on_close). The address contains the token:
 * it does not go to the logs. false: could not even start (then no on_close).
 * After true, on_open or on_close arrives.
 */
bool ds_net_connect(const char *url, const ds_net_handlers_t *h);

/* Sends a text frame; false without an open connection or on error. */
bool ds_net_send(const char *text, size_t len);

/* Closes the connection without calling on_close. */
void ds_net_close(void);

/*
 * HTTP result: status 0 on a network error or timeout (data NULL).
 * data and content_type are valid only during the call; content_type may be "".
 */
typedef void (*ds_http_cb)(void *user, int status, const uint8_t *data, size_t len,
                           const char *content_type);

/* GET; cb is called exactly once if it returns true. Address with a token: no logs. */
bool ds_http_get(const char *url, ds_http_cb cb, void *user);

/* Whether the connection requires an API token (web: true, USB: false). */
bool ds_net_needs_token(void);

/* Called at the start of ds_app_tick: USB reads the port and fires events, web does nothing. */
void ds_net_poll(void);

#ifdef __cplusplus
}
#endif

#endif /* DS_NET_H */
