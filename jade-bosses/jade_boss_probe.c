/*
 * Project Jade MMO - localizador de Boss/Elite (probe passivo).
 *
 * Build Linux/Wine:
 *   gcc -shared -fPIC -O2 -w -pthread -o jade_boss_probe.so \
 *       jade_boss_probe.c -ldl
 *
 * Windows (MinGW/clang):
 *   x86_64-w64-mingw32-gcc -shared -O2 -w -o jade_boss_probe.dll \
 *       jade_boss_probe.c -lws2_32
 *
 * O probe apenas LE campos IL2CPP. Nao chama API do Unity dentro da thread
 * de varredura e nao altera nada no jogo/servidor.
 *
 * Estado publicado (arquivo texto, escrita atomica):
 *   ok=1 t=<ms> px=<x> py=<y> pz=<z> hp=<hp> total=<mobs> count=<boss/elite>
 *   b0=rank:level:hp:x:y:z:dist:netid:nome_percent_encoded
 *   ...
 */

#ifndef _WIN32
#define _GNU_SOURCE
#include <dlfcn.h>
#include <math.h>
#include <sys/syscall.h>
#include <unistd.h>
#else
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <process.h>
/* O cross-compile usa -nostdlib e nao tem math.h; sqrt vem da msvcrt. */
double sqrt(double);
#endif
#include <stdarg.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#ifdef _WIN32
/* winshim/stdio.h minimal: declaracoes usadas pelo probe. */
int fflush(FILE *stream);
int rename(const char *oldpath, const char *newpath);
#endif

#ifdef _WIN32
#define strcasecmp _stricmp
#define GETPID() ((int)_getpid())
#define SLEEP_S(n) Sleep((DWORD)((n) * 1000))
#define SLEEP_MS(n) Sleep((DWORD)(n))
#else
#define GETPID() ((int)getpid())
#define SLEEP_S(n) sleep((unsigned)(n))
#define SLEEP_MS(n) usleep((useconds_t)((n) * 1000))
#endif

/* O PE do jogo e MSVC x64. No Linux/Wine e no MinGW forçamos a ABI Windows. */
#if defined(_MSC_VER)
#define MSABI
#else
#define MSABI __attribute__((ms_abi))
#endif

typedef void Il2CppDomain;
typedef void Il2CppAssembly;
typedef void Il2CppImage;
typedef void Il2CppClass;
typedef void Il2CppField;
typedef void Il2CppObject;
typedef void Il2CppArray;
typedef struct MethodInfo MethodInfo;
typedef struct { void *klass; void *monitor; } Il2CppObjectHeader;
typedef struct { Il2CppObjectHeader obj; void *bounds; size_t max_length; } Il2CppArrayHeader;
typedef struct { Il2CppObjectHeader obj; } Il2CppObjectDef;
typedef struct { Il2CppObjectDef obj; int32_t length; uint16_t chars[1]; } Il2CppString;

static Il2CppDomain* (*il2cpp_domain_get)(void) MSABI;
static Il2CppAssembly* (*il2cpp_domain_assembly_open)(Il2CppDomain*, const char*) MSABI;
static Il2CppImage* (*il2cpp_assembly_get_image)(Il2CppAssembly*) MSABI;
static Il2CppClass* (*il2cpp_class_from_name)(Il2CppImage*, const char*, const char*) MSABI;
static Il2CppField* (*il2cpp_class_get_field_from_name)(Il2CppClass*, const char*) MSABI;
static void (*il2cpp_field_static_get_value)(Il2CppField*, void*) MSABI;
static size_t (*il2cpp_field_get_offset)(Il2CppField*) MSABI;
static Il2CppClass* (*il2cpp_object_get_class)(Il2CppObject*) MSABI;
static size_t (*il2cpp_array_length)(Il2CppArray*) MSABI;
static size_t (*il2cpp_class_array_element_size)(Il2CppClass*) MSABI;
static const char* (*il2cpp_class_get_name)(Il2CppClass*) MSABI;
static Il2CppClass* (*il2cpp_class_get_parent)(Il2CppClass*) MSABI;
static void* (*il2cpp_thread_attach)(Il2CppDomain*) MSABI;

static bool g_loaded = false;
static bool g_debug = true;
static uintptr_t g_pe_base = 0;
static volatile int g_started = 0;
static char g_state_path[512] = "";
static char g_log_path[512] = "";
static long g_scan_ms = 10000;
static long g_publish_ms = 180;
static uint64_t g_last_scan_ms = 0;
static uint64_t g_last_publish_ms = 0;
static uint64_t g_last_diag_ms = 0;

