/*
 * Aplikacja (singleton): połączenie z daemonem, ponawianie, model, akcje
 * i okładka. Logi tylko ze stałych: adresy zawierają token.
 */
#define _POSIX_C_SOURCE 200809L

#include "app/ds_app.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "ds_platform.h"

#define DS_APP_URL_CAP 1024

#define DS_MSG_UNAVAILABLE "Brak połączenia z daemonem"

typedef enum {
    CONN_WAIT,       /* bez połączenia, następna próba o retry_at_ms */
    CONN_CONNECTING, /* ds_net_connect w toku */
    CONN_OPEN,
    CONN_DISABLED /* pusty token: bez łączenia i bez ponowień */
} conn_state_t;

/* Ostatnio zgłoszony do UI stan połączenia. */
typedef enum { REPORTED_UNKNOWN, REPORTED_UP, REPORTED_DOWN } reported_t;

/* Ponowienia po 1, 2, 5, potem co 10 s od zamknięcia. */
static const uint32_t k_retry_ms[] = {1000u, 2000u, 5000u, 10000u};
#define DS_RETRY_STEPS (sizeof(k_retry_ms) / sizeof(k_retry_ms[0]))

/* Żądanie okładki w locie: odpowiedź z innego połączenia jest odrzucana. */
typedef struct {
    ds_http_cb cb;
    void *user;
    uint32_t epoch;
} art_req_t;

/*
 * Jedyny stan aplikacji. Statyczny, bo model ma ok. 270 KB (nigdy na stosie).
 * epoch rośnie przy każdym zamknięciu połączenia i wyjściu z active.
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
    /* Bufory na wynik parsera (duże, więc nie na stosie). */
    ds_event_t ev;
    ds_action_result_t res;
} s_app;

/* --- pomocnicze -------------------------------------------------------------- */

static void notify_model(uint32_t changed)
{
    if (changed != 0 && s_app.listener.on_model != NULL) {
        s_app.listener.on_model(changed);
    }
}

/* Zgłasza tylko zmianę względem ostatniego zgłoszenia (pierwsze zawsze). */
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
 * <scheme><origin><path>?token=<token z kodowaniem procentowym>.
 * false przy braku adresu daemona albo za małym buforze (bufor wtedy pusty).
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

/* Zeruje bufor z tokenem (volatile: kompilator nie pominie zapisu). */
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

/*
 * Treść z modelu od razu znika, a sesja wraca do „nieznana” (fail-closed:
 * ds_model_active jest false aż do pierwszego snapshotu nowego połączenia).
 */
static void forget_content(void)
{
    s_app.epoch++;
    ds_model_clear_content(&s_app.model);
    ds_model_reset_topic(&s_app.model, DS_T_SESSION);
    s_app.model.connected = false;
}

/*
 * Zamknięcie (każdy kod, także 4001) albo nieudane otwarcie: czyszczenie
 * modelu, oczekujące akcje dostają unavailable, następna próba według
 * k_retry_ms. on_connection(false) tylko przy zmianie zgłoszonego stanu
 * (zamknięcie otwartego albo pierwsza nieudana próba od startu).
 */
static void connection_lost(bool was_open)
{
    s_app.state = CONN_WAIT;
    forget_content();
    schedule_retry();
    notify_connection(false);
    if (was_open) {
        notify_model(DS_CONTENT_MASK | DS_TOPIC_BIT(DS_T_SESSION));
    }
    ds_pending_fail_all(&s_app.pending, "unavailable", DS_MSG_UNAVAILABLE);
}

/* --- zdarzenia sieci --------------------------------------------------------- */

static void net_on_open(void *user)
{
    (void)user;
    if (s_app.state != CONN_CONNECTING) {
        return;
    }
    s_app.state = CONN_OPEN;
    s_app.retry_step = 0;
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
    uint32_t changed = 0;
    ds_msg_kind_t kind =
        ds_proto_apply(&s_app.model, text, len, &changed, &s_app.ev, &s_app.res);
    if (was_active && !ds_model_active(&s_app.model)) {
        s_app.epoch++; /* okładka pobrana przed blokadą już nie trafi do UI */
    }
    notify_model(changed);

    switch (kind) {
    case DS_MSG_EVENT:
        if (s_app.listener.on_event != NULL) {
            s_app.listener.on_event(&s_app.ev);
        }
        break;
    case DS_MSG_ACTION_RESULT: {
        /* Kopia: cb może wysłać następną akcję, a bufor jest wspólny. */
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

/* Adres łącza USB (ds_net_usb.c pomija adresy). */
#define DS_APP_USB_URL "usb"

static void start_connect(void)
{
    const ds_net_handlers_t h = {net_on_open, net_on_message, net_on_close, NULL};
    if (!ds_net_needs_token()) {
        /* USB: bez tokenu i adresu daemona. */
        s_app.state = CONN_CONNECTING;
        if (!ds_net_connect(DS_APP_USB_URL, &h)) {
            connection_lost(false);
        }
        return;
    }
    const char *token = ds_platform_token();
    if (token == NULL || token[0] == '\0') {
        /* Bez tokenu daemon i tak odrzuci połączenie: nie łączymy się wcale. */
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
        /* Restart (testy): oczekujące dostają unavailable. */
        if (s_app.state == CONN_CONNECTING || s_app.state == CONN_OPEN) {
            ds_net_close();
        }
        s_app.state = CONN_WAIT;
        ds_pending_fail_all(&s_app.pending, "unavailable", DS_MSG_UNAVAILABLE);
    }
    /* epoch i listener przeżywają restart: okładka w locie należy do
     * poprzedniego stanu, a listener ustawiony przed init dostaje zgłoszenia
     * już z samego startu. */
    uint32_t epoch = s_app.epoch + 1;
    ds_app_listener_t listener = s_app.listener;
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
    /* USB: odczyt portu i zdarzenia łącza (web: nic). */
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
