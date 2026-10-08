/*
 * Powiadomienia (część singletonu ds_ui): kafelek wysuwany z góry
 * (200 ms) na 5 s, kolejka najwyżej 10 oczekujących (przy przepełnieniu
 * odrzucane najstarsze). Błąd (4 s) i „Cofnij” (5 s) pokazują się od razu,
 * a wyparte powiadomienie wraca na początek kolejki.
 */
#ifndef DS_TOAST_H
#define DS_TOAST_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "lvgl.h"
#include "model/ds_proto.h"

#define DS_TOAST_QUEUE_MAX 10
#define DS_TOAST_SLIDE_MS 200u
#define DS_TOAST_EVENT_MS 5000u
#define DS_TOAST_ERROR_MS 4000u
#define DS_TOAST_UNDO_MS 5000u
#define DS_TOAST_INFO_MS 3000u

/* Kafelek na parent (na wierzchu); bez powiadomień do ds_toast_set_enabled(true). */
void ds_toast_init(lv_obj_t *parent);

/* Wyłączone (blokada, brak połączenia): czyści kolejkę i ukrywa kafelek, nowe pomija. */
void ds_toast_set_enabled(bool enabled);

/* Powiadomienie o zdarzeniu (session.changed i nieznane pomijane). */
void ds_toast_event(const ds_event_t *ev);

/* Czerwony kafelek z komunikatem na 4 s. */
void ds_toast_error(const char *message);

/*
 * Informacja po dotknięciu (np. „Odświeżanie…”, „Otwarto spotkanie”): ikona
 * i nagłówek źródła tematu topic (nazwa z protokołu), tekst; od razu, na 3 s.
 * Wyparta przez błąd albo „Cofnij” już nie wraca; pokazane „Cofnij” wraca
 * po niej z resztą swojego czasu.
 */
void ds_toast_info(const char *topic, const char *text);

/*
 * Kafelek z tekstem i przyciskiem „Cofnij” na 5 s; dotknięcie woła
 * on_undo(user). Po zniknięciu, wyparciu albo blokadzie on_undo nie jest wołane.
 */
void ds_toast_undo(const char *text, void (*on_undo)(void *), void *user);

/* Usuwa pokazany kafelek i oczekujące. */
void ds_toast_clear(void);

/* Upływ czasu: koniec pokazu i następny z kolejki. */
void ds_toast_tick(uint32_t now_ms);

/* Liczba oczekujących (bez pokazanego). */
size_t ds_toast_queue_len(void);

/* Pokazany kafelek albo NULL. */
lv_obj_t *ds_toast_current(void);

#endif /* DS_TOAST_H */