#define MAX_BOSSES 128
typedef struct {
    Il2CppObject *ptr;
    int rank;
    int level;
    int hp;
    float x, y, z;
    uint32_t net_id;
    char name[96];
} BossEntry;

static BossEntry g_bosses[MAX_BOSSES];
static int g_boss_count = 0;
static int g_total_mobs = 0;

static uint64_t now_ms(void) {
#ifdef _WIN32
    static LARGE_INTEGER freq = {0};
    if (!freq.QuadPart) QueryPerformanceFrequency(&freq);
    LARGE_INTEGER c; QueryPerformanceCounter(&c);
    return (uint64_t)(c.QuadPart * 1000 / freq.QuadPart);
#else
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000ULL + (uint64_t)ts.tv_nsec / 1000000ULL;
#endif
}

static long env_long(const char *name, long def, long lo, long hi) {
    const char *v = getenv(name);
    if (!v || !*v) return def;
    long n = strtol(v, NULL, 10);
    if (n < lo) n = lo;
    if (n > hi) n = hi;
    return n;
}

static bool env_bool(const char *name, bool def) {
    const char *v = getenv(name);
    if (!v || !*v) return def;
    if (!strcmp(v, "0") || !strcasecmp(v, "false") || !strcasecmp(v, "no")) return false;
    if (!strcmp(v, "1") || !strcasecmp(v, "true") || !strcasecmp(v, "yes")) return true;
    return def;
}

static void slog(const char *fmt, ...) {
    if (!g_debug || !g_log_path[0]) return;
    va_list ap; va_start(ap, fmt);
    char buf[1024]; vsnprintf(buf, sizeof(buf), fmt, ap); va_end(ap);
    FILE *f = fopen(g_log_path, "a");
    if (f) { fprintf(f, "%llu %s\n", (unsigned long long)now_ms(), buf); fclose(f); }
}

static void diag(const char *fmt, ...) {
    uint64_t t = now_ms();
    if (t - g_last_diag_ms < 3000) return;
    g_last_diag_ms = t;
    if (!g_debug || !g_log_path[0]) return;
    va_list ap; va_start(ap, fmt);
    char buf[1024]; vsnprintf(buf, sizeof(buf), fmt, ap); va_end(ap);
    slog("%s", buf);
}

/* Somente o processo do jogo interessa. */
static bool is_game_process(void) {
#ifndef _WIN32
    char comm[256] = {0};
    FILE *f = fopen("/proc/self/comm", "r");
    if (!f) return true;
    if (fgets(comm, sizeof(comm), f)) {
        char *nl = strchr(comm, '\n');
        if (nl) *nl = 0;
    }
    fclose(f);
    return strstr(comm, "Project Jade") != NULL;
#else
    return true;
#endif
}

static char *next_token(char **cursor) {
    char *s = *cursor;
    while (*s == ' ' || *s == '\t' || *s == '\n' || *s == '\r') s++;
    if (!*s) { *cursor = s; return NULL; }
    char *start = s;
    while (*s && *s != ' ' && *s != '\t' && *s != '\n' && *s != '\r') s++;
    if (*s) *s++ = 0;
    *cursor = s;
    return start;
}

static bool find_pe_base(void) {
    if (g_pe_base) return true;
#ifdef _WIN32
    HMODULE h = GetModuleHandleW(L"GameAssembly.dll");
    if (!h) h = GetModuleHandleA("GameAssembly.dll");
    if (!h) return false;
    g_pe_base = (uintptr_t)h;
#else
    FILE *f = fopen("/proc/self/maps", "r");
    if (!f) return false;
    char line[512];
    while (fgets(line, sizeof(line), f)) {
        if (!strstr(line, "GameAssembly.dll")) continue;
        char *cur = line;
        char *range = next_token(&cur);
        char *perms = next_token(&cur);
        char *offstr = next_token(&cur);
        if (!range || !perms || !offstr) continue;
        unsigned long start = strtoul(range, NULL, 16);
        unsigned long offset = strtoul(offstr, NULL, 16);
        if (start && offset == 0) { g_pe_base = (uintptr_t)start; break; }
    }
    fclose(f);
#endif
    if (g_pe_base) slog("il2cpp: GameAssembly.dll em 0x%llx", (unsigned long long)g_pe_base);
    return g_pe_base != 0;
}

