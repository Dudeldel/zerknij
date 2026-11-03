/*
 * LVGL v9.6.0 configuration for the Zerknij display.
 *
 * The file contains only settings that differ from the defaults or are required by the plan;
 * the rest is filled in by lv_conf_internal.h. LVGL receives the path through LV_CONF_PATH
 * (CMake: LV_BUILD_CONF_PATH in cmake/deps.cmake).
 */
#ifndef LV_CONF_H
#define LV_CONF_H

/* clang-format off */

#if defined(DS_PLATFORM_ESP)

/* Only this file configures LVGL (LV_KCONFIG_IGNORE in firmware/CMakeLists.txt).
 * IDF's sdkconfig.h defines CONFIG_LV_STDLIB_BUILTIN (Kconfig of the
 * LVGL component), and lv_conf_internal.h, after this file, uses it to enable LV_KCONFIG_PRESENT:
 * bool options without an entry here would then take the Kconfig defaults, but only in
 * files that included sdkconfig.h before LVGL (different configuration in different
 * files). We include sdkconfig.h here (#pragma once: later includes change
 * nothing) and remove this macro. */
#include "sdkconfig.h"
#undef CONFIG_LV_STDLIB_BUILTIN

/* ESP firmware (RGB565 panel, 16 bits). LVGL memory from PSRAM through
 * firmware/main/ds_lv_mem_esp.c (heap_caps_* with MALLOC_CAP_SPIRAM); without an operating
 * system in LVGL (a single UI loop task). lv_snapshot draws the Computer screen's charts
 * into images (src/ui/scr_system.c). */
#define LV_COLOR_DEPTH 16
#define LV_COLOR_FORMAT_DEFAULT LV_COLOR_FORMAT_RGB565
#define LV_USE_STDLIB_MALLOC  LV_STDLIB_CUSTOM
#define LV_USE_OS             LV_OS_NONE
#define LV_USE_SNAPSHOT 1

#else

/* Color: 32 bits per pixel (web and tests). LVGL 9.6 replaces LV_COLOR_DEPTH
 * with LV_COLOR_FORMAT_DEFAULT (a #warning without it), but the
 * SDL driver still reads LV_COLOR_DEPTH: both. */
#define LV_COLOR_DEPTH 32
#define LV_COLOR_FORMAT_DEFAULT LV_COLOR_FORMAT_XRGB8888

/* Memory from the C library (ASan sees every allocation). */
#define LV_USE_STDLIB_MALLOC  LV_STDLIB_CLIB

/* Screenshots for tests. */
#define LV_USE_SNAPSHOT 1

#endif

/* Strings and sprintf from the C library. */
#define LV_USE_STDLIB_STRING  LV_STDLIB_CLIB
#define LV_USE_STDLIB_SPRINTF LV_STDLIB_CLIB

/* Image decoders (PNG icons, JPG cover art). */
#define LV_USE_LODEPNG  1
#define LV_USE_TJPGD    1

/* Cache of decoded images: 1 MB (default 0, in which case every
 * weather icon refresh decodes the PNG from scratch). All platforms; on ESP
 * in PSRAM (LVGL allocator). */
#define LV_CACHE_DEF_SIZE (1024 * 1024)

/* Widgets used by the screen. */
#define LV_USE_TILEVIEW 1
#define LV_USE_ARC      1
#define LV_USE_BAR      1
#define LV_USE_LIST     1
#define LV_USE_MSGBOX   1

/* SDL driver only in the web build (definition from CMake). */
#if defined(DS_PLATFORM_WEB)
    #define LV_USE_SDL 1
#else
    #define LV_USE_SDL 0
#endif

/* LVGL logs from level WARN, through printf (on ESP the UART0 console, never the
 * USB link port). */
#define LV_USE_LOG 1
#define LV_LOG_LEVEL LV_LOG_LEVEL_WARN
#define LV_LOG_PRINTF 1

/* Pointer and allocation assertions. */
#define LV_USE_ASSERT_NULL   1
#define LV_USE_ASSERT_MALLOC 1

#endif /* LV_CONF_H */
