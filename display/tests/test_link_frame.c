/*
 * USB link frames (task E1): samples from the daemon repo (samples/usb/frames.json),
 * chunked stream decoder, decoder memory, ESP limit and fuzz with a fixed seed.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "cJSON.h"
#include "ds_hex.h"
#include "ds_samples.h"
#include "link/ds_link_frame.h"
#include "unity.h"

#define FUZZ_STREAMS 10000

static cJSON *s_doc;

void setUp(void) {}
void tearDown(void) {}

/* --- Writing decoder results --------------------------------------------- */

typedef struct {
    bool is_error;
    ds_link_err_t err;
    uint8_t type;
    uint8_t *payload;
    size_t len;
} event_t;

typedef struct {
    event_t *items;
    size_t n;
    size_t cap;
} events_t;

static void events_push(events_t *ev, event_t e)
{
    if (ev->n == ev->cap) {
        size_t cap = ev->cap ? ev->cap * 2u : 8u;
        event_t *items = realloc(ev->items, cap * sizeof(*items));
        TEST_ASSERT_NOT_NULL(items);
        ev->items = items;
        ev->cap = cap;
    }
    ev->items[ev->n++] = e;
}

static void on_frame(void *user, uint8_t type, const uint8_t *payload, size_t len)
{
    event_t e = {.is_error = false, .type = type, .len = len};
    e.payload = malloc(len + 1u);
    TEST_ASSERT_NOT_NULL(e.payload);
    if (len > 0u) {
        memcpy(e.payload, payload, len);
    }
    events_push(user, e);
}

static void on_error(void *user, ds_link_err_t err)
{
    event_t e = {.is_error = true, .err = err};
    events_push(user, e);
}

static ds_link_sink_t sink_for(events_t *ev)
{
    ds_link_sink_t s = {.frame = on_frame, .error = on_error, .user = ev};
    return s;
}

static void events_clear(events_t *ev)
{
    for (size_t i = 0; i < ev->n; i++) {
        free(ev->items[i].payload);
    }
    free(ev->items);
    memset(ev, 0, sizeof(*ev));
}

static bool events_equal(const events_t *a, const events_t *b)
{
    if (a->n != b->n) {
        return false;
    }
    for (size_t i = 0; i < a->n; i++) {
        const event_t *x = &a->items[i];
        const event_t *y = &b->items[i];
        if (x->is_error != y->is_error) {
            return false;
        }
        if (x->is_error) {
            if (x->err != y->err) {
                return false;
            }
        } else if (x->type != y->type || x->len != y->len ||
                   (x->len > 0u && memcmp(x->payload, y->payload, x->len) != 0)) {
            return false;
        }
    }
    return true;
}

/* Stream into a new decoder in chunks of chunk B (0: all at once). */
static void decode_stream(size_t max_payload, const uint8_t *s, size_t n, size_t chunk,
                          events_t *ev)
{
    ds_link_decoder_t d;
    TEST_ASSERT_TRUE(ds_link_decoder_init(&d, max_payload));
    ds_link_sink_t sink = sink_for(ev);
    if (chunk == 0u) {
        ds_link_decoder_feed(&d, s, n, &sink);
    } else {
        for (size_t pos = 0; pos < n; pos += chunk) {
            size_t k = n - pos < chunk ? n - pos : chunk;
            ds_link_decoder_feed(&d, s + pos, k, &sink);
        }
    }
    TEST_ASSERT_TRUE(d.len <= d.max_segment);
    ds_link_decoder_free(&d);
}

/* --- Samples ----------------------------------------------------------------- */

static cJSON *section(const char *name)
{
    TEST_ASSERT_NOT_NULL_MESSAGE(s_doc, "missing samples/usb/frames.json (DS_PROTOCOL_DIR)");
    cJSON *arr = cJSON_GetObjectItemCaseSensitive(s_doc, name);
    TEST_ASSERT_TRUE(cJSON_IsArray(arr));
    TEST_ASSERT_TRUE(cJSON_GetArraySize(arr) > 0);
    return arr;
}

static const char *str_field(const cJSON *obj, const char *name)
{
    const cJSON *x = cJSON_GetObjectItemCaseSensitive(obj, name);
    TEST_ASSERT_TRUE_MESSAGE(cJSON_IsString(x), name);
    return x->valuestring;
}

static double num_field(const cJSON *obj, const char *name)
{
    const cJSON *x = cJSON_GetObjectItemCaseSensitive(obj, name);
    TEST_ASSERT_TRUE_MESSAGE(cJSON_IsNumber(x), name);
    return x->valuedouble;
}