/* Le a tabela de exports do PE (dlsym nao ve exports de DLL Windows). */
static void* pe_export(const char *name) {
    if (!g_pe_base) return NULL;
    uint8_t *b = (uint8_t*)g_pe_base;
    if (b[0] != 'M' || b[1] != 'Z') return NULL;
    int32_t lfanew = *(int32_t*)(b + 0x3C);
    if (lfanew <= 0 || lfanew > 0x100000) return NULL;
    uint8_t *pe = b + lfanew;
    if (memcmp(pe, "PE\0\0", 4) != 0) return NULL;
    uint8_t *opt = pe + 4 + 20;
    if (*(uint16_t*)opt != 0x20B) return NULL;
    uint32_t exp_rva = *(uint32_t*)(opt + 112);
    if (!exp_rva) return NULL;
    uint8_t *exp = b + exp_rva;
    uint32_t num_funcs = *(uint32_t*)(exp + 20);
    uint32_t num_names = *(uint32_t*)(exp + 24);
    uint32_t funcs_rva = *(uint32_t*)(exp + 28);
    uint32_t names_rva = *(uint32_t*)(exp + 32);
    uint32_t ords_rva = *(uint32_t*)(exp + 36);
    if (!num_funcs || !num_names || num_names > 100000) return NULL;
    uint32_t *funcs = (uint32_t*)(b + funcs_rva);
    uint32_t *names = (uint32_t*)(b + names_rva);
    uint16_t *ords = (uint16_t*)(b + ords_rva);
    for (uint32_t i = 0; i < num_names; i++) {
        const char *candidate = (const char*)(b + names[i]);
        if (strcmp(candidate, name) != 0) continue;
        uint16_t ordinal = ords[i];
        if (ordinal >= num_funcs) return NULL;
        uint32_t rva = funcs[ordinal];
        if (!rva) return NULL;
        return b + rva;
    }
    return NULL;
}

static bool load_il2cpp(void) {
    if (!find_pe_base()) return false;
#define S(name) *(void**)&name = (void*)pe_export(#name)
    S(il2cpp_domain_get); S(il2cpp_domain_assembly_open);
    S(il2cpp_assembly_get_image); S(il2cpp_class_from_name);
    S(il2cpp_class_get_field_from_name); S(il2cpp_field_static_get_value);
    S(il2cpp_field_get_offset); S(il2cpp_object_get_class);
    S(il2cpp_array_length); S(il2cpp_class_array_element_size);
    S(il2cpp_class_get_name); S(il2cpp_class_get_parent);
    S(il2cpp_thread_attach);
#undef S
    g_loaded = il2cpp_domain_get && il2cpp_domain_assembly_open &&
               il2cpp_assembly_get_image && il2cpp_class_from_name &&
               il2cpp_class_get_field_from_name && il2cpp_field_get_offset &&
               il2cpp_object_get_class && il2cpp_array_length &&
               il2cpp_class_array_element_size;
    if (g_loaded) slog("il2cpp: resolvido");
    return g_loaded;
}

static void* get_instance_field_ptr(Il2CppObject *obj, const char *name) {
    if (!obj || !il2cpp_object_get_class || !il2cpp_class_get_field_from_name) return NULL;
    Il2CppClass *k = il2cpp_object_get_class(obj);
    while (k) {
        Il2CppField *f = il2cpp_class_get_field_from_name(k, name);
        if (f) {
            size_t off = il2cpp_field_get_offset(f);
            if (off > 200000) return NULL;
            return (void*)((char*)obj + off);
        }
        k = il2cpp_class_get_parent ? il2cpp_class_get_parent(k) : NULL;
    }
    return NULL;
}

static Il2CppObject* static_object_field(Il2CppClass *klass, const char *name) {
    if (!klass || !il2cpp_class_get_field_from_name || !il2cpp_field_static_get_value) return NULL;
    Il2CppField *f = il2cpp_class_get_field_from_name(klass, name);
    if (!f) return NULL;
    Il2CppObject *v = NULL;
    il2cpp_field_static_get_value(f, &v);
    return v;
}

static Il2CppObject* static_field_from_assembly(Il2CppDomain *dom, const char *assembly,
                                                const char *ns, const char *cls,
                                                const char *field) {
    Il2CppAssembly *a = il2cpp_domain_assembly_open(dom, assembly);
    if (!a) return NULL;
    Il2CppImage *img = il2cpp_assembly_get_image(a);
    if (!img) return NULL;
    return static_object_field(il2cpp_class_from_name(img, ns, cls), field);
}

static Il2CppArray* object_array_field(Il2CppObject *obj, const char *name, size_t *esz) {
    if (esz) *esz = 0;
    void *p = get_instance_field_ptr(obj, name);
    if (!p) return NULL;
    Il2CppObject *arr = *(Il2CppObject**)p;
    if (!arr || !il2cpp_class_array_element_size) return NULL;
    Il2CppClass *k = il2cpp_object_get_class(arr);
    if (!k) return NULL;
    if (esz) *esz = il2cpp_class_array_element_size(k);
    return (Il2CppArray*)arr;
}

