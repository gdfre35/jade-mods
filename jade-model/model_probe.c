/*
 * Project Jade MMO — detector usado somente pela ferramenta de aparencia.
 * Compila em:
 *   Linux/Wine : jade_model_probe.so  (LD_PRELOAD)
 *   Windows    : jade_model_probe.dll (injetada por injetar_model.py)
 *
 * Tecnica usada:
 *   - le a tabela de exports do PE (GameAssembly.dll) diretamente;
 *   - localiza o PlayerNameplate do jogador local varrendo a memoria;
 *   - escreve somente campos visuais gerenciados (bodyColorId/rankCapeStyle);
 *   - NENHUMA chamada a API do Unity dentro da thread (derruba o cliente no Wine);
 *   - sem audio, sem socket, sem bot e sem mod de som.
 */

#ifndef _WIN32
#define _GNU_SOURCE
#include <dlfcn.h>
#include <pthread.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>
#include <fcntl.h>
#include <sys/stat.h>
#else
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <process.h>
#include <winsock2.h>
#include <ws2tcpip.h>
#endif
#include <stdarg.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#ifdef _WIN32
#define strcasecmp _stricmp
#define GETPID() ((int)_getpid())
#define SLEEP_S(n) Sleep((DWORD)((n) * 1000))
#define SLEEP_MS(n) Sleep((DWORD)(n))
#define SEND_FLAGS 0
#else
#define GETPID() ((int)getpid())
#define SLEEP_S(n) sleep((unsigned)(n))
#define SLEEP_MS(n) usleep((useconds_t)((n) * 1000))
#define SEND_FLAGS MSG_NOSIGNAL
#endif

/* O PE e compilado com MSVC. No Linux (Wine) e no MinGW precisamos forcar a ABI
 * Windows x64; no MSVC ela ja e o padrao. */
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
static void* (*il2cpp_thread_attach)(Il2CppDomain*) MSABI;
typedef struct MethodInfo MethodInfo;
static MethodInfo* (*il2cpp_class_get_method_from_name)(Il2CppClass*, const char*, int) MSABI;
static Il2CppObject* (*il2cpp_runtime_invoke)(MethodInfo*, void*, void**, void**) MSABI;
static uint32_t (*il2cpp_method_get_param_count)(MethodInfo*) MSABI;

static bool g_loaded = false;
#define MAX_TRACKED_MOBS 512
static bool g_debug = true;
static long g_poll_ms = 25;
static long g_debounce_ms = 120;
static bool g_require_rising = true;
static bool g_enable_mouse_rate = true;
static long g_slot_cooldown_ms = 200;
static long g_mouse_rate_divisor = 1;
static uint64_t g_last_slot_ms[256] = {0};
static uint32_t g_mouse_tick[256] = {0};
static uint64_t g_last_fire_ms = 0;
static uint64_t g_last_log_ms = 0;
static uint64_t g_last_diag_ms = 0;
static bool g_diag_loaded = false;
static bool g_enable_auto = true;
static bool g_enable_deaths = true;
static long g_auto_cooldown_ms = 250;
static long g_death_cooldown_ms = 1000;
static long g_mob_scan_ms = 300;
static uint64_t g_last_auto_ms = 0;
static uint64_t g_last_player_death_ms = 0;
static uint64_t g_last_mob_death_ms = 0;
static uint64_t g_last_mob_scan_ms = 0;
static uint64_t g_last_state_ms = 0;
static Il2CppObject *g_mob_ptrs[MAX_TRACKED_MOBS];
static int32_t g_mob_hp[MAX_TRACKED_MOBS];
static uint64_t g_mob_seen_gen[MAX_TRACKED_MOBS];
static uint64_t g_scan_gen = 0;
static uint64_t g_last_published_gen = 0;
static int g_socket_fd = -1;
static unsigned short g_port = 49777;
static long g_start_delay = 15;
static char g_log_path[512] = "";
#ifndef _WIN32
#else
#endif

/* Auto ataque (botao esquerdo) e mortes. */
static char g_state_path[512] = "";
#define MAX_TRACKED_MOBS 512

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

static void* get_instance_field_ptr(Il2CppObject *obj, const char *name);

static int32_t int_instance_field(Il2CppObject *obj, const char *name) {
    void *p = get_instance_field_ptr(obj, name);
    return p ? *(int32_t*)p : -1;
}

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

static void slog(const char *fmt, ...);

