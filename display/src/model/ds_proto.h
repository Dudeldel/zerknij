/*
 * Parser wiadomości daemona (spec daemona §5.2–§5.5) na cJSON.
 *
 * Każde wejście daje poprawny stan modelu albo zignorowaną wiadomość
 * (DS_MSG_IGNORED, model bez zmian). Złe typy pól i brakujące pola dają
 * wartości zerowe, a reszta tematu się wczytuje.
 */
#ifndef DS_PROTO_H
#define DS_PROTO_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "model/ds_model.h"

/* Ramka większa niż ten rozmiar jest ignorowana bez parsowania. */
#define DS_PROTO_MAX_FRAME (256u * 1024u)

typedef enum {
    DS_MSG_IGNORED,
    DS_MSG_HELLO,
    DS_MSG_SNAPSHOT,
    DS_MSG_TOPIC,
    DS_MSG_EVENT,
    DS_MSG_ACTION_RESULT,
    DS_MSG_ERROR
} ds_msg_kind_t;

typedef enum {
    DS_EV_NEW_ITEM,
    DS_EV_MEETING_SOON,
    DS_EV_CLAUDE_FINISHED,
    DS_EV_CLAUDE_NEEDS_INPUT,
    DS_EV_MACRO_FINISHED,
    DS_EV_MEET_AUTOJOIN_FAILED,
    DS_EV_SESSION_CHANGED,
    DS_EV_OTHER
} ds_event_kind_t;

/*
 * Zdarzenie chwilowe. Pola nieużywane przez dany rodzaj są puste albo 0.
 * - new_item: topic, id, title, count (1 dla pojedynczego elementu);
 * - meeting.soon: event_id, title, starts_in_s;
 * - claude.finished, claude.needs_input: id (session_id), project;
 * - macro.finished: macro_id, ok;
 * - meet.autojoin_failed: event_id, reason;
 * - session.changed: state.
 * Poza stanem active zostają tylko pola, które przepuszcza bramka daemona
 * (topic, count, starts_in_s, macro_id, ok, state).
 */
typedef struct {
    ds_event_kind_t kind;
    char topic[32];
    char id[DS_STR_MAIL_ID]; /* new_item: id z dowolnego tematu, także mail */
    char title[DS_STR_TEXT];
    int32_t count;
    int32_t starts_in_s;
    char event_id[DS_STR_MEET_ID];
    char reason[32];
    char project[DS_STR_NAME];
    char macro_id[DS_STR_MACRO_ID];
    bool ok;
    char state[DS_STR_SHORT];
} ds_event_t;

typedef struct {
    char id[40];
    bool ok;
    char error_code[32];
    char error_message[DS_STR_TEXT];
    char *result_json; /* malloc; NULL przy błędzie */
} ds_action_result_t;

/*
 * Stosuje wiadomość do modelu.
 *
 * - hello, snapshot, topic zmieniają model; *changed to maska bitów
 *   DS_TOPIC_BIT(ds_topic_t) zmienionych tematów (0 dla pozostałych).
 * - event wypełnia *ev, action_result wypełnia *res. Po DS_MSG_ACTION_RESULT
 *   wołający zwalnia res->result_json przez free(). Poza active wynik akcji
 *   niesie tylko id, ok i error_code (bez result_json i error_message).
 * - Poza active tematy z treścią są zapisywane jako redacted bez danych
 *   i komunikatu; snapshot z odrzuconą albo powtórzoną sesją zeruje sesję.
 * - Id za długie dla bufora są puste, nigdy przycięte.
 * - Stan sesji inny niż active (z snapshot, topic albo session.changed)
 *   czyści treść z modelu (ds_model_clear_content).
 *
 * changed, ev i res mogą być NULL; jeśli nie są, zawsze są zerowane na
 * początku wywołania.
 */
ds_msg_kind_t ds_proto_apply(ds_model_t *m, const char *json, size_t len, uint32_t *changed,
                             ds_event_t *ev, ds_action_result_t *res);

#endif /* DS_PROTO_H */
