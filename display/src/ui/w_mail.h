/*
 * Widget "mail": the Poczta card, the latest mail messages with their accounts; a tap on
 * the card opens the full list in a window, a tap on a row opens the message (mail.open),
 * a long press refreshes the topic.
 */
#ifndef DS_W_MAIL_H
#define DS_W_MAIL_H

#include "ui/ds_widget.h"

const ds_widget_type_t *ds_w_mail_type(void);

#endif /* DS_W_MAIL_H */
