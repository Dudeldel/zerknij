# Komponent main: płytka (panel RGB, CH422G, GT911), platforma ESP, port USB
# łącza, alokator LVGL w PSRAM i pętla UI.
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
    # ds_core (i LVGL przez LV_STDLIB_CUSTOM) woła funkcje stąd: ds_platform_*
    # i lv_*_core. Całe archiwum, żeby kolejność bibliotek przy linkowaniu nie
    # miała znaczenia.
    WHOLE_ARCHIVE)

# Ostrzeżenia jako błędy jak dla naszych źródeł w host i web, ale C11 z
# rozszerzeniami GNU (-std=gnu11 zamiast -std=c11) i bez przywracania
# wyłączonych przez ESP-IDF ostrzeżeń: nagłówki ESP-IDF (xt_utils.h, FreeRTOS)
# używają asm z GNU i mają nieużywane parametry w funkcjach inline. Pełne flagi
# (DS_STRICT_ESP_FLAGS) ma kod wspólny w ds_core.
target_compile_options(${COMPONENT_LIB} PRIVATE -std=gnu11 -Wall -Wextra -Werror -Wshadow)
