/* Communication carousel screen (mail, a "Czaty" tile with chat and discord topics, messengers). */
#ifndef DS_SCR_COMM_H
#define DS_SCR_COMM_H

#include "ui/ds_ui.h"

/* Screen operations for ds_ui_register_screen(DS_SCR_COMM, …) (static memory). */
const ds_screen_ops_t *ds_scr_comm_ops(void);

#endif /* DS_SCR_COMM_H */
