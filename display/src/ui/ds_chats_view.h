/*
 * Kafel „Czaty”: wspólna lista tematów chat i discord oraz licznik Chat na
 * pasku, niezależne od rysowania (testy bez ekranu). Reguły: ustalenia 10
 * i 11 planu Discorda.
 */
#ifndef DS_CHATS_VIEW_H
#define DS_CHATS_VIEW_H

#include <stdbool.h>
#include <stdint.h>

#include "model/ds_model.h"
#include "ui/ds_ui.h"

typedef enum { DS_CHATS_CHAT, DS_CHATS_DISCORD } ds_chats_source_t;

/*
 * Wiersz listy: index to indeks przestrzeni w m->chat.spaces albo rozmowy
 * w m->discord.conversations, at to last.at (0 bez last).
 */
typedef struct {
    ds_chats_source_t source;
    uint8_t index;
    int64_t at;
} ds_chats_row_t;

typedef struct {
    ds_topic_view_t view;  /* widok kafla */
    ds_topic_t card_topic; /* karta przy UNAVAILABLE, komunikat przy STALE */
    int32_t unread;
    ds_chats_row_t rows[2 * DS_MAX_ITEMS];
    uint8_t n_rows;
} ds_chats_t;

/*
 * Lista kafla z modelu. Źródło ma dane, gdy jego widok (ds_ui_topic_view) to
 * DATA albo STALE, a Discord dodatkowo tylko przy running (zamknięty Discord
 * jest jak bez danych, więc błąd Chatu daje kartę błędu Chatu). Przy unread_only tylko
 * wiersze z unread > 0. Kolejność od największego at, przy równym at Chat
 * przed Discordem, w obrębie źródła kolejność z tematu.
 *
 * Gdy któreś źródło ma dane: view STALE, jeśli któryś temat jest stale albo
 * ma status error (card_topic: pierwszy taki, najpierw chat), inaczej DATA.
 * Gdy żadne: chat z error → UNAVAILABLE chat; discord z error → UNAVAILABLE
 * discord; chat wyłączony → UNAVAILABLE chat; inaczej EMPTY. card_topic
 * domyślnie DS_T_CHAT.
 *
 * unread: suma chat.unread_total i discord.unread źródeł z danymi, ujemne
 * liczone jako 0, najwyżej INT32_MAX.
 */
void ds_chats_build(const ds_model_t *m, bool unread_only, ds_chats_t *out);

/*
 * Licznik Chat na pasku: suma nieujemnych ds_model_count dla chat i discord
 * (Discord w ok albo stale bez running liczy się jako -1, czyli bez danych),
 * najwyżej INT32_MAX; -1 (przygaszona ikona), gdy obie wartości są ujemne.
 * Przy redacted suma zredagowanych liczników.
 */
int32_t ds_chats_count(const ds_model_t *m);

#endif /* DS_CHATS_VIEW_H */
