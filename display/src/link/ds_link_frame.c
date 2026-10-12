/* USB link frames: CRC-32, COBS, stream decoder and frame data layout. */
#include "link/ds_link_frame.h"

#include <stdlib.h>
#include <string.h>

/* Type and CRC: the smallest frame after decoding. */
#define FRAME_OVERHEAD 5u
/* Longest COBS block without a zero (code 0xFF). */
#define COBS_BLOCK 254u
/* Initial decoder buffer and the threshold for releasing it after a large segment. */
#define DECODER_INITIAL_CAP 256u
#define DECODER_KEEP_CAP (64u * 1024u)

/* CRC-32/ISO-HDLC, reversed polynomial 0xEDB88320. */
static const uint32_t k_crc_table[256] = {
    0x00000000u, 0x77073096u, 0xEE0E612Cu, 0x990951BAu, 0x076DC419u, 0x706AF48Fu,
    0xE963A535u, 0x9E6495A3u, 0x0EDB8832u, 0x79DCB8A4u, 0xE0D5E91Eu, 0x97D2D988u,
    0x09B64C2Bu, 0x7EB17CBDu, 0xE7B82D07u, 0x90BF1D91u, 0x1DB71064u, 0x6AB020F2u,
    0xF3B97148u, 0x84BE41DEu, 0x1ADAD47Du, 0x6DDDE4EBu, 0xF4D4B551u, 0x83D385C7u,
    0x136C9856u, 0x646BA8C0u, 0xFD62F97Au, 0x8A65C9ECu, 0x14015C4Fu, 0x63066CD9u,
    0xFA0F3D63u, 0x8D080DF5u, 0x3B6E20C8u, 0x4C69105Eu, 0xD56041E4u, 0xA2677172u,
    0x3C03E4D1u, 0x4B04D447u, 0xD20D85FDu, 0xA50AB56Bu, 0x35B5A8FAu, 0x42B2986Cu,
    0xDBBBC9D6u, 0xACBCF940u, 0x32D86CE3u, 0x45DF5C75u, 0xDCD60DCFu, 0xABD13D59u,
    0x26D930ACu, 0x51DE003Au, 0xC8D75180u, 0xBFD06116u, 0x21B4F4B5u, 0x56B3C423u,
    0xCFBA9599u, 0xB8BDA50Fu, 0x2802B89Eu, 0x5F058808u, 0xC60CD9B2u, 0xB10BE924u,
    0x2F6F7C87u, 0x58684C11u, 0xC1611DABu, 0xB6662D3Du, 0x76DC4190u, 0x01DB7106u,
    0x98D220BCu, 0xEFD5102Au, 0x71B18589u, 0x06B6B51Fu, 0x9FBFE4A5u, 0xE8B8D433u,
    0x7807C9A2u, 0x0F00F934u, 0x9609A88Eu, 0xE10E9818u, 0x7F6A0DBBu, 0x086D3D2Du,
    0x91646C97u, 0xE6635C01u, 0x6B6B51F4u, 0x1C6C6162u, 0x856530D8u, 0xF262004Eu,
    0x6C0695EDu, 0x1B01A57Bu, 0x8208F4C1u, 0xF50FC457u, 0x65B0D9C6u, 0x12B7E950u,
    0x8BBEB8EAu, 0xFCB9887Cu, 0x62DD1DDFu, 0x15DA2D49u, 0x8CD37CF3u, 0xFBD44C65u,
    0x4DB26158u, 0x3AB551CEu, 0xA3BC0074u, 0xD4BB30E2u, 0x4ADFA541u, 0x3DD895D7u,
    0xA4D1C46Du, 0xD3D6F4FBu, 0x4369E96Au, 0x346ED9FCu, 0xAD678846u, 0xDA60B8D0u,
    0x44042D73u, 0x33031DE5u, 0xAA0A4C5Fu, 0xDD0D7CC9u, 0x5005713Cu, 0x270241AAu,
    0xBE0B1010u, 0xC90C2086u, 0x5768B525u, 0x206F85B3u, 0xB966D409u, 0xCE61E49Fu,
    0x5EDEF90Eu, 0x29D9C998u, 0xB0D09822u, 0xC7D7A8B4u, 0x59B33D17u, 0x2EB40D81u,
    0xB7BD5C3Bu, 0xC0BA6CADu, 0xEDB88320u, 0x9ABFB3B6u, 0x03B6E20Cu, 0x74B1D29Au,
    0xEAD54739u, 0x9DD277AFu, 0x04DB2615u, 0x73DC1683u, 0xE3630B12u, 0x94643B84u,
    0x0D6D6A3Eu, 0x7A6A5AA8u, 0xE40ECF0Bu, 0x9309FF9Du, 0x0A00AE27u, 0x7D079EB1u,
    0xF00F9344u, 0x8708A3D2u, 0x1E01F268u, 0x6906C2FEu, 0xF762575Du, 0x806567CBu,
    0x196C3671u, 0x6E6B06E7u, 0xFED41B76u, 0x89D32BE0u, 0x10DA7A5Au, 0x67DD4ACCu,
    0xF9B9DF6Fu, 0x8EBEEFF9u, 0x17B7BE43u, 0x60B08ED5u, 0xD6D6A3E8u, 0xA1D1937Eu,
    0x38D8C2C4u, 0x4FDFF252u, 0xD1BB67F1u, 0xA6BC5767u, 0x3FB506DDu, 0x48B2364Bu,
    0xD80D2BDAu, 0xAF0A1B4Cu, 0x36034AF6u, 0x41047A60u, 0xDF60EFC3u, 0xA867DF55u,
    0x316E8EEFu, 0x4669BE79u, 0xCB61B38Cu, 0xBC66831Au, 0x256FD2A0u, 0x5268E236u,
    0xCC0C7795u, 0xBB0B4703u, 0x220216B9u, 0x5505262Fu, 0xC5BA3BBEu, 0xB2BD0B28u,
    0x2BB45A92u, 0x5CB36A04u, 0xC2D7FFA7u, 0xB5D0CF31u, 0x2CD99E8Bu, 0x5BDEAE1Du,
    0x9B64C2B0u, 0xEC63F226u, 0x756AA39Cu, 0x026D930Au, 0x9C0906A9u, 0xEB0E363Fu,
    0x72076785u, 0x05005713u, 0x95BF4A82u, 0xE2B87A14u, 0x7BB12BAEu, 0x0CB61B38u,
    0x92D28E9Bu, 0xE5D5BE0Du, 0x7CDCEFB7u, 0x0BDBDF21u, 0x86D3D2D4u, 0xF1D4E242u,
    0x68DDB3F8u, 0x1FDA836Eu, 0x81BE16CDu, 0xF6B9265Bu, 0x6FB077E1u, 0x18B74777u,
    0x88085AE6u, 0xFF0F6A70u, 0x66063BCAu, 0x11010B5Cu, 0x8F659EFFu, 0xF862AE69u,
    0x616BFFD3u, 0x166CCF45u, 0xA00AE278u, 0xD70DD2EEu, 0x4E048354u, 0x3903B3C2u,
    0xA7672661u, 0xD06016F7u, 0x4969474Du, 0x3E6E77DBu, 0xAED16A4Au, 0xD9D65ADCu,
    0x40DF0B66u, 0x37D83BF0u, 0xA9BCAE53u, 0xDEBB9EC5u, 0x47B2CF7Fu, 0x30B5FFE9u,
    0xBDBDF21Cu, 0xCABAC28Au, 0x53B39330u, 0x24B4A3A6u, 0xBAD03605u, 0xCDD70693u,
    0x54DE5729u, 0x23D967BFu, 0xB3667A2Eu, 0xC4614AB8u, 0x5D681B02u, 0x2A6F2B94u,
    0xB40BBE37u, 0xC30C8EA1u, 0x5A05DF1Bu, 0x2D02EF8Du,
};

