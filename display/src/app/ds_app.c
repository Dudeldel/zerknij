/*
 * Application (singleton): daemon connection, retries, model, actions
 * and cover art. Logs only from constants: the URLs contain the token.
 */
#define _POSIX_C_SOURCE 200809L

#include "app/ds_app.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "cJSON.h"
#include "ds_platform.h"

#define DS_APP_URL_CAP 1024

#define DS_MSG_UNAVAILABLE "Brak połączenia z daemonem"

typedef enum {
    CONN_WAIT,       /* not connected, next attempt at retry_at_ms */
    CONN_CONNECTING, /* ds_net_connect in progress */
    CONN_OPEN,
    CONN_DISABLED /* empty token: no connecting and no retries */
} conn_state_t;

/* Connection state last reported to the UI. */
typedef enum { REPORTED_UNKNOWN, REPORTED_UP, REPORTED_DOWN } reported_t;

/* Retries after 1, 2, 5, then every 10 s from the close. */
static const uint32_t k_retry_ms[] = {1000u, 2000u, 5000u, 10000u};
#define DS_RETRY_STEPS (sizeof(k_retry_ms) / sizeof(k_retry_ms[0]))

/* Cover art request in flight: a response from another connection is discarded. */
typedef struct {
    ds_http_cb cb;
    void *user;
    uint32_t epoch;
} art_req_t;

/*
 * The only application state. Static; the model's topic data is in its slots (heap).
 * epoch grows on every connection close and on leaving active.
 */
static struct {
    bool inited;
    ds_model_t model;
    ds_pending_t pending;
    ds_app_listener_t listener;
    conn_state_t state;
    reported_t reported;
    size_t retry_step;
    uint32_t retry_at_ms;
    uint32_t next_action;
    uint32_t epoch;
    /* This connection's hello listed `layout`, and its last subscribe frame (malloc). */
    bool hello_layout;
    char *subscribed;
    /* Buffers for the parser output (large, so not on the stack). */
    ds_event_t ev;
    ds_action_result_t res;
} s_app;

/* --- helpers ----------------------------------------------------------------- */

static void notify_model(ds_slot_mask_t changed)
{
    if (changed != 0 && s_app.listener.on_model != NULL) {
        s_app.listener.on_model(changed);
    }
    /* A replaced layout lived until the listener had destroyed what pointed into it. */
    ds_model_release_retired(&s_app.model);
}

/* Reports only a change relative to the last report (the first one always). */
static void notify_connection(bool connected)
{
    reported_t now = connected ? REPORTED_UP : REPORTED_DOWN;
    if (s_app.reported == now) {
        return;
    }
    s_app.reported = now;
    if (s_app.listener.on_connection != NULL) {
        s_app.listener.on_connection(connected);
    }
}

static void fail_now(ds_action_cb cb, void *user, const char *code, const char *message)
{
    if (cb == NULL) {
        return;
    }
    ds_action_result_t res;
    ds_action_result_error(&res, "", code, message);
    cb(user, &res);
}

static bool is_unreserved(unsigned char c)
{
    return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') ||
           c == '-' || c == '.' || c == '_' || c == '~';
}

/*
 * <scheme><origin><path>?token=<percent-encoded token>.
 * false when the daemon address is missing or the buffer is too small (the buffer is then empty).
 */
static bool build_url(char *out, size_t cap, const char *scheme, const char *path)
{
    static const char hex[] = "0123456789ABCDEF";
    const char *origin = ds_platform_origin();
    const char *token = ds_platform_token();
    out[0] = '\0';
    if (origin == NULL || origin[0] == '\0' || token == NULL) {
        return false;
    }
    int n = snprintf(out, cap, "%s%s%s?token=", scheme, origin, path);
    if (n < 0 || (size_t)n >= cap) {
        out[0] = '\0';
        return false;
    }
    size_t pos = (size_t)n;
    for (const unsigned char *p = (const unsigned char *)token; *p != '\0'; p++) {
        if (is_unreserved(*p)) {
            if (pos + 1 >= cap) {
                out[0] = '\0';
                return false;
            }
            out[pos++] = (char)*p;
        } else {
            if (pos + 3 >= cap) {
                out[0] = '\0';
                return false;
            }
            out[pos++] = '%';
            out[pos++] = hex[*p >> 4];
            out[pos++] = hex[*p & 0x0f];
        }
    }
    out[pos] = '\0';
    return true;
}

/* Zeroes the token buffer (volatile: the compiler will not elide the write). */
static void wipe(char *buf, size_t cap)
{
    volatile char *p = buf;
    for (size_t i = 0; i < cap; i++) {
        p[i] = 0;
    }
}

