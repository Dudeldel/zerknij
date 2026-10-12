/*
 * Web network: WebSocket through emscripten_websocket_*, HTTP through emscripten_fetch
 * (XHR backend, no IndexedDB). Callbacks come from the browser's event loop
 * on the main thread, never from inside the functions below.
 *
 * Addresses contain the token: they do not go to the logs.
 */
#define _POSIX_C_SOURCE 200809L

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>

#include <emscripten.h>
#include <emscripten/fetch.h>
#include <emscripten/websocket.h>

#include "ds_net.h"

/* HTTP request time limit (cover art: the daemon has its own fetch limit). */
#define DS_HTTP_TIMEOUT_MS 30000u

/*
 * new WebSocket() and xhr.open() throw an exception on a bad address, and an exception
 * from inside emscripten_websocket_new or emscripten_fetch would pass through
 * WASM to window.onerror (error screen). So we check the address earlier on the
 * JS side. ws != 0: ws/wss, otherwise http/https.
 */
EM_JS(int, ds_web_url_ok, (const char *url, int ws), {
    try {
        var u = new URL(UTF8ToString(url));
        var ok = ws ? (u.protocol === "ws:" || u.protocol === "wss:")
                    : (u.protocol === "http:" || u.protocol === "https:");
        return ok && u.host !== "" ? 1 : 0;
    } catch (e) {
        return 0;
    }
});

/* 0: no socket (Emscripten identifiers are positive). */
static EMSCRIPTEN_WEBSOCKET_T s_ws;
static bool s_open;
static ds_net_handlers_t s_h;

/* Releases the current socket without further callbacks. */
static void drop_socket(bool close_it)
{
    if (s_ws <= 0) {
        s_ws = 0;
        s_open = false;
        return;
    }
    EMSCRIPTEN_WEBSOCKET_T ws = s_ws;
    s_ws = 0;
    s_open = false;
    if (close_it) {
        unsigned short state = 0;
        if (emscripten_websocket_get_ready_state(ws, &state) == EMSCRIPTEN_RESULT_SUCCESS &&
            state <= 1) { /* CONNECTING or OPEN */
            emscripten_websocket_close(ws, 1000, NULL);
        }
    }
    emscripten_websocket_delete(ws);
}

static bool ws_on_open(int type, const EmscriptenWebSocketOpenEvent *e, void *ud)
{
    (void)type;
    (void)ud;
    if (e->socket != s_ws) {
        return true;
    }
    s_open = true;
    if (s_h.on_open != NULL) {
        s_h.on_open(s_h.user);
    }
    return true;
}

static bool ws_on_message(int type, const EmscriptenWebSocketMessageEvent *e, void *ud)
{
    (void)type;
    (void)ud;
    /* The daemon sends only text; binary frames are skipped. */
    if (e->socket != s_ws || !s_open || !e->isText || e->data == NULL || e->numBytes == 0) {
        return true;
    }
    /* For text numBytes includes the trailing NUL. */
    if (s_h.on_message != NULL) {
        s_h.on_message(s_h.user, (const char *)e->data, (size_t)e->numBytes - 1u);
    }
    return true;
}

static bool ws_on_error(int type, const EmscriptenWebSocketErrorEvent *e, void *ud)
{
    (void)type;
    (void)e;
    (void)ud;
    /* After an error a close always arrives; it is handled there. */
    return true;
}

static bool ws_on_close(int type, const EmscriptenWebSocketCloseEvent *e, void *ud)
{
    (void)type;
    (void)ud;
    if (e->socket != s_ws) {
        return true;
    }
    int code = (int)e->code;
    ds_net_handlers_t h = s_h;
    drop_socket(false);
    if (h.on_close != NULL) {
        h.on_close(h.user, code);
    }
    return true;
}

bool ds_net_connect(const char *url, const ds_net_handlers_t *h)
{
    drop_socket(true);
    if (url == NULL || h == NULL || !emscripten_websocket_is_supported() ||
        !ds_web_url_ok(url, 1)) {
        return false;
    }
    EmscriptenWebSocketCreateAttributes attr;
    emscripten_websocket_init_create_attributes(&attr);
    attr.url = url;
    attr.protocols = NULL;
    attr.createOnMainThread = true;
    EMSCRIPTEN_WEBSOCKET_T ws = emscripten_websocket_new(&attr);
    if (ws <= 0) {
        return false;
    }
    s_ws = ws;
    s_open = false;
    s_h = *h;
    emscripten_websocket_set_onopen_callback(ws, NULL, ws_on_open);
    emscripten_websocket_set_onmessage_callback(ws, NULL, ws_on_message);
    emscripten_websocket_set_onerror_callback(ws, NULL, ws_on_error);
    emscripten_websocket_set_onclose_callback(ws, NULL, ws_on_close);
    return true;
}

