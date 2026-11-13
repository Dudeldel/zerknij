/*
 * Layout screens: the widgets of every layout screen in boxes on the carousel tiles, their
 * updates limited to their topics, and destroy when a box is deleted.
 */
#include "ui/scr_layout.h"

#include <string.h>

#include "ui/ds_carousel.h"
#include "ui/ds_widget.h"

#define DS_LAYOUT_MAX_ALL (DS_LAYOUT_MAX_SCREENS * DS_LAYOUT_MAX_WIDGETS)

/* A widget on a tile. type NULL: the unavailable card (no state, no updates). */
typedef struct {
    const ds_widget_type_t *type;
    void *state;
    const ds_layout_widget_t *cfg;
    lv_obj_t *box; /* NULL once deleted */
    int16_t screen;
    int16_t index;
    ds_slot_mask_t mask; /* slots of its topics, for masks_model */
} ds_layout_inst_t;

/* Part of the ds_ui singleton. */
static struct {
    const ds_layout_t *layout;
    ds_layout_inst_t w[DS_LAYOUT_MAX_ALL];
    int n;
    /* Model the masks were computed for (NULL: compute on the next update). */
    const ds_model_t *masks_model;
} s_lay;

/*
 * The box goes: first its children (the widget's own delete handlers still see its
 * state), then the state.
 */
static void on_box_delete(lv_event_t *e)
{
    ds_layout_inst_t *w = lv_event_get_user_data(e);
    lv_obj_t *box = lv_event_get_current_target(e);
    while (lv_obj_get_child_count(box) > 0) {
        lv_obj_delete(lv_obj_get_child(box, 0));
    }
    w->box = NULL;
    const ds_widget_type_t *t = w->type;
    void *state = w->state;
    w->type = NULL;
    w->state = NULL;
    if (t != NULL && t->destroy != NULL) {
        t->destroy(state);
    }
}

/*
 * LVGL clips an object's children to its coordinates plus its own extra draw size, also with
 * overflow visible: the box claims the gap around it, so its cards' shadows (at most 11 px:
 * ds_style_card) are drawn into the margins and gaps as on today's screens.
 */
static void on_box_ext_draw_size(lv_event_t *e)
{
    lv_event_set_ext_draw_size(e, DS_WIDGET_GAP);
}

static lv_obj_t *create_box(lv_obj_t *tile, const ds_layout_t *l, const ds_layout_widget_t *cfg)
{
    lv_area_t a = ds_widget_rect(l->cols, l->rows, cfg->at, cfg->size);
    lv_obj_t *box = lv_obj_create(tile);
    lv_obj_remove_style_all(box);
    lv_obj_set_pos(box, a.x1, a.y1);
    lv_obj_set_size(box, lv_area_get_width(&a), lv_area_get_height(&a));
    lv_obj_set_scrollable(box, false);
    lv_obj_set_clickable(box, false);
    lv_obj_set_overflow_visible(box, true);
    lv_obj_add_event_cb(box, on_box_ext_draw_size, LV_EVENT_REFR_EXT_DRAW_SIZE, NULL);
    lv_obj_refresh_ext_draw_size(box);
    return box;
}

void ds_scr_layout_clear(void)
{
    for (int i = 0; i < s_lay.n; i++) {
        if (s_lay.w[i].box != NULL) {
            lv_obj_delete(s_lay.w[i].box);
        }
    }
    memset(&s_lay, 0, sizeof(s_lay));
}

void ds_scr_layout_build(const ds_layout_t *l)
{
    ds_scr_layout_clear();
    if (l == NULL) {
        return;
    }
    s_lay.layout = l;
    for (int s = 0; s < l->n_screens && s < DS_LAYOUT_MAX_SCREENS; s++) {
        lv_obj_t *tile = ds_carousel_tile(s);
        if (tile == NULL) {
            continue;
        }
        lv_obj_set_scrollable(tile, false);
        const ds_layout_screen_t *scr = &l->screens[s];
        for (int i = 0; i < scr->n_widgets && i < DS_LAYOUT_MAX_WIDGETS; i++) {
            const ds_layout_widget_t *cfg = &scr->widgets[i];
            ds_layout_inst_t *w = &s_lay.w[s_lay.n++];
            w->cfg = cfg;
            w->screen = (int16_t)s;
            w->index = (int16_t)i;
            w->box = create_box(tile, l, cfg);
            lv_obj_add_event_cb(w->box, on_box_delete, LV_EVENT_DELETE, w);
            const char *text = ds_widget_unavailable_text(cfg);
            if (text != NULL) {
                ds_widget_unavailable_create(w->box, text, cfg->type);
                continue;
            }
            const ds_widget_type_t *t = ds_widget_find(cfg->type);
            w->state = t->create(w->box, l, cfg);
            w->type = t;
        }
    }
}

/* Slots of a widget's layout topics and its type's extra topics. */
static ds_slot_mask_t widget_mask(const ds_model_t *m, const ds_layout_inst_t *w)
{
    ds_slot_mask_t mask = 0;
    for (int i = 0; i < w->cfg->n_topics; i++) {
        const char *name = ds_layout_widget_topic(s_lay.layout, w->cfg, i);
        if (name != NULL) {
            mask |= ds_model_mask(m, name);
        }
    }
    for (const char *const *t = w->type->extra_topics; t != NULL && *t != NULL; t++) {
        mask |= ds_model_mask(m, *t);
    }
    return mask;
}

void ds_scr_layout_update(const ds_model_t *m, ds_slot_mask_t changed)
{
    if (m == NULL || changed == 0) {
        return;
    }
    /* Slot indices change only with the slot set, which comes with a full refresh. */
    bool recompute = changed == DS_SLOT_MASK_ALL || m != s_lay.masks_model;
    s_lay.masks_model = m;
    for (int i = 0; i < s_lay.n; i++) {
        ds_layout_inst_t *w = &s_lay.w[i];
        if (w->type == NULL || w->type->update == NULL) {
            continue;
        }
        if (recompute) {
            w->mask = widget_mask(m, w);
        }
        ds_slot_mask_t mine = changed == DS_SLOT_MASK_ALL ? DS_SLOT_MASK_ALL : changed & w->mask;
        if (mine != 0) {
            w->type->update(w->state, m, mine);
        }
    }
}

lv_obj_t *ds_scr_layout_box(int s, int w)
{
    for (int i = 0; i < s_lay.n; i++) {
        if (s_lay.w[i].screen == s && s_lay.w[i].index == w) {
            return s_lay.w[i].box;
        }
    }
    return NULL;
}