static void schedule_retry(void)
{
    s_app.retry_at_ms = ds_platform_ms() + k_retry_ms[s_app.retry_step];
    if (s_app.retry_step + 1 < DS_RETRY_STEPS) {
        s_app.retry_step++;
    }
}

/* --- subscription ------------------------------------------------------------- */

/* Topics every subscribe lists (the daemon's ALWAYS_SUBSCRIBED plus layout). */
static const char *const k_core_topics[] = {"session", "clock", "health", DS_TOPIC_LAYOUT};

/* Forgets the connection's subscription (close, new connection). */
static void reset_subscription(void)
{
    s_app.hello_layout = false;
    free(s_app.subscribed);
    s_app.subscribed = NULL;
}

/* Adds a string to an array; false when out of memory. */
static bool add_topic(cJSON *topics, const char *name)
{
    cJSON *item = cJSON_CreateString(name);
    if (item == NULL) {
        return false;
    }
    if (!cJSON_AddItemToArray(topics, item)) {
        cJSON_Delete(item);
        return false;
    }
    return true;
}

/*
 * subscribe frame with the core topics plus the layout's (l may be NULL); NULL when any
 * part cannot be built (out of memory): then nothing is sent, never a partial list.
 */
static char *build_subscribe(const ds_layout_t *l)
{
    cJSON *root = cJSON_CreateObject();
    if (root == NULL) {
        return NULL;
    }
    /* Key order of the frame: v, type, topics. */
    bool ok = cJSON_AddNumberToObject(root, "v", 1) != NULL &&
              cJSON_AddStringToObject(root, "type", "subscribe") != NULL;
    cJSON *topics = ok ? cJSON_AddArrayToObject(root, "topics") : NULL;
    ok = topics != NULL;
    for (size_t i = 0; ok && i < sizeof(k_core_topics) / sizeof(k_core_topics[0]); i++) {
        ok = add_topic(topics, k_core_topics[i]);
    }
    for (int32_t i = 0; ok && l != NULL && i < l->n_topics; i++) {
        ok = add_topic(topics, l->topics[i]);
    }
    char *text = ok ? cJSON_PrintUnformatted(root) : NULL;
    cJSON_Delete(root);
    if (text == NULL) {
        return NULL;
    }
    /* A copy with malloc: cJSON's hooks may use another allocator (PSRAM on ESP). */
    size_t len = strlen(text);
    char *frame = malloc(len + 1);
    if (frame != NULL) {
        memcpy(frame, text, len + 1);
    }
    cJSON_free(text);
    return frame;
}

/* Sends subscribe for the layout (NULL: the core topics) unless it equals the last one. */
static void subscribe(const ds_layout_t *l)
{
    char *frame = build_subscribe(l);
    if (frame == NULL) {
        printf("ds: subscribe bez pamięci\n");
        return;
    }
    if (s_app.subscribed != NULL && strcmp(s_app.subscribed, frame) == 0) {
        free(frame);
        return;
    }
    if (!ds_net_send(frame, strlen(frame))) {
        /* The connection is closing: the next one subscribes again. */
        free(frame);
        return;
    }
    free(s_app.subscribed);
    s_app.subscribed = frame;
}

/*
 * The model content disappears immediately and the session returns to "unknown" (fail-closed:
 * ds_model_active stays false until the first snapshot of the new connection).
 */
static void forget_content(void)
{
    s_app.epoch++;
    ds_model_clear_content(&s_app.model);
    ds_model_reset_topic(&s_app.model, "session");
    s_app.model.connected = false;
}

/*
 * Close (any code, including 4001) or a failed open: clearing the
 * model, pending actions get unavailable, next attempt according to
 * k_retry_ms. on_connection(false) only on a change of the reported state
 * (close of an open connection or the first failed attempt since start).
 */
static void connection_lost(bool was_open)
{
    s_app.state = CONN_WAIT;
    reset_subscription();
    forget_content();
    schedule_retry();
    notify_connection(false);
    if (was_open) {
        notify_model(ds_model_content_mask(&s_app.model) | ds_model_mask(&s_app.model, "session"));
    }
    ds_pending_fail_all(&s_app.pending, "unavailable", DS_MSG_UNAVAILABLE);
}

/* --- network events ---------------------------------------------------------- */

static void net_on_open(void *user)
{
    (void)user;
    if (s_app.state != CONN_CONNECTING) {
        return;
    }
    s_app.state = CONN_OPEN;
    s_app.retry_step = 0;
    reset_subscription();
    s_app.model.connected = true;
    printf("ds: połączono z daemonem\n");
    notify_connection(true);
}