static int int_instance_field(Il2CppObject *obj, const char *name, int def) {
    void *p = get_instance_field_ptr(obj, name);
    return p ? *(int32_t*)p : def;
}

static Il2CppString* string_instance_field(Il2CppObject *obj, const char *name) {
    void *p = get_instance_field_ptr(obj, name);
    return p ? *(Il2CppString**)p : NULL;
}

/* UTF-16 -> UTF-8 com percent-encoding (%XX), para caber em uma linha. */
static void pct_string(Il2CppString *s, char *out, size_t outsz) {
    if (!out || outsz == 0) return;
    out[0] = 0;
    if (!s) return;
    static const char hex[] = "0123456789ABCDEF";
    size_t j = 0;
    for (int32_t i = 0; i < s->length && j + 7 < outsz; i++) {
        uint16_t c = s->chars[i];
        unsigned char utf8[3];
        size_t n = 0;
        if (c < 0x80) utf8[n++] = (unsigned char)c;
        else if (c < 0x800) {
            utf8[n++] = 0xC0 | (c >> 6);
            utf8[n++] = 0x80 | (c & 0x3F);
        } else {
            utf8[n++] = 0xE0 | (c >> 12);
            utf8[n++] = 0x80 | ((c >> 6) & 0x3F);
            utf8[n++] = 0x80 | (c & 0x3F);
        }
        for (size_t k = 0; k < n; k++) {
            unsigned char uc = utf8[k];
            if ((uc >= 'A' && uc <= 'Z') || (uc >= 'a' && uc <= 'z') ||
                (uc >= '0' && uc <= '9') || uc == '_' || uc == '-' || uc == '.') {
                out[j++] = (char)uc;
            } else {
                out[j++] = '%';
                out[j++] = hex[uc >> 4];
                out[j++] = hex[uc & 0x0F];
            }
        }
    }
    out[j] = 0;
}

/* SimpleMove do jogador local via Mirror.NetworkClient.localPlayer. */
static Il2CppObject* find_local_simple_move(Il2CppDomain *dom) {
    Il2CppAssembly *mirrorAsm = il2cpp_domain_assembly_open(dom, "Mirror");
    if (!mirrorAsm) return NULL;
    Il2CppImage *mirror = il2cpp_assembly_get_image(mirrorAsm);
    if (!mirror) return NULL;
    Il2CppClass *nc = il2cpp_class_from_name(mirror, "Mirror", "NetworkClient");
    if (!nc) return NULL;
    Il2CppObject *lp = static_object_field(nc, "<localPlayer>k__BackingField");
    if (!lp) lp = static_object_field(nc, "localPlayer");
    if (!lp) return NULL;
    void *pb = get_instance_field_ptr(lp, "<NetworkBehaviours>k__BackingField");
    if (!pb) pb = get_instance_field_ptr(lp, "NetworkBehaviours");
    if (!pb) return NULL;
    Il2CppObject *behaviours = *(Il2CppObject**)pb;
    if (!behaviours || !il2cpp_array_length) return NULL;
    size_t n = il2cpp_array_length((Il2CppArray*)behaviours);
    size_t esz = il2cpp_class_array_element_size(il2cpp_object_get_class(behaviours));
    char *base = (char*)behaviours + sizeof(Il2CppArrayHeader);
    for (size_t i = 0; i < n; i++) {
        Il2CppObject *b = *(Il2CppObject**)(base + i * esz);
        if (!b) continue;
        Il2CppClass *bk = il2cpp_object_get_class(b);
        const char *bn = bk && il2cpp_class_get_name ? il2cpp_class_get_name(bk) : NULL;
        if (bn && strcmp(bn, "SimpleMove") == 0) return b;
    }
    return NULL;
}

static uint32_t net_id_of(Il2CppObject *behaviour) {
    void *pn = get_instance_field_ptr(behaviour, "<netIdentity>k__BackingField");
    if (!pn) return 0;
    Il2CppObject *ni = *(Il2CppObject**)pn;
    if (!ni) return 0;
    void *pid = get_instance_field_ptr(ni, "<netId>k__BackingField");
    return pid ? *(uint32_t*)pid : 0;
}

/* Posicao do mob: NetworkTransformReliable.clientSnapshots -> float[16].
 * O cliente guarda dois snapshots de 8 floats; x/y/z ficam em 4/5/6. */