static uint8_t *hex_field(const cJSON *obj, const char *name, size_t *len)
{
    uint8_t *out = NULL;
    TEST_ASSERT_TRUE_MESSAGE(ds_hex_decode(str_field(obj, name), &out, len), name);
    return out;
}

static ds_link_err_t err_from_name(const char *name)
{
    if (strcmp(name, "too_long") == 0) {
        return DS_LINK_ERR_TOO_LONG;
    }
    if (strcmp(name, "cobs") == 0) {
        return DS_LINK_ERR_COBS;
    }
    if (strcmp(name, "short") == 0) {
        return DS_LINK_ERR_SHORT;
    }
    TEST_ASSERT_EQUAL_STRING("crc", name);
    return DS_LINK_ERR_CRC;
}

static int s_n_encode, s_n_decode, s_n_payloads, s_n_invalid, s_n_invalid_skipped;

static void test_crc32_check_value(void)
{
    const uint8_t check[] = "123456789";
    TEST_ASSERT_EQUAL_HEX32(0xCBF43926u, ds_link_crc32(check, 9));
    TEST_ASSERT_EQUAL_HEX32(0u, ds_link_crc32(NULL, 0));
}

static void test_encode_samples(void)
{
    const cJSON *c;
    cJSON_ArrayForEach(c, section("encode"))
    {
        const char *name = str_field(c, "name");
        size_t plen, flen;
        uint8_t *payload = hex_field(c, "payload_hex", &plen);
        uint8_t *frame = hex_field(c, "frame_hex", &flen);
        uint8_t type = (uint8_t)num_field(c, "type");

        size_t max = ds_link_encoded_max(plen);
        TEST_ASSERT_TRUE_MESSAGE(max >= flen, name);
        uint8_t *out = malloc(max);
        TEST_ASSERT_NOT_NULL(out);
        TEST_ASSERT_EQUAL_size_t_MESSAGE(flen, ds_link_encode(type, payload, plen, out, max), name);
        TEST_ASSERT_EQUAL_HEX8_ARRAY_MESSAGE(frame, out, flen, name);
        /* Exactly this much space suffices, one byte less does not. */
        TEST_ASSERT_EQUAL_size_t_MESSAGE(flen, ds_link_encode(type, payload, plen, out, flen), name);
        TEST_ASSERT_EQUAL_size_t_MESSAGE(0u, ds_link_encode(type, payload, plen, out, flen - 1u),
                                         name);

        /* The same frame through the decoder gives type and data. */
        events_t ev = {0};
        decode_stream(plen, frame, flen, 0, &ev);
        TEST_ASSERT_EQUAL_size_t_MESSAGE(1u, ev.n, name);
        TEST_ASSERT_FALSE_MESSAGE(ev.items[0].is_error, name);
        TEST_ASSERT_EQUAL_UINT8_MESSAGE(type, ev.items[0].type, name);
        TEST_ASSERT_EQUAL_size_t_MESSAGE(plen, ev.items[0].len, name);
        if (plen > 0u) {
            TEST_ASSERT_EQUAL_HEX8_ARRAY_MESSAGE(payload, ev.items[0].payload, plen, name);
        }
        events_clear(&ev);
        free(out);
        free(payload);
        free(frame);
        s_n_encode++;
    }
}

static void test_decode_samples(void)
{
    const cJSON *c;
    cJSON_ArrayForEach(c, section("decode"))
    {
        const char *name = str_field(c, "name");
        size_t slen;
        uint8_t *stream = hex_field(c, "stream_hex", &slen);
        size_t max_payload = (size_t)num_field(c, "max_payload");

        events_t want = {0};
        const cJSON *e;
        const cJSON *expect = cJSON_GetObjectItemCaseSensitive(c, "expect");
        TEST_ASSERT_TRUE_MESSAGE(cJSON_IsArray(expect), name);
        cJSON_ArrayForEach(e, expect)
        {
            const cJSON *err = cJSON_GetObjectItemCaseSensitive(e, "error");
            if (err != NULL) {
                TEST_ASSERT_TRUE_MESSAGE(cJSON_IsString(err), name);
                event_t x = {.is_error = true, .err = err_from_name(err->valuestring)};
                events_push(&want, x);
            } else {
                event_t x = {.is_error = false, .type = (uint8_t)num_field(e, "type")};
                x.payload = hex_field(e, "payload_hex", &x.len);
                events_push(&want, x);
            }
        }

        /* All at once, one byte at a time and three bytes at a time: the same result. */
        static const size_t chunks[] = {0u, 1u, 3u};
        for (size_t i = 0; i < sizeof(chunks) / sizeof(chunks[0]); i++) {
            events_t got = {0};
            decode_stream(max_payload, stream, slen, chunks[i], &got);
            char msg[160];
            snprintf(msg, sizeof(msg), "%s, chunks of %zu B", name, chunks[i]);
            TEST_ASSERT_TRUE_MESSAGE(events_equal(&want, &got), msg);
            events_clear(&got);
        }
        events_clear(&want);
        free(stream);
        s_n_decode++;
    }
}

