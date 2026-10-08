/*
 * Ekran Claude (claude_usage, claude_sessions): łuki limitu 5 h
 * i tygodniowego z czasem resetu, koszt dziś i w miesiącu, sesje Claude Code.
 */
#ifndef DS_SCR_CLAUDE_H
#define DS_SCR_CLAUDE_H

#include <stdint.h>

#include "lvgl.h"
#include "ui/ds_ui.h"

typedef enum { DS_SCR_CLAUDE_5H, DS_SCR_CLAUDE_WEEKLY } ds_scr_claude_window_t;

/* Ekran do ds_ui_register_screen(DS_SCR_CLAUDE, …). */
const ds_screen_ops_t *ds_scr_claude_ops(void);

/*
 * Kolor łuku (0xRRGGBB) dla procentu zaokrąglonego jak w napisie: DS_C_OK
 * poniżej 70%, DS_C_ACCENT 70–89%, DS_C_DANGER od 90%.
 */
uint32_t ds_scr_claude_arc_color(int32_t pct);

/* Łuk okna (dla testów); NULL bez ekranu albo bez danych. */
lv_obj_t *ds_scr_claude_arc(ds_scr_claude_window_t w);

#endif /* DS_SCR_CLAUDE_H */
