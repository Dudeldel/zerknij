/*
 * USB link to the daemon on the display side (task E2). Description in ds_link.h,
 * protocol in the ESP display plan ("USB link contract (version 1)").
 *
 * The frame decoder calls the sink from inside ds_link_decoder_feed, and the sink must not
 * call ds_link_decoder_* functions (E1). Therefore:
 *   - a close and a new connection increment gen, and the sink skips events
 *     when gen differs from the one at the start of feeding (the remaining
 *     segments belong to the old connection);
 *   - a decoder reset during feeding is deferred until feed returns;
 *   - on_close is deferred (close_pending) and called from ds_link_poll after feed.
 *
 * Logs only from constants (event, codes), never with frame content.
 */
#include "link/ds_link.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "ds_platform.h"
#include "link/ds_link_frame.h"

/* Buffer for one port read (heap). */
#define DS_LINK_READ_CHUNK 4096u

/* hello_device data: "DSKS", version, attempt number, firmware version. */
#define DS_LINK_HELLO_CAP (4u + 1u + 4u + DS_LINK_FIRMWARE_MAX)

typedef enum { LINK_IDLE, LINK_CONNECTING, LINK_OPEN } link_state_t;

/* FAILED: request finished without a reply, cb with status 0 in the next poll. */
typedef enum { ART_FREE, ART_WAITING, ART_FAILED } art_state_t;

typedef struct {
    art_state_t state;
    uint32_t seq;
    uint32_t queued_ms; /* time the request was put into the queue */
    ds_http_cb cb;
    void *user;
} art_slot_t;

static struct {
    bool inited;
    ds_link_port_t port;
    char firmware[DS_LINK_FIRMWARE_MAX + 1u];
    uint32_t attempt;
    link_state_t state;
    ds_net_handlers_t h;
    /* Grows on every close and new connection. */
    uint32_t gen;

    ds_link_decoder_t dec;
    bool in_feed;
    uint32_t feed_gen;
    bool dec_reset_pending;
    bool in_poll;

    /* Output queue: bytes [out_head, out_head + out_len) wait for the port. */
    uint8_t *out;
    size_t out_head;
    size_t out_len;
    uint8_t *rx;

    uint32_t last_hello_ms;
    uint32_t last_rx_ms;

    /* Times of the latest broken frames after the handshake (ring). */
    uint32_t bad_ms[DS_LINK_BAD_FRAMES_MAX];
    unsigned bad_count;
    unsigned bad_next;

    art_slot_t art[DS_LINK_ART_PENDING_MAX];
    uint32_t art_seq;

    bool close_pending;
    int close_code;
} s_link;

/* --- output queue -------------------------------------------------------------- */

static void out_clear(void)
{
    s_link.out_head = 0;
    s_link.out_len = 0;
}

/* Frame at the end of the queue; false when it does not fit (queue unchanged). */
static bool out_put(uint8_t type, const uint8_t *payload, size_t len)
{
    if (s_link.out_len == 0u) {
        s_link.out_head = 0;
    }
    size_t need = ds_link_encoded_max(len);
    if (s_link.out_head > 0u && need > DS_LINK_OUT_MAX - s_link.out_head - s_link.out_len) {
        memmove(s_link.out, s_link.out + s_link.out_head, s_link.out_len);
        s_link.out_head = 0;
    }
    size_t end = s_link.out_head + s_link.out_len;
    size_t n = ds_link_encode(type, payload, len, s_link.out + end, DS_LINK_OUT_MAX - end);
    if (n == 0u) {
        return false;
    }
    s_link.out_len += n;
    return true;
}

/* Write to the port, as much as it accepts. */
static void out_flush(void)
{
    while (s_link.out_len > 0u) {
        size_t n = s_link.port.write(s_link.out + s_link.out_head, s_link.out_len);
        if (n == 0u) {
            break;
        }
        if (n > s_link.out_len) {
            n = s_link.out_len;
        }
        s_link.out_head += n;
        s_link.out_len -= n;
    }
    if (s_link.out_len == 0u) {
        s_link.out_head = 0;
    }
}

/* --- cover art ----------------------------------------------------------------- */

static void arts_fail_all(void)
{
    for (unsigned i = 0; i < DS_LINK_ART_PENDING_MAX; i++) {
        if (s_link.art[i].state == ART_WAITING) {
            s_link.art[i].state = ART_FAILED;
        }
    }
}

/* Oldest pending request (numbers grow, with wraparound). */
static void arts_fail_oldest(void)
{
    art_slot_t *oldest = NULL;
    for (unsigned i = 0; i < DS_LINK_ART_PENDING_MAX; i++) {
        art_slot_t *a = &s_link.art[i];
        if (a->state == ART_WAITING &&
            (oldest == NULL || (int32_t)(a->seq - oldest->seq) < 0)) {
            oldest = a;
        }
    }
    if (oldest != NULL) {
        oldest->state = ART_FAILED;
    }
}

