# External dependencies fetched with FetchContent at pinned tags.
# Fetched sources land in build-*/_deps, never in the repo.

include(FetchContent)

# LVGL: built with LVGL's own CMake, without examples, demos and ThorVG.
# Cache values with FORCE, because LVGL's CMake declares them through option() and set(CACHE).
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

# cJSON and Unity are single .c files: we fetch just the sources (SOURCE_SUBDIR
# without a CMakeLists.txt) and build our own targets, without their CMake scripts.
FetchContent_Declare(cjson
    GIT_REPOSITORY https://github.com/DaveGamble/cJSON.git
    GIT_TAG v1.7.19
    GIT_SHALLOW TRUE
    SOURCE_SUBDIR _bez_cmake)

FetchContent_MakeAvailable(lvgl cjson)

# LVGL's CMake adds the lv_conf.h directory (src/) as a SYSTEM include for the
# library's users. Our headers from src/ would then be system headers, without
# warnings. LV_CONF_PATH is absolute, so this directory is not needed.
foreach(_prop INTERFACE_INCLUDE_DIRECTORIES INTERFACE_SYSTEM_INCLUDE_DIRECTORIES)
    get_target_property(_dirs lvgl ${_prop})
    if(_dirs)
        list(FILTER _dirs EXCLUDE REGEX "^\\$<BUILD_INTERFACE:${CMAKE_SOURCE_DIR}/src>$")
        set_target_properties(lvgl PROPERTIES ${_prop} "${_dirs}")
    endif()
    # A change in LVGL's CMake may change the form of the entry: then the filter would silently stop working.
    get_target_property(_dirs lvgl ${_prop})
    if(_dirs MATCHES "${CMAKE_SOURCE_DIR}/src(>|;|$)")
        message(FATAL_ERROR "Directory ${CMAKE_SOURCE_DIR}/src still in ${_prop} of the lvgl target: "
            "fix the filter in cmake/deps.cmake")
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
    # fflush(stdout) after every test and at the end: the FAIL line reaches the output
    # before the LeakSanitizer report, which ends the process without flushing buffers.
    target_compile_definitions(unity PUBLIC UNITY_USE_FLUSH_STDOUT)
endif()
