/*
 * Wspólny start ekranu: łączy warstwy app i ui (które nie znają się nawzajem)
 * i robi to samo na każdej platformie. Platforma tworzy wyświetlacz i pętlę,
 * a tu jest wszystko między nimi.
 */
#ifndef DS_MAIN_H
#define DS_MAIN_H

#include <stdint.h>

#include "lvgl.h"
#include "model/ds_model.h"

/*
 * Hook platformy po zmianie modelu (np. czas z tematu clock na ESP).
 * Woła się po ds_ui_model_changed; changed to maska DS_TOPIC_BIT, m to model
 * ds_app (ważny przez cały czas działania programu).
 */
typedef void (*ds_main_model_hook_t)(const ds_model_t *m, uint32_t changed);

/*
 * Kolejność (ds_ui.h): ds_theme_init, rejestracja siedmiu ekranów, ds_ui_init
 * z zależnościami z ds_app, napis „Brak tokenu…” gdy sieć wymaga tokenu
 * (ds_net_needs_token), a token pusty, listener
 * ds_app, ds_app_init. disp to wyświetlacz platformy, z aktywnym ekranem.
 * hook może być NULL; zapamiętany do następnego ds_main_start.
 */
void ds_main_start(lv_display_t *disp, ds_main_model_hook_t hook);

#endif /* DS_MAIN_H */
