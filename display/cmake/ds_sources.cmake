# List of ds_core sources (model, assets, ui, app, main and the shared part of the link)
# shared by host, web and ESP firmware. The consumer only does include(); the file
# sets:
#   DS_REPO_ROOT          repo root (from the location of this file, not from the including directory),
#   DS_CORE_SOURCES       sources as absolute paths,
#   DS_CORE_INCLUDE_DIRS  core header directories (src and src/platform, because the core
#                         includes ds_platform.h).
# Left out of the list: the platform implementation (src/platform/*) and src/link/ds_net_usb.c
# (firmware only). The shared src/link/ds_link_frame.c and ds_link.c are in the
# "USB link" block below.
# Subsequent tasks append sources in compact list(APPEND _ds_core_rel …) blocks.

get_filename_component(DS_REPO_ROOT "${CMAKE_CURRENT_LIST_DIR}/.." ABSOLUTE)

set(_ds_core_rel)

# Model: topic state and the protocol parser (task 4).
list(APPEND _ds_core_rel
    src/model/ds_text.c
    src/model/ds_time.c
    src/model/ds_topics.c
    src/model/ds_model.c
    src/model/ds_proto.c)

# Task 5: assets (generated fonts and weather icons), theme and shared widgets.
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

# Task 8: daemon connection, actions with limits and cover art.
list(APPEND _ds_core_rel
    src/app/ds_actions.c
    src/app/ds_app.c)

# Task 9: screen shell (bar, carousel, notifications, windows, lock).
list(APPEND _ds_core_rel
    src/ui/ds_ui.c src/ui/ds_bar.c src/ui/ds_carousel.c
    src/ui/ds_toast.c src/ui/ds_modal.c src/ui/ds_locked.c)

# Shared parts of the widgets: actions, lists, unavailable cards and time (scr_util), cover
# art, local time, macro look, chart data of the system topic, the chat and discord list.
list(APPEND _ds_core_rel
    src/ui/scr_util.c src/ui/ds_art.c src/ui/ds_fmt.c src/ui/ds_macro_look.c
    src/ui/ds_system_view.c src/ui/ds_chats_view.c)

# Shared screen startup (joins app and ui).
list(APPEND _ds_core_rel
    src/main/ds_main.c)

# USB link: frames (E1) and link (E2). ds_net_usb.c (ds_net.h over the link) only
# in firmware, as the network implementation instead of ds_net_web.c.
list(APPEND _ds_core_rel
    src/link/ds_link_frame.c
    src/link/ds_link.c)

# Layouts: the layout topic and the view topics.
list(APPEND _ds_core_rel
    src/model/ds_layout.c
    src/model/ds_views.c)

# Widget runtime (registry, grid, layout screens) and the widget types.
list(APPEND _ds_core_rel
    src/ui/ds_widget.c src/ui/scr_layout.c src/ui/ds_widgets_all.c
    src/ui/w_start_util.c src/ui/w_meeting_next.c src/ui/w_meetings_today.c
    src/ui/w_weather_now.c src/ui/w_weather_hours.c
    src/ui/w_comm_util.c src/ui/w_mail.c src/ui/w_chats.c src/ui/w_messenger.c
    src/ui/w_work_util.c src/ui/w_jira.c src/ui/w_bitbucket.c src/ui/w_tasks.c
    src/ui/w_agent.c src/ui/w_agent_usage.c src/ui/w_agent_sessions.c
    src/ui/w_player.c src/ui/w_mic.c src/ui/w_macros.c
    src/ui/w_sys.c src/ui/w_cpu.c src/ui/w_memory.c src/ui/w_temperature.c
    src/ui/w_network.c src/ui/w_disk.c src/ui/w_processes.c
    src/ui/w_generic.c src/ui/w_list.c src/ui/w_value.c src/ui/w_counter.c)

set(DS_CORE_SOURCES)
foreach(_f IN LISTS _ds_core_rel)
    list(APPEND DS_CORE_SOURCES "${DS_REPO_ROOT}/${_f}")
endforeach()
unset(_ds_core_rel)
unset(_f)

set(DS_CORE_INCLUDE_DIRS "${DS_REPO_ROOT}/src" "${DS_REPO_ROOT}/src/platform")