static void diag(const char *fmt, ...) {
    uint64_t t = now_ms();
    if (t - g_last_diag_ms < 3000) return;
    g_last_diag_ms = t;
    va_list ap; va_start(ap, fmt);
    char buf[1024];
    vsnprintf(buf, sizeof(buf), fmt, ap);
    va_end(ap);
    slog("%s", buf);
}

/* So o processo do jogo interessa (no Windows a DLL so entra no jogo). */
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
    (void)0;
    return true;
#endif
}

static void slog(const char *fmt, ...) {
    if (!g_debug) return;
    va_list ap; va_start(ap, fmt);
    char buf[1024];
    vsnprintf(buf, sizeof(buf), fmt, ap);
    va_end(ap);
    FILE *f = fopen(g_log_path, "a");
    if (f) {
        fprintf(f, "%llu %s\n", (unsigned long long)now_ms(), buf);
        fclose(f);
    }
}

/* Separador simples, portavel (strtok_r nao existe no Windows). */

static uintptr_t g_pe_base = 0;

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
    if (!g_pe_base) return false;
#endif
    slog("il2cpp: GameAssembly.dll mapeada em 0x%llx", (unsigned long long)g_pe_base);
    return true;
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
    if (*(uint16_t*)opt != 0x20B) return NULL; /* PE32+ */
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
    if (!find_pe_base()) {
#ifndef _WIN32
        diag("il2cpp: GameAssembly.dll nao encontrada em /proc/self/maps");
#else
        diag("il2cpp: GameAssembly.dll nao encontrada no processo");
#endif
        return false;
    }
#define S(name) *(void**)&name = (void*)pe_export(#name)
    S(il2cpp_domain_get); S(il2cpp_domain_assembly_open); S(il2cpp_assembly_get_image);
    S(il2cpp_class_from_name); S(il2cpp_class_get_field_from_name);
    S(il2cpp_field_static_get_value); S(il2cpp_field_get_offset);
    S(il2cpp_object_get_class); S(il2cpp_array_length);
    S(il2cpp_class_array_element_size); S(il2cpp_class_get_name);
    S(il2cpp_thread_attach);
    S(il2cpp_class_get_method_from_name); S(il2cpp_runtime_invoke);
    S(il2cpp_method_get_param_count);
#undef S
    g_loaded = il2cpp_domain_get && il2cpp_domain_assembly_open &&
               il2cpp_assembly_get_image && il2cpp_class_from_name &&
               il2cpp_class_get_field_from_name && il2cpp_field_get_offset &&
               il2cpp_object_get_class && il2cpp_array_length;
    if (!g_diag_loaded) {
        g_diag_loaded = true;
        slog("il2cpp: domain_get=%d asm_open=%d class_from_name=%d field_offset=%d loaded=%d",
             il2cpp_domain_get != NULL, il2cpp_domain_assembly_open != NULL,
             il2cpp_class_from_name != NULL, il2cpp_field_get_offset != NULL, g_loaded ? 1 : 0);
    }
    return g_loaded;
}

static void* get_instance_field_ptr(Il2CppObject *obj, const char *name) {
    if (!obj || !il2cpp_object_get_class) return NULL;
    Il2CppClass *klass = il2cpp_object_get_class(obj);
    Il2CppField *f = il2cpp_class_get_field_from_name(klass, name);
    if (!f) return NULL;
    return (void*)((char*)obj + il2cpp_field_get_offset(f));
}

static Il2CppObject* static_object_field(Il2CppClass *klass, const char *name) {
    if (!klass) return NULL;
    Il2CppField *f = il2cpp_class_get_field_from_name(klass, name);
    if (!f) return NULL;
    Il2CppObject *v = NULL;
    il2cpp_field_static_get_value(f, &v);
    return v;
}

/* Campo estatico de uma classe em outra assembly (ex.: Mirror.NetworkClient). */
static Il2CppObject* static_field_from_assembly(Il2CppDomain *dom, const char *assembly,
                                               const char *ns, const char *cls,
                                               const char *field) {
    Il2CppAssembly *a = il2cpp_domain_assembly_open(dom, assembly);
    if (!a) return NULL;
    Il2CppImage *img = il2cpp_assembly_get_image(a);
    if (!img) return NULL;
    return static_object_field(il2cpp_class_from_name(img, ns, cls), field);
}