static float net_transform_float(Il2CppObject *nt, int index, int *ok) {
    *ok = 0;
    if (!nt) return 0.f;
    void *pl = get_instance_field_ptr(nt, "clientSnapshots");
    if (!pl) return 0.f;
    Il2CppObject *dict = *(Il2CppObject**)pl;
    if (!dict) return 0.f;
    Il2CppArray *vals = *(Il2CppArray**)((char*)dict + 24);
    if (!vals || !il2cpp_array_length || il2cpp_array_length(vals) <= (size_t)index) return 0.f;
    float *arr = (float*)((char*)vals + sizeof(Il2CppArrayHeader));
    *ok = 1;
    return arr[index];
}

static float mob_snapshot_float(Il2CppObject *mob, int index, int *ok) {
    *ok = 0;
    void *pm = get_instance_field_ptr(mob, "movement");
    if (!pm) return 0.f;
    Il2CppObject *mv = *(Il2CppObject**)pm;
    if (!mv) return 0.f;
    return net_transform_float(mv, index, ok);
}

static void state_vec(Il2CppObject *obj, const char *field, float out[3]) {
    out[0] = out[1] = out[2] = 0.f;
    void *p = get_instance_field_ptr(obj, field);
    if (p) memcpy(out, p, sizeof(float) * 3);
}

static int boss_index_of(Il2CppObject *m) {
    for (int i = 0; i < g_boss_count; i++)
        if (g_bosses[i].ptr == m) return i;
    if (g_boss_count >= MAX_BOSSES) return -1;
    int i = g_boss_count++;
    memset(&g_bosses[i], 0, sizeof(g_bosses[i]));
    g_bosses[i].ptr = m;
    return i;
}

static bool contains_ci(const char *hay, const char *needle) {
    if (!hay || !needle || !*needle) return false;
    size_t nlen = strlen(needle);
    for (const char *p = hay; *p; p++) {
        size_t i = 0;
        while (needle[i] && p[i]) {
            char a = p[i], b = needle[i];
            if (a >= 'A' && a <= 'Z') a = (char)(a + 32);
            if (b >= 'A' && b <= 'Z') b = (char)(b + 32);
            if (a != b) break;
            i++;
        }
        if (i == nlen) return true;
    }
    return false;
}

static void note_mob(Il2CppObject *m) {
    if (!m) return;
    void *pdata = get_instance_field_ptr(m, "data");
    if (!pdata) return;
    Il2CppObject *data = *(Il2CppObject**)pdata;
    if (!data) return;
    int rank = int_instance_field(data, "rank", -1);
    if (rank < 0) return;

    Il2CppString *dn = string_instance_field(data, "displayName");
    Il2CppString *eid = string_instance_field(data, "enemyID");
    char dnbuf[96], eidbuf[96];
    pct_string(dn, dnbuf, sizeof(dnbuf));
    pct_string(eid, eidbuf, sizeof(eidbuf));
    slog("mob: rank=%d name=%s id=%s ptr=%p", rank,
         dnbuf[0] ? dnbuf : "?", eidbuf[0] ? eidbuf : "?", (void*)m);

    /* Heuristica: alguns mobs aparecem como Elite/Boss no jogo mas rank==0. */
    if (rank == 0) {
        if (contains_ci(dnbuf, "boss") || contains_ci(eidbuf, "boss")) rank = 2;
        else if (contains_ci(dnbuf, "elite") || contains_ci(eidbuf, "elite")) rank = 1;
    }
    if (rank < 1 || rank > 2) return; /* 1=Elite, 2=Boss */

    int ox, oy, oz;
    float x = mob_snapshot_float(m, 4, &ox);
    float y = mob_snapshot_float(m, 5, &oy);
    float z = mob_snapshot_float(m, 6, &oz);
    if (!ox || !oy || !oz) return;

    int i = boss_index_of(m);
    if (i < 0) return;
    BossEntry *b = &g_bosses[i];
    b->rank = rank;
    b->level = int_instance_field(data, "level", 0);
    b->hp = int_instance_field(m, "health", -1);
    b->x = x; b->y = y; b->z = z;
    b->net_id = net_id_of(m);
    Il2CppString *name = dn ? dn : eid;
    pct_string(name, b->name, sizeof(b->name));
    if (!b->name[0]) snprintf(b->name, sizeof(b->name), "rank%d", rank);
}

