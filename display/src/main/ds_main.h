/*
 * Common screen startup: joins the app and ui layers (which do not know each other)
 * and does the same on every platform. The platform creates the display and the loop,
 * and everything between them is here.
 */
#ifndef DS_MAIN_H
#define DS_MAIN_H

#include <stdint.h>

#include "lvgl.h"
#include "model/ds_model.h"

/*
 * Platform hook after a model change (e.g. time from the clock topic on ESP).
 * Called after ds_ui_model_changed; changed is a slot mask (ds_model.h), m is the ds_app
 * model (valid for the whole lifetime of the program).
 */
typedef void (*ds_main_model_hook_t)(const ds_model_t *m, ds_slot_mask_t changed);

/*
 * Order (ds_ui.h): ds_theme_init, registration of the seven screens, ds_ui_init
 * with dependencies from ds_app, the "Brak tokenu…" label when the network requires a token
 * (ds_net_needs_token) and the token is empty, the ds_app
 * listener, ds_app_init. disp is the platform's display, with an active screen.
 * hook may be NULL; remembered until the next ds_main_start.
 */
void ds_main_start(lv_display_t *disp, ds_main_model_hook_t hook);

/*
 * Like ds_main_start, but the screens come from the layout (layouts plan E3; the fixed start
 * stays until E10): ds_widget_register_all instead of the seven screens and
 * ds_ui_init_layout instead of ds_ui_init.
 */
void ds_main_start_layout(lv_display_t *disp, ds_main_model_hook_t hook);

#endif /* DS_MAIN_H */