/* Le um campo do tipo array e devolve o tamanho do elemento. */
static Il2CppArray* object_array_field(Il2CppObject *obj, const char *name, size_t *esz) {
    *esz = 0;
    void *p = get_instance_field_ptr(obj, name);
    if (!p) return NULL;
    Il2CppObject *arr = *(Il2CppObject**)p;
    if (!arr || !il2cpp_class_array_element_size) return NULL;
    Il2CppClass *k = il2cpp_object_get_class(arr);
    if (!k) return NULL;
    *esz = il2cpp_class_array_element_size(k);
    return (Il2CppArray*)arr;
}

/* UTF-16 (IL2CPP string) -> UTF-8, com escape de JSON. */
static void json_string(Il2CppString *s, char *out, size_t outsz) {
    if (!out || outsz == 0) return;
    out[0] = 0;
    if (!s) return;
    size_t j = 0;
    int32_t len = s->length;
    for (int32_t i = 0; i < len && j + 7 < outsz; i++) {
        uint16_t c = s->chars[i];
        char utf8[5] = {0};
        size_t n = 0;
        if (c < 0x80) { utf8[n++] = (char)c; }
        else if (c < 0x800) { utf8[n++] = 0xC0 | (c >> 6); utf8[n++] = 0x80 | (c & 0x3F); }
        else { utf8[n++] = 0xE0 | (c >> 12); utf8[n++] = 0x80 | ((c >> 6) & 0x3F); utf8[n++] = 0x80 | (c & 0x3F); }
        for (size_t k = 0; k < n; k++) {
            unsigned char uc = (unsigned char)utf8[k];
            if (uc == '"' || uc == '\\') { out[j++] = '\\'; out[j++] = (char)uc; }
            else if (uc < 0x20) j += (size_t)snprintf(out + j, outsz - j, "\\u%04x", uc);
            else out[j++] = (char)uc;
        }
    }
    out[j] = 0;
}

/* JadeSkillCatalog.Active[slot].Id -> string UTF-8. */
static void skill_id(uint8_t slot, char *out, size_t outsz) {
    if (!out || outsz == 0) return;
    out[0] = 0;
    Il2CppDomain *dom = il2cpp_domain_get();
    if (!dom) return;
    Il2CppAssembly *a = il2cpp_domain_assembly_open(dom, "Assembly-CSharp");
    if (!a) return;
    Il2CppImage *img = il2cpp_assembly_get_image(a);
    if (!img) return;
    Il2CppClass *cat = il2cpp_class_from_name(img, "", "JadeSkillCatalog");
    if (!cat) return;
    Il2CppArray *active = (Il2CppArray*)static_object_field(cat, "Active");
    if (!active) return;
    size_t count = il2cpp_array_length(active);
    if ((size_t)slot >= count) return;
    Il2CppClass *arrklass = il2cpp_object_get_class((Il2CppObject*)active);
    size_t esz = il2cpp_class_array_element_size(arrklass);
    char *base = (char*)active + sizeof(Il2CppArrayHeader);
    Il2CppObject *skill = *(Il2CppObject**)(base + (size_t)slot * esz);
    if (!skill) return;
    Il2CppField *idf = il2cpp_class_get_field_from_name(il2cpp_object_get_class(skill), "Id");
    if (!idf) return;
    Il2CppString *id = *(Il2CppString**)((char*)skill + il2cpp_field_get_offset(idf));
    json_string(id, out, outsz);
}

/* SimpleMove do jogador local, atraves de Mirror.NetworkClient.localPlayer. */
static Il2CppObject* find_local_simple_move(Il2CppDomain *dom, Il2CppImage *asmcs) {
    Il2CppAssembly *mirrorAsm = il2cpp_domain_assembly_open(dom, "Mirror");
    if (!mirrorAsm) return NULL;
    Il2CppImage *mirror = il2cpp_assembly_get_image(mirrorAsm);
    if (!mirror) return NULL;
    Il2CppClass *nc = il2cpp_class_from_name(mirror, "Mirror", "NetworkClient");
    if (!nc) return NULL;
    Il2CppObject *lp = static_object_field(nc, "<localPlayer>k__BackingField");
    if (!lp) lp = static_object_field(nc, "localPlayer");
    if (!lp) return NULL;
    Il2CppClass *lpklass = il2cpp_object_get_class(lp);
    if (!lpklass) return NULL;
    Il2CppObject *behaviours = *(Il2CppObject**)get_instance_field_ptr(lp, "<NetworkBehaviours>k__BackingField");
    if (!behaviours) behaviours = *(Il2CppObject**)get_instance_field_ptr(lp, "NetworkBehaviours");
    if (!behaviours) return NULL;
    size_t n = il2cpp_array_length((Il2CppArray*)behaviours);
    size_t esz = il2cpp_class_array_element_size(il2cpp_object_get_class(behaviours));
    char *base = (char*)behaviours + sizeof(Il2CppArrayHeader);
    (void)asmcs;
    for (size_t i = 0; i < n; i++) {
        Il2CppObject *b = *(Il2CppObject**)(base + i * esz);
        if (!b) continue;
        Il2CppClass *bk = il2cpp_object_get_class(b);
        const char *bn = bk && il2cpp_class_get_name ? il2cpp_class_get_name(bk) : NULL;
        if (bn && strcmp(bn, "SimpleMove") == 0) return b;
    }
    return NULL;
}

