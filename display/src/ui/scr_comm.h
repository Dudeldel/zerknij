/* Ekran karuzeli Komunikacja (mail, chat, messengers). */
#ifndef DS_SCR_COMM_H
#define DS_SCR_COMM_H

#include "ui/ds_ui.h"

/* Operacje ekranu do ds_ui_register_screen(DS_SCR_COMM, …) (pamięć statyczna). */
const ds_screen_ops_t *ds_scr_comm_ops(void);

#endif /* DS_SCR_COMM_H */
