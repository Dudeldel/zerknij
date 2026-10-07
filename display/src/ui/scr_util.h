/*
 * Części wspólne ekranów karuzeli (Start, Komunikacja, Praca): akcje
 * przypięte do obiektów, nagłówki kart, wiersze list, panele z kartą
 * tematu niedostępnego i czas lokalny wydarzeń.
 */
#ifndef DS_SCR_UTIL_H
#define DS_SCR_UTIL_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "lvgl.h"
#include "model/ds_model.h"
#include "model/ds_proto.h"
#include "ui/ds_ui.h"

/* Margines kafla i odstęp między kartami. */
#define DS_SCR_PAD 14
#define DS_SCR_GAP 12

/* --- Akcje przypięte do obiektu -------------------------------------------- */

/* Wygląd obiektu w trakcie akcji. */
typedef enum {
    DS_SCR_BUSY_NONE,    /* bez zmian (np. odświeżenie tematu) */
    DS_SCR_BUSY_DISABLE, /* LV_STATE_DISABLED (wiersz, kafel) */
    DS_SCR_BUSY_BUTTON   /* ds_action_button_set_busy (kółko ładowania) */
} ds_scr_busy_t;

/* Wynik akcji; owner żyje (wynik dla usuniętego obiektu nie przychodzi). */
typedef void (*ds_scr_done_fn)(lv_obj_t *owner, const ds_action_result_t *res);

/*
 * Wysyła akcję przypiętą do owner (najwyżej jedna naraz na obiekt). Do
 * wyniku owner jest w trakcie (busy), a usunięcie owner anuluje akcję
 * (ds_ui_cancel w LV_EVENT_DELETE). Wynik może przyjść synchronicznie, przed
 * powrotem. done NULL: błąd trafia do ds_toast_error. false, gdy owner ma już
 * akcję w trakcie albo params_json jest NULL (wtedy nic nie wysłano).
 */
bool ds_scr_action(lv_obj_t *owner, ds_scr_busy_t busy, const char *name, const char *params_json,
                   ds_scr_done_fn done);

/* owner ma akcję w trakcie. */
bool ds_scr_action_pending(lv_obj_t *owner);

/* Anuluje akcję owner (bez wyniku) i zdejmuje stan „w trakcie”. */
void ds_scr_action_cancel(lv_obj_t *owner);

/* Błąd akcji jako czerwony kafelek; true przy sukcesie. */
bool ds_scr_check_result(const ds_action_result_t *res);

/*
 * Parametry {"k1":"v1"} albo {"k1":"v1","k2":"v2"} z cJSON (zwalnia wołający
 * przez cJSON_free; NULL bez pamięci).
 */
char *ds_scr_params1(const char *k1, const char *v1);
char *ds_scr_params2(const char *k1, const char *v1, const char *k2, const char *v2);

/* source.refresh {topic} przypięte do owner i powiadomienie „Odświeżanie…”. */
void ds_scr_refresh(lv_obj_t *owner, ds_topic_t t);

/* --- Czas ---------------------------------------------------------------------- */

/* Teraz: clock.epoch z modelu, a bez niego ds_platform_epoch. */
int64_t ds_scr_now(const ds_model_t *m);

/* Godzina lokalna "HH:MM" czasu epoch, ze strefą z clock.iso (ds_fmt_offset_s, bez localtime). */
void ds_scr_hhmm(const ds_model_t *m, int64_t epoch, char out[6]);

/* Liczba dni od 1970-01-01 dla daty "YYYY-MM-DD"; false dla złej daty. */
bool ds_scr_date_days(const char *date, int32_t *out);

/* Dzień lokalny (dni od 1970-01-01) czasu epoch, ze strefą z clock.iso. */
int32_t ds_scr_local_day(const ds_model_t *m, int64_t epoch);

/* Dzisiejszy dzień lokalny: z clock.date, a bez niego z ds_scr_now. */
int32_t ds_scr_today(const ds_model_t *m);

/*
 * Termin zadania ("YYYY-MM-DD") względem dziś: „Po terminie” (DS_C_DANGER),
 * „Dziś” (DS_C_ACCENT_DARK), „Jutro” albo data „9 października”
 * (DS_C_MUTED). Zła albo pusta data: pusty napis.
 */
void ds_scr_due_text(const ds_model_t *m, const char *due, char *out, size_t cap,
                     uint32_t *color);

/* Liczba zaokrąglona do całkowitej i ograniczona do [lo, hi] (NaN: 0 w zakresie). */
int32_t ds_scr_round(double v, int32_t lo, int32_t hi);

/* Temperatura zaokrąglona do stopnia, np. "13°" albo "-3°" (ograniczona do ±999). */
void ds_scr_temp(char *out, size_t cap, double c);

/* --- Widgety ------------------------------------------------------------------- */

/* Pusty kontener bez stylu: nieklikalny, bez przewijania. */
lv_obj_t *ds_scr_box(lv_obj_t *parent);

