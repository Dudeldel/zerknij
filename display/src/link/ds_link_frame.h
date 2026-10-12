/*
 * USB link frames with the daemon (ESP display plan, "USB link contract (version 1)").
 *
 * Frame before encoding: type (1 B) | data (N B) | CRC-32 (4 B, LE), CRC-32/ISO-HDLC
 * (like zlib.crc32) over the bytes type | data. The whole thing in COBS (blocks up to 254 B) in the shortest
 * encoding: after a full FF block at the very end there is no 01 block. The frame is followed by a 0x00 byte.
 * Integers in the data are little-endian.
 *
 * Module without LVGL and without a platform: compiles on the host, in Emscripten and on ESP
 * (32 bit), so lengths are size_t and protocol fields have a fixed width.
 */
#ifndef DS_LINK_FRAME_H
#define DS_LINK_FRAME_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define DS_LINK_MAGIC "DSKS"
#define DS_LINK_VERSION 1u

/* Longest protocol text and longest cover art in a frame. */
#define DS_LINK_MAX_TEXT (256u * 1024u)
#define DS_LINK_MAX_ART (2u * 1024u * 1024u)
/* ESP decoder data limit (frames from the daemon). */
#define DS_LINK_DEVICE_MAX_PAYLOAD (DS_LINK_MAX_ART + 1024u)

/* Firmware version in hello_device: ASCII 0x20–0x7E, 1–32 B. */
#define DS_LINK_FIRMWARE_MAX 32u

typedef enum {
    DS_LINK_HELLO_DEVICE = 0x01,
    DS_LINK_HELLO_REPLY = 0x02,
    DS_LINK_TEXT = 0x10,
    DS_LINK_ART_REQUEST = 0x20,
    DS_LINK_ART_REPLY = 0x21,
    DS_LINK_PING = 0x30,
    DS_LINK_PONG = 0x31,
    DS_LINK_END = 0x40
} ds_link_type_t;

/* Status in hello_reply. */
#define DS_LINK_HELLO_OK 0u
#define DS_LINK_HELLO_BUSY 1u
#define DS_LINK_HELLO_VERSION 2u

typedef enum {
    DS_LINK_ERR_TOO_LONG,
    DS_LINK_ERR_COBS,
    DS_LINK_ERR_SHORT,
    DS_LINK_ERR_CRC
} ds_link_err_t;

/* --- Encoding ------------------------------------------------------------- */

/* CRC-32/ISO-HDLC (zlib.crc32) over n bytes. */
uint32_t ds_link_crc32(const uint8_t *p, size_t n);

/* Upper bound on the length of an encoded frame with payload_len B of data (with the trailing 0x00).
 * SIZE_MAX if the length cannot be represented in size_t. */
size_t ds_link_encoded_max(size_t payload_len);

/* Frame of type type with data payload (len B; for len 0 payload may be NULL) into out.
 * Result: number of bytes including the trailing 0x00, 0 if cap is too small. */
size_t ds_link_encode(uint8_t type, const uint8_t *payload, size_t len, uint8_t *out, size_t cap);

/* --- Stream decoder --------------------------------------------------- */

/*
 * Consumer of decoder results. frame receives the type (also an unknown one, the link judges it)
 * and data valid only until the call returns. Callbacks must not call
 * ds_link_decoder_* functions of the same decoder. Null function pointers are skipped.
 */
typedef struct {
    void (*frame)(void *user, uint8_t type, const uint8_t *payload, size_t len);
    void (*error)(void *user, ds_link_err_t err);
    void *user;
} ds_link_sink_t;

/*
 * Decoder of segments between 0x00 bytes. The fields are private (in the header only so
 * that the decoder can live in the caller's struct and tests can check memory).
 * The segment buffer on the heap grows up to max_segment; after a segment larger than 64 KiB
 * it is released. Bytes of an over-long segment are not stored.
 */
typedef struct {
    uint8_t *buf;       /* segment in progress or NULL */
    size_t len;         /* segment bytes in buf */
    size_t cap;         /* size of buf */
    size_t max_payload; /* data limit M */
    size_t max_segment; /* M + 5 + ceil((M + 5) / 254) + 1 */
    bool discarding;    /* discarding the rest of an over-long segment up to 0x00 */
} ds_link_decoder_t;

/* Decoder with data limit max_payload (M). false on out of memory or a limit
 * whose segment length does not fit in size_t (the decoder is then zeroed). */
bool ds_link_decoder_init(ds_link_decoder_t *d, size_t max_payload);
/* Frees the buffer and zeroes the decoder. Can be called repeatedly. */
void ds_link_decoder_free(ds_link_decoder_t *d);
/* Drops an unfinished segment (e.g. on a new connection), limit unchanged. */
void ds_link_decoder_reset(ds_link_decoder_t *d);

/*
 * Next piece of the stream. Segment checks in contract order: empty skipped,
 * too long too_long (immediately upon exceeding, without waiting for 0x00), cobs, short,
 * crc, too much data too_long. The result does not depend on how the stream is split into pieces.
 * Running out of memory to grow the buffer also gives too_long (segment discarded up to 0x00).
 */
void ds_link_decoder_feed(ds_link_decoder_t *d, const uint8_t *data, size_t len,
                          const ds_link_sink_t *sink);

/* --- Data layout ----------------------------------------------------------- */

/* hello_device data: "DSKS", DS_LINK_VERSION, attempt (u32), firmware.
 * 0 if cap is too small or firmware is outside ASCII 0x20–0x7E or a length of 1–32 B. */
size_t ds_link_put_hello_device(uint8_t *out, size_t cap, uint32_t attempt, const char *firmware);

/* u32 little-endian (art_request, pong). */
void ds_link_put_u32(uint8_t out[4], uint32_t v);

/* hello_reply: exactly 5 B (status u8, attempt number u32). */
bool ds_link_get_hello_reply(const uint8_t *p, size_t n, uint8_t *status, uint32_t *attempt);

/* Exactly 4 B: ping, pong, art_request. */
bool ds_link_get_u32(const uint8_t *p, size_t n, uint32_t *v);

/* end: exactly 2 B (code u16). */
bool ds_link_get_end(const uint8_t *p, size_t n, uint16_t *code);

/* Reply with cover art. data points into p (valid as long as p). */
typedef struct {
    uint32_t seq;
    uint16_t status;
    char type[16]; /* NUL-terminated */
    const uint8_t *data;
    size_t len;
} ds_link_art_reply_t;

/*
 * art_reply: number u32, status u16, type length u8, type, image bytes. Bad layout (false):
 * fewer than 7 B, truncated type, longer than 15 characters or outside ASCII 0x20–0x7E, apart from
 * status 200 a non-empty type or data, with 200 more than DS_LINK_MAX_ART B of image.
 */
bool ds_link_get_art_reply(const uint8_t *p, size_t n, ds_link_art_reply_t *out);

#endif /* DS_LINK_FRAME_H */