/* CRC state without the final inversion, so the sum can be computed from several pieces. */
static uint32_t crc_update(uint32_t c, const uint8_t *p, size_t n)
{
    for (size_t i = 0; i < n; i++) {
        c = k_crc_table[(c ^ p[i]) & 0xFFu] ^ (c >> 8);
    }
    return c;
}

uint32_t ds_link_crc32(const uint8_t *p, size_t n)
{
    return crc_update(0xFFFFFFFFu, p, n) ^ 0xFFFFFFFFu;
}

/* --- Encoding ------------------------------------------------------------- */

/* Bytes after COBS for raw B before encoding (without the frame's 0x00); SIZE_MAX on overflow. */
static size_t cobs_max(size_t raw)
{
    size_t blocks = raw / COBS_BLOCK + (raw % COBS_BLOCK != 0u ? 1u : 0u);
    if (raw > SIZE_MAX - blocks - 1u) {
        return SIZE_MAX;
    }
    return raw + blocks + 1u;
}

size_t ds_link_encoded_max(size_t payload_len)
{
    if (payload_len > SIZE_MAX - FRAME_OVERHEAD) {
        return SIZE_MAX;
    }
    size_t seg = cobs_max(payload_len + FRAME_OVERHEAD);
    return seg == SIZE_MAX ? SIZE_MAX : seg + 1u;
}