/* Etykieta z czcionką i kolorem (0xRRGGBB). */
lv_obj_t *ds_scr_label(lv_obj_t *parent, const lv_font_t *font, uint32_t color, const char *text);

/*
 * Jedna linia z wielokropkiem: LV_LABEL_LONG_MODE_DOTS i wysokość jednej
 * linii czcionki etykiety (przy wysokości według treści LVGL zawija tekst).
 */
void ds_scr_one_line(lv_obj_t *label);

/* Etykieta w jednej linii na całą szerokość, z wielokropkiem. */
lv_obj_t *ds_scr_label_dots(lv_obj_t *parent, const lv_font_t *font, uint32_t color,
                            const char *text);

/* Pigułka z tekstem (np. licznik, stan). */
lv_obj_t *ds_scr_pill(lv_obj_t *parent, const char *text, uint32_t bg, uint32_t fg);

/* Klikalny wiersz listy (kolumna flex) z tłem po wciśnięciu i przygaszeniem w trakcie. */
lv_obj_t *ds_scr_row(lv_obj_t *parent);

/*
 * Wiersz z akcją: cb na LV_EVENT_SHORT_CLICKED z user_data = index, zdarzenia
 * przechodzą do rodzica (przytrzymanie wiersza odświeża kafel, nie uruchamia
 * akcji). active false (np. puste id): wiersz nieaktywny.
 */
lv_obj_t *ds_scr_action_row(lv_obj_t *parent, bool active, lv_event_cb_t cb, uint32_t index);

/* Lista przewijana w pionie (kolumna flex), rośnie na resztę rodzica. */
lv_obj_t *ds_scr_list(lv_obj_t *parent);

/*
 * Przebudowa listy z zachowaniem przewinięcia: ds_scr_list_begin zapamiętuje
 * pozycję i czyści listę, ds_scr_list_end przywraca pozycję (w granicach
 * nowej treści).
 */
int32_t ds_scr_list_begin(lv_obj_t *list);
void ds_scr_list_end(lv_obj_t *list, int32_t scroll_y);

/* Notka (szara karta bez cienia): ikona, tytuł i komunikat zawijany. */
lv_obj_t *ds_scr_note(lv_obj_t *parent, const char *icon, const char *title, const char *message);

/* Napis zamiast pustej listy (ikona i tekst wyśrodkowane). */
lv_obj_t *ds_scr_empty(lv_obj_t *parent, const char *icon, const char *text);

/* Nagłówek karty: ikona źródła, tytuł, znacznik „nieaktualne” i licznik. */
typedef struct {
    lv_obj_t *box;
    lv_obj_t *title;
    lv_obj_t *stale;
    lv_obj_t *count;
} ds_scr_header_t;

void ds_scr_header_create(ds_scr_header_t *h, lv_obj_t *parent, const char *icon, uint32_t color,
                          const char *title);

/* Znacznik przy stale, licznik > 0 widoczny (inaczej ukryty). */
void ds_scr_header_set(ds_scr_header_t *h, ds_topic_view_t view, int32_t count);

/*
 * Panel tematu: kontener (slot) z kartą danych albo szarą kartą tematu
 * niedostępnego na całą wysokość. Przytrzymanie karty albo szarej karty
 * odświeża temat (akcja przypięta do slotu).
 */
typedef struct {
    lv_obj_t *slot;
    lv_obj_t *card;
    lv_obj_t *unavailable;
    ds_topic_t topic;
    const char *title;
} ds_scr_panel_t;

/* Slot i karta (kolumna flex, styl karty); przytrzymanie karty: source.refresh. */
void ds_scr_panel_create(ds_scr_panel_t *p, lv_obj_t *parent, ds_topic_t topic, const char *title);

/*
 * Widok tematu panelu: przy niedostępnym szara karta zamiast karty danych.
 * To samo co ds_scr_panel_show(p, m, ds_ui_topic_view(m, p->topic), p->topic).
 */
ds_topic_view_t ds_scr_panel_update(ds_scr_panel_t *p, const ds_model_t *m);

/*
 * Jak ds_scr_panel_update, ale widok i temat szarej karty (komunikat błędu)
 * podaje wołający, np. kafel z dwoma źródłami. Przy view UNAVAILABLE temat
 * card_topic musi mieć widok UNAVAILABLE (inaczej slot zostaje pusty).
 * Przytrzymanie dalej odświeża p->topic.
 */
void ds_scr_panel_show(ds_scr_panel_t *p, const ds_model_t *m, ds_topic_view_t view,
                       ds_topic_t card_topic);

/* Obiekt (np. nagłówek) odświeża temat panelu po przytrzymaniu. */
void ds_scr_panel_hold_to_refresh(ds_scr_panel_t *p, lv_obj_t *obj);

#endif /* DS_SCR_UTIL_H */
