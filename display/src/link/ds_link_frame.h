/*
 * Ramki łącza USB z daemonem (plan ekranu ESP, „Kontrakt łącza USB (wersja 1)”).
 *
 * Ramka przed kodowaniem: typ (1 B) | dane (N B) | CRC-32 (4 B, LE), CRC-32/ISO-HDLC
 * (jak zlib.crc32) z bajtów typ | dane. Całość w COBS (bloki do 254 B) w najkrótszym
 * zapisie: po pełnym bloku FF na samym końcu nie ma bloku 01. Po ramce bajt 0x00.
 * Liczby całkowite w danych są little-endian.
 *
 * Moduł bez LVGL i bez platformy: kompiluje się na hoście, w Emscriptenie i na ESP
 * (32 bity), więc długości to size_t, a pola protokołu mają stałą szerokość.
 */
#ifndef DS_LINK_FRAME_H
#define DS_LINK_FRAME_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define DS_LINK_MAGIC "DSKS"
#define DS_LINK_VERSION 1u

/* Najdłuższy tekst protokołu i najdłuższa okładka w ramce. */
#define DS_LINK_MAX_TEXT (256u * 1024u)
#define DS_LINK_MAX_ART (2u * 1024u * 1024u)
/* Limit danych dekodera ESP (ramki od daemona). */
#define DS_LINK_DEVICE_MAX_PAYLOAD (DS_LINK_MAX_ART + 1024u)

/* Wersja firmware w hello_device: ASCII 0x20–0x7E, 1–32 B. */
#define DS_LINK_FIRMWARE_MAX 32u

typedef enum {
    DS_LINK_HELLO_DEVICE = 0x01,
    DS_LINK_HELLO_REPLY = 0x02,
    DS_LINK_TEXT = 0x10,
    DS_LINK_ART_REQUEST = 0x20,
    DS_LINK_ART_REPLY = 0x21,
    DS_LINK_PING = 0x30,
    DS_LINK_PONG = 0x31,
    DS_LINK_END = 0x40
} ds_link_type_t;

/* Status w hello_reply. */
#define DS_LINK_HELLO_OK 0u
#define DS_LINK_HELLO_BUSY 1u
#define DS_LINK_HELLO_VERSION 2u

typedef enum {
    DS_LINK_ERR_TOO_LONG,
    DS_LINK_ERR_COBS,
    DS_LINK_ERR_SHORT,
    DS_LINK_ERR_CRC
} ds_link_err_t;

/* --- Kodowanie ------------------------------------------------------------ */

/* CRC-32/ISO-HDLC (zlib.crc32) z n bajtów. */
uint32_t ds_link_crc32(const uint8_t *p, size_t n);

/* Górne ograniczenie długości zakodowanej ramki z danymi payload_len B (z końcowym 0x00).
 * Przy długości, której nie da się zapisać w size_t, SIZE_MAX. */
size_t ds_link_encoded_max(size_t payload_len);

/* Ramka typu type z danymi payload (len B; przy len 0 payload może być NULL) do out.
 * Wynik: liczba bajtów razem z końcowym 0x00, 0 przy za małym cap. */
size_t ds_link_encode(uint8_t type, const uint8_t *payload, size_t len, uint8_t *out, size_t cap);

/* --- Dekoder strumienia --------------------------------------------------- */

/*
 * Odbiorca wyników dekodera. frame dostaje typ (także nieznany, ocenia go łącze)
 * i dane ważne tylko do powrotu z wywołania. Wywołania nie mogą wołać funkcji
 * ds_link_decoder_* tego samego dekodera. Puste wskaźniki funkcji są pomijane.
 */
typedef struct {
    void (*frame)(void *user, uint8_t type, const uint8_t *payload, size_t len);
    void (*error)(void *user, ds_link_err_t err);
    void *user;
} ds_link_sink_t;

/*
 * Dekoder odcinków między bajtami 0x00. Pola są prywatne (w nagłówku tylko po to,
 * żeby dekoder mógł leżeć w strukturze wołającego, a testy sprawdzić pamięć).
 * Bufor odcinka na stercie rośnie do max_segment; po odcinku większym niż 64 KiB
 * jest zwalniany. Bajty odcinka za długiego nie są przechowywane.
 */
typedef struct {
    uint8_t *buf;       /* odcinek w trakcie albo NULL */
    size_t len;         /* bajty odcinka w buf */
    size_t cap;         /* rozmiar buf */
    size_t max_payload; /* limit danych M */
    size_t max_segment; /* M + 5 + ceil((M + 5) / 254) + 1 */
    bool discarding;    /* odrzucanie reszty za długiego odcinka do 0x00 */
} ds_link_decoder_t;

/* Dekoder z limitem danych max_payload (M). false przy braku pamięci albo limicie,
 * którego długość odcinka nie mieści się w size_t (dekoder wtedy wyzerowany). */
bool ds_link_decoder_init(ds_link_decoder_t *d, size_t max_payload);
/* Zwalnia bufor i zeruje dekoder. Można wołać wielokrotnie. */
void ds_link_decoder_free(ds_link_decoder_t *d);
/* Porzuca niedokończony odcinek (np. przy nowym połączeniu), limit bez zmian. */
void ds_link_decoder_reset(ds_link_decoder_t *d);

/*
 * Kolejny kawałek strumienia. Kontrole odcinka w kolejności kontraktu: pusty pomijany,
 * za długi too_long (od razu po przekroczeniu, bez czekania na 0x00), cobs, short,
 * crc, za dużo danych too_long. Wynik nie zależy od podziału strumienia na kawałki.
 * Brak pamięci na wzrost bufora też daje too_long (odcinek odrzucony do 0x00).
 */
void ds_link_decoder_feed(ds_link_decoder_t *d, const uint8_t *data, size_t len,
                          const ds_link_sink_t *sink);

/* --- Układ danych ----------------------------------------------------------- */

/* Dane hello_device: "DSKS", DS_LINK_VERSION, attempt (u32), firmware.
 * 0 przy za małym cap albo firmware spoza ASCII 0x20–0x7E lub długości 1–32 B. */
size_t ds_link_put_hello_device(uint8_t *out, size_t cap, uint32_t attempt, const char *firmware);

/* u32 little-endian (art_request, pong). */
void ds_link_put_u32(uint8_t out[4], uint32_t v);

/* hello_reply: dokładnie 5 B (status u8, numer próby u32). */
bool ds_link_get_hello_reply(const uint8_t *p, size_t n, uint8_t *status, uint32_t *attempt);

/* Dokładnie 4 B: ping, pong, art_request. */
bool ds_link_get_u32(const uint8_t *p, size_t n, uint32_t *v);

/* end: dokładnie 2 B (kod u16). */
bool ds_link_get_end(const uint8_t *p, size_t n, uint16_t *code);

/* Odpowiedź z okładką. data wskazuje w p (ważne tak długo jak p). */
typedef struct {
    uint32_t seq;
    uint16_t status;
    char type[16]; /* zakończony NUL */
    const uint8_t *data;
    size_t len;
} ds_link_art_reply_t;

/*
 * art_reply: numer u32, status u16, długość typu u8, typ, bajty obrazu. Zły układ (false):
 * mniej niż 7 B, typ ucięty, dłuższy niż 15 znaków albo spoza ASCII 0x20–0x7E, poza
 * statusem 200 niepusty typ albo dane, przy 200 więcej niż DS_LINK_MAX_ART B obrazu.
 */
bool ds_link_get_art_reply(const uint8_t *p, size_t n, ds_link_art_reply_t *out);

#endif /* DS_LINK_FRAME_H */
