/*
 * Okno na środku ekranu (część singletonu ds_ui): tytuł, przycisk
 * „Zamknij”, przewijana zawartość na przyciemnionym tle. Jedno naraz.
 */
#ifndef DS_MODAL_H
#define DS_MODAL_H

#include <stdbool.h>

#include "lvgl.h"

/* Warstwa okna na parent (na wierzchu, ukryta). */
void ds_modal_init(lv_obj_t *parent);

/*
 * Otwiera okno (poprzednie zamyka) i zwraca pusty kontener na zawartość
 * (kolumna flex, przewijana w pionie). Poza active, bez połączenia i bez
 * powłoki NULL.
 *
 * Kontener i wszystko, co ekran w nim utworzy, są ważne tylko do zamknięcia
 * okna. Okno zamyka: tło, „Zamknij”, ds_modal_close, kolejne ds_modal_open,
 * blokada i rozłączenie. Ekran, który trzyma wskaźniki do zawartości (np. do
 * wpisania wyniku akcji), ustawia zaraz po otwarciu ds_modal_set_on_close
 * i w nim zapomina wskaźniki (a oczekującą akcję anuluje przez ds_ui_cancel).
 */
lv_obj_t *ds_modal_open(const char *title);

/*
 * Jak ds_modal_open, ale okno na cały ekran: 800×480 w (0, 0), bez
 * zaokrągleń, zakrywa też pasek górny. Te same zasady zamykania
 * i ds_modal_set_on_close; kolejne ds_modal_open wraca do zwykłego okna.
 */
lv_obj_t *ds_modal_open_full(const char *title);

/*
 * Callback zamknięcia bieżącego okna: wołany dokładnie raz, przy zamknięciu
 * z dowolnej przyczyny, po ukryciu okna (zawartość jest już nieważna). Bez
 * otwartego okna nic nie robi. Kolejne ds_modal_open zaczyna bez callbacku.
 */
void ds_modal_set_on_close(void (*on_close)(void *user), void *user);

/* Zamyka okno i usuwa zawartość (asynchronicznie, więc można wołać z przycisku w oknie). */
void ds_modal_close(void);

bool ds_modal_is_open(void);

/* Wyłączone (blokada, brak połączenia): zamyka okno, ds_modal_open daje NULL. */
void ds_modal_set_enabled(bool enabled);

#endif /* DS_MODAL_H */