static void send_event_id(const char *id, uint8_t slot, const char *source) {
    (void)id; (void)slot; (void)source;
}


/* --- Mortes de mobs (leitura passiva de JadeMonster.health) --- */

static int mob_slot(Il2CppObject *m) {
    for (int i = 0; i < MAX_TRACKED_MOBS; i++) {
        if (g_mob_ptrs[i] == m) return i;
        if (!g_mob_ptrs[i]) {
            g_mob_ptrs[i] = m;
            g_mob_hp[i] = -1; /* primeiro avisto: nao dispara morte */
            return i;
        }
    }
    return -1;
}

static void note_mob_health(Il2CppObject *m, uint64_t t) {
    void *p = get_instance_field_ptr(m, "health");
    if (!p) return;
    int32_t hp = *(int32_t*)p;
    int i = mob_slot(m);
    if (i < 0) return;
    g_mob_seen_gen[i] = g_scan_gen;
    int32_t prev = g_mob_hp[i];
    g_mob_hp[i] = hp;
    if (prev > 0 && hp <= 0 &&
        t - g_last_mob_death_ms >= (uint64_t)g_death_cooldown_ms) {
        send_event_id("mob_death", 255, "JadeMonster.health");
        g_last_mob_death_ms = t;
    }
    if (hp <= 0) {
        /* Nao guarda ponteiro de mob morto: ele pode ser libertado a qualquer
         * momento e uma leitura tardia causa c0000005. */
        g_mob_ptrs[i] = NULL;
        g_mob_hp[i] = 0;
        g_mob_seen_gen[i] = 0;
    }
}

static void scan_network_identity(Il2CppObject *ni, uint64_t t) {
    void *p = get_instance_field_ptr(ni, "<NetworkBehaviours>k__BackingField");
    if (!p) p = get_instance_field_ptr(ni, "NetworkBehaviours");
    if (!p) return;
    Il2CppObject *arr = *(Il2CppObject**)p;
    if (!arr || !il2cpp_array_length) return;
    size_t n = il2cpp_array_length((Il2CppArray*)arr);
    size_t esz = 0;
    Il2CppClass *k = il2cpp_object_get_class(arr);
    if (!k || !il2cpp_class_array_element_size) return;
    esz = il2cpp_class_array_element_size(k);
    char *base = (char*)arr + sizeof(Il2CppArrayHeader);
    for (size_t i = 0; i < n; i++) {
        Il2CppObject *b = *(Il2CppObject**)(base + i * esz);
        if (!b) continue;
        Il2CppClass *bk = il2cpp_object_get_class(b);
        const char *bn = bk && il2cpp_class_get_name ? il2cpp_class_get_name(bk) : NULL;
        if (bn && strcmp(bn, "JadeMonster") == 0) note_mob_health(b, t);
    }
}


/* Estado publicado para o daemon do bot: vida, XP, posicao do jogador e
 * quantidade de mobs vivos por perto. Apenas leitura de campos IL2CPP. */
static int32_t player_int_field(Il2CppObject *player, const char *name) {
    void *p = get_instance_field_ptr(player, name);
    return p ? *(int32_t*)p : 0;
}

static void state_vec(Il2CppObject *obj, const char *field, float out[3]) {
    out[0] = out[1] = out[2] = 0.f;
    void *p = get_instance_field_ptr(obj, field);
    if (p) memcpy(out, p, sizeof(float) * 3);
}

