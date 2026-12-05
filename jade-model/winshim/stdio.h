#ifndef WINSHIM_STDIO_H
#define WINSHIM_STDIO_H
#include <stddef.h>
#include <stdarg.h>
typedef struct _iobuf FILE;
FILE *fopen(const char *path, const char *mode);
int fclose(FILE *stream);
int fgetc(FILE *stream);
char *fgets(char *s, int n, FILE *stream);
#define EOF (-1)
int fprintf(FILE *stream, const char *format, ...);
int printf(const char *format, ...);
int _snprintf(char *s, size_t n, const char *format, ...);
int _vsnprintf(char *s, size_t n, const char *format, va_list ap);
int js_snprintf(char *s, size_t n, const char *format, ...);
int js_vsnprintf(char *s, size_t n, const char *format, va_list ap);
#define snprintf js_snprintf
#define vsnprintf js_vsnprintf
#endif