static void scan_hashset(Il2CppObject *set) {
    if (!set) return;
    int32_t count = int_instance_field(set, "_count", 0);
    size_t esz = 0;
    Il2CppArray *entries = object_array_field(set, "_entries", &esz);
    if (!entries) return;
    size_t n = il2cpp_array_length(entries);
    size_t limit = (count > 0 && count < 8192) ? (size_t)count + 128 : n;
    if (n > limit) n = limit;
    char *base = (char*)entries + sizeof(Il2CppArrayHeader);
    for (size_t i = 0; i < n; i++) {
        char *e = base + i * 16; /* HashSet.Entry: hash(4) + next(4) + ptr(8) */
        if (*(int32_t*)e < 0) continue;
        Il2CppObject *m = *(Il2CppObject**)(e + 8);
        if (!m) continue;
        Il2CppClass *mk = il2cpp_object_get_class(m);
        const char *mn = mk && il2cpp_class_get_name ? il2cpp_class_get_name(mk) : NULL;
        if (!mn || strcmp(mn, "JadeMonster") != 0) continue;
        g_total_mobs++;
        note_mob(m);
    }
}

static void scan_network_identity(Il2CppObject *ni) {
    void *pb = get_instance_field_ptr(ni, "<NetworkBehaviours>k__BackingField");
    if (!pb) pb = get_instance_field_ptr(ni, "NetworkBehaviours");
    if (!pb) return;
    Il2CppObject *arr = *(Il2CppObject**)pb;
    if (!arr || !il2cpp_array_length) return;
    size_t n = il2cpp_array_length((Il2CppArray*)arr);
    size_t esz = il2cpp_class_array_element_size(il2cpp_object_get_class(arr));
    char *base = (char*)arr + sizeof(Il2CppArrayHeader);
    for (size_t i = 0; i < n; i++) {
        Il2CppObject *b = *(Il2CppObject**)(base + i * esz);
        if (!b) continue;
        Il2CppClass *bk = il2cpp_object_get_class(b);
        const char *bn = bk && il2cpp_class_get_name ? il2cpp_class_get_name(bk) : NULL;
        if (bn && strcmp(bn, "JadeMonster") == 0) {
            g_total_mobs++;
            note_mob(b);
        }
    }
}

static void scan_mobs(Il2CppDomain *dom, Il2CppImage *asmcs) {
    g_boss_count = 0;
    g_total_mobs = 0;

    /* Fonte 1: SimpleMove.areaMonsters (HashSet<JadeMonster>). */
    Il2CppClass *smk = asmcs ? il2cpp_class_from_name(asmcs, "", "SimpleMove") : NULL;
    scan_hashset(smk ? static_object_field(smk, "areaMonsters") : NULL);

    /* Fonte 2: Mirror.NetworkClient.spawned (Dictionary<uint, NetworkIdentity>).
     * Cobre mobs que por algum motivo nao estejam no HashSet. */
    Il2CppObject *dict = static_field_from_assembly(dom, "Mirror", "Mirror",
                                                   "NetworkClient", "spawned");
    if (dict) {
        int32_t count = int_instance_field(dict, "_count", 0);
        size_t esz = 0;
        Il2CppArray *entries = object_array_field(dict, "_entries", &esz);
        if (entries) {
            size_t n = il2cpp_array_length(entries);
            size_t limit = (count > 0 && count < 8192) ? (size_t)count + 128 : n;
            if (n > limit) n = limit;
            char *base = (char*)entries + sizeof(Il2CppArrayHeader);
            for (size_t i = 0; i < n; i++) {
                char *e = base + i * 24; /* Entry: hash(4)+next(4)+key(4)+pad(4)+ptr(8) */
                if (*(int32_t*)e < 0) continue;
                Il2CppObject *ni = *(Il2CppObject**)(e + 16);
                if (ni) scan_network_identity(ni);
            }
        }
    }
}