/* Posicao do mob vem do historico de snapshots de rede do NetworkTransform:
 * clientSnapshots e um Dictionary; o array de valores tem 16 floats (2
 * snapshots de 8 floats). indice 4=x, 5=y, 6=z. */
static float mob_snapshot_float(Il2CppObject *mob, int index, int *ok) {
    *ok = 0;
    void *pm = get_instance_field_ptr(mob, "movement");
    if (!pm) return 0.f;
    Il2CppObject *mv = *(Il2CppObject**)pm;
    if (!mv) return 0.f;
    void *pl = get_instance_field_ptr(mv, "clientSnapshots");
    if (!pl) return 0.f;
    Il2CppObject *dict = *(Il2CppObject**)pl;
    if (!dict) return 0.f;
    Il2CppArray *vals = *(Il2CppArray**)((char*)dict + 24);
    if (!vals || !il2cpp_array_length || il2cpp_array_length(vals) <= index) return 0.f;
    float *arr = (float*)((char*)vals + sizeof(Il2CppArrayHeader));
    *ok = 1;
    return arr[index];
}


/* ---------------- ferramenta de modelo ---------------- */

typedef struct {
    bool enabled;
    int body_color_id;
    int cape_style;
    long apply_ms;
} ModelCfg;

static ModelCfg g_cfg = { true, -1, -1, 250 };
static char g_cfg_path[512] = {0};
static Il2CppClass *g_np_class = NULL;
static uintptr_t g_np = 0;
static int g_color_count = 0;
static bool g_color_count_checked = false;

static void ensure_parent_dir(const char *path) {
    if (!path || !*path) return;
    char buf[512];
    snprintf(buf, sizeof(buf), "%s", path);
    char *slash = strrchr(buf, '/');
#ifdef _WIN32
    char *bs = strrchr(buf, '\\');
    if (bs && (!slash || bs > slash)) slash = bs;
#endif
    if (!slash) return;
    *slash = 0;
#ifdef _WIN32
    CreateDirectoryA(buf, NULL);
#else
    mkdir(buf, 0755);
#endif
}

static void default_paths(void) {
    if (!g_cfg_path[0]) {
        const char *custom = getenv("JADE_MODEL_CONFIG");
        if (custom && *custom) snprintf(g_cfg_path, sizeof(g_cfg_path), "%s", custom);
#ifdef _WIN32
        else {
            const char *base = getenv("LOCALAPPDATA");
            if (!base || !*base) base = getenv("TEMP");
            snprintf(g_cfg_path, sizeof(g_cfg_path),
                     "%s\\.jade-model\\model-settings.txt", base ? base : ".");
        }
#else
        else snprintf(g_cfg_path, sizeof(g_cfg_path), "%s/.jade-model/model-settings.txt",
                      getenv("HOME") ? getenv("HOME") : ".");
#endif
    }
    if (!g_state_path[0]) {
        const char *custom = getenv("JADE_MODEL_STATE");
        if (custom && *custom) snprintf(g_state_path, sizeof(g_state_path), "%s", custom);
#ifdef _WIN32
        else {
            const char *base = getenv("LOCALAPPDATA");
            if (!base || !*base) base = getenv("TEMP");
            snprintf(g_state_path, sizeof(g_state_path),
                     "%s\\.jade-model\\model_state.txt", base ? base : ".");
        }
#else
        else snprintf(g_state_path, sizeof(g_state_path), "%s/.jade-model/model_state.txt",
                      getenv("HOME") ? getenv("HOME") : ".");
#endif
    }
    if (!g_log_path[0]) {
        const char *custom = getenv("JADE_MODEL_LOG");
        if (custom && *custom) snprintf(g_log_path, sizeof(g_log_path), "%s", custom);
#ifdef _WIN32
        else {
            const char *base = getenv("LOCALAPPDATA");
            if (!base || !*base) base = getenv("TEMP");
            snprintf(g_log_path, sizeof(g_log_path), "%s\\.jade-model\\model.log",
                     base ? base : ".");
        }
#else
        else snprintf(g_log_path, sizeof(g_log_path), "%s/.jade-model/model.log",
                      getenv("HOME") ? getenv("HOME") : ".");
#endif
    }
    ensure_parent_dir(g_cfg_path);
    ensure_parent_dir(g_state_path);
    ensure_parent_dir(g_log_path);
}

