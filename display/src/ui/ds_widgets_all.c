#include "ui/ds_widgets_all.h"

#include "ui/ds_widget.h"
#include "ui/w_agent_sessions.h"
#include "ui/w_agent_usage.h"
#include "ui/w_bitbucket.h"
#include "ui/w_chats.h"
#include "ui/w_counter.h"
#include "ui/w_cpu.h"
#include "ui/w_disk.h"
#include "ui/w_jira.h"
#include "ui/w_list.h"
#include "ui/w_macros.h"
#include "ui/w_mail.h"
#include "ui/w_meeting_next.h"
#include "ui/w_meetings_today.h"
#include "ui/w_memory.h"
#include "ui/w_messenger.h"
#include "ui/w_mic.h"
#include "ui/w_network.h"
#include "ui/w_player.h"
#include "ui/w_processes.h"
#include "ui/w_tasks.h"
#include "ui/w_temperature.h"
#include "ui/w_value.h"
#include "ui/w_weather_hours.h"
#include "ui/w_weather_now.h"

/* By the screens of the default layout, then the generic types. */
void ds_widget_register_all(void)
{
    ds_widget_register(ds_w_meeting_next_type());
    ds_widget_register(ds_w_meetings_today_type());
    ds_widget_register(ds_w_weather_now_type());
    ds_widget_register(ds_w_weather_hours_type());
    ds_widget_register(ds_w_mail_type());
    ds_widget_register(ds_w_chats_type());
    ds_widget_register(ds_w_messenger_type());
    ds_widget_register(ds_w_jira_type());
    ds_widget_register(ds_w_bitbucket_type());
    ds_widget_register(ds_w_tasks_type());
    ds_widget_register(ds_w_agent_usage_type());
    ds_widget_register(ds_w_agent_sessions_type());
    ds_widget_register(ds_w_player_type());
    ds_widget_register(ds_w_mic_type());
    ds_widget_register(ds_w_macros_type());
    ds_widget_register(ds_w_cpu_type());
    ds_widget_register(ds_w_memory_type());
    ds_widget_register(ds_w_temperature_type());
    ds_widget_register(ds_w_network_type());
    ds_widget_register(ds_w_disk_type());
    ds_widget_register(ds_w_processes_type());
    ds_widget_register(ds_w_list_type());
    ds_widget_register(ds_w_value_type());
    ds_widget_register(ds_w_counter_type());
}
