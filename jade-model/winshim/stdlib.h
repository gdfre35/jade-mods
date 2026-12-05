#ifndef WINSHIM_STDLIB_H
#define WINSHIM_STDLIB_H
#include <stddef.h>
char *getenv(const char *name);
long strtol(const char *s, char **end, int base);
int atoi(const char *s);
long atol(const char *s);
#endif
