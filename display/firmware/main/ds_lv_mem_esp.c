/*
 * LVGL allocator on ESP (LV_USE_STDLIB_MALLOC LV_STDLIB_CUSTOM in src/lv_conf.h):
 * everything from PSRAM. Objects, styles, draw layers, the image cache
 * (1 MiB) and cover art (ds_art through lv_malloc) do not take internal DRAM.
 */
#include "esp_heap_caps.h"
#include "lvgl.h"

#define DS_LV_CAPS (MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT)

void lv_mem_init(void)
{
    /* The ESP-IDF heap is ready before app_main. */
}

void lv_mem_deinit(void)
{
}

lv_mem_pool_t lv_mem_add_pool(void *mem, size_t bytes)
{
    /* No pools of its own: everything from the PSRAM heap. */
    LV_UNUSED(mem);
    LV_UNUSED(bytes);
    return NULL;
}

void lv_mem_remove_pool(lv_mem_pool_t pool)
{
    LV_UNUSED(pool);
}

void *lv_malloc_core(size_t size)
{
    return heap_caps_malloc(size, DS_LV_CAPS);
}

void *lv_realloc_core(void *p, size_t new_size)
{
    return heap_caps_realloc(p, new_size, DS_LV_CAPS);
}

void lv_free_core(void *p)
{
    heap_caps_free(p);
}

void lv_mem_monitor_core(lv_mem_monitor_t *mon_p)
{
    multi_heap_info_t info;
    heap_caps_get_info(&info, DS_LV_CAPS);
    size_t total = info.total_free_bytes + info.total_allocated_bytes;
    mon_p->total_size = total;
    mon_p->free_size = info.total_free_bytes;
    mon_p->free_biggest_size = info.largest_free_block;
    mon_p->free_cnt = info.free_blocks;
    mon_p->used_cnt = info.allocated_blocks;
    mon_p->max_used = total - info.minimum_free_bytes;
    mon_p->used_pct = total > 0 ? (uint8_t)(100u - (info.total_free_bytes * 100u) / total) : 0;
    mon_p->frag_pct = info.total_free_bytes > 0
                          ? (uint8_t)(100u - (info.largest_free_block * 100u) / info.total_free_bytes)
                          : 0;
}

lv_result_t lv_mem_test_core(void)
{
    return heap_caps_check_integrity(DS_LV_CAPS, false) ? LV_RESULT_OK : LV_RESULT_INVALID;
}
