# Firmware ekranu Zerknij: Waveshare ESP32-S3-Touch-LCD-7, ESP-IDF v6.1.
#
# Budowanie (na maszynie z minikube najwyżej -j8, nie gołe idf.py build):
#   . ~/esp/esp-idf/export.sh
#   idf.py -C firmware -B firmware/build set-target esp32s3
#   cmake --build firmware/build -j8
#
# Komponenty: main (płytka, platforma ESP, port USB, pętla UI) i ds_core
# (components/ds_core: wspólne źródła ekranu z cmake/ds_sources.cmake oraz
# src/link/ds_net_usb.c). LVGL, cJSON i GT911 z rejestru komponentów
# (main/idf_component.yml, wersje przypięte w dependencies.lock).
cmake_minimum_required(VERSION 3.22)

include($ENV{IDF_PATH}/tools/cmake/project.cmake)

# Tylko komponenty wymagane przez main i jego zależności (bez Wi-Fi i Bluetooth).
idf_build_set_property(MINIMAL_BUILD ON)

get_filename_component(DS_REPO_ROOT "${CMAKE_CURRENT_LIST_DIR}/.." ABSOLUTE)

# Definicje dla wszystkich komponentów (LVGL i nasze źródła muszą widzieć tę samą
# konfigurację):
#   DS_PLATFORM_ESP        gałąź ESP w src/lv_conf.h i kodzie wspólnym;
#   LV_CONF_PATH           src/lv_conf.h (LVGL konfigurowany plikiem, nie Kconfig);
#   LV_KCONFIG_IGNORE      LVGL nie czyta CONFIG_LV_* z sdkconfig.h: opcje spoza
#                          lv_conf.h mają wartości domyślne jak w host i web;
#   DS_ART_MAX_PNG_PIXELS  limit PNG okładki na ESP (512×512).
idf_build_set_property(COMPILE_DEFINITIONS "DS_PLATFORM_ESP=1" APPEND)
idf_build_set_property(COMPILE_DEFINITIONS "LV_CONF_PATH=\"${DS_REPO_ROOT}/src/lv_conf.h\"" APPEND)
idf_build_set_property(COMPILE_DEFINITIONS "LV_KCONFIG_IGNORE=1" APPEND)
idf_build_set_property(COMPILE_DEFINITIONS "DS_ART_MAX_PNG_PIXELS=262144u" APPEND)
# Głębokość zagnieżdżenia JSON: parser cJSON jest rekurencyjny, a działa na stosie
# pętli UI (32 KiB).
idf_build_set_property(COMPILE_DEFINITIONS "CJSON_NESTING_LIMIT=64" APPEND)

project(zerknij_display)