/* Requests without a reply after DS_LINK_ART_TIMEOUT_MS (e.g. an art_request broken on the way
 * to the daemon or a reply glued to the next frame) get 0 as on close. */
static void arts_expire(void)
{
    uint32_t now = ds_platform_ms();
    for (unsigned i = 0; i < DS_LINK_ART_PENDING_MAX; i++) {
        art_slot_t *a = &s_link.art[i];
        if (a->state == ART_WAITING &&
            (uint32_t)(now - a->queued_ms) >= DS_LINK_ART_TIMEOUT_MS) {
            a->state = ART_FAILED;
        }
    }
}

/* Status 0 for requests finished before this call (cb may start new ones). */
static void arts_deliver_failed(void)
{
    bool due[DS_LINK_ART_PENDING_MAX];
    for (unsigned i = 0; i < DS_LINK_ART_PENDING_MAX; i++) {
        due[i] = s_link.art[i].state == ART_FAILED;
    }
    for (unsigned i = 0; i < DS_LINK_ART_PENDING_MAX; i++) {
        if (!due[i] || s_link.art[i].state != ART_FAILED) {
            continue;
        }
        art_slot_t a = s_link.art[i];
        s_link.art[i] = (art_slot_t){0};
        a.cb(a.user, 0, NULL, 0, "");
    }
}

/* --- connection state ---------------------------------------------------------- */

static void decoder_reset(void)
{
    if (s_link.in_feed) {
        s_link.dec_reset_pending = true;
    } else {
        ds_link_decoder_reset(&s_link.dec);
    }
}

/*
 * End of the current connection (or of connecting): the rest of the events from this feed is
 * skipped, queue and decoder start over, pending cover art requests get 0. notify:
 * on_close(code) at the nearest point of ds_link_poll, otherwise no on_close.
 */
static void link_end(bool notify, int code)
{
    s_link.state = LINK_IDLE;
    s_link.gen++;
    out_clear();
    decoder_reset();
    s_link.bad_count = 0;
    s_link.bad_next = 0;
    arts_fail_all();
    s_link.close_pending = notify;
    s_link.close_code = code;
}

static void deliver_close(void)
{
    if (!s_link.close_pending) {
        return;
    }
    s_link.close_pending = false;
    printf("ds: łącze USB zamknięte (kod %d)\n", s_link.close_code);
    if (s_link.h.on_close != NULL) {
        s_link.h.on_close(s_link.h.user, s_link.close_code);
    }
}

/* Byte 0x00 and hello_device when the queue is empty; otherwise skipped (the port is not receiving). */
static void send_hello(void)
{
    s_link.last_hello_ms = ds_platform_ms();
    if (s_link.out_len != 0u) {
        return;
    }
    uint8_t p[DS_LINK_HELLO_CAP];
    size_t n = ds_link_put_hello_device(p, sizeof(p), s_link.attempt, s_link.firmware);
    if (n == 0u) {
        return;
    }
    s_link.out_head = 0;
    s_link.out[0] = 0u;
    s_link.out_len = 1u;
    if (!out_put(DS_LINK_HELLO_DEVICE, p, n)) {
        out_clear();
        return;
    }
    out_flush();
}

/* --- frames from the daemon ---------------------------------------------------- */

static void on_hello_reply(const uint8_t *p, size_t n)
{
    uint8_t status = 0;
    uint32_t attempt = 0;
    if (!ds_link_get_hello_reply(p, n, &status, &attempt) || attempt != s_link.attempt) {
        return;
    }
    switch (status) {
    case DS_LINK_HELLO_OK:
        s_link.state = LINK_OPEN;
        s_link.last_rx_ms = ds_platform_ms();
        s_link.bad_count = 0;
        s_link.bad_next = 0;
        printf("ds: łącze USB otwarte\n");
        if (s_link.h.on_open != NULL) {
            s_link.h.on_open(s_link.h.user);
        }
        break;
    case DS_LINK_HELLO_BUSY:
        link_end(true, DS_LINK_CLOSE_BUSY);
        break;
    case DS_LINK_HELLO_VERSION:
        link_end(true, DS_LINK_CLOSE_VERSION);
        break;
    default:
        break; /* unknown status: bad layout, skipped */
    }
}

static void on_art_reply(const uint8_t *p, size_t n)
{
    ds_link_art_reply_t r;
    if (!ds_link_get_art_reply(p, n, &r)) {
        return;
    }
    for (unsigned i = 0; i < DS_LINK_ART_PENDING_MAX; i++) {
        if (s_link.art[i].state == ART_WAITING && s_link.art[i].seq == r.seq) {
            art_slot_t a = s_link.art[i];
            s_link.art[i] = (art_slot_t){0};
            bool ok = r.status == 200u;
            a.cb(a.user, (int)r.status, ok ? r.data : NULL, ok ? r.len : 0u, ok ? r.type : "");
            return;
        }
    }
}