size_t ds_link_encode(uint8_t type, const uint8_t *payload, size_t len, uint8_t *out, size_t cap)
{
    if (out == NULL || (payload == NULL && len > 0u) || len > SIZE_MAX - FRAME_OVERHEAD) {
        return 0;
    }
    uint8_t head[1] = {type};
    uint32_t crc = crc_update(crc_update(0xFFFFFFFFu, head, 1), payload, len) ^ 0xFFFFFFFFu;
    uint8_t tail[4];
    ds_link_put_u32(tail, crc);

    /* Three pieces of data before encoding: type, data, CRC. */
    const uint8_t *parts[3] = {head, payload, tail};
    const size_t lens[3] = {1u, len, 4u};
    const size_t total = len + FRAME_OVERHEAD;

    if (cap == 0u) {
        return 0;
    }
    size_t code_pos = 0; /* position of the current block's code */
    size_t w = 1;
    uint8_t code = 1;
    size_t done = 0;
    for (size_t k = 0; k < 3u; k++) {
        for (size_t i = 0; i < lens[k]; i++) {
            uint8_t b = parts[k][i];
            done++;
            if (b == 0u) {
                out[code_pos] = code;
                if (w >= cap) {
                    return 0;
                }
                code_pos = w++;
                code = 1;
                continue;
            }
            if (w >= cap) {
                return 0;
            }
            out[w++] = b;
            code++;
            if (code == 0xFFu) {
                out[code_pos] = code;
                if (done == total) {
                    /* Full block at the very end: no 01 block (the shortest encoding). */
                    code = 0;
                    break;
                }
                if (w >= cap) {
                    return 0;
                }
                code_pos = w++;
                code = 1;
            }
        }
    }
    if (code != 0u) {
        out[code_pos] = code;
    }
    if (w >= cap) {
        return 0;
    }
    out[w++] = 0u;
    return w;
}

/* --- Decoder ---------------------------------------------------------------- */

bool ds_link_decoder_init(ds_link_decoder_t *d, size_t max_payload)
{
    if (d == NULL) {
        return false;
    }
    memset(d, 0, sizeof(*d));
    if (max_payload > SIZE_MAX - FRAME_OVERHEAD) {
        return false;
    }
    size_t seg = cobs_max(max_payload + FRAME_OVERHEAD);
    if (seg == SIZE_MAX) {
        return false;
    }
    size_t cap = seg < DECODER_INITIAL_CAP ? seg : DECODER_INITIAL_CAP;
    d->buf = malloc(cap);
    if (d->buf == NULL) {
        return false;
    }
    d->cap = cap;
    d->max_payload = max_payload;
    d->max_segment = seg;
    return true;
}

