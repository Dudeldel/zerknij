/*
 * Warstwa blokady (część singletonu ds_ui): cały ekran z przyciemnionym
 * zegarem. Przy blokadzie godzina i data z tematu clock, bez połączenia
 * godzina z ds_platform_local_hhmm, ikona i „Brak połączenia z daemonem”.
 * Poza zegarem żadnej treści tematów.
 */
#ifndef DS_LOCKED_H
#define DS_LOCKED_H

#include <stdint.h>

#include "lvgl.h"
#include "model/ds_model.h"

#define DS_C_LOCKED_BG 0x1a1714
#define DS_C_LOCKED_TEXT 0x8a8178

typedef enum { DS_LOCKED_HIDDEN, DS_LOCKED_SESSION, DS_LOCKED_DISCONNECTED } ds_locked_mode_t;

/* Warstwa na parent (na wierzchu, ukryta). */
lv_obj_t *ds_locked_create(lv_obj_t *parent);

/* Tryb i teksty (m może być NULL: wtedy godzina z platformy). */
void ds_locked_set(ds_locked_mode_t mode, const ds_model_t *m);

ds_locked_mode_t ds_locked_mode(void);

/* Godzina z platformy (bez połączenia albo clock bez godziny) odświeżana co tyle. */
#define DS_LOCKED_CLOCK_REFRESH_MS 1000u

/* Odświeża godzinę z platformy najwyżej co DS_LOCKED_CLOCK_REFRESH_MS. */
void ds_locked_tick(uint32_t now_ms);

/* Napis przy braku połączenia; NULL przywraca „Brak połączenia z daemonem”. */
void ds_locked_set_offline_text(const char *text);

/* Warstwa na wierzch (nad oknem i powiadomieniami). */
void ds_locked_raise(void);

#endif /* DS_LOCKED_H */
