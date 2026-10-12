/*
 * Cover art from memory: JPG (TJpgDec from LVGL) or PNG (lodepng from LVGL)
 * decoded once and scaled to a size×size square as an lv_image_dsc_t
 * (RGB888 in LVGL byte order).
 *
 * LVGL decoders with an lv_image_dsc_t holding a raw JPG do not scale an image decoded
 * in tiles (TJpgDec), and lodepng would keep the full image in the cache:
 * hence a single decode on fetch and ready 240×240 pixels.
 */
#ifndef DS_ART_H
#define DS_ART_H

#include <stddef.h>
#include <stdint.h>

#include "lvgl.h"

/* Largest side of the result (size): 1..1024, otherwise NULL. */
#define DS_ART_MAX_SIZE 1024u

/* Largest source image (pixels): 1024×1024. Larger gives NULL (no allocation). */
#define DS_ART_MAX_SRC_PIXELS (1024u * 1024u)

/*
 * Largest PNG image (pixels), checked before decoding: lodepng keeps
 * the whole RGBA image (4 B per pixel) and intermediate data. Firmware sets 262144u.
 */
#ifndef DS_ART_MAX_PNG_PIXELS
#define DS_ART_MAX_PNG_PIXELS (1024u * 1024u)
#endif

/*
 * Decodes JPG or PNG (by signature, not by Content-Type) and scales to
 * size×size (size 1..DS_ART_MAX_SIZE; area average, nearest
 * pixel when enlarging). Progressive JPEG, a corrupt file, an unknown format
 * or an image that is too large: NULL.
 * JPEG is scaled while decoding, without a buffer for the whole image: apart from
 * the result only the TJpgDec pool (4 KB) and sums for at most 16 rows
 * (MCU height × min(w, size) × 12 B). PNG is decoded by lodepng in full (RGBA).
 * The result is freed by ds_art_free.
 */
lv_image_dsc_t *ds_art_decode(const uint8_t *data, size_t len, uint32_t size);

/*
 * Frees the cover art: first lv_image_cache_drop (LVGL cache and header
 * entries by descriptor address), then the memory. NULL does nothing.
 * The widget that shows it must first be given another source.
 */
void ds_art_free(lv_image_dsc_t *art);

#ifdef DS_PLATFORM_HOST
/*
 * Tests only: peak of memory held at once by ds_art (results, TJpgDec pool,
 * work buffers, lodepng image) since the last ds_art_reset_peak.
 * ds_art_reset_peak sets the peak to the memory held right now (live cover art).
 */
size_t ds_art_peak_bytes(void);
void ds_art_reset_peak(void);
#endif

#endif /* DS_ART_H */
