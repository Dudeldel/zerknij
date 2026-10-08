/*
 * Czas lokalny dla dowolnej chwili (epoch) na ekranach.
 *
 * Przesunięcie strefy pochodzi z clock.iso w modelu (strefa daemona; działa
 * też bez bazy stref, np. na ESP), bez localtime i TZ. "Dziś" względem
 * ds_platform_epoch. Ograniczenie: przesunięcie bieżące, więc godzina po
 * drugiej stronie zmiany czasu (DST) wychodzi o godzinę obok.
 */
#ifndef DS_FMT_H
#define DS_FMT_H

#include <stddef.h>
#include <stdint.h>

#include "model/ds_model.h"

/*
 * Przesunięcie czasu lokalnego względem UTC w sekundach z m->clock.iso
 * (końcówka "Z" albo "±HH:MM", do ±18 h). Brak modelu, pusty albo błędny
 * clock.iso: 0 (UTC).
 */
int32_t ds_fmt_offset_s(const ds_model_t *m);

/* "HH:MM" czasu lokalnego (off z ds_fmt_offset_s); epoch 0 (brak) daje "—". */
void ds_fmt_hhmm(int64_t epoch, int32_t off, char out[8]);

/*
 * Dzień i godzina: "dziś 13:20", "jutro 10:00", "czw 10:00" (skrót dnia
 * tygodnia), dalej niż tydzień albo w przeszłości "06.10 10:00"; 0 daje "—".
 */
void ds_fmt_day_hhmm(int64_t epoch, int32_t off, char *out, size_t cap);

/* Krótko: dziś "HH:MM", innego dnia "DD.MM HH:MM"; 0 daje "—". */
void ds_fmt_when(int64_t epoch, int32_t off, char *out, size_t cap);

/* Liczba z precyzją decimals (0–2) i przecinkiem dziesiętnym, np. "3,87". */
void ds_fmt_decimal(double value, int decimals, char *out, size_t cap);

/*
 * Polska odmiana rzeczownika po liczbie: one dla 1; few, gdy n % 10 w 2–4
 * i n % 100 poza 12–14; many w pozostałych przypadkach (także 0).
 * Np. ds_fmt_plural(n, "makro", "makra", "makr").
 */
const char *ds_fmt_plural(uint32_t n, const char *one, const char *few, const char *many);

/*
 * Rozmiar w potęgach 1024 z jednostką B, kB, MB, GB albo TB (największą, w której
 * wartość jest ≥ 1): "0 B", "1,5 kB", "32,0 GB", "125 GB". B to liczba całkowita,
 * wyżej jedna cyfra po przecinku, gdy wartość zaokrąglona do 0,1 jest mniejsza niż
 * 100, inaczej liczba całkowita (połówki w górę). Za mały bufor daje ucięty tekst
 * z NUL; cap 0 i out NULL nic nie robią.
 */
void ds_fmt_bytes(uint64_t bytes, char *out, size_t cap);

/*
 * "{used} / {total} {jednostka}", np. "15,0 / 32,0 GB". Jednostka z total (jak
 * w ds_fmt_bytes), każda z dwóch liczb z regułą cyfr z ds_fmt_bytes.
 */
void ds_fmt_bytes_pair(uint64_t used, uint64_t total, char *out, size_t cap);

/*
 * Przepustowość: "{n} B/s" poniżej 1024, wyżej kB/s, MB/s, GB/s (potęgi 1024),
 * jedna cyfra po przecinku, gdy wartość zaokrąglona do 0,1 jest mniejsza niż 10,
 * inaczej liczba całkowita. DS_SYSTEM_NONE i wartości ujemne dają "—".
 */
void ds_fmt_rate(int32_t bytes_per_s, char *out, size_t cap);

#endif /* DS_FMT_H */
