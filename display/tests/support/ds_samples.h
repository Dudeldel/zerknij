/*
 * Protocol message samples from the daemon repo (DS_PROTOCOL_DIR/samples).
 */
#ifndef DS_SAMPLES_H
#define DS_SAMPLES_H

/* Contents of the samples/<name> file, NUL-terminated (malloc, freed by the caller); NULL if missing. */
char *ds_samples_load(const char *name);

#endif /* DS_SAMPLES_H */
