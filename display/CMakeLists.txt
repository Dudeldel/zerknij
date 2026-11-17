cmake_minimum_required(VERSION 3.28)

# Web without an explicit build type: Release (-O3). Without optimization LVGL in WASM
# is slow and large. A plain variable before project() also covers the dependencies.
if(DS_PLATFORM STREQUAL "web" AND NOT CMAKE_BUILD_TYPE AND NOT CMAKE_CONFIGURATION_TYPES)
    set(CMAKE_BUILD_TYPE Release)
endif()

project(zerknij_display LANGUAGES C CXX)

# --- Options -------------------------------------------------------------

set(DS_PLATFORM "host" CACHE STRING "Build platform: host (tests) or web (Emscripten)")
set_property(CACHE DS_PLATFORM PROPERTY STRINGS host web)
if(NOT DS_PLATFORM MATCHES "^(host|web)$")
    message(FATAL_ERROR "DS_PLATFORM must be host or web, got: ${DS_PLATFORM}")
endif()

set(DS_PROTOCOL_DIR "${CMAKE_SOURCE_DIR}/../daemon/protocol" CACHE PATH
    "protocol/ directory from the daemon repo (schema and message samples)")
# Without the samples the targets that do not use them still build, so only a warning.
if(NOT EXISTS "${DS_PROTOCOL_DIR}/samples")
    message(WARNING "No protocol samples in ${DS_PROTOCOL_DIR}/samples. "
        "Model tests will fail. Pass the daemon's protocol/ directory: "
        "-DDS_PROTOCOL_DIR=<path to the daemon>/protocol")
endif()

# The platform definition also goes to LVGL (lv_conf.h picks the drivers by it).
if(DS_PLATFORM STREQUAL "web")
    add_compile_definitions(DS_PLATFORM_WEB=1)
else()
    add_compile_definitions(DS_PLATFORM_HOST=1)
endif()

# Host tests: ASan and UBSan for all code, including dependencies.
# A UBSan error aborts the program, so a test fails instead of only warning.
if(DS_PLATFORM STREQUAL "host")
    add_compile_options(-fsanitize=address,undefined -fno-sanitize-recover=all
                        -fno-omit-frame-pointer -g)
    add_link_options(-fsanitize=address,undefined)
endif()

# Web: SDL2 headers from the Emscripten ports for LVGL (SDL driver) and our sources.
# CONFIG_LV_USE_SDL stays empty, so the LVGL CMake does not look for SDL2 on the system.
if(DS_PLATFORM STREQUAL "web")
    add_compile_options(-sUSE_SDL=2)
endif()

include(cmake/deps.cmake)

# Strict flags only for our sources; warnings from LVGL, cJSON and Unity are not errors.
function(ds_strict target)
    set_target_properties(${target} PROPERTIES
        C_STANDARD 11 C_STANDARD_REQUIRED ON C_EXTENSIONS OFF)
    target_compile_options(${target} PRIVATE -Wall -Wextra -Werror -Wshadow)
endfunction()

# --- Platform ------------------------------------------------------------

if(DS_PLATFORM STREQUAL "host")
    add_library(ds_platform STATIC src/platform/host/ds_platform_host.c)
else()
    add_library(ds_platform STATIC src/platform/web/ds_platform_web.c)
endif()
# Task 8: web network (WebSocket and fetch); on host a fake in tests/support.
if(DS_PLATFORM STREQUAL "web")
    target_sources(ds_platform PRIVATE src/platform/web/ds_net_web.c)
endif()
target_include_directories(ds_platform PUBLIC src/platform)
ds_strict(ds_platform)

# --- ds_core: model, app, ui, assets, main (without the platform) ----------
# The list of sources is shared with the ESP firmware: cmake/ds_sources.cmake sets
# DS_CORE_SOURCES (absolute paths) and DS_CORE_INCLUDE_DIRS.

include(${CMAKE_CURRENT_LIST_DIR}/cmake/ds_sources.cmake)

add_library(ds_core STATIC ${DS_CORE_SOURCES})
ds_strict(ds_core)
target_include_directories(ds_core PUBLIC ${DS_CORE_INCLUDE_DIRS})
target_link_libraries(ds_core PUBLIC lvgl cjson ds_platform)

# --- Web: a single build-web/index.html file with embedded JS and WASM -------

if(DS_PLATFORM STREQUAL "web")
    set(DS_WEB_SHELL "${CMAKE_SOURCE_DIR}/src/platform/web/shell.html")
    add_executable(ds_web src/platform/web/main_web.c)
    target_link_libraries(ds_web PRIVATE ds_core lvgl ds_platform)
    ds_strict(ds_web)
    set_target_properties(ds_web PROPERTIES
        OUTPUT_NAME index
        SUFFIX ".html"
        RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}"
        LINK_DEPENDS "${DS_WEB_SHELL}"
        # wasm-opt from emsdk 6.0.11 (binaryen) crashes randomly (SIGSEGV, SIGILL,
        # SIGFPE) with several threads on this module (checked on the development machine, optimization
        # -Os to -O3). One thread is stable, and the module is small.
        RULE_LAUNCH_LINK "${CMAKE_COMMAND} -E env BINARYEN_CORES=1")
    target_link_options(ds_web PRIVATE
        -sUSE_SDL=2 -sALLOW_MEMORY_GROWTH=1 -sINITIAL_MEMORY=67108864
        -sSTACK_SIZE=1048576
        -sFETCH=1 -lwebsocket.js -sSINGLE_FILE=1
        "SHELL:--shell-file ${DS_WEB_SHELL}")
    # Task 8: emscripten_fetch without IndexedDB (nothing beyond program memory).
    target_link_options(ds_web PRIVATE -sFETCH_SUPPORT_INDEXEDDB=0)
