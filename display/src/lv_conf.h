/*
 * Konfiguracja LVGL v9.6.0 dla ekranu Deskstation.
 *
 * Plik zawiera tylko ustawienia różne od domyślnych albo wymagane przez plan;
 * resztę uzupełnia lv_conf_internal.h. LVGL dostaje ścieżkę przez LV_CONF_PATH
 * (CMake: LV_BUILD_CONF_PATH w cmake/deps.cmake).
 */
#ifndef LV_CONF_H
#define LV_CONF_H

/* clang-format off */

#if defined(DS_PLATFORM_ESP)

/* Tylko ten plik konfiguruje LVGL (LV_KCONFIG_IGNORE w firmware/CMakeLists.txt).
 * sdkconfig.h z IDF definiuje CONFIG_LV_STDLIB_BUILTIN (Kconfig komponentu
 * LVGL), a lv_conf_internal.h po tym pliku włącza przez nie LV_KCONFIG_PRESENT:
 * opcje bool bez wpisu tutaj brałyby wtedy domyślne z Kconfig, ale tylko w
 * plikach, które włączyły sdkconfig.h przed LVGL (różna konfiguracja w różnych
 * plikach). Włączamy sdkconfig.h tu (#pragma once: późniejsze włączenia nic
 * nie zmieniają) i usuwamy to makro. */
#include "sdkconfig.h"
#undef CONFIG_LV_STDLIB_BUILTIN

/* Firmware ESP (panel RGB565, 16 bitów). Pamięć LVGL z PSRAM przez
 * firmware/main/ds_lv_mem_esp.c (heap_caps_* z MALLOC_CAP_SPIRAM); bez systemu
 * operacyjnego w LVGL (jedno zadanie pętli UI) i bez zrzutów (tylko testy). */
#define LV_COLOR_DEPTH 16
#define LV_COLOR_FORMAT_DEFAULT LV_COLOR_FORMAT_RGB565
#define LV_USE_STDLIB_MALLOC  LV_STDLIB_CUSTOM
#define LV_USE_OS             LV_OS_NONE
#define LV_USE_SNAPSHOT 0

#else

/* Kolor: 32 bity na piksel (web i testy). LVGL 9.6 zastępuje LV_COLOR_DEPTH
 * przez LV_COLOR_FORMAT_DEFAULT (ostrzeżenie #warning bez niego), ale sterownik
 * SDL nadal czyta LV_COLOR_DEPTH: oba. */
#define LV_COLOR_DEPTH 32
#define LV_COLOR_FORMAT_DEFAULT LV_COLOR_FORMAT_XRGB8888

/* Pamięć z biblioteki C (ASan widzi każdą alokację). */
#define LV_USE_STDLIB_MALLOC  LV_STDLIB_CLIB

/* Zrzuty ekranów do testów. */
#define LV_USE_SNAPSHOT 1

#endif

/* Napisy i sprintf z biblioteki C. */
#define LV_USE_STDLIB_STRING  LV_STDLIB_CLIB
#define LV_USE_STDLIB_SPRINTF LV_STDLIB_CLIB

/* Dekodery obrazów (ikony PNG, okładki JPG). */
#define LV_USE_LODEPNG  1
#define LV_USE_TJPGD    1

/* Pamięć podręczna zdekodowanych obrazów: 1 MB (domyślnie 0, wtedy każde
 * odświeżenie ikony pogody dekoduje PNG od nowa). Wszystkie platformy; na ESP
 * w PSRAM (alokator LVGL). */
#define LV_CACHE_DEF_SIZE (1024 * 1024)

/* Widgety używane przez ekran. */
#define LV_USE_TILEVIEW 1
#define LV_USE_ARC      1
#define LV_USE_BAR      1
#define LV_USE_LIST     1
#define LV_USE_MSGBOX   1

/* Sterownik SDL tylko w budowaniu web (definicja z CMake). */
#if defined(DS_PLATFORM_WEB)
    #define LV_USE_SDL 1
#else
    #define LV_USE_SDL 0
#endif

/* Logi LVGL od poziomu WARN, przez printf (na ESP konsola UART0, nigdy port
 * USB łącza). */
#define LV_USE_LOG 1
#define LV_LOG_LEVEL LV_LOG_LEVEL_WARN
#define LV_LOG_PRINTF 1

/* Asercje wskaźników i alokacji. */
#define LV_USE_ASSERT_NULL   1
#define LV_USE_ASSERT_MALLOC 1

#endif /* LV_CONF_H */