static uint32_t u32_field(const cJSON *obj, const char *name)
{
    return (uint32_t)num_field(obj, name);
}

static void test_payload_samples(void)
{
    const cJSON *c;
    cJSON_ArrayForEach(c, section("payloads"))
    {
        const char *name = str_field(c, "name");
        const char *type = str_field(c, "type");
        const cJSON *f = cJSON_GetObjectItemCaseSensitive(c, "fields");
        TEST_ASSERT_TRUE_MESSAGE(cJSON_IsObject(f), name);
        size_t n;
        uint8_t *p = hex_field(c, "payload_hex", &n);

        if (strcmp(type, "hello_device") == 0) {
            /* hello_device on the C side is only encoded. */
            TEST_ASSERT_EQUAL_UINT32_MESSAGE(DS_LINK_VERSION, u32_field(f, "link_version"), name);
            uint8_t out[64];
            size_t k = ds_link_put_hello_device(out, sizeof(out), u32_field(f, "attempt"),
                                                str_field(f, "firmware"));
            TEST_ASSERT_EQUAL_size_t_MESSAGE(n, k, name);
            TEST_ASSERT_EQUAL_HEX8_ARRAY_MESSAGE(p, out, n, name);
            TEST_ASSERT_EQUAL_size_t_MESSAGE(n, ds_link_put_hello_device(out, n, u32_field(f, "attempt"),
                                                                          str_field(f, "firmware")),
                                             name);
            TEST_ASSERT_EQUAL_size_t_MESSAGE(0u, ds_link_put_hello_device(out, n - 1u,
                                                                           u32_field(f, "attempt"),
                                                                           str_field(f, "firmware")),
                                             name);
        } else if (strcmp(type, "hello_reply") == 0) {
            uint8_t status = 0xEE;
            uint32_t attempt = 0;
            TEST_ASSERT_TRUE_MESSAGE(ds_link_get_hello_reply(p, n, &status, &attempt), name);
            TEST_ASSERT_EQUAL_UINT8_MESSAGE(u32_field(f, "status"), status, name);
            TEST_ASSERT_EQUAL_UINT32_MESSAGE(u32_field(f, "attempt"), attempt, name);
        } else if (strcmp(type, "art_request") == 0 || strcmp(type, "ping") == 0 ||
                   strcmp(type, "pong") == 0) {
            uint32_t v = 0;
            TEST_ASSERT_TRUE_MESSAGE(ds_link_get_u32(p, n, &v), name);
            TEST_ASSERT_EQUAL_UINT32_MESSAGE(u32_field(f, "seq"), v, name);
            uint8_t out[4];
            ds_link_put_u32(out, v);
            TEST_ASSERT_EQUAL_size_t_MESSAGE(4u, n, name);
            TEST_ASSERT_EQUAL_HEX8_ARRAY_MESSAGE(p, out, 4, name);
        } else if (strcmp(type, "end") == 0) {
            uint16_t code = 0;
            TEST_ASSERT_TRUE_MESSAGE(ds_link_get_end(p, n, &code), name);
            TEST_ASSERT_EQUAL_UINT16_MESSAGE(u32_field(f, "code"), code, name);
        } else if (strcmp(type, "art_reply") == 0) {
            ds_link_art_reply_t r;
            memset(&r, 0xAB, sizeof(r));
            TEST_ASSERT_TRUE_MESSAGE(ds_link_get_art_reply(p, n, &r), name);
            TEST_ASSERT_EQUAL_UINT32_MESSAGE(u32_field(f, "seq"), r.seq, name);
            TEST_ASSERT_EQUAL_UINT16_MESSAGE(u32_field(f, "status"), r.status, name);
            TEST_ASSERT_EQUAL_STRING_MESSAGE(str_field(f, "content_type"), r.type, name);
            size_t dlen;
            uint8_t *data = hex_field(f, "data_hex", &dlen);
            TEST_ASSERT_EQUAL_size_t_MESSAGE(dlen, r.len, name);
            if (dlen > 0u) {
                TEST_ASSERT_EQUAL_HEX8_ARRAY_MESSAGE(data, r.data, dlen, name);
            }
            free(data);
        } else {
            TEST_FAIL_MESSAGE(name);
        }
        free(p);
        s_n_payloads++;
    }
}

