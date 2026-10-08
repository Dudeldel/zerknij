# ds_core w firmware: te same źródła co host i web (cmake/ds_sources.cmake:
# model, zasoby, ui, app, main, ramki i łącze USB) oraz src/link/ds_net_usb.c,
# czyli ds_net.h przez łącze USB (tylko firmware, zamiast ds_net_web.c).
#
# Platforma (ds_platform.h) i alokator LVGL są w komponencie main
# (ds_platform_esp.c, ds_lv_mem_esp.c); main jest linkowany w całości
# (WHOLE_ARCHIVE), więc odwołania stąd do main się rozwiązują.
#
# Statyczny stan ds_core (model ok. 270 KB, ds_app, ds_ui, łącze) trafia do
# PSRAM przez fragment linkera main/linker.lf (libds_core.a, własny schemat
# ds_extram_bss).

include(${CMAKE_CURRENT_LIST_DIR}/../../../cmake/ds_sources.cmake)

idf_component_register(
    SRCS ${DS_CORE_SOURCES} "${DS_REPO_ROOT}/src/link/ds_net_usb.c"
    INCLUDE_DIRS ${DS_CORE_INCLUDE_DIRS}
    REQUIRES lvgl__lvgl espressif__cjson)

# Ostre flagi jak w host i web (ds_strict w CMakeLists.txt repo): C11 bez
# rozszerzeń GNU, ostrzeżenia jako błędy. ESP-IDF dodaje wcześniej -std=gnu23 i
# wyłącza część ostrzeżeń z -Wextra (-Wno-unused-parameter, -Wno-sign-compare,
# -Wno-enum-conversion, -Wno-old-style-declaration, -Wno-error=…). Węższe
# opcje GCC wygrywają z grupą niezależnie od kolejności, więc te wracają jawnie
# (DS_STRICT_ESP_FLAGS, tylko dla ds_core; main ma własne, łagodniejsze flagi).
set(DS_STRICT_ESP_FLAGS
    -Wall -Wextra -Werror -Wshadow
    -Wunused-parameter -Wsign-compare -Wenum-conversion -Wold-style-declaration
    -Werror=unused-function -Werror=unused-variable -Werror=unused-but-set-variable
    -Werror=deprecated-declarations -Werror=extra)
target_compile_options(${COMPONENT_LIB} PRIVATE -std=c11 ${DS_STRICT_ESP_FLAGS})
