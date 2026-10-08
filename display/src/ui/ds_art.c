/*
 * Okładka: JPG przez TJpgDec, PNG przez lodepng (oba wbudowane w LVGL),
 * skalowanie do kwadratu i opis lv_image_dsc_t w jednym bloku pamięci.
 * JPG skalowany blok po bloku w wywołaniu zwrotnym TJpgDec (opis przy jpg_io_t).
 */
#include "ds_art.h"

#include <stdbool.h>
#include <string.h>

#include "src/libs/lodepng/lodepng.h"
#include "src/misc/cache/instance/lv_image_cache.h"
#include "src/libs/tjpgd/tjpgd.h"
#include "ui/ds_theme.h"

/* Pamięć robocza TJpgDec (jak TJPGD_WORKBUFF_SIZE w lv_tjpgd.c). */
#define DS_ART_TJPGD_POOL 4096u
/*
 * Przesunięcie pikseli od początku bloku: rozmiar opisu zaokrąglony w górę do
 * 64 B. Wyrównanie samych pikseli jest więc takie jak bloku z lv_malloc
 * (malloc: zwykle 16 B); RGB888 nie wymaga więcej (LVGL czyta je bajtami).
 */
#define DS_ART_DATA_ALIGN 64u

/* --- Pamięć: lv_malloc z licznikiem szczytu w testach ---------------------------------- */

#ifdef DS_PLATFORM_HOST
static size_t s_mem_now;
static size_t s_mem_peak;

size_t ds_art_peak_bytes(void)
{
    return s_mem_peak;
}

void ds_art_reset_peak(void)
{
    s_mem_peak = s_mem_now;
}

static void mem_count(size_t n, bool add)
{
    if (add) {
        s_mem_now += n;
        if (s_mem_now > s_mem_peak) {
            s_mem_peak = s_mem_now;
        }
    } else {
        s_mem_now -= n;
    }
}
#else
static void mem_count(size_t n, bool add)
{
    (void)n;
    (void)add;
}
#endif

static void *art_malloc(size_t n)
{
    void *p = lv_malloc(n);
    if (p != NULL) {
        mem_count(n, true);
    }
    return p;
}

/* n: rozmiar podany przy art_malloc. NULL nic nie robi. */
static void art_free(void *p, size_t n)
{
    if (p != NULL) {
        lv_free(p);
        mem_count(n, false);
    }
}

static bool src_size_ok(uint32_t w, uint32_t h, uint32_t max_pixels)
{
    return w > 0 && h > 0 && (uint64_t)w * h <= max_pixels;
}

/*
 * Skalowanie (JPG i PNG): piksel celu (dx, dy) to średnia z prostokąta źródła
 * [x0, x1) × [y0, y1), gdzie x0 = dx·w/size, x1 = (dx+1)·w/size (całkowite),
 * a przy powiększaniu prostokąt ma jeden piksel (x1 = x0 + 1). Zaokrąglenie:
 * (suma + n/2) / n.
 */
static uint32_t span_lo(uint32_t d, uint32_t src, uint32_t size)
{
    return (uint32_t)((uint64_t)d * src / size);
}

static uint32_t span_hi(uint32_t d, uint32_t src, uint32_t size)
{
    uint32_t lo = span_lo(d, src, size);
    uint32_t hi = span_lo(d + 1u, src, size);
    return hi > lo ? hi : lo + 1u;
}

/* --- Wynik: opis lv_image_dsc_t i piksele w jednym bloku -------------------------------- */

static size_t data_offset(void)
{
    return (sizeof(lv_image_dsc_t) + DS_ART_DATA_ALIGN - 1u) & ~(size_t)(DS_ART_DATA_ALIGN - 1u);
}

static size_t art_bytes(uint32_t size)
{
    return data_offset() + (size_t)size * size * 3u;
}

/* Pusty wynik size×size (piksele nieustawione); zwalnia art_free(art, art_bytes(size)). */
static lv_image_dsc_t *art_alloc(uint32_t size)
{
    size_t data_size = (size_t)size * size * 3u;
    uint8_t *block = art_malloc(art_bytes(size));
    if (block == NULL) {
        return NULL;
    }
    lv_image_dsc_t *dsc = (lv_image_dsc_t *)block;
    memset(dsc, 0, sizeof(*dsc));
    dsc->header.magic = LV_IMAGE_HEADER_MAGIC;
    dsc->header.cf = LV_COLOR_FORMAT_RGB888;
    dsc->header.w = size;
    dsc->header.h = size;
    dsc->header.stride = size * 3u;
    dsc->data_size = (uint32_t)data_size;
    dsc->data = block + data_offset();
    return dsc;
}

static uint8_t *art_pixels(lv_image_dsc_t *art)
{
    return (uint8_t *)art + data_offset();
}

