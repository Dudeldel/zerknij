/* USB link port fake for host tests. */
#include "ds_fake_port.h"

#include <stdlib.h>
#include <string.h>

#include "link/ds_link_frame.h"
#include "unity.h"

typedef struct {
    uint8_t *data;
    size_t len;
    size_t cap;
} bytes_t;

static struct {
    bytes_t rx;
    size_t rx_pos;
    int read_calls;
    bytes_t tx;
    size_t write_cap;
    size_t write_budget;
    /* Frames from tx, recounted after every change to tx. */
    bool frames_valid;
    ds_fake_frame_t *frames;
    int frame_count;
    int frame_cap;
    int tx_errors;
    bool overflow;
    /* Position in rx from which bytes go after the dropped ones (SIZE_MAX: none). */
    size_t lost_at;
} s_port = {.write_cap = SIZE_MAX, .write_budget = SIZE_MAX, .lost_at = SIZE_MAX};

static void bytes_append(bytes_t *b, const uint8_t *p, size_t n)
{
    if (b->len + n > b->cap) {
        size_t cap = b->cap ? b->cap : 1024u;
        while (cap < b->len + n) {
            cap *= 2u;
        }
        uint8_t *data = realloc(b->data, cap);
        TEST_ASSERT_NOT_NULL(data);
        b->data = data;
        b->cap = cap;
    }
    if (n > 0u) {
        memcpy(b->data + b->len, p, n);
        b->len += n;
    }
}

static void frames_clear(void)
{
    for (int i = 0; i < s_port.frame_count; i++) {
        free(s_port.frames[i].payload);
    }
    free(s_port.frames);
    s_port.frames = NULL;
    s_port.frame_count = 0;
    s_port.frame_cap = 0;
    s_port.tx_errors = 0;
    s_port.frames_valid = false;
}

static size_t port_write(const uint8_t *data, size_t len)
{
    size_t n = len < s_port.write_cap ? len : s_port.write_cap;
    if (n > s_port.write_budget) {
        n = s_port.write_budget;
    }
    if (s_port.write_budget != SIZE_MAX) {
        s_port.write_budget -= n;
    }
    bytes_append(&s_port.tx, data, n);
    s_port.frames_valid = false;
    return n;
}

static size_t port_read(uint8_t *buf, size_t cap)
{
    /* Like the receive task in firmware: the flag is set before bytes
     * from beyond the gap arrive; a single read does not cross the gap. */
    if (s_port.lost_at == s_port.rx_pos && s_port.rx_pos < s_port.rx.len) {
        s_port.overflow = true;
        s_port.lost_at = SIZE_MAX;
    }
    size_t left = s_port.rx.len - s_port.rx_pos;
    if (s_port.lost_at != SIZE_MAX && s_port.lost_at > s_port.rx_pos &&
        s_port.lost_at - s_port.rx_pos < left) {
        left = s_port.lost_at - s_port.rx_pos;
    }
    size_t n = left < cap ? left : cap;
    if (n > 0u) {
        memcpy(buf, s_port.rx.data + s_port.rx_pos, n);
        s_port.rx_pos += n;
        s_port.read_calls++;
    }
    if (s_port.rx_pos == s_port.rx.len) {
        if (s_port.lost_at != SIZE_MAX) {
            s_port.lost_at -= s_port.rx.len;
        }
        s_port.rx.len = 0;
        s_port.rx_pos = 0;
    }
    return n;
}

static bool port_overflowed(void)
{
    bool o = s_port.overflow;
    s_port.overflow = false;
    return o;
}

static const ds_link_port_t k_port = {port_write, port_read, port_overflowed};
static const ds_link_port_t k_port_no_overflow = {port_write, port_read, NULL};

const ds_link_port_t *ds_fake_port(void)
{
    return &k_port;
}

const ds_link_port_t *ds_fake_port_no_overflow(void)
{
    return &k_port_no_overflow;
}

void ds_fake_port_set_overflow(bool overflow)
{
    s_port.overflow = overflow;
}

void ds_fake_port_mark_lost(void)
{
    s_port.lost_at = s_port.rx.len;
}

void ds_fake_port_reset(void)
{
    frames_clear();
    free(s_port.rx.data);
    free(s_port.tx.data);
    memset(&s_port, 0, sizeof(s_port));
    s_port.write_cap = SIZE_MAX;
    s_port.write_budget = SIZE_MAX;
    s_port.lost_at = SIZE_MAX;
}

void ds_fake_port_set_write_cap(size_t cap)
{
    s_port.write_cap = cap;
}

void ds_fake_port_set_write_budget(size_t budget)
{
    s_port.write_budget = budget;
}

void ds_fake_port_feed(const uint8_t *data, size_t len)
{
    bytes_append(&s_port.rx, data, len);
}

void ds_fake_port_feed_frame(uint8_t type, const uint8_t *payload, size_t len)
{
    size_t cap = ds_link_encoded_max(len);
    uint8_t *buf = malloc(cap);
    TEST_ASSERT_NOT_NULL(buf);
    size_t n = ds_link_encode(type, payload, len, buf, cap);
    TEST_ASSERT_TRUE(n > 0u);
    ds_fake_port_feed(buf, n);
    free(buf);
}

size_t ds_fake_port_rx_left(void)
{
    return s_port.rx.len - s_port.rx_pos;
}

int ds_fake_port_read_calls(void)
{
    return s_port.read_calls;
}

const uint8_t *ds_fake_port_tx(size_t *len)
{
    *len = s_port.tx.len;
    return s_port.tx.data;
}

void ds_fake_port_tx_clear(void)
{
    s_port.tx.len = 0;
    s_port.frames_valid = false;
}

static void on_frame(void *user, uint8_t type, const uint8_t *payload, size_t len)
{
    (void)user;
    if (s_port.frame_count == s_port.frame_cap) {
        int cap = s_port.frame_cap ? s_port.frame_cap * 2 : 8;
        ds_fake_frame_t *frames = realloc(s_port.frames, (size_t)cap * sizeof(*frames));
        TEST_ASSERT_NOT_NULL(frames);
        s_port.frames = frames;
        s_port.frame_cap = cap;
    }
    ds_fake_frame_t *f = &s_port.frames[s_port.frame_count++];
    f->type = type;
    f->len = len;
    f->payload = malloc(len + 1u);
    TEST_ASSERT_NOT_NULL(f->payload);
    if (len > 0u) {
        memcpy(f->payload, payload, len);
    }
}

static void on_error(void *user, ds_link_err_t err)
{
    (void)user;
    (void)err;
    s_port.tx_errors++;
}

static void decode_tx(void)
{
    if (s_port.frames_valid) {
        return;
    }
    frames_clear();
    ds_link_decoder_t d;
    TEST_ASSERT_TRUE(ds_link_decoder_init(&d, DS_LINK_MAX_TEXT));
    const ds_link_sink_t sink = {on_frame, on_error, NULL};
    if (s_port.tx.len > 0u) {
        ds_link_decoder_feed(&d, s_port.tx.data, s_port.tx.len, &sink);
    }
    ds_link_decoder_free(&d);
    s_port.frames_valid = true;
}

int ds_fake_port_frame_count(void)
{
    decode_tx();
    return s_port.frame_count;
}

const ds_fake_frame_t *ds_fake_port_frame(int i)
{
    decode_tx();
    return (i >= 0 && i < s_port.frame_count) ? &s_port.frames[i] : NULL;
}

int ds_fake_port_tx_errors(void)
{
    decode_tx();
    return s_port.tx_errors;
}