static void test_invalid_payload_samples(void)
{
    const cJSON *c;
    cJSON_ArrayForEach(c, section("invalid_payloads"))
    {
        const char *name = str_field(c, "name");
        const char *type = str_field(c, "type");
        TEST_ASSERT_TRUE_MESSAGE(cJSON_IsNull(cJSON_GetObjectItemCaseSensitive(c, "expect")), name);
        size_t n;
        uint8_t *p = hex_field(c, "payload_hex", &n);

        if (strcmp(type, "hello_device") == 0) {
            /* C only encodes hello_device (the daemon decodes), so the bad layouts from samples have no
             * counterpart here. Firmware version requirements are checked by
             * test_put_hello_device_rejects_bad_firmware. */
            s_n_invalid_skipped++;
            free(p);
            continue;
        }
        bool ok;
        if (strcmp(type, "hello_reply") == 0) {
            uint8_t status;
            uint32_t attempt;
            ok = ds_link_get_hello_reply(p, n, &status, &attempt);
        } else if (strcmp(type, "art_request") == 0 || strcmp(type, "ping") == 0 ||
                   strcmp(type, "pong") == 0) {
            uint32_t v;
            ok = ds_link_get_u32(p, n, &v);
        } else if (strcmp(type, "end") == 0) {
            uint16_t code;
            ok = ds_link_get_end(p, n, &code);
        } else if (strcmp(type, "art_reply") == 0) {
            ds_link_art_reply_t r;
            ok = ds_link_get_art_reply(p, n, &r);
        } else {
            TEST_FAIL_MESSAGE(name);
            ok = true;
        }
        TEST_ASSERT_FALSE_MESSAGE(ok, name);
        free(p);
        s_n_invalid++;
    }
}

/* --- Layout of data outside samples --------------------------------------- */

static void test_put_hello_device_rejects_bad_firmware(void)
{
    uint8_t out[64];
    char fw33[34];
    memset(fw33, '1', 33);
    fw33[33] = '\0';
    char fw32[33];
    memset(fw32, '1', 32);
    fw32[32] = '\0';
    TEST_ASSERT_EQUAL_size_t(0u, ds_link_put_hello_device(out, sizeof(out), 1, ""));
    TEST_ASSERT_EQUAL_size_t(0u, ds_link_put_hello_device(out, sizeof(out), 1, NULL));
    TEST_ASSERT_EQUAL_size_t(0u, ds_link_put_hello_device(out, sizeof(out), 1, fw33));
    TEST_ASSERT_EQUAL_size_t(0u, ds_link_put_hello_device(out, sizeof(out), 1, "0.1\n"));
    TEST_ASSERT_EQUAL_size_t(0u, ds_link_put_hello_device(out, sizeof(out), 1, "0.1\xc5\x82"));
    TEST_ASSERT_EQUAL_size_t(0u, ds_link_put_hello_device(out, sizeof(out), 1, "0.1\x7f"));
    TEST_ASSERT_EQUAL_size_t(9u + 32u, ds_link_put_hello_device(out, sizeof(out), 1, fw32));
    TEST_ASSERT_EQUAL_size_t(10u, ds_link_put_hello_device(out, sizeof(out), 0xA1B2C3D4u, " "));
    static const uint8_t want[] = {'D', 'S', 'K', 'S', 1, 0xD4, 0xC3, 0xB2, 0xA1, ' '};
    TEST_ASSERT_EQUAL_HEX8_ARRAY(want, out, sizeof(want));
}

static void test_art_reply_type_limit(void)
{
    uint8_t p[7 + 16 + 3] = {7, 0, 0, 0, 200, 0};
    ds_link_art_reply_t r;
    /* 15 characters pass, 16 is a bad layout. */
    p[6] = 15;
    memset(p + 7, 'a', 15);
    TEST_ASSERT_TRUE(ds_link_get_art_reply(p, 7 + 15, &r));
    TEST_ASSERT_EQUAL_STRING("aaaaaaaaaaaaaaa", r.type);
    TEST_ASSERT_EQUAL_size_t(0u, r.len);
    p[6] = 16;
    memset(p + 7, 'a', 16);
    TEST_ASSERT_FALSE(ds_link_get_art_reply(p, 7 + 16, &r));
    TEST_ASSERT_FALSE(ds_link_get_art_reply(p, 7 + 16 + 3, &r));
    /* A status other than 200 without type and data passes. */
    static const uint8_t s502[] = {1, 0, 0, 0, 0xF6, 0x01, 0};
    TEST_ASSERT_TRUE(ds_link_get_art_reply(s502, sizeof(s502), &r));
    TEST_ASSERT_EQUAL_UINT16(502, r.status);
    TEST_ASSERT_EQUAL_STRING("", r.type);
}

