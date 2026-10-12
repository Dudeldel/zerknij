# main component: the board (RGB panel, CH422G, GT911), ESP platform, USB link
# port, LVGL allocator in PSRAM and the UI loop.
idf_component_register(
    SRCS
        "main_esp.c"
        "ds_board.c"
        "ds_platform_esp.c"
        "ds_usb_port.c"
        "ds_lv_mem_esp.c"
    INCLUDE_DIRS "."
    REQUIRES ds_core
    PRIV_REQUIRES
        esp_lcd
        esp_driver_gpio
        esp_driver_i2c
        esp_driver_usb_serial_jtag
        esp_timer
        esp_app_format
        esp_psram
        heap
        espressif__esp_lcd_touch_gt911
    LDFRAGMENTS "linker.lf"
    # ds_core (and LVGL through LV_STDLIB_CUSTOM) calls functions from here: ds_platform_*
    # and lv_*_core. The whole archive, so that the library order when linking
    # does not matter.
    WHOLE_ARCHIVE)

# Warnings as errors like for our sources in host and web, but C11 with
# GNU extensions (-std=gnu11 instead of -std=c11) and without restoring the
# warnings disabled by ESP-IDF: the ESP-IDF headers (xt_utils.h, FreeRTOS)
# use GNU asm and have unused parameters in inline functions. The full flags
# (DS_STRICT_ESP_FLAGS) are used by the shared code in ds_core.
target_compile_options(${COMPONENT_LIB} PRIVATE -std=gnu11 -Wall -Wextra -Werror -Wshadow)
