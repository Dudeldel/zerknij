/* Ekran karuzeli Start (calendar, weather, clock). */
#ifndef DS_SCR_START_H
#define DS_SCR_START_H

#include "ui/ds_ui.h"

/* Operacje ekranu do ds_ui_register_screen(DS_SCR_START, …) (pamięć statyczna). */
const ds_screen_ops_t *ds_scr_start_ops(void);

#endif /* DS_SCR_START_H */
