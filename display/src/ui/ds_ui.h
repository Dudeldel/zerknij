/*
 * Powłoka ekranu (singleton ds_ui): pasek, karuzela ekranów, powiadomienia,
 * okna i warstwa blokady.
 *
 * Wszystkie obiekty leżą na aktywnym ekranie wyświetlacza (bez lv_layer_top),
 * więc zrzut ekranu obejmuje całość. Moduły ds_bar, ds_carousel, ds_toast,
 * ds_modal i ds_locked to części tego singletonu: ds_ui_init zeruje ich stan.
 *
 * Prywatność: poza stanem active i bez połączenia widać tylko warstwę
 * blokady (zegar); pasek i karuzela są ukryte, okno zamknięte, a kolejka
 * powiadomień wyczyszczona.
 */
#ifndef DS_UI_H
#define DS_UI_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "lvgl.h"
#include "model/ds_model.h"
#include "model/ds_proto.h"

/* Wymiary: pasek u góry, pod nim kafle karuzeli, na dole pasek ekranów (ikony). */
#define DS_UI_SCREEN_W 800
#define DS_UI_SCREEN_H 480
#define DS_UI_BAR_H 44
#define DS_UI_NAV_H 40
#define DS_UI_TILE_H (DS_UI_SCREEN_H - DS_UI_BAR_H - DS_UI_NAV_H)

/* Karuzela: przejście co 15 s, dotyk wstrzymuje przewijanie na 60 s. */
#define DS_UI_AUTO_ADVANCE_MS 15000u
#define DS_UI_TOUCH_PAUSE_MS 60000u

typedef enum {
    DS_SCR_START,
    DS_SCR_COMM,
    DS_SCR_WORK,
    DS_SCR_CLAUDE,
    DS_SCR_SYSTEM,
    DS_SCR_MUSIC,
    DS_SCR_MACROS,
    DS_SCR__COUNT
} ds_screen_t;

/* Zgodne z ds_action_cb i ds_http_cb z warstwy app (zadanie 8). */
typedef void (*ds_ui_action_cb_t)(void *user, const ds_action_result_t *res);
typedef void (*ds_ui_http_cb_t)(void *user, int status, const uint8_t *data, size_t len,
                                const char *content_type);

/* Zależności od warstwy app (ds_app_action, ds_app_cancel, ds_app_fetch_art); testy podają atrapy. */
typedef struct {
    uint32_t (*action)(const char *name, const char *params_json, ds_ui_action_cb_t cb,
                       void *user);
    void (*cancel)(uint32_t action_id);
    bool (*fetch_art)(ds_ui_http_cb_t cb, void *user);
} ds_ui_deps_t;

/*
 * Ekran karuzeli: create raz na kaflu (800×DS_UI_TILE_H), update przy zmianie
 * tematów z maski topics (bity DS_TOPIC_BIT). update dostaje też tematy
 * wyczyszczone przy blokadzie i rozłączeniu, więc ma wtedy usunąć treść.
 */
typedef struct {
    void (*create)(lv_obj_t *tile);
    void (*update)(const ds_model_t *m, uint32_t changed);
    uint32_t topics;
} ds_screen_ops_t;

/*
 * Tworzy powłokę na aktywnym ekranie disp (jeden kontener na całym
 * ekranie). Wymaga wcześniejszego ds_theme_init(disp). deps kopiowane; NULL
 * albo puste pola: akcje kończą się od razu błędem unavailable. Na starcie
 * bez połączenia (warstwa „Brak połączenia z daemonem”). Drugie wywołanie
 * bez lv_deinit usuwa poprzednią powłokę.
 *
 * Kolejność w programie (zadanie 12): ds_theme_init, ds_ui_init,
 * ds_app_set_listener, ds_app_init. Listener ds_app przeżywa ds_app_init,
 * więc kolejność ds_app_set_listener i ds_app_init jest dowolna, ale
 * ds_ui_init przed nimi: pierwsze zgłoszenia (on_connection(false) przy
 * nieudanej próbie) trafiają wtedy do gotowej powłoki. Listener woła
 * ds_ui_model_changed(ds_app_model(), changed), ds_ui_event
 * i ds_ui_connection.
 */
