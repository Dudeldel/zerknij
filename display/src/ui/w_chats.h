/*
 * Widget "chats": the Czaty card joining the chat and discord topics (topic indices 0 and
 * 1, either may be off; list rules in ds_chats_view.h). A Chat row opens the space
 * (chat.open), a Discord row brings up the app window (discord.open), a tap on the card
 * opens the full list, a long press refreshes chat.
 */
#ifndef DS_W_CHATS_H
#define DS_W_CHATS_H

#include "ui/ds_widget.h"

const ds_widget_type_t *ds_w_chats_type(void);

#endif /* DS_W_CHATS_H */
