#include <stdio.h>
int js_vsnprintf(char *s, size_t n, const char *fmt, va_list ap) {
    int r;
    if (!s || n == 0) return -1;
    r = _vsnprintf(s, n - 1, fmt, ap);
    s[n - 1] = '\0';
    return r < 0 ? (int)(n - 1) : r;
}
int js_snprintf(char *s, size_t n, const char *fmt, ...) {
    int r;
    va_list ap;
    va_start(ap, fmt);
    r = js_vsnprintf(s, n, fmt, ap);
    va_end(ap);
    return r;
}