static void overflow(void)
{
    printf("ds: łącze USB: przepełniona kolejka wyjściowa\n");
    link_end(true, DS_LINK_CLOSE_OVERFLOW);
}

static void on_open_frame(uint8_t type, const uint8_t *p, size_t n)
{
    switch (type) {
    case DS_LINK_TEXT:
        if (n <= DS_LINK_MAX_TEXT && s_link.h.on_message != NULL) {
            s_link.h.on_message(s_link.h.user, (const char *)p, n);
        }
        break;
    case DS_LINK_PING: {
        uint32_t v = 0;
        if (ds_link_get_u32(p, n, &v)) {
            uint8_t pong[4];
            ds_link_put_u32(pong, v);
            if (!out_put(DS_LINK_PONG, pong, sizeof(pong))) {
                overflow();
            }
        }
        break;
    }
    case DS_LINK_ART_REPLY:
        on_art_reply(p, n);
        break;
    case DS_LINK_END: {
        uint16_t code = 0;
        if (ds_link_get_end(p, n, &code)) {
            link_end(true, (int)code);
        }
        break;
    }
    default:
        break; /* unknown type and duplicated hello_reply: skipped */
    }
}

static void sink_frame(void *user, uint8_t type, const uint8_t *p, size_t n)
{
    (void)user;
    if (s_link.gen != s_link.feed_gen) {
        return;
    }
    if (s_link.state == LINK_CONNECTING) {
        if (type == DS_LINK_HELLO_REPLY) {
            on_hello_reply(p, n);
        }
    } else if (s_link.state == LINK_OPEN) {
        on_open_frame(type, p, n);
    }
}

/*
 * Broken frame after the handshake: counts towards the streak, and the oldest pending
 * cover art request gets 0 (the daemon replies in order, so the lost frame could have been
 * its reply; on ESP running out of decoder memory is also too_long).
 */
static void sink_error(void *user, ds_link_err_t err)
{
    (void)user;
    (void)err;
    if (s_link.gen != s_link.feed_gen || s_link.state != LINK_OPEN) {
        return;
    }
    arts_fail_oldest();
    uint32_t now = ds_platform_ms();
    s_link.bad_ms[s_link.bad_next] = now;
    s_link.bad_next = (s_link.bad_next + 1u) % DS_LINK_BAD_FRAMES_MAX;
    if (s_link.bad_count < DS_LINK_BAD_FRAMES_MAX) {
        s_link.bad_count++;
    }
    /* Full ring: bad_next points at the oldest of the last five. */
    if (s_link.bad_count == DS_LINK_BAD_FRAMES_MAX &&
        (uint32_t)(now - s_link.bad_ms[s_link.bad_next]) < DS_LINK_BAD_FRAMES_WINDOW_MS) {
        printf("ds: łącze USB: seria zepsutych ramek\n");
        link_end(true, DS_LINK_CLOSE_PROTOCOL);
    }
}

/*
 * Lost receive bytes (port.overflowed): after a gap in the stream frames may
 * get glued together, so the link closes with code 1011 (decoder from scratch, cover art 0), and
 * ds_app connects again (new greeting and snapshot). Without a connection the flag
 * is only cleared. true when the link was closed.
 */
static bool rx_lost(void)
{
    if (s_link.port.overflowed == NULL || !s_link.port.overflowed()) {
        return false;
    }
    if (s_link.state == LINK_IDLE) {
        return false;
    }
    printf("ds: łącze USB: zgubione bajty odbioru\n");
    link_end(true, DS_LINK_CLOSE_OVERFLOW);
    return true;
}

static void feed(const uint8_t *p, size_t n)
{
    static const ds_link_sink_t sink = {sink_frame, sink_error, NULL};
    s_link.in_feed = true;
    s_link.feed_gen = s_link.gen;
    ds_link_decoder_feed(&s_link.dec, p, n, &sink);
    s_link.in_feed = false;
    if (s_link.dec_reset_pending) {
        s_link.dec_reset_pending = false;
        ds_link_decoder_reset(&s_link.dec);
    }
}

/* --- API ----------------------------------------------------------------------- */

static void release(void)
{
    ds_link_decoder_free(&s_link.dec);
    free(s_link.out);
    free(s_link.rx);
    memset(&s_link, 0, sizeof(s_link));
}

