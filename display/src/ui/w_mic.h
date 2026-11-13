/*
 * Widget "mic" (layouts spec §8, topic mic): the "Mikrofon" card with the state and a
 * toggle (mic.set_mute), as on the former Music screen.
 */
#ifndef DS_W_MIC_H
#define DS_W_MIC_H

#include "lvgl.h"
#include "ui/ds_widget.h"

const ds_widget_type_t *ds_w_mic_type(void);

/* For tests: the toggle of the widget drawn in box. */
lv_obj_t *ds_w_mic_switch(lv_obj_t *box);

#endif /* DS_W_MIC_H */
