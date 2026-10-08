/*
 * Aplikacja (singleton): połączenie z daemonem, ponawianie, model tematów,
 * akcje z limitami czasu i okładka. Bez LVGL; UI słucha przez listener.
 *
 * Prywatność (Review Focus 2): każde zamknięcie połączenia (także 4001)
 * i nieudane otwarcie natychmiast czyszczą treść modelu i sesję, więc
 * ds_model_active jest false aż do pierwszego snapshotu nowego połączenia.
 */
#ifndef DS_APP_H
#define DS_APP_H

#include <stdbool.h>
#include <stdint.h>

#include "app/ds_actions.h"
#include "model/ds_model.h"
#include "model/ds_proto.h"
#include "ds_net.h"

/* Limity czasu akcji (ms) i ponawianie połączenia (ms od zamknięcia). */
#define DS_ACTION_TIMEOUT_MS 35000u
#define DS_ACTION_MACRO_TIMEOUT_MS 600000u

/* Największa okładka (jak ART_MAX_BYTES w daemonie, api/media_art.py). */
#define DS_ART_MAX_BYTES (2u * 1024u * 1024u)

typedef struct {
    /* Zmienione tematy (maska DS_TOPIC_BIT), także po wyczyszczeniu treści. */
    void (*on_model)(uint32_t changed);
    /* Zdarzenie chwilowe; ev ważne tylko w trakcie wywołania. */
    void (*on_event)(const ds_event_t *ev);
    /*
     * Zmiana stanu połączenia: tylko przejścia względem ostatniego zgłoszenia.
     * Pierwsza nieudana próba od startu zgłasza false, kolejne nieudane
     * ponowienia już nie.
     */
    void (*on_connection)(bool connected);
} ds_app_listener_t;

/*
 * Start (albo restart w testach): pusty model, pierwsza próba połączenia.
 * Listener ustawiony wcześniej zostaje (także przy restarcie), więc
 * ds_app_set_listener przed ds_app_init dostaje też zgłoszenie z samego
 * startu. Pusty token (ds_platform_token): bez łączenia i bez ponowień,
 * on_connection(false) i jeden log; dotyczy tylko sieci z tokenem
 * (ds_net_needs_token). USB łączy się bez tokenu, z adresem "usb".
 */
void ds_app_init(void);

/* Co klatkę: ds_net_poll (USB: zdarzenia łącza), ponowienia połączenia
 * i limity czasu akcji. */
void ds_app_tick(void);

const ds_model_t *ds_app_model(void);

bool ds_app_connected(void);

/*
 * Wysyła akcję. Zwraca numer akcji (> 0) albo 0, gdy nie wysłano: wtedy cb
 * jest wołane od razu z błędem (unavailable bez połączenia, busy przy
 * DS_PENDING_MAX oczekujących, invalid_params przy złych parametrach).
 * Wynik przychodzi do cb dokładnie raz: od daemona, timeout po limicie
 * (35 s, macro.run 600 s) albo unavailable po rozłączeniu.
 *
 * Uwaga: cb może przyjść synchronicznie, jeszcze przed powrotem z
 * ds_app_action (wtedy zwracane jest 0), więc wołający nie może zakładać, że
 * ma już numer akcji. Z wnętrza cb nie wolno ponawiać tej samej akcji
 * (przy braku połączenia ponowienie od razu wywoła cb znowu, bez końca).
 */
uint32_t ds_app_action(const char *name, const char *params_json, ds_action_cb cb, void *user);

/* Anuluje oczekiwanie: wynik tej akcji nie trafi do cb. */
void ds_app_cancel(uint32_t action_id);

/* Listener jest kopiowany; NULL wyłącza powiadomienia. */
void ds_app_set_listener(const ds_app_listener_t *listener);

/*
 * Pobiera okładkę (GET /api/v1/media/art z tokenem, przez USB ds_http_get
 * z adresem "usb", czyli art_request łącza). false bez połączenia
 * albo poza active (wtedy cb niewywołane). Odpowiedź, która przyjdzie po
 * rozłączeniu albo poza active, jest odrzucana bez wywołania cb, więc user
 * musi żyć do wyniku albo do rozłączenia lub blokady (on_connection(false),
 * on_model z bitem sesji). Odpowiedź większa niż DS_ART_MAX_BYTES daje cb ze
 * statusem 0 bez danych.
 */
bool ds_app_fetch_art(ds_http_cb cb, void *user);

#endif /* DS_APP_H */