static void test_art_reply_data_limit(void)
{
    size_t n = 7u + 9u + DS_LINK_MAX_ART + 1u;
    uint8_t *p = calloc(n, 1);
    TEST_ASSERT_NOT_NULL(p);
    p[4] = 200;
    p[6] = 9;
    memcpy(p + 7, "image/png", 9);
    ds_link_art_reply_t r;
    TEST_ASSERT_TRUE(ds_link_get_art_reply(p, n - 1u, &r));
    TEST_ASSERT_EQUAL_STRING("image/png", r.type);
    TEST_ASSERT_EQUAL_size_t(DS_LINK_MAX_ART, r.len);
    TEST_ASSERT_EQUAL_PTR(p + 16, r.data);
    TEST_ASSERT_FALSE(ds_link_get_art_reply(p, n, &r));
    free(p);
}

static void test_getters_reject_null(void)
{
    static const uint8_t four[4] = {1, 2, 3, 4};
    uint32_t v = 0;
    TEST_ASSERT_TRUE(ds_link_get_u32(four, 4, &v));
    TEST_ASSERT_EQUAL_HEX32(0x04030201u, v);
    TEST_ASSERT_FALSE(ds_link_get_u32(NULL, 4, &v));
    TEST_ASSERT_FALSE(ds_link_get_u32(four, 4, NULL));
    TEST_ASSERT_FALSE(ds_link_get_end(NULL, 2, NULL));
    TEST_ASSERT_FALSE(ds_link_get_hello_reply(NULL, 5, NULL, NULL));
    TEST_ASSERT_FALSE(ds_link_get_art_reply(NULL, 7, NULL));
}

/* --- Decoder: memory and limits ----------------------------------------- */

/* A text frame with len B of data (zero pattern) in a new buffer. */
static uint8_t *make_frame(size_t len, uint8_t seed, size_t *out_len)
{
    uint8_t *payload = malloc(len + 1u);
    TEST_ASSERT_NOT_NULL(payload);
    for (size_t i = 0; i < len; i++) {
        payload[i] = (uint8_t)(i * 7u + seed);
    }
    size_t max = ds_link_encoded_max(len);
    uint8_t *frame = malloc(max);
    TEST_ASSERT_NOT_NULL(frame);
    *out_len = ds_link_encode(DS_LINK_TEXT, payload, len, frame, max);
    TEST_ASSERT_TRUE(*out_len > 0u);
    free(payload);
    return frame;
}

static void test_too_long_bytes_not_stored(void)
{
    ds_link_decoder_t d;
    TEST_ASSERT_TRUE(ds_link_decoder_init(&d, 8));
    TEST_ASSERT_EQUAL_size_t(15u, d.max_segment);
    size_t cap0 = d.cap;
    events_t ev = {0};
    ds_link_sink_t sink = sink_for(&ev);
    uint8_t junk[4096];
    memset(junk, 0x07, sizeof(junk));
    for (int i = 0; i < 256; i++) { /* 1 MiB without 0x00 */
        ds_link_decoder_feed(&d, junk, sizeof(junk), &sink);
        TEST_ASSERT_EQUAL_size_t(0u, d.len);
        TEST_ASSERT_EQUAL_size_t(cap0, d.cap);
    }
    TEST_ASSERT_EQUAL_size_t(1u, ev.n);
    TEST_ASSERT_TRUE(ev.items[0].is_error);
    TEST_ASSERT_EQUAL_INT(DS_LINK_ERR_TOO_LONG, ev.items[0].err);
    /* After 0x00 the decoder accepts frames again. */
    size_t flen;
    uint8_t *frame = make_frame(8, 1, &flen);
    uint8_t zero = 0;
    ds_link_decoder_feed(&d, &zero, 1, &sink);
    ds_link_decoder_feed(&d, frame, flen, &sink);
    TEST_ASSERT_EQUAL_size_t(2u, ev.n);
    TEST_ASSERT_FALSE(ev.items[1].is_error);
    TEST_ASSERT_EQUAL_size_t(8u, ev.items[1].len);
    free(frame);
    events_clear(&ev);
    ds_link_decoder_free(&d);
}