bool ds_net_send(const char *text, size_t len)
{
    if (s_ws <= 0 || !s_open || text == NULL || len > UINT32_MAX - 1u) {
        return false;
    }
    /* emscripten_websocket_send_utf8_text requires a NUL at the end. */
    char *copy = malloc(len + 1);
    if (copy == NULL) {
        return false;
    }
    memcpy(copy, text, len);
    copy[len] = '\0';
    EMSCRIPTEN_RESULT r = emscripten_websocket_send_utf8_text(s_ws, copy);
    free(copy);
    return r == EMSCRIPTEN_RESULT_SUCCESS;
}

void ds_net_close(void)
{
    drop_socket(true);
}

/* --- HTTP -------------------------------------------------------------------- */

typedef struct {
    ds_http_cb cb;
    void *user;
} http_ctx_t;

/* Content-Type from the response headers (without parameters), "" when missing. */
static void content_type_of(emscripten_fetch_t *f, char *out, size_t cap)
{
    out[0] = '\0';
    size_t n = emscripten_fetch_get_response_headers_length(f);
    if (n == 0 || n > 64u * 1024u) {
        return;
    }
    char *headers = malloc(n + 1);
    if (headers == NULL) {
        return;
    }
    emscripten_fetch_get_response_headers(f, headers, n + 1);
    headers[n] = '\0';
    static const char key[] = "content-type:";
    for (char *line = headers; line != NULL && *line != '\0';) {
        char *next = strstr(line, "\r\n");
        if (strncasecmp(line, key, sizeof(key) - 1) == 0) {
            const char *v = line + sizeof(key) - 1;
            while (*v == ' ' || *v == '\t') {
                v++;
            }
            size_t len = 0;
            while (v[len] != '\0' && v[len] != ';' && v[len] != '\r' && v[len] != ' ' &&
                   len + 1 < cap) {
                len++;
            }
            memcpy(out, v, len);
            out[len] = '\0';
            break;
        }
        line = next != NULL ? next + 2 : NULL;
    }
    free(headers);
}

/* onsuccess and onerror: exactly one call per request. */
static void http_done(emscripten_fetch_t *f)
{
    /* A second call for the same request (should not happen) does nothing. */
    if (f->userData == NULL) {
        return;
    }
    http_ctx_t ctx = *(http_ctx_t *)f->userData;
    free(f->userData);
    f->userData = NULL;
    int status = (int)f->status;
    bool ok = status >= 200 && status < 300;
    char content_type[64];
    content_type_of(f, content_type, sizeof(content_type));
    const uint8_t *data = ok ? (const uint8_t *)f->data : NULL;
    size_t len = ok && f->data != NULL ? (size_t)f->numBytes : 0u;
    ctx.cb(ctx.user, status, data, len, content_type);
    emscripten_fetch_close(f);
}

bool ds_http_get(const char *url, ds_http_cb cb, void *user)
{
    if (url == NULL || cb == NULL || !ds_web_url_ok(url, 0)) {
        return false;
    }
    http_ctx_t *ctx = malloc(sizeof(*ctx));
    if (ctx == NULL) {
        return false;
    }
    ctx->cb = cb;
    ctx->user = user;

    emscripten_fetch_attr_t attr;
    emscripten_fetch_attr_init(&attr);
    strcpy(attr.requestMethod, "GET");
    attr.attributes = EMSCRIPTEN_FETCH_LOAD_TO_MEMORY;
    attr.timeoutMSecs = DS_HTTP_TIMEOUT_MS;
    attr.onsuccess = http_done;
    attr.onerror = http_done;
    attr.userData = ctx;
    if (emscripten_fetch(&attr, url) == NULL) {
        free(ctx);
        return false;
    }
    return true;
}

bool ds_net_needs_token(void)
{
    return true;
}

/* Events come from the browser loop: nothing to do. */
void ds_net_poll(void) {}