/* --- JPG: skalowanie w trakcie dekodowania ------------------------------------------- */

/*
 * TJpgDec (JD_USE_SCALE 0 w LVGL) oddaje bloki MCU (do 16×16, przycięte na
 * prawej i dolnej krawędzi) w kolejności rastrowej: pas MCU od lewej do
 * prawej, potem następny pas. Każdy piksel bloku od razu trafia do sum
 * (akumulatorów), bez bufora całego obrazu.
 *
 * Wiersz akumulatorów ma klucz:
 * - zmniejszanie w pionie (h ≥ size): wiersz celu dy, sumy wierszy źródła [y0, y1);
 * - powiększanie w pionie: wiersz źródła y, z którego biorą piksele wiersze celu
 *   o y0 = y (każdy taki wiersz to kopia sum jednego wiersza źródła).
 * Kolumny tak samo: kolumna celu dx (w ≥ size) albo kolumna źródła x.
 * Wtedy każdy piksel źródła trafia do dokładnie jednej sumy, a piksel celu to
 * jedna suma podzielona przez ten sam n co w średniej z obszaru: wynik jest
 * identyczny z liczeniem na pełnym obrazie.
 *
 * Pas MCU ma najwyżej `ring` wierszy źródła, więc dotyka najwyżej `ring`
 * kolejnych kluczy: pierścień `ring` wierszy akumulatorów. Klucz jest domykany
 * (wiersze celu policzone, wiersz akumulatorów wyzerowany), gdy początek
 * nowego pasa przekroczy jego ostatni wiersz źródła; reszta po dekodowaniu.
 */
typedef struct {
    const uint8_t *data;
    size_t len;
    size_t pos;
    uint32_t w;
    uint32_t h;
    uint32_t size;
    bool down_x; /* w >= size: klucz kolumny to dx, inaczej x */
    bool down_y; /* h >= size: klucz wiersza to dy, inaczej y */
    uint32_t keys_x;
    uint32_t keys_y;
    uint32_t ring;    /* wiersze pierścienia: wysokość MCU */
    uint32_t *acc;    /* ring × keys_x × 3 sumy w kolejności bajtów TJpgDec (B, G, R) */
    bool band;        /* był już pierwszy blok */
    uint32_t band_top;
    uint32_t next_key; /* pierwszy niedomknięty klucz wiersza */
    uint32_t next_dy;  /* pierwszy niepoliczony wiersz celu */
    uint8_t *out;      /* piksele wyniku size×size×3 */
} jpg_io_t;

/* Wejście TJpgDec: odczyt z pamięci; buf NULL to pominięcie n bajtów. */
static size_t jpg_input(JDEC *jd, uint8_t *buf, size_t n)
{
    jpg_io_t *io = jd->device;
    size_t left = io->len - io->pos;
    if (n > left) {
        n = left;
    }
    if (buf != NULL) {
        memcpy(buf, io->data + io->pos, n);
    }
    io->pos += n;
    return n;
}

/* Klucz kolumny albo wiersza źródła v (src pikseli w osi). */
static uint32_t key_of(uint32_t v, uint32_t src, uint32_t size, bool down)
{
    /* Zmniejszanie: największe d z span_lo(d) <= v. */
    return down ? (uint32_t)((((uint64_t)v + 1u) * size - 1u) / src) : v;
}

/* Pierwszy wiersz źródła za kluczem wiersza k. */
static uint32_t key_end_y(const jpg_io_t *io, uint32_t k)
{
    return io->down_y ? span_lo(k + 1u, io->h, io->size) : k + 1u;
}

/* Pierwsza kolumna źródła za kluczem kolumny k. */
static uint32_t key_end_x(const jpg_io_t *io, uint32_t k)
{
    return io->down_x ? span_lo(k + 1u, io->w, io->size) : k + 1u;
}

/* Wiersze celu z klucza k, potem zerowanie wiersza akumulatorów. */
static void close_key(jpg_io_t *io, uint32_t k)
{
    uint32_t *row = io->acc + (size_t)(k % io->ring) * io->keys_x * 3u;
    while (io->next_dy < io->size) {
        uint32_t dy = io->next_dy;
        uint32_t y0 = span_lo(dy, io->h, io->size);
        if ((io->down_y ? dy : y0) != k) {
            break;
        }
        uint64_t ny = span_hi(dy, io->h, io->size) - y0;
        uint8_t *o = io->out + (size_t)dy * io->size * 3u;
        for (uint32_t dx = 0; dx < io->size; dx++, o += 3) {
            uint32_t x0 = span_lo(dx, io->w, io->size);
            const uint32_t *a = row + (size_t)(io->down_x ? dx : x0) * 3u;
            uint64_t n = ny * (span_hi(dx, io->w, io->size) - x0);
            o[0] = (uint8_t)((a[0] + n / 2) / n);
            o[1] = (uint8_t)((a[1] + n / 2) / n);
            o[2] = (uint8_t)((a[2] + n / 2) / n);
        }
        io->next_dy++;
    }
    memset(row, 0, (size_t)io->keys_x * 3u * sizeof(*row));
}