static void test_too_long_at_device_limit_bounded(void)
{
    ds_link_decoder_t d;
    TEST_ASSERT_TRUE(ds_link_decoder_init(&d, DS_LINK_DEVICE_MAX_PAYLOAD));
    events_t ev = {0};
    ds_link_sink_t sink = sink_for(&ev);
    size_t n = 3u * 1024u * 1024u;
    uint8_t *junk = malloc(n);
    TEST_ASSERT_NOT_NULL(junk);
    memset(junk, 0x55, n);
    ds_link_decoder_feed(&d, junk, n, &sink);
    TEST_ASSERT_EQUAL_size_t(1u, ev.n);
    TEST_ASSERT_EQUAL_INT(DS_LINK_ERR_TOO_LONG, ev.items[0].err);
    TEST_ASSERT_EQUAL_size_t(0u, d.len);
    TEST_ASSERT_TRUE(d.cap <= 64u * 1024u);
    free(junk);
    events_clear(&ev);
    ds_link_decoder_free(&d);
}

static void test_big_frame_frees_buffer(void)
{
    ds_link_decoder_t d;
    TEST_ASSERT_TRUE(ds_link_decoder_init(&d, DS_LINK_DEVICE_MAX_PAYLOAD));
    events_t ev = {0};
    ds_link_sink_t sink = sink_for(&ev);
    size_t flen;
    uint8_t *frame = make_frame(64u * 1024u, 3, &flen);
    ds_link_decoder_feed(&d, frame, flen, &sink);
    TEST_ASSERT_EQUAL_size_t(1u, ev.n);
    TEST_ASSERT_FALSE(ev.items[0].is_error);
    TEST_ASSERT_EQUAL_size_t(64u * 1024u, ev.items[0].len);
    TEST_ASSERT_NULL(d.buf);
    TEST_ASSERT_EQUAL_size_t(0u, d.cap);
    free(frame);
    /* Small frames do not free the buffer, and after freeing the decoder keeps working. */
    frame = make_frame(100, 4, &flen);
    ds_link_decoder_feed(&d, frame, flen, &sink);
    TEST_ASSERT_EQUAL_size_t(2u, ev.n);
    TEST_ASSERT_EQUAL_size_t(100u, ev.items[1].len);
    TEST_ASSERT_NOT_NULL(d.buf);
    TEST_ASSERT_TRUE(d.cap <= 64u * 1024u);
    free(frame);
    events_clear(&ev);
    ds_link_decoder_free(&d);
    TEST_ASSERT_NULL(d.buf);
    ds_link_decoder_free(&d);
}

static void test_device_limit(void)
{
    for (size_t extra = 0; extra < 2u; extra++) {
        size_t len = DS_LINK_DEVICE_MAX_PAYLOAD + extra;
        size_t flen;
        uint8_t *frame = make_frame(len, 9, &flen);
        events_t ev = {0};
        decode_stream(DS_LINK_DEVICE_MAX_PAYLOAD, frame, flen, 0, &ev);
        TEST_ASSERT_EQUAL_size_t(1u, ev.n);
        if (extra == 0u) {
            TEST_ASSERT_FALSE(ev.items[0].is_error);
            TEST_ASSERT_EQUAL_size_t(len, ev.items[0].len);
        } else {
            TEST_ASSERT_TRUE(ev.items[0].is_error);
            TEST_ASSERT_EQUAL_INT(DS_LINK_ERR_TOO_LONG, ev.items[0].err);
        }
        events_clear(&ev);
        free(frame);
    }
}

static void test_reset_drops_partial_segment(void)
{
    ds_link_decoder_t d;
    TEST_ASSERT_TRUE(ds_link_decoder_init(&d, 8));
    events_t ev = {0};
    ds_link_sink_t sink = sink_for(&ev);
    size_t flen;
    uint8_t *frame = make_frame(8, 2, &flen);
    /* Start of a frame, reset, a whole frame: only the latter. */
    ds_link_decoder_feed(&d, frame, 5, &sink);
    ds_link_decoder_reset(&d);
    ds_link_decoder_feed(&d, frame, flen, &sink);
    /* Too long a segment, reset: discarding ends without 0x00. */
    uint8_t junk[20];
    memset(junk, 1, sizeof(junk));
    ds_link_decoder_feed(&d, junk, sizeof(junk), &sink);
    ds_link_decoder_reset(&d);
    ds_link_decoder_feed(&d, frame, flen, &sink);
    TEST_ASSERT_EQUAL_size_t(3u, ev.n);
    TEST_ASSERT_FALSE(ev.items[0].is_error);
    TEST_ASSERT_EQUAL_INT(DS_LINK_ERR_TOO_LONG, ev.items[1].err);
    TEST_ASSERT_FALSE(ev.items[2].is_error);
    free(frame);
    events_clear(&ev);
    ds_link_decoder_free(&d);
}

