# Zależności zewnętrzne pobierane przez FetchContent z przypiętymi tagami.
# Pobrane źródła lądują w build-*/_deps, nigdy w repo.

include(FetchContent)

# LVGL: budowany własnym CMake LVGL, bez przykładów, dem i ThorVG.
# Wartości w cache z FORCE, bo CMake LVGL deklaruje je przez option() i set(CACHE).
set(LV_BUILD_CONF_PATH "${CMAKE_SOURCE_DIR}/src/lv_conf.h" CACHE PATH "" FORCE)
set(CONFIG_LV_BUILD_EXAMPLES OFF CACHE BOOL "" FORCE)
set(CONFIG_LV_BUILD_DEMOS OFF CACHE BOOL "" FORCE)
set(CONFIG_LV_USE_THORVG OFF CACHE BOOL "" FORCE)
set(CONFIG_LV_USE_THORVG_INTERNAL OFF CACHE BOOL "" FORCE)
set(LV_BUILD_INSTALL OFF CACHE BOOL "" FORCE)

FetchContent_Declare(lvgl
    GIT_REPOSITORY https://github.com/lvgl/lvgl.git
    GIT_TAG v9.6.0
    GIT_SHALLOW TRUE)

# cJSON i Unity to pojedyncze pliki .c: pobieramy same źródła (SOURCE_SUBDIR
# bez CMakeLists.txt) i budujemy własne cele, bez ich skryptów CMake.
FetchContent_Declare(cjson
    GIT_REPOSITORY https://github.com/DaveGamble/cJSON.git
    GIT_TAG v1.7.19
    GIT_SHALLOW TRUE
    SOURCE_SUBDIR _bez_cmake)

FetchContent_MakeAvailable(lvgl cjson)

# CMake LVGL dodaje katalog lv_conf.h (src/) jako SYSTEM include dla użytkowników
# biblioteki. Nasze nagłówki z src/ byłyby wtedy nagłówkami systemowymi, bez
# ostrzeżeń. LV_CONF_PATH jest bezwzględna, więc ten katalog nie jest potrzebny.
foreach(_prop INTERFACE_INCLUDE_DIRECTORIES INTERFACE_SYSTEM_INCLUDE_DIRECTORIES)
    get_target_property(_dirs lvgl ${_prop})
    if(_dirs)
        list(FILTER _dirs EXCLUDE REGEX "^\\$<BUILD_INTERFACE:${CMAKE_SOURCE_DIR}/src>$")
        set_target_properties(lvgl PROPERTIES ${_prop} "${_dirs}")
    endif()
    # Zmiana w CMake LVGL może zmienić postać wpisu: wtedy filtr przestałby działać po cichu.
    get_target_property(_dirs lvgl ${_prop})
    if(_dirs MATCHES "${CMAKE_SOURCE_DIR}/src(>|;|$)")
        message(FATAL_ERROR "Katalog ${CMAKE_SOURCE_DIR}/src nadal w ${_prop} celu lvgl: "
            "popraw filtr w cmake/deps.cmake")
    endif()
endforeach()

add_library(cjson STATIC ${cjson_SOURCE_DIR}/cJSON.c)
target_include_directories(cjson SYSTEM PUBLIC ${cjson_SOURCE_DIR})

if(DS_PLATFORM STREQUAL "host")
    FetchContent_Declare(unity
        GIT_REPOSITORY https://github.com/ThrowTheSwitch/Unity.git
        GIT_TAG v2.7.0
        GIT_SHALLOW TRUE
        SOURCE_SUBDIR _bez_cmake)
    FetchContent_MakeAvailable(unity)

    add_library(unity STATIC ${unity_SOURCE_DIR}/src/unity.c)
    target_include_directories(unity SYSTEM PUBLIC ${unity_SOURCE_DIR}/src)
    # fflush(stdout) po każdym teście i na końcu: linia FAIL trafia na wyjście
    # przed raportem LeakSanitizera, który kończy proces bez opróżnienia buforów.
    target_compile_definitions(unity PUBLIC UNITY_USE_FLUSH_STDOUT)
endif()
