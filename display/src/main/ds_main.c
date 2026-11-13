#include "main/ds_main.h"

#include <stddef.h>

#include "app/ds_app.h"
#include "ds_net.h"
#include "ds_platform.h"
#include "ui/ds_theme.h"
#include "ui/ds_ui.h"
#include "ui/ds_widgets_all.h"
#include "ui/scr_agents.h"
#include "ui/scr_comm.h"
#include "ui/scr_macros.h"
#include "ui/scr_music.h"
#include "ui/scr_start.h"
#include "ui/scr_system.h"
#include "ui/scr_work.h"

/* Shell actions and cover art through ds_app. */
static const ds_ui_deps_t s_deps = {ds_app_action, ds_app_cancel, ds_app_fetch_art};

static ds_main_model_hook_t s_hook;

static void on_model(ds_slot_mask_t changed)
{
    ds_ui_model_changed(ds_app_model(), changed);
    if (s_hook != NULL) {
        s_hook(ds_app_model(), changed);
    }
}

static const ds_app_listener_t s_listener = {on_model, ds_ui_event, ds_ui_connection,
                                             ds_ui_set_no_layout};

/* Shared tail of both starts: the token hint, the ds_app listener and ds_app_init. */
static void start_app(void)
{
    /* Without a token ds_app does not connect at all: a no-connection layer with a hint.
     * USB (ds_net_needs_token false) connects without a token. */
    const char *token = ds_platform_token();
    if (ds_net_needs_token() && (token == NULL || token[0] == '\0')) {
        ds_ui_set_offline_text("Brak tokenu: otwórz przez zerknij ui");
    }

    ds_app_set_listener(&s_listener);
    ds_app_init();
}

void ds_main_start(lv_display_t *disp, ds_main_model_hook_t hook)
{
    s_hook = hook;

    ds_theme_init(disp);
    ds_ui_register_screen(DS_SCR_START, ds_scr_start_ops());
    ds_ui_register_screen(DS_SCR_COMM, ds_scr_comm_ops());
    ds_ui_register_screen(DS_SCR_WORK, ds_scr_work_ops());
    ds_ui_register_screen(DS_SCR_AGENTS, ds_scr_agents_ops());
    ds_ui_register_screen(DS_SCR_SYSTEM, ds_scr_system_ops());
    ds_ui_register_screen(DS_SCR_MUSIC, ds_scr_music_ops());
    ds_ui_register_screen(DS_SCR_MACROS, ds_scr_macros_ops());
    ds_ui_init(disp, &s_deps);
    start_app();
}

void ds_main_start_layout(lv_display_t *disp, ds_main_model_hook_t hook)
{
    s_hook = hook;

    ds_theme_init(disp);
    ds_widget_register_all();
    ds_ui_init_layout(disp, &s_deps);
    start_app();
}
