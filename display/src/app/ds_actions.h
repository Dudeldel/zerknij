/*
 * Akcje daemona: budowanie wiadomości `action` i kolejka oczekujących na
 * wynik (limity czasu, anulowanie). Bez sieci i bez LVGL.
 */
#ifndef DS_ACTIONS_H
#define DS_ACTIONS_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "model/ds_proto.h"

/* Najwięcej akcji czekających jednocześnie na wynik. */
#define DS_PENDING_MAX 32
/* Bufor na id akcji ("a<numer>"). */
#define DS_ACTION_ID_CAP 16
/* Bufor na nazwę akcji (np. "calendar.join"). */
#define DS_ACTION_NAME_CAP 48

/*
 * Buduje {"v":1,"type":"action","id":…,"name":…,"params":…} w buf.
 * params_json NULL daje {}; inaczej musi to być obiekt JSON (wstawiany bez
 * zmian). id i name tylko z [A-Za-z0-9._-]. Zwraca długość bez NUL albo -1
 * (za mały bufor albo złe wejście; wtedy buf pusty, jeśli cap > 0).
 */
int ds_action_build(char *buf, size_t cap, const char *id, const char *name,
                    const char *params_json);

/*
 * Wynik akcji dla wołającego: res ważny tylko w trakcie wywołania
 * (res->result_json zwalnia właściciel wyniku, nie cb).
 */
typedef void (*ds_action_cb)(void *user, const ds_action_result_t *res);

typedef struct {
    bool used;
    char id[DS_ACTION_ID_CAP];
    char name[DS_ACTION_NAME_CAP];
    uint32_t deadline_ms;
    ds_action_cb cb;
    void *user;
} ds_pending_entry_t;

/* Kolejka oczekujących; zerowa struktura (albo ds_pending_init) jest pusta. */
typedef struct {
    ds_pending_entry_t items[DS_PENDING_MAX];
} ds_pending_t;

void ds_pending_init(ds_pending_t *q);

/* Liczba oczekujących. */
size_t ds_pending_count(const ds_pending_t *q);

/*
 * Dodaje oczekującą akcję. false: kolejka pełna, id puste, za długie albo już
 * oczekujące, name za długie. cb może być NULL (wynik bez odbiorcy).
 */
bool ds_pending_add(ds_pending_t *q, const char *id, const char *name, uint32_t deadline_ms,
                    ds_action_cb cb, void *user);

/*
 * Wynik od daemona: wpis z res->id znika, potem cb. false: nieznane id
 * (wynik zignorowany, także drugi wynik z tym samym id).
 */
bool ds_pending_resolve(ds_pending_t *q, const ds_action_result_t *res);

/* Usuwa wpis bez wywołania cb. false: nieznane id. */
bool ds_pending_cancel(ds_pending_t *q, const char *id);

/*
 * Wpisy z now_ms po terminie (now_ms > deadline_ms, odporne na zawinięcie
 * licznika) dostają błąd timeout „Brak odpowiedzi daemona”. Zwraca liczbę.
 */
size_t ds_pending_expire(ds_pending_t *q, uint32_t now_ms);

/* Wszystkie wpisy dostają błąd code/message (stałe). */
void ds_pending_fail_all(ds_pending_t *q, const char *code, const char *message);

/*
 * Wypełnia res błędem: id, ok = false, code, message, bez result_json.
 * Pomocnicze dla błędów zgłaszanych przez program (nie przez daemona).
 */
void ds_action_result_error(ds_action_result_t *res, const char *id, const char *code,
                            const char *message);

#endif /* DS_ACTIONS_H */
