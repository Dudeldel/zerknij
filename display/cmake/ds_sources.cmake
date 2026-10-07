# Lista źródeł ds_core (model, assets, ui, app, main i wspólna część łącza)
# wspólna dla hosta, web i firmware ESP. Konsument robi tylko include(); plik
# ustawia:
#   DS_REPO_ROOT          korzeń repo (z położenia tego pliku, nie z katalogu włączającego),
#   DS_CORE_SOURCES       źródła jako ścieżki bezwzględne,
#   DS_CORE_INCLUDE_DIRS  katalogi nagłówków rdzenia (src i src/platform, bo rdzeń
#                         dołącza ds_platform.h).
# Bez listy zostają: implementacja platformy (src/platform/*) i src/link/ds_net_usb.c
# (tylko firmware). Wspólne src/link/ds_link_frame.c i ds_link.c są w bloku
# „Łącze USB” niżej.
# Kolejne zadania dopisują źródła zwartymi blokami list(APPEND _ds_core_rel …).

get_filename_component(DS_REPO_ROOT "${CMAKE_CURRENT_LIST_DIR}/.." ABSOLUTE)

set(_ds_core_rel)

# Model: stan tematów i parser protokołu (zadanie 4).
list(APPEND _ds_core_rel
    src/model/ds_text.c
    src/model/ds_time.c
    src/model/ds_topics.c
    src/model/ds_model.c
    src/model/ds_proto.c)

# Zadanie 5: zasoby (wygenerowane czcionki i ikony pogody), motyw i wspólne widgety.
list(APPEND _ds_core_rel
    src/assets/font_inter_16.c src/assets/font_inter_20.c
    src/assets/font_inter_28.c src/assets/font_inter_72.c
    src/assets/font_icons_24.c src/assets/font_icons_32.c
    src/assets/ds_weather_icons.c
    src/assets/weather/clear_day.c src/assets/weather/clear_night.c
    src/assets/weather/partly_cloudy_day.c src/assets/weather/partly_cloudy_night.c
    src/assets/weather/overcast.c src/assets/weather/fog.c src/assets/weather/drizzle.c
    src/assets/weather/rain.c src/assets/weather/snow.c
    src/assets/weather/thunderstorms_rain.c src/assets/weather/not_available.c
    src/ui/ds_theme.c src/ui/ds_widgets.c)

# Zadanie 8: połączenie z daemonem, akcje z limitami i okładka.
list(APPEND _ds_core_rel
    src/app/ds_actions.c
    src/app/ds_app.c)

# Zadanie 9: powłoka ekranu (pasek, karuzela, powiadomienia, okna, blokada).
list(APPEND _ds_core_rel
    src/ui/ds_ui.c src/ui/ds_bar.c src/ui/ds_carousel.c
    src/ui/ds_toast.c src/ui/ds_modal.c src/ui/ds_locked.c)

# Zadanie 10: ekrany Start, Komunikacja i Praca.
list(APPEND _ds_core_rel
    src/ui/scr_util.c src/ui/scr_start.c src/ui/scr_comm.c src/ui/scr_work.c)

# Zadanie 11: ekrany Claude, Muzyka i Makra (okładka JPG i PNG z pamięci, czas lokalny).
list(APPEND _ds_core_rel
    src/ui/ds_art.c src/ui/ds_fmt.c
    src/ui/scr_claude.c src/ui/scr_music.c src/ui/scr_macros.c)

# Macro board E1: ikona i kolor makra z nazw w temacie.
list(APPEND _ds_core_rel
    src/ui/ds_macro_look.c)

# Statystyki komputera: dane wykresów (E1) i ekran Komputer (E2).
list(APPEND _ds_core_rel
    src/ui/ds_system_view.c src/ui/scr_system.c)

# Discord E1: wspólna lista kafla „Czaty” (chat i discord) i licznik Chat na pasku.
list(APPEND _ds_core_rel
    src/ui/ds_chats_view.c)

# E4: wspólny start ekranu (łączy app i ui).
list(APPEND _ds_core_rel
    src/main/ds_main.c)

# Łącze USB: ramki (E1) i łącze (E2). ds_net_usb.c (ds_net.h przez łącze) tylko
# w firmware, jako implementacja sieci zamiast ds_net_web.c.
list(APPEND _ds_core_rel
    src/link/ds_link_frame.c
    src/link/ds_link.c)

set(DS_CORE_SOURCES)
foreach(_f IN LISTS _ds_core_rel)
    list(APPEND DS_CORE_SOURCES "${DS_REPO_ROOT}/${_f}")
endforeach()
unset(_ds_core_rel)
unset(_f)

set(DS_CORE_INCLUDE_DIRS "${DS_REPO_ROOT}/src" "${DS_REPO_ROOT}/src/platform")