static void net_on_message(void *user, const char *text, size_t len)
{
    (void)user;
    if (s_app.state != CONN_OPEN) {
        return;
    }
    bool was_active = ds_model_active(&s_app.model);
    ds_slot_mask_t changed = 0;
    ds_msg_kind_t kind =
        ds_proto_apply(&s_app.model, text, len, &changed, &s_app.ev, &s_app.res);
    if (was_active && !ds_model_active(&s_app.model)) {
        s_app.epoch++; /* cover art fetched before the lock no longer reaches the UI */
    }
    notify_model(changed);

    if (kind == DS_MSG_HELLO) {
        s_app.hello_layout = ds_proto_hello_lists(text, len, DS_TOPIC_LAYOUT);
        if (!s_app.hello_layout && ds_model_forget_layout(&s_app.model)) {
            /* A daemon without layouts: a clean model (fixed slots) behind the layer. */
            notify_model(DS_SLOT_MASK_ALL);
        }
        if (s_app.listener.on_no_layout != NULL) {
            s_app.listener.on_no_layout(!s_app.hello_layout);
        }
        if (s_app.hello_layout && s_app.state == CONN_OPEN) {
            subscribe(NULL);
        }
    } else if (s_app.hello_layout && s_app.state == CONN_OPEN &&
               (kind == DS_MSG_SNAPSHOT || ds_model_changed(&s_app.model, changed, DS_TOPIC_LAYOUT))) {
        /*
         * After every snapshot too: a layout kept from the previous connection (the new one's
         * was rejected) still needs this connection's subscription. subscribe() sends only a
         * frame that differs from the last one. The listener may have closed the connection
         * (state checked above).
         */
        const ds_layout_t *l = ds_model_layout(&s_app.model);
        if (l != NULL) {
            subscribe(l);
        }
    }

    switch (kind) {
    case DS_MSG_EVENT:
        if (s_app.listener.on_event != NULL) {
            s_app.listener.on_event(&s_app.ev);
        }
        break;
    case DS_MSG_ACTION_RESULT: {
        /* Copy: cb may send the next action, and the buffer is shared. */
        ds_action_result_t res = s_app.res;
        memset(&s_app.res, 0, sizeof(s_app.res));
        ds_pending_resolve(&s_app.pending, &res);
        free(res.result_json);
        break;
    }
    case DS_MSG_ERROR:
        printf("ds: błąd od daemona\n");
        break;
    default:
        break;
    }
}

static void net_on_close(void *user, int code)
{
    (void)user;
    if (s_app.state != CONN_CONNECTING && s_app.state != CONN_OPEN) {
        return;
    }
    bool was_open = s_app.state == CONN_OPEN;
    if (was_open) {
        printf("ds: rozłączono z daemonem (kod %d)\n", code);
    }
    connection_lost(was_open);
}

/* USB link address (ds_net_usb.c ignores addresses). */
#define DS_APP_USB_URL "usb"

static void start_connect(void)
{
    const ds_net_handlers_t h = {net_on_open, net_on_message, net_on_close, NULL};
    if (!ds_net_needs_token()) {
        /* USB: no token and no daemon address. */
        s_app.state = CONN_CONNECTING;
        if (!ds_net_connect(DS_APP_USB_URL, &h)) {
            connection_lost(false);
        }
        return;
    }
    const char *token = ds_platform_token();
    if (token == NULL || token[0] == '\0') {
        /* Without a token the daemon would reject the connection anyway: do not connect at all. */
        printf("ds: brak tokenu w adresie strony, nie łączę się z daemonem\n");
        s_app.state = CONN_DISABLED;
        forget_content();
        notify_connection(false);
        return;
    }
    char url[DS_APP_URL_CAP];
    if (!build_url(url, sizeof(url), "ws://", "/api/v1/ws")) {
        printf("ds: brak adresu daemona\n");
        connection_lost(false);
        return;
    }
    s_app.state = CONN_CONNECTING;
    bool started = ds_net_connect(url, &h);
    wipe(url, sizeof(url));
    if (!started) {
        connection_lost(false);
    }
}

/* --- API --------------------------------------------------------------------- */

void ds_app_init(void)
{
    if (s_app.inited) {
        /* Restart (tests): pending actions get unavailable. */
        if (s_app.state == CONN_CONNECTING || s_app.state == CONN_OPEN) {
            ds_net_close();
        }
        s_app.state = CONN_WAIT;
        ds_pending_fail_all(&s_app.pending, "unavailable", DS_MSG_UNAVAILABLE);
    }
    /* epoch and listener survive a restart: a cover art request in flight belongs to the
     * previous state, and a listener set before init receives the reports
     * from the very start. */
    uint32_t epoch = s_app.epoch + 1;
    ds_app_listener_t listener = s_app.listener;
    if (s_app.inited) {
        ds_model_deinit(&s_app.model);
    }
    free(s_app.subscribed);
    memset(&s_app, 0, sizeof(s_app));
    s_app.epoch = epoch;
    s_app.listener = listener;
    ds_model_init(&s_app.model);
    ds_pending_init(&s_app.pending);
    s_app.state = CONN_WAIT;
    s_app.inited = true;
    start_connect();
}