static void test_null_sink_callbacks(void)
{
    ds_link_decoder_t d;
    TEST_ASSERT_TRUE(ds_link_decoder_init(&d, 8));
    ds_link_sink_t sink = {0};
    size_t flen;
    uint8_t *frame = make_frame(8, 2, &flen);
    ds_link_decoder_feed(&d, frame, flen, &sink);
    static const uint8_t bad[] = {0x05, 0x11, 0x00};
    ds_link_decoder_feed(&d, bad, sizeof(bad), &sink);
    ds_link_decoder_feed(&d, frame, flen, NULL);
    ds_link_decoder_feed(&d, NULL, 0, &sink);
    free(frame);
    ds_link_decoder_free(&d);
}

/* --- Fuzz -------------------------------------------------------------------- */

static uint32_t s_seed = 20261006u;

static uint32_t rnd(void)
{
    s_seed = s_seed * 1103515245u + 12345u;
    return s_seed >> 8;
}

typedef struct {
    uint8_t *p;
    size_t n;
    size_t cap;
} bytes_t;

static void bytes_add(bytes_t *b, const uint8_t *p, size_t n)
{
    if (b->n + n > b->cap) {
        size_t cap = b->cap ? b->cap : 256u;
        while (cap < b->n + n) {
            cap *= 2u;
        }
        uint8_t *q = realloc(b->p, cap);
        TEST_ASSERT_NOT_NULL(q);
        b->p = q;
        b->cap = cap;
    }
    if (n > 0u) {
        memcpy(b->p + b->n, p, n);
    }
    b->n += n;
}

/* Random frame: data with or without zeros, lengths near COBS block boundaries. */
static size_t random_frame(uint8_t *out, size_t cap, uint8_t *type, uint8_t *payload,
                           size_t *plen)
{
    static const size_t lens[] = {0, 1, 3, 4, 8, 9, 248, 249, 250, 253, 254, 255, 300, 507, 508, 600};
    size_t len = rnd() % 3u == 0u ? lens[rnd() % (sizeof(lens) / sizeof(lens[0]))] : rnd() % 64u;
    uint32_t zeros = rnd() % 4u; /* 0: no zeros, 3: many zeros */
    for (size_t i = 0; i < len; i++) {
        uint8_t b = (uint8_t)rnd();
        if (zeros == 0u) {
            b = b ? b : 1u;
        } else if (rnd() % (zeros == 3u ? 2u : 16u) == 0u) {
            b = 0;
        }
        payload[i] = b;
    }
    *plen = len;
    *type = (uint8_t)rnd();
    size_t n = ds_link_encode(*type, payload, len, out, cap);
    TEST_ASSERT_TRUE(n > 0u);
    TEST_ASSERT_TRUE(n <= ds_link_encoded_max(len));
    return n;
}

static void feed_random_chunks(ds_link_decoder_t *d, const uint8_t *s, size_t n,
                               const ds_link_sink_t *sink)
{
    size_t pos = 0;
    while (pos < n) {
        size_t k = 1u + rnd() % 40u;
        if (k > n - pos) {
            k = n - pos;
        }
        ds_link_decoder_feed(d, s + pos, k, sink);
        TEST_ASSERT_TRUE(d->len <= d->max_segment);
        pos += k;
    }
}

