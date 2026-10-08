/* Wczytywanie próbek protokołu z DS_PROTOCOL_DIR/samples. */
#include "ds_samples.h"

#include <stdio.h>
#include <stdlib.h>

char *ds_samples_load(const char *name)
{
    char path[1024];
    int n = snprintf(path, sizeof(path), "%s/samples/%s", DS_PROTOCOL_DIR, name);
    if (n < 0 || (size_t)n >= sizeof(path)) {
        return NULL;
    }
    FILE *f = fopen(path, "rb");
    if (f == NULL) {
        return NULL;
    }
    char *buf = NULL;
    long size = -1;
    if (fseek(f, 0, SEEK_END) == 0) {
        size = ftell(f);
    }
    if (size >= 0 && fseek(f, 0, SEEK_SET) == 0) {
        buf = malloc((size_t)size + 1);
        if (buf != NULL) {
            if (fread(buf, 1, (size_t)size, f) == (size_t)size) {
                buf[size] = '\0';
            } else {
                free(buf);
                buf = NULL;
            }
        }
    }
    fclose(f);
    return buf;
}