static void load_cfg(void) {
    FILE *f = fopen(g_cfg_path, "r");
    if (!f) return;
    char line[512];
    while (fgets(line, sizeof(line), f)) {
        char *p = line;
        while (*p == ' ' || *p == '\t') p++;
        if (*p == '#' || *p == ';' || *p == '\n' || *p == '\r' || !*p) continue;
        char *eq = strchr(p, '=');
        if (!eq) continue;
        *eq = 0;
        char *key = p;
        char *val = eq + 1;
        char *end = val + strlen(val);
        while (end > val && (end[-1] == '\n' || end[-1] == '\r' || end[-1] == ' ')) *--end = 0;
        char *kend = key + strlen(key);
        while (kend > key && (kend[-1] == ' ' || kend[-1] == '\t')) *--kend = 0;
        if (!strcmp(key, "enabled")) g_cfg.enabled = atoi(val) != 0;
        else if (!strcmp(key, "body_color_id")) g_cfg.body_color_id = atoi(val);
        else if (!strcmp(key, "cape_style")) g_cfg.cape_style = atoi(val);
        else if (!strcmp(key, "apply_ms")) {
            long v = atol(val);
            if (v < 50) v = 50;
            if (v > 5000) v = 5000;
            g_cfg.apply_ms = v;
        }
    }
    fclose(f);
}

static bool read_mem(uintptr_t addr, void *dst, size_t len) {
#ifdef _WIN32
    SIZE_T got = 0;
    return ReadProcessMemory(GetCurrentProcess(), (LPCVOID)addr, dst, len, &got) && got == len;
#else
    int fd = open("/proc/self/mem", O_RDONLY);
    if (fd < 0) return false;
    ssize_t n = pread(fd, dst, len, (off_t)addr);
    close(fd);
    return n == (ssize_t)len;
#endif
}

static uintptr_t find_nameplate(Il2CppObject *sm, Il2CppClass *npc) {
    if (!sm || !npc) return 0;
    uintptr_t target = (uintptr_t)sm;
    uintptr_t wanted_klass = (uintptr_t)npc;
    uintptr_t found = 0;
#define CHUNK (1u << 20)
    static uint8_t buf[CHUNK];
#ifndef _WIN32
    FILE *maps = fopen("/proc/self/maps", "r");
    int fd = open("/proc/self/mem", O_RDONLY);
    if (!maps || fd < 0) { if (maps) fclose(maps); if (fd >= 0) close(fd); return 0; }
    char line[512];
    while (fgets(line, sizeof(line), maps)) {
        unsigned long start = 0, end = 0;
        char perms[8] = {0};
        if (sscanf(line, "%lx-%lx %7s", &start, &end, perms) != 3) continue;
        if (perms[0] != 'r') continue;
        for (uintptr_t a = ((uintptr_t)start + 7) & ~(uintptr_t)7;
             a + 8 <= (uintptr_t)end; a += CHUNK) {
            size_t want = (size_t)((a + CHUNK <= (uintptr_t)end) ? CHUNK : ((uintptr_t)end - a));
            want &= ~(size_t)7;
            if (!want) break;
            ssize_t n = pread(fd, buf, want, (off_t)a);
            if (n != (ssize_t)want) continue;
            for (size_t i = 0; i + 8 <= (size_t)n; i += 8) {
                uintptr_t v;
                memcpy(&v, buf + i, sizeof(v));
                if (v != target) continue;
                uintptr_t hit = a + i;
                if (hit < 232) continue;
                uintptr_t obj = hit - 232;
                uintptr_t klass = 0;
                if (pread(fd, &klass, sizeof(klass), (off_t)obj) != (ssize_t)sizeof(klass)) continue;
                if (klass == wanted_klass) { found = obj; break; }
            }
            if (found) break;
        }
        if (found) break;
    }
    fclose(maps);
    close(fd);
#else
    SYSTEM_INFO si;
    GetSystemInfo(&si);
    for (uintptr_t a = (uintptr_t)si.lpMinimumApplicationAddress;
         a < (uintptr_t)si.lpMaximumApplicationAddress && !found; ) {
        MEMORY_BASIC_INFORMATION mbi;
        memset(&mbi, 0, sizeof(mbi));
        if (!VirtualQuery((LPCVOID)a, &mbi, sizeof(mbi))) break;
        uintptr_t base = (uintptr_t)mbi.BaseAddress;
        uintptr_t end = base + (uintptr_t)mbi.RegionSize;
        bool readable = mbi.State == MEM_COMMIT &&
            (mbi.Protect == PAGE_READONLY || mbi.Protect == PAGE_READWRITE ||
             mbi.Protect == PAGE_WRITECOPY || mbi.Protect == PAGE_EXECUTE_READ ||
             mbi.Protect == PAGE_EXECUTE_READWRITE || mbi.Protect == PAGE_EXECUTE_WRITECOPY);
        if (readable) {
            for (uintptr_t p = (base + 7) & ~(uintptr_t)7; p + 8 <= end; p += CHUNK) {
                size_t want = (size_t)((p + CHUNK <= end) ? CHUNK : (end - p));
                want &= ~(size_t)7;
                if (!want) break;
                SIZE_T got = 0;
                if (!ReadProcessMemory(GetCurrentProcess(), (LPCVOID)p, buf, want, &got) || got != want) continue;
                for (size_t i = 0; i + 8 <= got; i += 8) {
                    uintptr_t v;
                    memcpy(&v, buf + i, sizeof(v));
                    if (v != target) continue;
                    uintptr_t hit = p + i;
                    if (hit < 232) continue;
                    uintptr_t obj = hit - 232;
                    uintptr_t klass = 0;
                    if (!read_mem(obj, &klass, sizeof(klass))) continue;
                    if (klass == wanted_klass) { found = obj; break; }
                }
                if (found) break;
            }
        }
        if (end <= a) break;
        a = end;
    }
#endif
#undef CHUNK
    return found;
}