static void test_fuzz_streams(void)
{
    static const size_t limits[] = {8, 64, 300, 1024, DS_LINK_MAX_TEXT};
    uint8_t frame[1200];
    uint8_t payload[700];
    for (int round = 0; round < FUZZ_STREAMS; round++) {
        size_t max_payload = limits[rnd() % (sizeof(limits) / sizeof(limits[0]))];
        bytes_t s = {0};
        int pieces = 1 + (int)(rnd() % 8u);
        for (int i = 0; i < pieces; i++) {
            uint8_t type;
            size_t plen;
            size_t fl = random_frame(frame, sizeof(frame), &type, payload, &plen);
            switch (rnd() % 6u) {
            case 0: /* whole frame */
                bytes_add(&s, frame, fl);
                break;
            case 1: /* truncated frame */
                bytes_add(&s, frame, rnd() % fl);
                break;
            case 2: /* frame with a replaced byte */
                frame[rnd() % fl] = (uint8_t)rnd();
                bytes_add(&s, frame, fl);
                break;
            case 3: { /* random bytes with zeros */
                size_t k = rnd() % 64u;
                for (size_t j = 0; j < k; j++) {
                    uint8_t b = (uint8_t)(rnd() % 3u == 0u ? 0u : rnd());
                    bytes_add(&s, &b, 1);
                }
                break;
            }
            case 4: { /* long segment without zeros */
                size_t k = rnd() % 1500u;
                for (size_t j = 0; j < k; j++) {
                    uint8_t b = (uint8_t)(1u + rnd() % 255u);
                    bytes_add(&s, &b, 1);
                }
                break;
            }
            default: { /* zeros */
                uint8_t z[3] = {0};
                bytes_add(&s, z, 1u + rnd() % 3u);
                break;
            }
            }
        }

        /* The whole and random chunks give the same; every tenth stream also byte by byte. */
        events_t whole = {0};
        decode_stream(max_payload, s.p, s.n, 0, &whole);

        ds_link_decoder_t d;
        TEST_ASSERT_TRUE(ds_link_decoder_init(&d, max_payload));
        events_t parts = {0};
        ds_link_sink_t sink = sink_for(&parts);
        feed_random_chunks(&d, s.p, s.n, &sink);
        char msg[64];
        snprintf(msg, sizeof(msg), "stream %d", round);
        TEST_ASSERT_TRUE_MESSAGE(events_equal(&whole, &parts), msg);
        if (round % 10 == 0) {
            events_t bytes = {0};
            decode_stream(max_payload, s.p, s.n, 1, &bytes);
            TEST_ASSERT_TRUE_MESSAGE(events_equal(&whole, &bytes), msg);
            events_clear(&bytes);
        }
        for (size_t i = 0; i < parts.n; i++) {
            if (!parts.items[i].is_error) {
                TEST_ASSERT_TRUE_MESSAGE(parts.items[i].len <= max_payload, msg);
            }
        }

        /* 0x00 and a valid frame within the limit: that frame at the end. */
        uint8_t type;
        size_t plen;
        size_t fl;
        do {
            fl = random_frame(frame, sizeof(frame), &type, payload, &plen);
        } while (plen > max_payload);
        uint8_t zero = 0;
        size_t before = parts.n;
        ds_link_decoder_feed(&d, &zero, 1, &sink);
        feed_random_chunks(&d, frame, fl, &sink);
        TEST_ASSERT_TRUE_MESSAGE(parts.n > before, msg);
        const event_t *last = &parts.items[parts.n - 1u];
        TEST_ASSERT_FALSE_MESSAGE(last->is_error, msg);
        TEST_ASSERT_EQUAL_UINT8_MESSAGE(type, last->type, msg);
        TEST_ASSERT_EQUAL_size_t_MESSAGE(plen, last->len, msg);
        if (plen > 0u) {
            TEST_ASSERT_EQUAL_HEX8_ARRAY_MESSAGE(payload, last->payload, plen, msg);
        }
        TEST_ASSERT_EQUAL_size_t_MESSAGE(0u, d.len, msg);

        ds_link_decoder_free(&d);
        events_clear(&whole);
        events_clear(&parts);
        free(s.p);
    }
}

int main(void)
{
    char *text = ds_samples_load("usb/frames.json");
    s_doc = text ? cJSON_Parse(text) : NULL;
    free(text);

    UNITY_BEGIN();
    RUN_TEST(test_crc32_check_value);
    RUN_TEST(test_encode_samples);
    RUN_TEST(test_decode_samples);
    RUN_TEST(test_payload_samples);
    RUN_TEST(test_invalid_payload_samples);
    RUN_TEST(test_put_hello_device_rejects_bad_firmware);
    RUN_TEST(test_art_reply_type_limit);
    RUN_TEST(test_art_reply_data_limit);
    RUN_TEST(test_getters_reject_null);
    RUN_TEST(test_too_long_bytes_not_stored);
    RUN_TEST(test_too_long_at_device_limit_bounded);
    RUN_TEST(test_big_frame_frees_buffer);
    RUN_TEST(test_device_limit);
    RUN_TEST(test_reset_drops_partial_segment);
    RUN_TEST(test_null_sink_callbacks);
    RUN_TEST(test_fuzz_streams);
    int rc = UNITY_END();

    printf("Samples: encode %d, decode %d, payloads %d, invalid_payloads %d (skipped "
           "hello_device: %d), fuzz %d streams\n",
           s_n_encode, s_n_decode, s_n_payloads, s_n_invalid, s_n_invalid_skipped, FUZZ_STREAMS);
    cJSON_Delete(s_doc);
    return rc;
}