static void publish_state(Il2CppObject *player) {
    if (!g_state_path[0]) return;
    float pp[3] = {0.f, 0.f, 0.f};
    int hp = -1;
    if (player) {
        state_vec(player, "state", pp);
        hp = int_instance_field(player, "health", -1);
    }

    char tmp_path[600];
    snprintf(tmp_path, sizeof(tmp_path), "%s.tmp", g_state_path);
    FILE *f = fopen(tmp_path, "w");
    if (!f) return;
    fprintf(f, "ok=%d t=%llu px=%.3f py=%.3f pz=%.3f hp=%d total=%d count=%d\n",
            player ? 1 : 0, (unsigned long long)now_ms(),
            pp[0], pp[1], pp[2], hp, g_total_mobs, g_boss_count);

    /* Ordena por distancia para o overlay mostrar os mais proximos primeiro. */
    int order[MAX_BOSSES];
    float dist[MAX_BOSSES];
    for (int i = 0; i < g_boss_count; i++) {
        order[i] = i;
        float dx = g_bosses[i].x - pp[0], dz = g_bosses[i].z - pp[2];
        dist[i] = dx * dx + dz * dz;
    }
    for (int i = 0; i < g_boss_count; i++) {
        for (int j = i + 1; j < g_boss_count; j++) {
            if (dist[order[j]] < dist[order[i]]) {
                int t = order[i]; order[i] = order[j]; order[j] = t;
            }
        }
    }
    for (int k = 0; k < g_boss_count; k++) {
        BossEntry *b = &g_bosses[order[k]];
        float dx = b->x - pp[0], dz = b->z - pp[2];
        float d = (float)sqrt((double)(dx * dx + dz * dz));
        fprintf(f, "b%d=%d:%d:%d:%.3f:%.3f:%.3f:%.2f:%u:%s\n",
                k, b->rank, b->level, b->hp, b->x, b->y, b->z, d,
                b->net_id, b->name);
    }
    fflush(f);
    fclose(f);
    rename(tmp_path, g_state_path);
}

static void* worker(void *arg) {
    (void)arg;
    /* Pequeno atraso para o jogo terminar de carregar. */
    const char *sd = getenv("JADE_BOSS_START_DELAY");
    long delay = sd && *sd ? strtol(sd, NULL, 10) : 2;
    if (delay > 0) SLEEP_S(delay);
    for (int i = 0; i < 60 && !is_game_process(); i++) SLEEP_S(1);
    if (!is_game_process()) return NULL;

    g_debug = env_bool("JADE_BOSS_DEBUG", true);
    const char *logp = getenv("JADE_BOSS_LOG");
    if (logp && *logp) snprintf(g_log_path, sizeof(g_log_path), "%s", logp);
    g_scan_ms = env_long("JADE_BOSS_SCAN_MS", 10000, 80, 60000);
    g_publish_ms = env_long("JADE_BOSS_PUBLISH_MS", 180, 60, 5000);

#ifndef _WIN32
    if (!g_log_path[0]) snprintf(g_log_path, sizeof(g_log_path), "/tmp/opencode/jade_boss.log");
#else
    if (!g_log_path[0]) {
        const char *tmp = getenv("TEMP");
        snprintf(g_log_path, sizeof(g_log_path), "%s\\jade_boss.log", tmp ? tmp : ".");
    }
#endif

    slog("init pid=%d state=%s scan=%ldms publish=%ldms",
         GETPID(), g_state_path, g_scan_ms, g_publish_ms);

    Il2CppObject *player = NULL;
    uint64_t last_resolve = 0;
#ifdef _WIN32
    bool attached = false;
#endif

    for (;;) {
        if (!g_loaded && !load_il2cpp()) { SLEEP_S(2); continue; }
#ifdef _WIN32
        if (!attached && il2cpp_thread_attach) {
            il2cpp_thread_attach(il2cpp_domain_get());
            attached = true;
        }
#endif
        Il2CppDomain *dom = il2cpp_domain_get();
        if (!dom) { SLEEP_S(2); continue; }
        Il2CppAssembly *asmcsA = il2cpp_domain_assembly_open(dom, "Assembly-CSharp");
        if (!asmcsA) { SLEEP_S(2); continue; }
        Il2CppImage *asmcs = il2cpp_assembly_get_image(asmcsA);
        if (!asmcs) { SLEEP_S(2); continue; }

        uint64_t t = now_ms();
        if (!player || t - last_resolve >= 1000) {
            player = find_local_simple_move(dom);
            last_resolve = t;
        }
        if (t - g_last_scan_ms >= (uint64_t)g_scan_ms) {
            g_last_scan_ms = t;
            scan_mobs(dom, asmcs);
            diag("scan: total=%d bosses=%d player=%p", g_total_mobs, g_boss_count, (void*)player);
        }
        if (t - g_last_publish_ms >= (uint64_t)g_publish_ms) {
            g_last_publish_ms = t;
            publish_state(player);
        }
        SLEEP_MS(50);
    }
    return NULL;
}

#ifdef _WIN32
static DWORD WINAPI worker_thread(LPVOID unused) {
    (void)unused;
    worker(NULL);
    return 0;
}
#endif

#ifndef _WIN32
static void* spawn_wine_thread(void);
#endif