endif()

# --- Host tests ----------------------------------------------------------

if(DS_PLATFORM STREQUAL "host")
    enable_testing()

    add_library(ds_test_support STATIC tests/support/ds_test_display.c)
    target_include_directories(ds_test_support PUBLIC tests/support)
    target_link_libraries(ds_test_support PUBLIC ds_core lvgl unity ds_platform)
    target_compile_definitions(ds_test_support PUBLIC
        DS_SNAPSHOT_DIR="${CMAKE_SOURCE_DIR}/tests/snapshots"
        DS_SNAPSHOT_ACTUAL_DIR="${CMAKE_BINARY_DIR}/snapshots-actual"
        DS_PROTOCOL_DIR="${DS_PROTOCOL_DIR}")
    ds_strict(ds_test_support)

    # Aggregate target: cmake --build build-host --target ds_tests builds all tests.
    add_custom_target(ds_tests)

    # One tests/<name>.c file is one Unity program and one CTest test.
    function(ds_add_test name)
        add_executable(${name} tests/${name}.c)
        target_link_libraries(${name} PRIVATE ds_test_support)
        ds_strict(${name})
        add_dependencies(ds_tests ${name})
        add_test(NAME ${name} COMMAND ${name})
        set_tests_properties(${name} PROPERTIES ENVIRONMENT
            "ASAN_OPTIONS=detect_leaks=1:abort_on_error=0;UBSAN_OPTIONS=print_stacktrace=1:halt_on_error=1")
    endfunction()

    ds_add_test(test_smoke)

    # Model and protocol parser (task 4).
    target_sources(ds_test_support PRIVATE tests/support/ds_samples.c tests/support/ds_test_model.c)
    ds_add_test(test_text)
    ds_add_test(test_time)
    ds_add_test(test_model)
    ds_add_test(test_model_slots)
    ds_add_test(test_proto)
    ds_add_test(test_proto_fuzz)

    # Task 5: assets, theme and shared widgets.
    ds_add_test(test_widgets)

    # Task 8: connection, actions and HTTP (network fake).
    target_sources(ds_test_support PRIVATE tests/support/ds_fake_net.c)
    ds_add_test(test_actions)
    ds_add_test(test_app)

    # Task 9: screen shell.
    ds_add_test(test_ui_shell)

    # Shared parts of the widgets: scr_util time and texts, ds_fmt, cover art decoding.
    ds_add_test(test_ui_util)
    target_compile_definitions(test_ui_util PRIVATE
        DS_FIXTURE_DIR="${CMAKE_SOURCE_DIR}/tests/fixtures")

    # Macro board E1: macro icon and color names from protocol/macro_icons.json.
    ds_add_test(test_macro_look)

    # Shared screen startup (ds_main_start).
    ds_add_test(test_main)

    # E1 (computer statistics): icons, formats and chart points of the system topic.
    ds_add_test(test_system)

    # Discord E1: joining the chat and discord lists, the Chat counter on the bar.
    ds_add_test(test_chats)

    # Task E3: cover art without a buffer for the whole image. Its own copy of ds_art.c with a small
    # PNG limit (64×64); its symbols take precedence over ds_art.o from ds_core.
    ds_add_test(test_art)
    target_sources(test_art PRIVATE src/ui/ds_art.c)
    target_compile_definitions(test_art PRIVATE
        DS_FIXTURE_DIR="${CMAKE_SOURCE_DIR}/tests/fixtures"
        DS_ART_MAX_PNG_PIXELS=4096u)

    # E1: USB link frames (samples/usb/frames.json samples, hex from the samples).
    target_sources(ds_test_support PRIVATE tests/support/ds_hex.c)
    ds_add_test(test_link_frame)

    # E2: USB link with a port fake. ds_net_usb.c (firmware) compiled into this test:
    # its ds_net_* take precedence over the network fake from ds_test_support.
    target_sources(ds_test_support PRIVATE tests/support/ds_fake_port.c)
    ds_add_test(test_link)
    target_sources(test_link PRIVATE src/link/ds_net_usb.c)

    # Layouts E2: the layout and view topics, slots that follow the layout, subscription.
    ds_add_test(test_layout_proto)
    ds_add_test(test_subscribe)

    # Layouts E3: widget runtime (registry, grid, screens and bar from the layout).
    ds_add_test(test_widget_runtime)

    # Layouts E4–E9: widget types by group.
    ds_add_test(test_w_start)
    ds_add_test(test_w_comm)
    ds_add_test(test_w_work)
    foreach(_w_test test_w_agents test_w_music test_w_macros)
        ds_add_test(${_w_test})
        target_compile_definitions(${_w_test} PRIVATE
            DS_FIXTURE_DIR="${CMAKE_SOURCE_DIR}/tests/fixtures")
    endforeach()
    ds_add_test(test_w_system)
    ds_add_test(test_w_generic)

    # Layouts E10: the default layout's screens through the app, the memory budget and the
    # bounds of the full UI.
    ds_add_test(test_default_layout)
    target_compile_definitions(test_default_layout PRIVATE
        DS_FIXTURE_DIR="${CMAKE_SOURCE_DIR}/tests/fixtures")
    ds_add_test(test_memory_budget)

    # Layout editor W1: pictures of single widgets for the settings panel (not a test; run by
    # daemon/tools/widget_images.py with a job list).
    add_executable(ds_widget_shots tools/ds_widget_shots.c)
    target_link_libraries(ds_widget_shots PRIVATE ds_test_support)
    target_compile_definitions(ds_widget_shots PRIVATE
        DS_FIXTURE_DIR="${CMAKE_SOURCE_DIR}/tests/fixtures")
    ds_strict(ds_widget_shots)
endif()