static bool nameplate_valid(void) {
    if (!g_np || !g_np_class) return false;
    uintptr_t klass = 0;
    if (!read_mem(g_np, &klass, sizeof(klass))) return false;
    if (klass != (uintptr_t)g_np_class) { g_np = 0; return false; }
    return true;
}

static void apply_fields(Il2CppObject *sm, uint64_t t) {
    (void)t;
    if (!g_cfg.enabled) return;
    if (g_np && nameplate_valid() && g_cfg.body_color_id >= 0) {
        int32_t color = g_cfg.body_color_id;
        if (g_color_count > 0) {
            if (color < 0) color = 0;
            if (color >= g_color_count) color = g_color_count - 1;
        }
        int32_t *p = (int32_t*)((char*)g_np + 168);
        if (*p != color) {
            *p = color;
            slog("modelo: bodyColorId %d -> %d", (int)*p, color);
        }
    }
    if (sm && g_cfg.cape_style >= 0) {
        uint8_t *p = (uint8_t*)((char*)sm + 2305);
        uint8_t style = (uint8_t)(g_cfg.cape_style & 0xff);
        if (*p != style) {
            *p = style;
            slog("modelo: rankCapeStyle %u -> %u", (unsigned)*p, (unsigned)style);
        }
    }
}

static void publish_model_state(uint64_t t, Il2CppObject *sm) {
    FILE *f = fopen(g_state_path, "w");
    if (!f) return;
    int body = -1, cape = -1;
    if (sm) {
        if (nameplate_valid()) body = *(int32_t*)((char*)g_np + 168);
        cape = *(uint8_t*)((char*)sm + 2305);
    }
    fprintf(f, "ok=%d t=%llu sm=%p np=%p body_color_id=%d cape_style=%d "
               "color_count=%d enabled=%d config=%s\n",
            sm ? 1 : 0, (unsigned long long)t, (void*)sm, (void*)g_np,
            body, cape, g_color_count, g_cfg.enabled ? 1 : 0, g_cfg_path);
    fclose(f);
}

