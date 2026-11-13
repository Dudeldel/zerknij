#include "ui/ds_macro_look.h"

#include <stddef.h>
#include <string.h>

#include "assets/ds_icons.h"
#include "ui/ds_theme.h"

/* Names as in protocol/macro_icons.json; test_macro_look checks consistency with the file. */
static const struct {
    const char *name;
    const char *glyph;
} ICONS[] = {
    {"mail", DS_ICON_MAIL},
    {"chat", DS_ICON_CHAT},
    {"forum", DS_ICON_FORUM},
    {"sms", DS_ICON_SMS},
    {"event", DS_ICON_EVENT},
    {"schedule", DS_ICON_SCHEDULE},
    {"videocam", DS_ICON_VIDEOCAM},
    {"music_note", DS_ICON_MUSIC},
    {"mic", DS_ICON_MIC},
    {"lock", DS_ICON_LOCK},
    {"task_alt", DS_ICON_TASK},
    {"refresh", DS_ICON_REFRESH},
    {"open_in_new", DS_ICON_OPEN},
    {"bolt", DS_ICON_BOLT},
    {"rocket_launch", DS_ICON_ROCKET},
    {"record_voice_over", DS_ICON_VOICE},
    {"confirmation_number", DS_ICON_TICKET},
    {"merge", DS_ICON_MERGE},
    {"smart_toy", DS_ICON_CLAUDE},
    {"sync", DS_ICON_SYNC},
    {"history", DS_ICON_HISTORY},
    {"apps", DS_ICON_APPS},
    {"language", DS_ICON_LANGUAGE},
    {"link", DS_ICON_LINK},
    {"home", DS_ICON_HOME},
    {"work", DS_ICON_WORK},
    {"code", DS_ICON_CODE},
    {"terminal", DS_ICON_TERMINAL},
    {"folder", DS_ICON_FOLDER},
    {"description", DS_ICON_DESCRIPTION},
    {"bug_report", DS_ICON_BUG},
    {"build", DS_ICON_BUILD},
    {"settings", DS_ICON_SETTINGS},
    {"search", DS_ICON_SEARCH},
    {"cloud", DS_ICON_CLOUD},
    {"database", DS_ICON_DATABASE},
    {"dns", DS_ICON_DNS},
    {"shopping_cart", DS_ICON_CART},
    {"payments", DS_ICON_PAYMENTS},
    {"receipt_long", DS_ICON_RECEIPT},
    {"account_balance", DS_ICON_BANK},
    {"school", DS_ICON_SCHOOL},
    {"star", DS_ICON_STAR},
    {"favorite", DS_ICON_FAVORITE},
    {"bookmark", DS_ICON_BOOKMARK},
    {"calendar_month", DS_ICON_CALENDAR_MONTH},
    {"call", DS_ICON_CALL},
    {"groups", DS_ICON_GROUPS},
    {"person", DS_ICON_PERSON},
    {"photo_camera", DS_ICON_CAMERA},
    {"monitoring", DS_ICON_MONITORING},
    {"dashboard", DS_ICON_DASHBOARD},
    {"map", DS_ICON_MAP},
    {"memory", DS_ICON_CPU},
};

static const struct {
    const char *name;
    uint32_t hex;
} COLORS[] = {
    {"grey", DS_C_MUTED},
    {"blue", DS_C_JIRA},
    {"red", DS_C_DANGER},
    {"yellow", DS_C_YELLOW},
    {"green", DS_C_OK},
    {"pink", DS_C_MACROS},
    {"purple", DS_C_CALENDAR},
    {"cyan", DS_C_CYAN},
    {"orange", DS_C_ACCENT},
};

const char *ds_macro_icon_glyph(const char *name)
{
    if (name == NULL || name[0] == '\0') {
        return NULL;
    }
    for (size_t i = 0; i < sizeof(ICONS) / sizeof(ICONS[0]); i++) {
        if (strcmp(ICONS[i].name, name) == 0) {
            return ICONS[i].glyph;
        }
    }
    return NULL;
}

bool ds_macro_color_hex(const char *name, uint32_t *out)
{
    if (name == NULL || name[0] == '\0' || out == NULL) {
        return false;
    }
    for (size_t i = 0; i < sizeof(COLORS) / sizeof(COLORS[0]); i++) {
        if (strcmp(COLORS[i].name, name) == 0) {
            *out = COLORS[i].hex;
            return true;
        }
    }
    return false;
}

void ds_macro_look(const ds_macro_t *mac, const char **glyph, uint32_t *color)
{
    const char *g = mac != NULL ? ds_macro_icon_glyph(mac->icon) : NULL;
    *glyph = g != NULL ? g : DS_ICON_BOLT;
    uint32_t c;
    *color = (mac != NULL && ds_macro_color_hex(mac->color, &c)) ? c : DS_C_MACROS;
}
