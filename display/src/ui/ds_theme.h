/*
 * Motyw ekranu (spec §4.6, styl B): ciepłe jasne tło, jasne karty
 * z zaokrągleniem i delikatnym cieniem, kolorowe ikony źródeł.
 */
#ifndef DS_THEME_H
#define DS_THEME_H

#include "lvgl.h"

/* Kolory podstawowe (0xRRGGBB, do lv_color_hex). */
#define DS_C_BG     0xf4efe8
#define DS_C_CARD   0xfffaf3
#define DS_C_TEXT   0x2b2622
#define DS_C_MUTED  0x6d645c
#define DS_C_ACCENT 0xe0662b
#define DS_C_DANGER 0xd93b3b
#define DS_C_OK     0x2f9e6e

/*
 * Dolny kolor gradientu przycisku akcentowego: biały tekst ma kontrast co
 * najmniej 4,5:1 w dolnej połowie przycisku (w połowie wysokości 4,65:1).
 * DS_C_MUTED ma co najmniej 4,5:1 na tle, karcie i karcie niedostępnej.
 */
#define DS_C_ACCENT_DARK 0x9a461d
/* Tło szarej karty tematu niedostępnego (error, disabled). */
#define DS_C_UNAVAILABLE 0xebe5dc

/* Kolory źródeł (tło ikony źródła). */
#define DS_C_MAIL      0xe0662b
#define DS_C_CHAT      0x2f9e6e
#define DS_C_MESSENGER 0x4b6bdc
#define DS_C_WHATSAPP  0x3bb56b
#define DS_C_JIRA      0x2f6fde
#define DS_C_BITBUCKET 0x3657c9
#define DS_C_CALENDAR  0x8e5bd6
#define DS_C_TASKS     0x2b8fd6
#define DS_C_CLAUDE    0xc96442
#define DS_C_SPOTIFY   0x1db954
#define DS_C_MACROS    0xd64a7a
#define DS_C_DISCORD   0x5865f2
/* Paleta makr (obok DS_C_ACCENT, DS_C_OK, DS_C_JIRA, DS_C_CALENDAR, DS_C_DANGER, DS_C_MUTED). */
#define DS_C_YELLOW    0xd4a017
#define DS_C_CYAN      0x1aa3b8
/* Serie wykresów ekranu Komputer (jasne tło karty; kontrast linii z gradientem pod nią). */
#define DS_C_SYS_CPU      0x2f6fde
#define DS_C_SYS_RAM      0x8e5bd6
#define DS_C_SYS_TEMP     0xe0662b
#define DS_C_SYS_NET_DOWN 0x1aa3b8
#define DS_C_SYS_NET_UP   0xd64a7a
#define DS_C_SYS_DISK     0x2f9e6e

/*
 * Ekrany karuzeli: tło wciśniętego wiersza, pigułki (neutralna, odliczanie,
 * stany PR-a; tekst na tle z kontrastem co najmniej 4,5:1), minione
 * wydarzenia, góra gradientu karty pogody, biały znak na kolorowym tle.
 */
#define DS_C_PRESSED     0xf1e8dd
#define DS_C_CHIP        0xebe5dc
#define DS_C_SOON_BG     0xfbe3d6
#define DS_C_OK_BG       0xdcf1e6
#define DS_C_OK_TEXT     0x1d6b48
#define DS_C_DANGER_BG   0xfadede
#define DS_C_DANGER_TEXT 0xa52a2a
#define DS_C_PAST        0xb9aea3
#define DS_C_WEATHER_TOP 0xfdf0e2
#define DS_C_WHITE       0xffffff

/* Kolor cienia kart (ciepły brąz, krycie 12%). */
#define DS_C_SHADOW 0x50401e

/* Karta: tło DS_C_CARD, promień 16, cień 14 px, wypełnienie 14. */
extern lv_style_t ds_style_card;
/* Tytuł: Inter 28 w kolorze tekstu. */
extern lv_style_t ds_style_title;
/* Tekst drugorzędny: Inter 16 w kolorze DS_C_MUTED. */
extern lv_style_t ds_style_muted;

/*
 * Motyw domyślny LVGL w trybie jasnym (akcent DS_C_ACCENT, czcionka ds_font_20)
 * z tłem ekranów DS_C_BG i tekstem DS_C_TEXT; inicjuje też style ds_style_*.
 * Wywołać po lv_init i utworzeniu wyświetlacza, przed tworzeniem widgetów;
 * wołać raz na wyświetlacz (motyw potomny jest jeden, w pamięci statycznej).
 */
void ds_theme_init(lv_display_t *disp);

#endif /* DS_THEME_H */