/* Domyka klucze wierszy kończące się przed wierszem źródła y. */
static void close_keys_before(jpg_io_t *io, uint32_t y)
{
    while (io->next_key < io->keys_y && key_end_y(io, io->next_key) <= y) {
        close_key(io, io->next_key);
        io->next_key++;
    }
}

/* Wyjście TJpgDec: blok BGR (kolejność LVGL) dodany do sum. 0 przerywa dekodowanie. */
static int jpg_output(JDEC *jd, void *bitmap, JRECT *rect)
{
    jpg_io_t *io = jd->device;
    if (rect->left > rect->right || rect->top > rect->bottom || rect->right >= io->w ||
        rect->bottom >= io->h || (uint32_t)(rect->bottom - rect->top) >= io->ring) {
        return 0;
    }
    if (!io->band || rect->top != io->band_top) {
        if (io->band && rect->top < io->band_top) {
            return 0; /* nie w kolejności rastrowej */
        }
        close_keys_before(io, rect->top);
        io->band = true;
        io->band_top = rect->top;
    }
    /* Klucze bloku muszą się zmieścić w pierścieniu od pierwszego niedomkniętego. */
    uint32_t key_top = key_of(rect->top, io->h, io->size, io->down_y);
    uint32_t key_bottom = key_of(rect->bottom, io->h, io->size, io->down_y);
    if (key_top < io->next_key || key_bottom - io->next_key >= io->ring) {
        return 0;
    }
    const uint8_t *p = bitmap;
    for (uint32_t y = rect->top; y <= rect->bottom; y++) {
        uint32_t ky = key_of(y, io->h, io->size, io->down_y);
        uint32_t *row = io->acc + (size_t)(ky % io->ring) * io->keys_x * 3u;
        uint32_t kx = key_of(rect->left, io->w, io->size, io->down_x);
        uint32_t kx_end = key_end_x(io, kx);
        for (uint32_t x = rect->left; x <= rect->right; x++, p += 3) {
            if (x >= kx_end) {
                kx++;
                kx_end = key_end_x(io, kx);
            }
            uint32_t *a = row + (size_t)kx * 3u;
            a[0] += p[0];
            a[1] += p[1];
            a[2] += p[2];
        }
    }
    return 1;
}

/* Dekoduje JPG wprost do pikseli wyniku size×size; NULL przy błędzie. */
static lv_image_dsc_t *decode_jpg(const uint8_t *data, size_t len, uint32_t size)
{
    jpg_io_t io = {.data = data, .len = len, .size = size};
    lv_image_dsc_t *art = NULL;
    size_t acc_bytes = 0;
    void *pool = art_malloc(DS_ART_TJPGD_POOL);
    if (pool == NULL) {
        return NULL;
    }
    JDEC jd;
    bool ok = jd_prepare(&jd, jpg_input, pool, DS_ART_TJPGD_POOL, &io) == JDR_OK &&
              src_size_ok(jd.width, jd.height, DS_ART_MAX_SRC_PIXELS) &&
              jd.msy >= 1 && jd.msy <= 2; /* obronnie: MCU 8 albo 16 wierszy */
    if (ok) {
        io.w = jd.width;
        io.h = jd.height;
        io.down_x = io.w >= size;
        io.down_y = io.h >= size;
        io.keys_x = io.down_x ? size : io.w;
        io.keys_y = io.down_y ? size : io.h;
        io.ring = jd.msy * 8u;
        acc_bytes = (size_t)io.ring * io.keys_x * 3u * sizeof(*io.acc);
        art = art_alloc(size);
        io.acc = art != NULL ? art_malloc(acc_bytes) : NULL;
        ok = io.acc != NULL;
    }
    if (ok) {
        memset(io.acc, 0, acc_bytes);
        io.out = art_pixels(art);
        /* Dekodowanie przerwane w środku pliku: błąd. Brakujące bloki przy JDR_OK: czarne. */
        ok = jd_decomp(&jd, jpg_output, 0) == JDR_OK;
    }
    if (ok) {
        while (io.next_key < io.keys_y) {
            close_key(&io, io.next_key);
            io.next_key++;
        }
    }
    art_free(io.acc, acc_bytes);
    art_free(pool, DS_ART_TJPGD_POOL);
    if (!ok && art != NULL) {
        art_free(art, art_bytes(size));
        art = NULL;
    }
    return art;
}