void ds_link_init(const ds_link_port_t *port, const char *firmware, uint32_t attempt_seed)
{
    release();
    if (port == NULL || port->write == NULL || port->read == NULL) {
        return;
    }
    s_link.port = *port;
    /* An over-long version stays empty: ds_link_connect then returns false. */
    if (firmware != NULL && strlen(firmware) <= DS_LINK_FIRMWARE_MAX) {
        memcpy(s_link.firmware, firmware, strlen(firmware) + 1u);
    }
    s_link.attempt = attempt_seed;
    s_link.out = malloc(DS_LINK_OUT_MAX);
    s_link.rx = malloc(DS_LINK_READ_CHUNK);
    if (s_link.out == NULL || s_link.rx == NULL ||
        !ds_link_decoder_init(&s_link.dec, DS_LINK_DEVICE_MAX_PAYLOAD)) {
        printf("ds: łącze USB: brak pamięci\n");
        release();
        return;
    }
    s_link.state = LINK_IDLE;
    s_link.inited = true;
}

bool ds_link_connect(const ds_net_handlers_t *h)
{
    if (!s_link.inited || h == NULL) {
        return false;
    }
    uint8_t p[DS_LINK_HELLO_CAP];
    if (ds_link_put_hello_device(p, sizeof(p), s_link.attempt + 1u, s_link.firmware) == 0u) {
        return false;
    }
    link_end(false, 0);
    /* Bytes lost before this connect do not concern the new connection. */
    if (s_link.port.overflowed != NULL) {
        (void)s_link.port.overflowed();
    }
    s_link.h = *h;
    s_link.attempt++;
    s_link.state = LINK_CONNECTING;
    send_hello();
    return true;
}

bool ds_link_send_text(const char *text, size_t len)
{
    if (!s_link.inited || s_link.state != LINK_OPEN || (text == NULL && len > 0u)) {
        return false;
    }
    if (!out_put(DS_LINK_TEXT, (const uint8_t *)text, len)) {
        overflow();
        return false;
    }
    return true;
}

void ds_link_close(void)
{
    if (!s_link.inited) {
        return;
    }
    link_end(false, 0);
}

bool ds_link_art_get(ds_http_cb cb, void *user)
{
    if (!s_link.inited || s_link.state != LINK_OPEN || cb == NULL) {
        return false;
    }
    art_slot_t *slot = NULL;
    for (unsigned i = 0; i < DS_LINK_ART_PENDING_MAX && slot == NULL; i++) {
        if (s_link.art[i].state == ART_FREE) {
            slot = &s_link.art[i];
        }
    }
    if (slot == NULL) {
        return false;
    }
    uint32_t seq = ++s_link.art_seq;
    if (seq == 0u) {
        seq = ++s_link.art_seq;
    }
    uint8_t p[4];
    ds_link_put_u32(p, seq);
    if (!out_put(DS_LINK_ART_REQUEST, p, sizeof(p))) {
        overflow();
        return false;
    }
    *slot = (art_slot_t){ART_WAITING, seq, ds_platform_ms(), cb, user};
    return true;
}

void ds_link_poll(void)
{
    if (!s_link.inited || s_link.in_poll) {
        return;
    }
    s_link.in_poll = true;

    /* Gap from before this poll: bytes in the port may come from outside it. */
    (void)rx_lost();
    /* on_close first: ds_app is already disconnected when cover art gets 0. */
    deliver_close();
    arts_expire();
    arts_deliver_failed();

    /* Read; after a close or a new connection in this poll the rest is skipped. */
    uint32_t gen = s_link.gen;
    size_t total = 0;
    while (total < DS_LINK_POLL_READ_MAX) {
        size_t want = DS_LINK_POLL_READ_MAX - total;
        if (want > DS_LINK_READ_CHUNK) {
            want = DS_LINK_READ_CHUNK;
        }
        size_t n = s_link.port.read(s_link.rx, want);
        if (n == 0u) {
            break;
        }
        if (n > want) {
            n = want;
        }
        total += n;
        if (s_link.gen != gen || s_link.state == LINK_IDLE) {
            continue;
        }
        /* The flag is set before bytes from outside the gap: checked after the read
         * it will not let them through to the decoder. */
        if (rx_lost()) {
            continue;
        }
        if (s_link.state == LINK_OPEN) {
            s_link.last_rx_ms = ds_platform_ms();
        }
        feed(s_link.rx, n);
        deliver_close();
    }

    uint32_t now = ds_platform_ms();
    if (s_link.state == LINK_CONNECTING &&
        (uint32_t)(now - s_link.last_hello_ms) >= DS_LINK_HELLO_INTERVAL_MS) {
        send_hello();
    } else if (s_link.state == LINK_OPEN &&
               (uint32_t)(now - s_link.last_rx_ms) >= DS_LINK_IDLE_TIMEOUT_MS) {
        printf("ds: łącze USB: brak bajtów od daemona\n");
        link_end(true, DS_LINK_CLOSE_IDLE);
    }
    deliver_close();
    out_flush();

    s_link.in_poll = false;
}