static void* worker(void *arg) {
    (void)arg;
    if (g_start_delay > 0) SLEEP_S(g_start_delay);
    if (!is_game_process()) return NULL;

    default_paths();
    load_cfg();
    slog("init modelo pid=%d cfg=%s state=%s apply=%ldms",
         GETPID(), g_cfg_path, g_state_path, g_cfg.apply_ms);

    Il2CppObject *sm = NULL;
    uint64_t last_resolve = 0, last_cfg = 0, last_scan = 0, last_apply = 0;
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
        if (!dom) { diag("il2cpp: domain nulo"); SLEEP_S(2); continue; }
        Il2CppAssembly *asmcsA = il2cpp_domain_assembly_open(dom, "Assembly-CSharp");
        if (!asmcsA) { diag("il2cpp: Assembly-CSharp nao encontrado"); SLEEP_S(2); continue; }
        Il2CppImage *asmcs = il2cpp_assembly_get_image(asmcsA);
        if (!asmcs) { diag("il2cpp: imagem nula"); SLEEP_S(2); continue; }

        uint64_t t = now_ms();
        if (t - last_cfg >= 1000) { load_cfg(); last_cfg = t; }

        if (!g_np_class) g_np_class = il2cpp_class_from_name(asmcs, "", "PlayerNameplate");

        if (!sm || t - last_resolve >= 500) {
            Il2CppObject *found = find_local_simple_move(dom, asmcs);
            if (found != sm) {
                sm = found;
                g_np = 0;
                if (sm) slog("modelo: SimpleMove local %p", (void*)sm);
            }
            last_resolve = t;
        }
        if (!sm) {
            diag("modelo: aguardando SimpleMove local");
            publish_model_state(t, NULL);
            SLEEP_MS(500);
            continue;
        }
        /* So consulta a paleta depois que o jogador local existe: chamar cedo
         * derruba o cliente no Wine. */
        if (!g_color_count_checked) {
            Il2CppClass *pal = il2cpp_class_from_name(asmcs, "", "JadeCharacterAppearancePalette");
            if (pal) {
                Il2CppField *f = il2cpp_class_get_field_from_name(pal, "ColorCount");
                if (f && il2cpp_field_static_get_value) {
                    int count = 0;
                    il2cpp_field_static_get_value(f, &count);
                    if (count > 0) g_color_count = count;
                }
            }
            if (g_color_count > 0) {
                slog("modelo: cores disponiveis=%d", g_color_count);
                g_color_count_checked = true;
            }
        }
        if (!g_np && g_np_class && t - last_scan >= 3000) {
            g_np = find_nameplate(sm, g_np_class);
            slog("modelo: PlayerNameplate %s", g_np ? "encontrado" : "ainda nao encontrado");
            last_scan = t;
        }
        if (t - last_apply >= (uint64_t)g_cfg.apply_ms) {
            apply_fields(sm, t);
            publish_model_state(t, sm);
            last_apply = t;
        }
        SLEEP_MS(50);
    }
    return NULL;
}

static void init_model_hook(void) {
    static bool started = false;
    if (started) return;
    started = true;
#ifndef _WIN32
    const char *pre = getenv("LD_PRELOAD");
    if (!pre || strstr(pre, "jade_model_probe") == NULL) return;
#endif
    g_start_delay = env_long("JADE_MODEL_START_DELAY", 5, 0, 300);
#ifdef _WIN32
    {
        const char *custom = getenv("JADE_MODEL_LOG");
        if (custom && *custom) snprintf(g_log_path, sizeof(g_log_path), "%s", custom);
        else {
            const char *tmp = getenv("LOCALAPPDATA");
            if (!tmp || !*tmp) tmp = getenv("TEMP");
            snprintf(g_log_path, sizeof(g_log_path), "%s\\.jade-model\\model.log",
                     tmp ? tmp : ".");
        }
    }
    HANDLE th = CreateThread(NULL, 0, (LPTHREAD_START_ROUTINE)worker, NULL, 0, NULL);
    if (th) CloseHandle(th);
#else
    /* O jogo e uma DLL Windows dentro do Wine: usar pthread direto deixa a
     * thread sem TEB do Windows e chamadas ao runtime IL2CPP quebram. */
    typedef unsigned long (__attribute__((ms_abi)) *WineThreadProc)(void*);
    typedef void* (__attribute__((ms_abi)) *WineCreateThreadFn)(
        void*, size_t, WineThreadProc, void*, unsigned long, unsigned long*);
    WineCreateThreadFn ct =
        (WineCreateThreadFn)dlsym(RTLD_DEFAULT, "CreateThread");
    if (ct) {
        void *h = ct(NULL, 0, (WineThreadProc)worker, NULL, 0, NULL);
        if (h) return;
    }
    pthread_t th;
    pthread_create(&th, NULL, worker, NULL);
    pthread_detach(th);
#endif
}

#ifndef _WIN32
__attribute__((constructor))
static void init_linux(void) { init_model_hook(); }
#else
BOOL APIENTRY DllMain(HMODULE hMod, DWORD reason, LPVOID reserved) {
    (void)reserved;
    if (reason == DLL_PROCESS_ATTACH) {
        DisableThreadLibraryCalls(hMod);
        init_model_hook();
    }
    return TRUE;
}
#endif