/* --- PNG -------------------------------------------------------------------------------- */

/* Średnia z obszaru z obrazu RGBA (przezroczystość na tle karty). */
static void resample_rgba(const uint8_t *px, uint32_t w, uint32_t h, size_t stride,
                          uint8_t *dst, uint32_t size)
{
    const uint32_t bg_r = (DS_C_CARD >> 16) & 0xffu;
    const uint32_t bg_g = (DS_C_CARD >> 8) & 0xffu;
    const uint32_t bg_b = DS_C_CARD & 0xffu;

    for (uint32_t dy = 0; dy < size; dy++) {
        uint32_t y0 = span_lo(dy, h, size);
        uint32_t y1 = span_hi(dy, h, size);
        for (uint32_t dx = 0; dx < size; dx++) {
            uint32_t x0 = span_lo(dx, w, size);
            uint32_t x1 = span_hi(dx, w, size);
            uint64_t r = 0;
            uint64_t g = 0;
            uint64_t b = 0;
            for (uint32_t y = y0; y < y1; y++) {
                const uint8_t *p = px + (size_t)y * stride + (size_t)x0 * 4u;
                for (uint32_t x = x0; x < x1; x++, p += 4) {
                    uint32_t a = p[3];
                    r += (p[0] * a + bg_r * (255u - a)) / 255u;
                    g += (p[1] * a + bg_g * (255u - a)) / 255u;
                    b += (p[2] * a + bg_b * (255u - a)) / 255u;
                }
            }
            uint64_t n = (uint64_t)(y1 - y0) * (x1 - x0);
            uint8_t *o = dst + ((size_t)dy * size + dx) * 3u;
            o[0] = (uint8_t)((b + n / 2) / n);
            o[1] = (uint8_t)((g + n / 2) / n);
            o[2] = (uint8_t)((r + n / 2) / n);
        }
    }
}

static lv_image_dsc_t *decode_png(const uint8_t *data, size_t len, uint32_t size)
{
    /* Wymiary z nagłówka przed dekodowaniem: bez alokacji obrazu ponad limit. */
    unsigned w = 0;
    unsigned h = 0;
    LodePNGState state;
    lodepng_state_init(&state);
    unsigned err = lodepng_inspect(&w, &h, &state, data, len);
    lodepng_state_cleanup(&state);
    if (err != 0 || !src_size_ok(w, h, DS_ART_MAX_PNG_PIXELS)) {
        return NULL;
    }
    /* lodepng z LVGL zwraca lv_draw_buf_t z pikselami RGBA (własny stride). */
    unsigned char *out = NULL;
    err = lodepng_decode32(&out, &w, &h, data, len);
    lv_draw_buf_t *buf = (lv_draw_buf_t *)out;
    /* Obraz z lodepng (alokacja w LVGL) też liczy się do szczytu ds_art. */
    size_t buf_bytes = buf != NULL ? sizeof(*buf) + buf->data_size : 0;
    mem_count(buf_bytes, true);
    lv_image_dsc_t *art = NULL;
    if (err == 0 && buf != NULL && src_size_ok(w, h, DS_ART_MAX_PNG_PIXELS) &&
        buf->header.w == w && buf->header.h == h) {
        art = art_alloc(size);
        if (art != NULL) {
            resample_rgba(buf->data, w, h, buf->header.stride, art_pixels(art), size);
        }
    }
    if (buf != NULL) {
        lv_draw_buf_destroy(buf);
    }
    mem_count(buf_bytes, false);
    return art;
}

/* --- API ------------------------------------------------------------------------------- */

static bool is_jpg(const uint8_t *data, size_t len)
{
    return len >= 3 && data[0] == 0xff && data[1] == 0xd8 && data[2] == 0xff;
}

static bool is_png(const uint8_t *data, size_t len)
{
    static const uint8_t k_sig[8] = {0x89, 'P', 'N', 'G', 0x0d, 0x0a, 0x1a, 0x0a};
    return len >= sizeof(k_sig) && memcmp(data, k_sig, sizeof(k_sig)) == 0;
}

lv_image_dsc_t *ds_art_decode(const uint8_t *data, size_t len, uint32_t size)
{
    if (data == NULL || size < 1 || size > DS_ART_MAX_SIZE) {
        return NULL;
    }
    if (is_png(data, len)) {
        return decode_png(data, len, size);
    }
    if (is_jpg(data, len)) {
        return decode_jpg(data, len, size);
    }
    return NULL;
}

void ds_art_free(lv_image_dsc_t *art)
{
    if (art == NULL) {
        return;
    }
    /* Pamięć podręczna obrazów i nagłówków LVGL trzyma wpisy po adresie opisu. */
    lv_image_cache_drop(art);
    art_free(art, data_offset() + art->data_size);
}