static void start_worker(void) {
    if (g_started) return;
    g_started = 1;
#ifdef _WIN32
    HANDLE th = CreateThread(NULL, 0, (LPTHREAD_START_ROUTINE)worker_thread,
                             NULL, 0, NULL);
    if (th) CloseHandle(th);
    else g_started = 0;
#else
    /* Nao usar pthread_create: a thread ficaria sem TEB do Windows e o
     * runtime IL2CPP morre ao acessar os proprios campos. A thread e criada
     * via ntdll (NtCreateThreadEx), na thread principal do jogo. */
    if (spawn_wine_thread() == NULL) g_started = 0;
#endif
}

#ifdef _WIN32
__declspec(dllexport)
#else
__attribute__((visibility("default")))
#endif
int jade_boss_start(const char *state_path) {
    if (state_path && *state_path)
        snprintf(g_state_path, sizeof(g_state_path), "%s", state_path);
    else if (!g_state_path[0]) {
#ifndef _WIN32
        snprintf(g_state_path, sizeof(g_state_path), "/tmp/opencode/jade_boss_state.txt");
#else
        const char *tmp = getenv("TEMP");
        snprintf(g_state_path, sizeof(g_state_path), "%s\\jade_boss_state.txt", tmp ? tmp : ".");
#endif
    }
    start_worker();
    return g_started ? 1 : 0;
}

#ifndef _WIN32
/* Wine nao exporta CreateThread como simbolo ELF. O ntdll.so exporta
 * NtCreateThreadEx; chamado da thread principal do jogo, ele cria uma thread
 * com TEB do Windows, que e o que o runtime IL2CPP exige. */
typedef int (*NtCreateThreadExFn)(void **handle, unsigned long access,
                                  void *obj_attr, void *process,
                                  void *start, void *arg,
                                  unsigned long flags, size_t zero_bits,
                                  size_t stack, size_t max_stack,
                                  void *attr_list);

static unsigned long __attribute__((ms_abi)) wine_worker_entry(void *arg) {
    worker(arg);
    return 0;
}

static NtCreateThreadExFn find_nt_create_thread_ex(void) {
    static NtCreateThreadExFn fn = NULL;
    if (fn) return fn;
    static const char *paths[] = {
        "ntdll.so",
        "/usr/lib/wine/x86_64-unix/ntdll.so",
        "/usr/lib64/wine/x86_64-unix/ntdll.so",
        "/usr/local/lib/wine/x86_64-unix/ntdll.so",
    };
    for (size_t i = 0; i < sizeof(paths) / sizeof(paths[0]); i++) {
        void *h = dlopen(paths[i], RTLD_LAZY | RTLD_LOCAL);
        if (!h) continue;
        void *p = dlsym(h, "NtCreateThreadEx");
        if (p) { fn = (NtCreateThreadExFn)p; break; }
    }
    return fn;
}

static void* spawn_wine_thread(void) {
    NtCreateThreadExFn fn = find_nt_create_thread_ex();
    if (!fn) return NULL;
    void *handle = NULL;
    fn(&handle, 0, NULL, (void*)-1, (void*)wine_worker_entry, NULL,
       0, 0, 0, 0, NULL);
    return handle;
}

/* O construtor roda no LD_PRELOAD, antes do Wine montar o TEB/IL2CPP. So
 * guarda o caminho; a thread nasce no primeiro clock_gettime da thread
 * principal do jogo (mesmo truque do jade-bot). */
__attribute__((constructor))
static void jade_boss_ctor(void) {
    const char *p = getenv("JADE_BOSS_STATE");
    if (p && *p) snprintf(g_state_path, sizeof(g_state_path), "%s", p);
}

static volatile int g_hook_done = 0;
static volatile int g_spawn_busy = 0;
static volatile int g_spawn_attempts = 0;

int clock_gettime(clockid_t clk_id, struct timespec *tp) {
    static int (*real_clock_gettime)(clockid_t, struct timespec *) = NULL;
    static volatile int resolving = 0;
    if (!real_clock_gettime && !resolving) {
        resolving = 1;
        real_clock_gettime = (int (*)(clockid_t, struct timespec *))
            dlsym(RTLD_NEXT, "clock_gettime");
        resolving = 0;
    }
    int rc = real_clock_gettime ? real_clock_gettime(clk_id, tp) : -1;
    if (!g_hook_done && !g_spawn_busy && !g_started &&
        g_spawn_attempts < 200 &&
        (long)syscall(SYS_gettid) == (long)GETPID() && is_game_process()) {
        g_spawn_busy = 1;
        g_spawn_attempts++;
        if (spawn_wine_thread() != NULL) {
            g_started = 1;
            g_hook_done = 1;
        }
        g_spawn_busy = 0;
    }
    return rc;
}
#endif