void ds_app_tick(void)
{
    if (!s_app.inited) {
        return;
    }
    /* USB: port read and link events (web: nothing). */
    ds_net_poll();
    uint32_t now = ds_platform_ms();
    if (s_app.state == CONN_WAIT && (int32_t)(now - s_app.retry_at_ms) >= 0) {
        start_connect();
    }
    ds_pending_expire(&s_app.pending, now);
}

const ds_model_t *ds_app_model(void)
{
    return &s_app.model;
}

bool ds_app_connected(void)
{
    return s_app.inited && s_app.state == CONN_OPEN;
}

uint32_t ds_app_action(const char *name, const char *params_json, ds_action_cb cb, void *user)
{
    if (!ds_app_connected()) {
        fail_now(cb, user, "unavailable", DS_MSG_UNAVAILABLE);
        return 0;
    }
    if (name == NULL || strlen(name) >= DS_ACTION_NAME_CAP) {
        fail_now(cb, user, "invalid_params", "Niepoprawna akcja");
        return 0;
    }
    uint32_t n = ++s_app.next_action;
    if (n == 0) {
        n = ++s_app.next_action;
    }
    char id[DS_ACTION_ID_CAP];
    snprintf(id, sizeof(id), "a%u", (unsigned)n);

    size_t cap = (params_json != NULL ? strlen(params_json) : 2u) + strlen(name) + 96u;
    char *frame = malloc(cap);
    if (frame == NULL) {
        fail_now(cb, user, "failed", "Brak pamięci");
        return 0;
    }
    int len = ds_action_build(frame, cap, id, name, params_json);
    if (len < 0) {
        free(frame);
        fail_now(cb, user, "invalid_params", "Niepoprawne parametry akcji");
        return 0;
    }
    uint32_t timeout =
        strcmp(name, "macro.run") == 0 ? DS_ACTION_MACRO_TIMEOUT_MS : DS_ACTION_TIMEOUT_MS;
    if (!ds_pending_add(&s_app.pending, id, name, ds_platform_ms() + timeout, cb, user)) {
        free(frame);
        fail_now(cb, user, "busy", "Za dużo akcji naraz");
        return 0;
    }
    bool sent = ds_net_send(frame, (size_t)len);
    free(frame);
    if (!sent) {
        ds_pending_cancel(&s_app.pending, id);
        fail_now(cb, user, "unavailable", DS_MSG_UNAVAILABLE);
        return 0;
    }
    return n;
}

void ds_app_cancel(uint32_t action_id)
{
    if (action_id == 0 || !s_app.inited) {
        return;
    }
    char id[DS_ACTION_ID_CAP];
    snprintf(id, sizeof(id), "a%u", (unsigned)action_id);
    ds_pending_cancel(&s_app.pending, id);
}

void ds_app_set_listener(const ds_app_listener_t *listener)
{
    if (listener != NULL) {
        s_app.listener = *listener;
    } else {
        s_app.listener = (ds_app_listener_t){0};
    }
}

static void art_done(void *user, int status, const uint8_t *data, size_t len,
                     const char *content_type)
{
    art_req_t req = *(art_req_t *)user;
    free(user);
    if (!s_app.inited || req.epoch != s_app.epoch || s_app.state != CONN_OPEN ||
        !ds_model_active(&s_app.model)) {
        printf("ds: okładka po rozłączeniu albo blokadzie, pomijam\n");
        return;
    }
    if (len > DS_ART_MAX_BYTES) {
        printf("ds: okładka za duża, pomijam\n");
        req.cb(req.user, 0, NULL, 0, "");
        return;
    }
    req.cb(req.user, status, data, len, content_type != NULL ? content_type : "");
}

bool ds_app_fetch_art(ds_http_cb cb, void *user)
{
    if (cb == NULL || !ds_app_connected() || !ds_model_active(&s_app.model)) {
        return false;
    }
    char url[DS_APP_URL_CAP];
    if (!ds_net_needs_token()) {
        snprintf(url, sizeof(url), "%s", DS_APP_USB_URL);
    } else if (!build_url(url, sizeof(url), "http://", "/api/v1/media/art")) {
        return false;
    }
    art_req_t *req = malloc(sizeof(*req));
    if (req == NULL) {
        wipe(url, sizeof(url));
        return false;
    }
    *req = (art_req_t){cb, user, s_app.epoch};
    bool started = ds_http_get(url, art_done, req);
    wipe(url, sizeof(url));
    if (!started) {
        free(req);
        return false;
    }
    return true;
}
