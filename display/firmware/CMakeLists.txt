# Zerknij display firmware: Waveshare ESP32-S3-Touch-LCD-7, ESP-IDF v6.1.
#
# Building (on a machine with minikube at most -j8, not a bare idf.py build):
#   . ~/esp/esp-idf/export.sh
#   idf.py -C firmware -B firmware/build set-target esp32s3
#   cmake --build firmware/build -j8
#
# Components: main (board, ESP platform, USB port, UI loop) and ds_core
# (components/ds_core: shared screen sources from cmake/ds_sources.cmake and
# src/link/ds_net_usb.c). LVGL, cJSON and GT911 from the component registry
# (main/idf_component.yml, versions pinned in dependencies.lock).
cmake_minimum_required(VERSION 3.22)

include($ENV{IDF_PATH}/tools/cmake/project.cmake)

# Only the components required by main and its dependencies (no Wi-Fi and Bluetooth).
idf_build_set_property(MINIMAL_BUILD ON)

get_filename_component(DS_REPO_ROOT "${CMAKE_CURRENT_LIST_DIR}/.." ABSOLUTE)

# Definitions for all components (LVGL and our sources must see the same
# configuration):
#   DS_PLATFORM_ESP        ESP branch in src/lv_conf.h and the shared code;
#   LV_CONF_PATH           src/lv_conf.h (LVGL configured by a file, not Kconfig);
#   LV_KCONFIG_IGNORE      LVGL does not read CONFIG_LV_* from sdkconfig.h: options outside
#                          lv_conf.h have default values as in host and web;
#   DS_ART_MAX_PNG_PIXELS  cover art PNG limit on ESP (512×512).
idf_build_set_property(COMPILE_DEFINITIONS "DS_PLATFORM_ESP=1" APPEND)
idf_build_set_property(COMPILE_DEFINITIONS "LV_CONF_PATH=\"${DS_REPO_ROOT}/src/lv_conf.h\"" APPEND)
idf_build_set_property(COMPILE_DEFINITIONS "LV_KCONFIG_IGNORE=1" APPEND)
idf_build_set_property(COMPILE_DEFINITIONS "DS_ART_MAX_PNG_PIXELS=262144u" APPEND)
# JSON nesting depth: the cJSON parser is recursive, and it runs on the stack of
# the UI loop (32 KiB).
idf_build_set_property(COMPILE_DEFINITIONS "CJSON_NESTING_LIMIT=64" APPEND)

project(zerknij_display)