void ds_ui_init(lv_display_t *disp, const ds_ui_deps_t *deps);

/* Model po zmianie (wskaźnik zapamiętany: model żyje dłużej niż UI). */
void ds_ui_model_changed(const ds_model_t *m, uint32_t changed);

/* Zdarzenie daemona: powiadomienie (tylko w stanie active z połączeniem). */
void ds_ui_event(const ds_event_t *ev);

/* Stan połączenia z daemonem; false pokazuje warstwę „Brak połączenia z daemonem”. */
void ds_ui_connection(bool connected);

/*
 * Napis warstwy braku połączenia zamiast „Brak połączenia z daemonem”
 * (NULL przywraca domyślny), np. przy braku tokenu w adresie. Po ds_ui_init:
 * nowa powłoka zaczyna od napisu domyślnego.
 */
void ds_ui_set_offline_text(const char *text);

/* Błąd do pokazania (czerwony kafelek), np. błąd akcji. */
void ds_ui_error(const char *message);

/*
 * Rejestr ekranów: ops (pamięć statyczna wołającego) albo NULL (kafel
 * z nazwą ekranu). Rejestracja przed ds_ui_init albo po nim (wtedy kafel
 * jest tworzony od nowa). Rejestr przeżywa ds_ui_init.
 */
void ds_ui_register_screen(ds_screen_t s, const ds_screen_ops_t *ops);

/* Przewija karuzelę na ekran s. */
void ds_ui_show_screen(ds_screen_t s, bool anim);

/* Ekran aktywny w karuzeli. */
ds_screen_t ds_ui_current_screen(void);

/* Powłoka istnieje (false przed ds_ui_init i po lv_deinit). */
bool ds_ui_alive(void);

/* Ostatni model z ds_ui_model_changed (NULL przed pierwszym). */
const ds_model_t *ds_ui_model(void);

/* Polska nazwa ekranu (Start, Komunikacja, …). */
const char *ds_ui_screen_name(ds_screen_t s);

/* Ikona ekranu (DS_ICON_*, znak ds_icons_24/32) i jej kolor (DS_C_*). */
const char *ds_ui_screen_icon(ds_screen_t s);
uint32_t ds_ui_screen_color(ds_screen_t s);

/* --- Dla ekranów: akcje przez zależności --------------------------------- */

/* Jak ds_app_action: 0 i od razu cb z błędem unavailable, gdy nie da się wysłać. */
uint32_t ds_ui_action(const char *name, const char *params_json, ds_ui_action_cb_t cb, void *user);
void ds_ui_cancel(uint32_t action_id);
bool ds_ui_fetch_art(ds_ui_http_cb_t cb, void *user);

/*
 * Komunikat błędu akcji do ds_toast_error: error_message z daemona albo
 * (poza active daemon go nie przysyła) tekst stały.
 */
const char *ds_ui_action_error_text(const ds_action_result_t *res);

/* --- Dla ekranów: temat niedostępny --------------------------------------- */

typedef enum {
    DS_VIEW_DATA,        /* ok: zwykłe dane */
    DS_VIEW_STALE,       /* stale: dane i ds_stale_mark_create przy tytule */
    DS_VIEW_UNAVAILABLE, /* error, disabled: ds_ui_unavailable_card */
    DS_VIEW_EMPTY        /* brak stanu albo redacted: bez treści */
} ds_topic_view_t;

ds_topic_view_t ds_ui_topic_view(const ds_model_t *m, ds_topic_t t);

/*
 * Szara karta tematu niedostępnego: przy error komunikat error.message,
 * przy disabled „Wyłączone w configu”. Dla innych stanów NULL.
 */
lv_obj_t *ds_ui_unavailable_card(lv_obj_t *parent, const ds_model_t *m, ds_topic_t t,
                                 const char *title);

/* Data po polsku z tematu clock, np. „wtorek, 6 października”; pusty, gdy brak. */
void ds_ui_format_date(char *out, size_t cap, const ds_clock_t *clock);

#endif /* DS_UI_H */
