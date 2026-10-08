/*
 * Port łącza USB na ESP (ds_usb_port.h). Logi tylko ze stałych, nigdy z bajtami
 * łącza. Konsola ESP jest na UART0, więc nic poza ramkami łącza nie trafia do
 * USB-Serial-JTAG.
 */
#include <stdatomic.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>

#include "driver/usb_serial_jtag.h"
#include "esp_app_desc.h"
#include "esp_heap_caps.h"
#include "esp_log.h"
#include "esp_random.h"
#include "freertos/FreeRTOS.h"
#include "freertos/idf_additions.h"
#include "freertos/stream_buffer.h"
#include "freertos/task.h"

#include "ds_usb_port.h"
#include "link/ds_link.h"
#include "link/ds_link_port.h"

static const char *TAG = "ds_usb";

/* Bufory sterownika (wewnętrzna DRAM, wymóg sterownika). */
#define DS_USB_DRIVER_BUF (16u * 1024u)
/* Między zadaniem odbioru a pętlą UI (PSRAM). Zapas na czas, gdy pętla UI
 * rysuje albo dekoduje okładkę i nie czyta (USB FS daje najwyżej ok. 1 MB/s,
 * więc ok. 0,5 s); ds_link_poll czyta najwyżej 256 KiB naraz. Bajty ponad to
 * giną i zamykają łącze (rx_task). */
#define DS_USB_STREAM_BYTES (512u * 1024u)
/* Odczyt sterownika na raz w zadaniu odbioru. */
#define DS_USB_RX_CHUNK 1024u
/* Zapis sterownika na raz. usb_serial_jtag_write_bytes przyjmuje całość albo
 * nic (bufor pierścieniowy), więc małe kawałki pozwalają zapełnić bufor
 * prawie do końca, a większy niż bufor nigdy by nie wszedł. */
#define DS_USB_TX_CHUNK 512u
#define DS_USB_RX_TASK_STACK 3072u
#define DS_USB_RX_TASK_PRIO 5
#define DS_USB_RX_TASK_CORE 0
/* Wersja firmware w hello_device: ASCII 0x20–0x7E, 1–32 B (kontrakt łącza). */
#define DS_USB_FW_MAX 32u

static StreamBufferHandle_t s_stream;
static uint8_t s_rx_buf[DS_USB_RX_CHUNK];
/* Zadanie odbioru zgubiło bajty (pełny s_stream); zeruje port_overflowed. */
static atomic_bool s_overflow;

static size_t port_write(const uint8_t *data, size_t len)
{
    size_t done = 0;
    while (done < len) {
        size_t n = len - done;
        if (n > DS_USB_TX_CHUNK) {
            n = DS_USB_TX_CHUNK;
        }
        int w = usb_serial_jtag_write_bytes(data + done, n, 0);
        if (w <= 0) {
            break;
        }
        done += (size_t)w;
    }
    return done;
}

static size_t port_read(uint8_t *buf, size_t cap)
{
    if (cap == 0u) {
        return 0;
    }
    return xStreamBufferReceive(s_stream, buf, cap, 0);
}

/*
 * Przerwanie USB-Serial-JTAG w ESP-IDF zawsze opróżnia FIFO i pomija wynik
 * zapisu do pierścienia sterownika: przy pełnym buforze bajty giną bez
 * wstrzymania nadawania komputera. Dlatego to zadanie nigdy nie czeka na
 * s_stream (pierścień sterownika opróżnia się na bieżąco), a bajtów, które się
 * nie zmieściły, nie da się odzyskać: znacznik s_overflow i ds_link_poll
 * zamyka łącze kodem 1011 (ds_app łączy się od nowa, nowy snapshot).
 * Znacznik jest ustawiany przed wysłaniem bajtów spoza luki, więc ds_link,
 * sprawdzając go po odczycie, nie przepuszcza ich do dekodera.
 */
static void rx_task(void *arg)
{
    (void)arg;
    for (;;) {
        int n = usb_serial_jtag_read_bytes(s_rx_buf, sizeof s_rx_buf, portMAX_DELAY);
        if (n <= 0) {
            continue;
        }
        size_t sent = xStreamBufferSend(s_stream, s_rx_buf, (size_t)n, 0);
        if (sent < (size_t)n) {
            atomic_store_explicit(&s_overflow, true, memory_order_release);
        }
    }
}

static bool port_overflowed(void)
{
    return atomic_exchange_explicit(&s_overflow, false, memory_order_acq_rel);
}

/* Wersja aplikacji (git describe albo PROJECT_VER) jako wersja firmware łącza:
 * znaki spoza 0x20–0x7E zamienione na '?', najwyżej 32 B, pusta to "unknown".
 * Inaczej ds_link_connect odmówiłby łączenia. */
static void firmware_version(char out[DS_USB_FW_MAX + 1u])
{
    const char *v = esp_app_get_description()->version;
    size_t n = 0;
    while (n < DS_USB_FW_MAX && v[n] != '\0') {
        unsigned char c = (unsigned char)v[n];
        out[n] = (c >= 0x20u && c <= 0x7Eu) ? (char)c : '?';
        n++;
    }
    out[n] = '\0';
    if (n == 0u) {
        memcpy(out, "unknown", sizeof "unknown");
    }
}

bool ds_usb_port_start(void)
{
    usb_serial_jtag_driver_config_t cfg = {
        .tx_buffer_size = DS_USB_DRIVER_BUF,
        .rx_buffer_size = DS_USB_DRIVER_BUF,
    };
    if (usb_serial_jtag_driver_install(&cfg) != ESP_OK) {
        ESP_LOGE(TAG, "usb_serial_jtag_driver_install failed");
        return false;
    }
    s_stream = xStreamBufferCreateWithCaps(DS_USB_STREAM_BYTES, 1, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (s_stream == NULL) {
        ESP_LOGE(TAG, "stream buffer alloc failed");
        return false;
    }
    if (xTaskCreatePinnedToCore(rx_task, "ds_usb_rx", DS_USB_RX_TASK_STACK, NULL, DS_USB_RX_TASK_PRIO, NULL,
                                DS_USB_RX_TASK_CORE) != pdPASS) {
        ESP_LOGE(TAG, "rx task create failed");
        return false;
    }

    static const ds_link_port_t port = {
        .write = port_write,
        .read = port_read,
        .overflowed = port_overflowed,
    };
    char fw[DS_USB_FW_MAX + 1u];
    firmware_version(fw);
    ds_link_init(&port, fw, esp_random());
    ESP_LOGI(TAG, "port ready");
    return true;
}
