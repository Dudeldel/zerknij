# ds_core in firmware: the same sources as host and web (cmake/ds_sources.cmake:
# model, assets, ui, app, main, frames and the USB link) plus src/link/ds_net_usb.c,
# i.e. ds_net.h over the USB link (firmware only, instead of ds_net_web.c).
#
# The platform (ds_platform.h) and the LVGL allocator are in the main component
# (ds_platform_esp.c, ds_lv_mem_esp.c); main is linked as a whole
# (WHOLE_ARCHIVE), so references from here to main resolve.
#
# The static state of ds_core (model about 270 KB, ds_app, ds_ui, link) goes to
# PSRAM through the main/linker.lf linker fragment (libds_core.a, its own
# ds_extram_bss scheme).

include(${CMAKE_CURRENT_LIST_DIR}/../../../cmake/ds_sources.cmake)

idf_component_register(
    SRCS ${DS_CORE_SOURCES} "${DS_REPO_ROOT}/src/link/ds_net_usb.c"
    INCLUDE_DIRS ${DS_CORE_INCLUDE_DIRS}
    REQUIRES lvgl__lvgl espressif__cjson)

# Strict flags as in host and web (ds_strict in the repo's CMakeLists.txt): C11 without
# GNU extensions, warnings as errors. ESP-IDF adds -std=gnu23 earlier and
# turns off some of the -Wextra warnings (-Wno-unused-parameter, -Wno-sign-compare,
# -Wno-enum-conversion, -Wno-old-style-declaration, -Wno-error=…). Narrower
# GCC options win over the group regardless of order, so these come back explicitly
# (DS_STRICT_ESP_FLAGS, only for ds_core; main has its own, milder flags).
set(DS_STRICT_ESP_FLAGS
    -Wall -Wextra -Werror -Wshadow
    -Wunused-parameter -Wsign-compare -Wenum-conversion -Wold-style-declaration
    -Werror=unused-function -Werror=unused-variable -Werror=unused-but-set-variable
    -Werror=deprecated-declarations -Werror=extra)
target_compile_options(${COMPONENT_LIB} PRIVATE -std=c11 ${DS_STRICT_ESP_FLAGS})
