/*
 * Browser entry point: LVGL on SDL2 (#canvas 800×480 canvas),
 * the browser's main loop calls ds_app_tick and lv_timer_handler.
 * Screen startup (theme, screens, shell, connection) is common: ds_main_start.
 */
#include <stdio.h>

#include <emscripten.h>

#include "lvgl.h"

#include "app/ds_app.h"
#include "ds_platform.h"
#include "main/ds_main.h"

#define DS_WEB_HOR_RES 800
#define DS_WEB_VER_RES 480

static void ds_web_loop(void)
{
    ds_app_tick();
    lv_timer_handler();
}

int main(void)
{
    lv_init();
    lv_tick_set_cb(ds_platform_ms);

    lv_display_t *disp = lv_sdl_window_create(DS_WEB_HOR_RES, DS_WEB_VER_RES);
    if (disp == NULL) {
        printf("ds: nie można utworzyć okna SDL\n");
        return 1;
    }
    lv_sdl_mouse_create();
    /* SDL sets the page title to "LVGL Simulator". */
    emscripten_set_window_title("Zerknij");

    ds_main_start(disp, NULL);

    /* 0 fps: pace from requestAnimationFrame; 1: main does not return. */
    emscripten_set_main_loop(ds_web_loop, 0, 1);
    return 0;
}
