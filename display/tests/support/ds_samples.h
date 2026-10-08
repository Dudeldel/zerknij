/*
 * Próbki wiadomości protokołu z repo daemona (DS_PROTOCOL_DIR/samples).
 */
#ifndef DS_SAMPLES_H
#define DS_SAMPLES_H

/* Treść pliku samples/<name> zakończona NUL (malloc, zwalnia wołający); NULL, gdy brak. */
char *ds_samples_load(const char *name);

#endif /* DS_SAMPLES_H */
