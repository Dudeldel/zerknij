cmake_minimum_required(VERSION 3.28)

# Web bez wskazanego typu buildu: Release (-O3). Bez optymalizacji LVGL w WASM
# jest wolny i duży. Zwykła zmienna przed project() obejmuje też zależności.
if(DS_PLATFORM STREQUAL "web" AND NOT CMAKE_BUILD_TYPE AND NOT CMAKE_CONFIGURATION_TYPES)
    set(CMAKE_BUILD_TYPE Release)
endif()

project(zerknij_display LANGUAGES C CXX)

# --- Opcje ---------------------------------------------------------------

set(DS_PLATFORM "host" CACHE STRING "Platforma budowania: host (testy) albo web (Emscripten)")
set_property(CACHE DS_PLATFORM PROPERTY STRINGS host web)
if(NOT DS_PLATFORM MATCHES "^(host|web)$")
    message(FATAL_ERROR "DS_PLATFORM musi być host albo web, jest: ${DS_PLATFORM}")
endif()

set(DS_PROTOCOL_DIR "${CMAKE_SOURCE_DIR}/../daemon/protocol" CACHE PATH
    "Katalog protocol/ z repo daemona (schemat i próbki wiadomości)")
# Bez próbek budują się cele, które ich nie używają, więc tylko ostrzeżenie.
if(NOT EXISTS "${DS_PROTOCOL_DIR}/samples")
    message(WARNING "Brak próbek protokołu w ${DS_PROTOCOL_DIR}/samples. "
        "Testy modelu nie przejdą. Podaj katalog protocol/ daemona: "
        "-DDS_PROTOCOL_DIR=<ścieżka do daemona>/protocol")
endif()

# Definicja platformy trafia też do LVGL (lv_conf.h wybiera po niej sterowniki).
if(DS_PLATFORM STREQUAL "web")
    add_compile_definitions(DS_PLATFORM_WEB=1)
else()
    add_compile_definitions(DS_PLATFORM_HOST=1)
endif()

# Testy host: ASan i UBSan dla całego kodu, łącznie z zależnościami.
# Błąd UBSan przerywa program, więc test pada zamiast tylko ostrzec.
if(DS_PLATFORM STREQUAL "host")
    add_compile_options(-fsanitize=address,undefined -fno-sanitize-recover=all
                        -fno-omit-frame-pointer -g)
    add_link_options(-fsanitize=address,undefined)
endif()

# Web: nagłówki SDL2 z portów Emscriptena dla LVGL (sterownik SDL) i naszych źródeł.
# CONFIG_LV_USE_SDL zostaje puste, więc CMake LVGL nie szuka SDL2 w systemie.
if(DS_PLATFORM STREQUAL "web")
    add_compile_options(-sUSE_SDL=2)
endif()

include(cmake/deps.cmake)

# Ostre flagi tylko dla naszych źródeł; ostrzeżenia LVGL, cJSON i Unity nie są błędami.
function(ds_strict target)
    set_target_properties(${target} PROPERTIES
        C_STANDARD 11 C_STANDARD_REQUIRED ON C_EXTENSIONS OFF)
    target_compile_options(${target} PRIVATE -Wall -Wextra -Werror -Wshadow)
endfunction()

# --- Platforma -----------------------------------------------------------

if(DS_PLATFORM STREQUAL "host")
    add_library(ds_platform STATIC src/platform/host/ds_platform_host.c)
else()
    add_library(ds_platform STATIC src/platform/web/ds_platform_web.c)
endif()
# Zadanie 8: sieć web (WebSocket i fetch); na host atrapa w tests/support.
if(DS_PLATFORM STREQUAL "web")
    target_sources(ds_platform PRIVATE src/platform/web/ds_net_web.c)
endif()
target_include_directories(ds_platform PUBLIC src/platform)
ds_strict(ds_platform)

# --- ds_core: model, app, ui, assets, main (bez platformy) -----------------
# Lista źródeł jest wspólna z firmware ESP: cmake/ds_sources.cmake ustawia
# DS_CORE_SOURCES (ścieżki bezwzględne) i DS_CORE_INCLUDE_DIRS.

include(${CMAKE_CURRENT_LIST_DIR}/cmake/ds_sources.cmake)

add_library(ds_core STATIC ${DS_CORE_SOURCES})
ds_strict(ds_core)
target_include_directories(ds_core PUBLIC ${DS_CORE_INCLUDE_DIRS})
target_link_libraries(ds_core PUBLIC lvgl cjson ds_platform)

