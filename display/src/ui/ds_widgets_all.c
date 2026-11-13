#include "ui/ds_widgets_all.h"

#include "ui/ds_widget.h"

/*
 * Each widget task (layouts plan E4–E9) adds its lines only right below its own markers,
 * here (its w_<type>.h includes) and in the function body (one
 * ds_widget_register(ds_w_<type>_type()); per type), so parallel tasks never touch the
 * same lines. Keep the markers and the blank lines between them.
 */

/* E4 Start */

/* E5 Komunikacja */

/* E6 Praca */
#include "ui/w_bitbucket.h"
#include "ui/w_jira.h"
#include "ui/w_tasks.h"

/* E7 Agenci, Muzyka, Makra */

/* E8 Komputer */

/* E9 Generic */

void ds_widget_register_all(void)
{
    /* E4 Start */

    /* E5 Komunikacja */

    /* E6 Praca */
    ds_widget_register(ds_w_jira_type());
    ds_widget_register(ds_w_bitbucket_type());
    ds_widget_register(ds_w_tasks_type());

    /* E7 Agenci, Muzyka, Makra */

    /* E8 Komputer */

    /* E9 Generic */
}
