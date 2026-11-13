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
#include "ui/w_chats.h"
#include "ui/w_mail.h"
#include "ui/w_messenger.h"

/* E6 Praca */

/* E7 Agenci, Muzyka, Makra */

/* E8 Komputer */

/* E9 Generic */

void ds_widget_register_all(void)
{
    /* E4 Start */

    /* E5 Komunikacja */
    ds_widget_register(ds_w_mail_type());
    ds_widget_register(ds_w_chats_type());
    ds_widget_register(ds_w_messenger_type());

    /* E6 Praca */

    /* E7 Agenci, Muzyka, Makra */

    /* E8 Komputer */

    /* E9 Generic */
}