# --- Web: jeden plik build-web/index.html z wbudowanym JS i WASM -------------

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
        # wasm-opt z emsdk 6.0.11 (binaryen) wywala się losowo (SIGSEGV, SIGILL,
        # SIGFPE) przy kilku wątkach na tym module (sprawdzone na maszynie deweloperskiej, optymalizacja
        # -Os do -O3). Jeden wątek jest stabilny, a moduł mały.
        RULE_LAUNCH_LINK "${CMAKE_COMMAND} -E env BINARYEN_CORES=1")
    target_link_options(ds_web PRIVATE
        -sUSE_SDL=2 -sALLOW_MEMORY_GROWTH=1 -sINITIAL_MEMORY=67108864
        -sSTACK_SIZE=1048576
        -sFETCH=1 -lwebsocket.js -sSINGLE_FILE=1
        "SHELL:--shell-file ${DS_WEB_SHELL}")
    # Zadanie 8: emscripten_fetch bez IndexedDB (nic poza pamięcią programu).
    target_link_options(ds_web PRIVATE -sFETCH_SUPPORT_INDEXEDDB=0)
endif()

# --- Testy host ----------------------------------------------------------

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

    # Zbiorczy cel: cmake --build build-host --target ds_tests buduje wszystkie testy.
    add_custom_target(ds_tests)

    # Jeden plik tests/<name>.c to jeden program Unity i jeden test CTest.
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

    # Model i parser protokołu (zadanie 4).
    target_sources(ds_test_support PRIVATE tests/support/ds_samples.c)
    ds_add_test(test_text)
    ds_add_test(test_time)
    ds_add_test(test_model)
    ds_add_test(test_proto)
    ds_add_test(test_proto_fuzz)

    # Zadanie 5: zasoby, motyw i wspólne widgety.
    ds_add_test(test_widgets)

    # Zadanie 8: połączenie, akcje i HTTP (atrapa sieci).
    target_sources(ds_test_support PRIVATE tests/support/ds_fake_net.c)
    ds_add_test(test_actions)
    ds_add_test(test_app)

    # Zadanie 9: powłoka ekranu.
    ds_add_test(test_ui_shell)

    # Zadanie 10: ekrany Start, Komunikacja i Praca.
    ds_add_test(test_screens_a)

    # Zadanie 11: ekrany Claude, Muzyka i Makra.
    ds_add_test(test_screens_b)
    target_compile_definitions(test_screens_b PRIVATE
        DS_FIXTURE_DIR="${CMAKE_SOURCE_DIR}/tests/fixtures")

    # Macro board E1: nazwy ikon i kolorów makr z protocol/macro_icons.json.
    ds_add_test(test_macro_look)

    # Wspólny start ekranu (ds_main_start).
    ds_add_test(test_main)

    # E1 (statystyki komputera): ikony, formaty i punkty wykresów tematu system.
    ds_add_test(test_system)

    # E2 (statystyki komputera): ekran Komputer.
    ds_add_test(test_scr_system)

    # Discord E1: łączenie list chat i discord, licznik Chat na pasku.
    ds_add_test(test_chats)

    # Zadanie E3: okładka bez bufora całego obrazu. Własna kopia ds_art.c z małym
    # limitem PNG (64×64); jej symbole mają pierwszeństwo przed ds_art.o z ds_core.
    ds_add_test(test_art)
    target_sources(test_art PRIVATE src/ui/ds_art.c)
    target_compile_definitions(test_art PRIVATE
        DS_FIXTURE_DIR="${CMAKE_SOURCE_DIR}/tests/fixtures"
        DS_ART_MAX_PNG_PIXELS=4096u)

    # E1: ramki łącza USB (próbki samples/usb/frames.json, hex z próbek).
    target_sources(ds_test_support PRIVATE tests/support/ds_hex.c)
    ds_add_test(test_link_frame)

    # E2: łącze USB z atrapą portu. ds_net_usb.c (firmware) wkompilowany w ten test:
    # jego ds_net_* mają pierwszeństwo przed atrapą sieci z ds_test_support.
    target_sources(ds_test_support PRIVATE tests/support/ds_fake_port.c)
    ds_add_test(test_link)
    target_sources(test_link PRIVATE src/link/ds_net_usb.c)
endif()