void ds_link_decoder_free(ds_link_decoder_t *d)
{
    if (d == NULL) {
        return;
    }
    free(d->buf);
    memset(d, 0, sizeof(*d));
}

/* After a large segment the buffer is returned to the system; the next segment starts from scratch. */
static void shrink(ds_link_decoder_t *d)
{
    if (d->cap > DECODER_KEEP_CAP) {
        free(d->buf);
        d->buf = NULL;
        d->cap = 0;
    }
}

void ds_link_decoder_reset(ds_link_decoder_t *d)
{
    if (d == NULL) {
        return;
    }
    d->len = 0;
    d->discarding = false;
    shrink(d);
}

/* Room for need B (need <= max_segment). */
static bool reserve(ds_link_decoder_t *d, size_t need)
{
    if (need <= d->cap) {
        return true;
    }
    size_t cap = d->cap < DECODER_INITIAL_CAP ? DECODER_INITIAL_CAP : d->cap;
    while (cap < need) {
        cap = cap > d->max_segment / 2u ? d->max_segment : cap * 2u;
    }
    if (cap > d->max_segment) {
        cap = d->max_segment;
    }
    uint8_t *buf = realloc(d->buf, cap);
    if (buf == NULL) {
        return false;
    }
    d->buf = buf;
    d->cap = cap;
    return true;
}

static void emit_error(const ds_link_sink_t *sink, ds_link_err_t err)
{
    if (sink != NULL && sink->error != NULL) {
        sink->error(sink->user, err);
    }
}

/* In-place COBS (a write never gets ahead of a read). Result: length or SIZE_MAX
 * when a block extends past the end of the segment. After the last block there is no zero. */
static size_t cobs_decode_in_place(uint8_t *buf, size_t n)
{
    size_t r = 0;
    size_t w = 0;
    while (r < n) {
        size_t code = buf[r];
        if (code > n - r) {
            return SIZE_MAX;
        }
        size_t k = code - 1u;
        memmove(buf + w, buf + r + 1u, k);
        w += k;
        r += code;
        if (code != 0xFFu && r < n) {
            buf[w++] = 0u;
        }
    }
    return w;
}

static void finish_segment(ds_link_decoder_t *d, const ds_link_sink_t *sink)
{
    size_t n = d->len;
    d->len = 0;
    if (n == 0u) {
        return;
    }
    size_t raw = cobs_decode_in_place(d->buf, n);
    if (raw == SIZE_MAX) {
        emit_error(sink, DS_LINK_ERR_COBS);
    } else if (raw < FRAME_OVERHEAD) {
        emit_error(sink, DS_LINK_ERR_SHORT);
    } else {
        uint32_t want = 0;
        (void)ds_link_get_u32(d->buf + raw - 4u, 4u, &want);
        if (ds_link_crc32(d->buf, raw - 4u) != want) {
            emit_error(sink, DS_LINK_ERR_CRC);
        } else if (raw - FRAME_OVERHEAD > d->max_payload) {
            emit_error(sink, DS_LINK_ERR_TOO_LONG);
        } else if (sink != NULL && sink->frame != NULL) {
            sink->frame(sink->user, d->buf[0], d->buf + 1, raw - FRAME_OVERHEAD);
        }
    }
    shrink(d);
}

