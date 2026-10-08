/*
 * Okładka z pamięci: JPG (TJpgDec z LVGL) albo PNG (lodepng z LVGL)
 * zdekodowane raz i przeskalowane do kwadratu size×size jako lv_image_dsc_t
 * (RGB888 w kolejności bajtów LVGL).
 *
 * Dekodery LVGL z lv_image_dsc_t z surowym JPG nie skalują obrazu dekodowanego
 * kafelkami (TJpgDec), a lodepng trzymałby pełny obraz w pamięci podręcznej:
 * dlatego jedno dekodowanie przy pobraniu i gotowe piksele 240×240.
 */
#ifndef DS_ART_H
#define DS_ART_H

#include <stddef.h>
#include <stdint.h>

#include "lvgl.h"

/* Największy bok wyniku (size): 1..1024, inaczej NULL. */
#define DS_ART_MAX_SIZE 1024u

/* Największy obraz źródłowy (piksele): 1024×1024. Większy daje NULL (bez alokacji). */
#define DS_ART_MAX_SRC_PIXELS (1024u * 1024u)

/*
 * Największy obraz PNG (piksele), sprawdzany przed dekodowaniem: lodepng trzyma
 * cały obraz RGBA (4 B na piksel) i dane pośrednie. Firmware ustawia 262144u.
 */
#ifndef DS_ART_MAX_PNG_PIXELS
#define DS_ART_MAX_PNG_PIXELS (1024u * 1024u)
#endif

/*
 * Dekoduje JPG albo PNG (po sygnaturze, nie po Content-Type) i skaluje do
 * size×size (size 1..DS_ART_MAX_SIZE; średnia z obszaru, przy powiększaniu
 * najbliższy piksel). JPEG progresywny, uszkodzony plik, nieznany format
 * albo za duży obraz: NULL.
 * JPEG jest skalowany w trakcie dekodowania, bez bufora całego obrazu: poza
 * wynikiem tylko pula TJpgDec (4 KB) i sumy dla najwyżej 16 wierszy
 * (wysokość MCU × min(w, size) × 12 B). PNG dekoduje lodepng w całości (RGBA).
 * Wynik zwalnia ds_art_free.
 */
lv_image_dsc_t *ds_art_decode(const uint8_t *data, size_t len, uint32_t size);

/*
 * Zwalnia okładkę: najpierw lv_image_cache_drop (wpisy pamięci podręcznej
 * i nagłówków LVGL po adresie opisu), potem pamięć. NULL nic nie robi.
 * Widget, który ją pokazuje, musi wcześniej dostać inne źródło.
 */
void ds_art_free(lv_image_dsc_t *art);

#ifdef DS_PLATFORM_HOST
/*
 * Tylko testy: szczyt pamięci zajętej naraz przez ds_art (wyniki, pula TJpgDec,
 * bufory robocze, obraz z lodepng) od ostatniego ds_art_reset_peak.
 * ds_art_reset_peak ustawia szczyt na pamięć zajętą w tej chwili (żywe okładki).
 */
size_t ds_art_peak_bytes(void);
void ds_art_reset_peak(void);
#endif

#endif /* DS_ART_H */
