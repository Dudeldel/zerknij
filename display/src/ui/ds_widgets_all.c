#include "ui/ds_widgets_all.h"

#include "ui/ds_widget.h"

/*
 * Each widget task (layouts plan E4–E9) adds its lines only right below its own markers,
 * here (its w_<type>.h includes) and in the function body (one
 * ds_widget_register(ds_w_<type>_type()); per type), so parallel tasks never touch the
 * same lines. Keep the markers and the blank lines between them.
 */

/* E4 Start */
#include "ui/w_meeting_next.h"
#include "ui/w_meetings_today.h"
#include "ui/w_weather_hours.h"
#include "ui/w_weather_now.h"

/* E5 Komunikacja */
#include "ui/w_chats.h"
#include "ui/w_mail.h"
#include "ui/w_messenger.h"

/* E6 Praca */
#include "ui/w_bitbucket.h"
#include "ui/w_jira.h"
#include "ui/w_tasks.h"

/* E7 Agenci, Muzyka, Makra */
#include "ui/w_agent_sessions.h"
#include "ui/w_agent_usage.h"
#include "ui/w_macros.h"
#include "ui/w_mic.h"
#include "ui/w_player.h"

/* E8 Komputer */
#include "ui/w_cpu.h"
#include "ui/w_disk.h"
#include "ui/w_memory.h"
#include "ui/w_network.h"
#include "ui/w_processes.h"
#include "ui/w_temperature.h"

/* E9 Generic */
#include "ui/w_counter.h"
#include "ui/w_list.h"
#include "ui/w_value.h"

void ds_widget_register_all(void)
{
    /* E4 Start */
    ds_widget_register(ds_w_meeting_next_type());
    ds_widget_register(ds_w_meetings_today_type());
    ds_widget_register(ds_w_weather_now_type());
    ds_widget_register(ds_w_weather_hours_type());

    /* E5 Komunikacja */
    ds_widget_register(ds_w_mail_type());
    ds_widget_register(ds_w_chats_type());
    ds_widget_register(ds_w_messenger_type());

    /* E6 Praca */
    ds_widget_register(ds_w_jira_type());
    ds_widget_register(ds_w_bitbucket_type());
    ds_widget_register(ds_w_tasks_type());

    /* E7 Agenci, Muzyka, Makra */
    ds_widget_register(ds_w_agent_usage_type());
    ds_widget_register(ds_w_agent_sessions_type());
    ds_widget_register(ds_w_player_type());
    ds_widget_register(ds_w_mic_type());
    ds_widget_register(ds_w_macros_type());

    /* E8 Komputer */
    ds_widget_register(ds_w_cpu_type());
    ds_widget_register(ds_w_memory_type());
    ds_widget_register(ds_w_temperature_type());
    ds_widget_register(ds_w_network_type());
    ds_widget_register(ds_w_disk_type());
    ds_widget_register(ds_w_processes_type());

    /* E9 Generic */
    ds_widget_register(ds_w_list_type());
    ds_widget_register(ds_w_value_type());
    ds_widget_register(ds_w_counter_type());
}