void ds_link_decoder_feed(ds_link_decoder_t *d, const uint8_t *data, size_t len,
                          const ds_link_sink_t *sink)
{
    if (d == NULL || data == NULL) {
        return;
    }
    const uint8_t *p = data;
    const uint8_t *end = data + len;
    while (p < end) {
        const uint8_t *zero = memchr(p, 0, (size_t)(end - p));
        if (d->discarding) {
            if (zero == NULL) {
                return;
            }
            d->discarding = false;
            p = zero + 1;
            continue;
        }
        size_t span = (size_t)((zero != NULL ? zero : end) - p);
        if (span > d->max_segment - d->len || !reserve(d, d->len + span)) {
            /* Segment too long: error right away, the rest up to 0x00 is not stored. */
            d->len = 0;
            d->discarding = true;
            shrink(d);
            emit_error(sink, DS_LINK_ERR_TOO_LONG);
            continue;
        }
        if (span > 0u) {
            memcpy(d->buf + d->len, p, span);
            d->len += span;
            p += span;
        }
        if (zero != NULL) {
            p = zero + 1;
            finish_segment(d, sink);
        }
    }
}

/* --- Data layout ------------------------------------------------------------ */

static bool printable(uint8_t c)
{
    return c >= 0x20u && c <= 0x7Eu;
}

void ds_link_put_u32(uint8_t out[4], uint32_t v)
{
    out[0] = (uint8_t)(v & 0xFFu);
    out[1] = (uint8_t)((v >> 8) & 0xFFu);
    out[2] = (uint8_t)((v >> 16) & 0xFFu);
    out[3] = (uint8_t)((v >> 24) & 0xFFu);
}

static uint32_t read_u32(const uint8_t *p)
{
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static uint16_t read_u16(const uint8_t *p)
{
    return (uint16_t)((unsigned)p[0] | ((unsigned)p[1] << 8));
}

size_t ds_link_put_hello_device(uint8_t *out, size_t cap, uint32_t attempt, const char *firmware)
{
    if (out == NULL || firmware == NULL) {
        return 0;
    }
    size_t fw_len = 0;
    while (firmware[fw_len] != '\0') {
        if (fw_len == DS_LINK_FIRMWARE_MAX || !printable((uint8_t)firmware[fw_len])) {
            return 0;
        }
        fw_len++;
    }
    size_t n = 9u + fw_len;
    if (fw_len == 0u || cap < n) {
        return 0;
    }
    memcpy(out, DS_LINK_MAGIC, 4);
    out[4] = (uint8_t)DS_LINK_VERSION;
    ds_link_put_u32(out + 5, attempt);
    memcpy(out + 9, firmware, fw_len);
    return n;
}

bool ds_link_get_hello_reply(const uint8_t *p, size_t n, uint8_t *status, uint32_t *attempt)
{
    if (p == NULL || status == NULL || attempt == NULL || n != 5u) {
        return false;
    }
    *status = p[0];
    *attempt = read_u32(p + 1);
    return true;
}

bool ds_link_get_u32(const uint8_t *p, size_t n, uint32_t *v)
{
    if (p == NULL || v == NULL || n != 4u) {
        return false;
    }
    *v = read_u32(p);
    return true;
}

bool ds_link_get_end(const uint8_t *p, size_t n, uint16_t *code)
{
    if (p == NULL || code == NULL || n != 2u) {
        return false;
    }
    *code = read_u16(p);
    return true;
}

bool ds_link_get_art_reply(const uint8_t *p, size_t n, ds_link_art_reply_t *out)
{
    if (p == NULL || out == NULL || n < 7u) {
        return false;
    }
    uint16_t status = read_u16(p + 4);
    size_t type_len = p[6];
    if (type_len > n - 7u || type_len >= sizeof(out->type)) {
        return false;
    }
    for (size_t i = 0; i < type_len; i++) {
        if (!printable(p[7u + i])) {
            return false;
        }
    }
    size_t data_len = n - 7u - type_len;
    if (status == 200u ? data_len > DS_LINK_MAX_ART : (type_len != 0u || data_len != 0u)) {
        return false;
    }
    out->seq = read_u32(p);
    out->status = status;
    memcpy(out->type, p + 7, type_len);
    out->type[type_len] = '\0';
    out->data = p + 7u + type_len;
    out->len = data_len;
    return true;
}
