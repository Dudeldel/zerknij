/*
 * Port łącza USB na ESP: natywny USB-Serial-JTAG (GPIO19/20, /dev/ttyACM*
 * po stronie komputera, 303a:1001) jako ds_link_port_t.
 *
 * Odbiór: zadanie FreeRTOS czyta sterownik i przekazuje bajty przez StreamBuffer
 * (512 KiB w PSRAM) do read(), które woła ds_link_poll w pętli UI. Bajty, które
 * się w nim nie zmieszczą, giną (sterownik nie wstrzymuje komputera); zgłasza
 * to overflowed() i ds_link zamyka łącze kodem 1011. Zapis: write()
 * bez czekania prosto do bufora nadawczego sterownika. Cała logika łącza zostaje
 * w jednym zadaniu (uwaga 13 planu).
 */
#ifndef DS_USB_PORT_H
#define DS_USB_PORT_H

#include <stdbool.h>

/*
 * Instaluje sterownik (bufory RX i TX po 16 KiB), tworzy StreamBuffer i zadanie
 * odbioru, potem ds_link_init(port, wersja aplikacji, esp_random()). Woła je
 * pętla UI przed ds_main_start. false przy błędzie: łącze zostaje bez portu
 * (ekran pokazuje brak połączenia).
 */
bool ds_usb_port_start(void);

#endif /* DS_USB_PORT_H */
