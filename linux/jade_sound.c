/*
 * Project Jade MMO — mod de som ao usar skills.
 * Compila em:
 *   Linux/Wine : jade_sound.so  (LD_PRELOAD)
 *   Windows    : jade_sound.dll (injetada por injetar_windows.py)
 *
 * Tecnica usada:
 *   - le a tabela de exports do PE (GameAssembly.dll) diretamente;
 *   - leitura passiva de IL2CPP em thread propria;
 *   - NENHUMA chamada a API do Unity dentro da thread (derruba o cliente no Wine);
 *   - evento enviado ao daemon fora do processo do jogo (socket UNIX no Linux,
 *     UDP 127.0.0.1 no Windows).
 */

#ifndef _WIN32
#define _GNU_SOURCE
#include <dlfcn.h>
#include <pthread.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>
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
static bool g_debug = true;
static long g_poll_ms = 25;
static long g_debounce_ms = 120;
static long g_start_delay = 15;
static bool g_require_rising = true;
static bool g_enable_mouse_rate = true;
static long g_slot_cooldown_ms = 200;
static long g_mouse_rate_divisor = 1;
static uint64_t g_last_slot_ms[256] = {0};
static uint32_t g_mouse_tick[256] = {0};
#ifndef _WIN32
static char g_socket_path[256] = "/tmp/jade-sound.sock";
static char g_log_path[512] = "/tmp/opencode/jade_sound.log";
#else
static char g_log_path[512] = "";
static unsigned short g_port = 49777;
#endif
static int g_socket_fd = -1;
static uint64_t g_last_fire_ms = 0;
static uint64_t g_last_log_ms = 0;
static uint64_t g_last_diag_ms = 0;
static bool g_diag_loaded = false;

/* Auto ataque (botao esquerdo) e mortes. */
static bool g_enable_auto = true;
static bool g_enable_deaths = true;
static long g_auto_cooldown_ms = 250;
static long g_death_cooldown_ms = 1000;
static long g_mob_scan_ms = 300;
static uint64_t g_last_auto_ms = 0;
static uint64_t g_last_player_death_ms = 0;
static uint64_t g_last_mob_death_ms = 0;
static uint64_t g_last_mob_scan_ms = 0;
static char g_state_path[512] = "";
static uint64_t g_last_state_ms = 0;
#define MAX_TRACKED_MOBS 512
static Il2CppObject *g_mob_ptrs[MAX_TRACKED_MOBS];
static int32_t g_mob_hp[MAX_TRACKED_MOBS];
/* So os mobs vistos na varredura mais recente podem ser lidos: ponteiros
 * antigos viram dangling quando o mob morre/despawna e derrubam oCliente. */
static uint64_t g_mob_seen_gen[MAX_TRACKED_MOBS];
static uint64_t g_scan_gen = 0;
static uint64_t g_last_published_gen = 0;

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
#ifdef JADE_BOT_PROBE
    (void)fmt;
    return;
#endif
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
#ifdef JADE_BOT_PROBE
    (void)id; (void)slot; (void)source;
    return;
#endif
    char msg[512];
    snprintf(msg, sizeof(msg),
             "{\"skill\":\"%s\",\"slot\":%u,\"source\":\"%s\",\"ms\":%llu}\n",
             id, (unsigned)slot, source, (unsigned long long)now_ms());
    if (g_socket_fd >= 0) {
#ifndef _WIN32
        struct sockaddr_un addr;
        memset(&addr, 0, sizeof(addr));
        addr.sun_family = AF_UNIX;
        snprintf(addr.sun_path, sizeof(addr.sun_path), "%.100s", g_socket_path);
        sendto(g_socket_fd, msg, strlen(msg), SEND_FLAGS,
               (struct sockaddr*)&addr, (socklen_t)sizeof(addr));
#else
        struct sockaddr_in addr;
        memset(&addr, 0, sizeof(addr));
        addr.sin_family = AF_INET;
        addr.sin_port = htons(g_port);
        addr.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
        sendto(g_socket_fd, msg, (int)strlen(msg), SEND_FLAGS,
               (struct sockaddr*)&addr, (socklen_t)sizeof(addr));
#endif
    }
    slog("FIRE skill=%s slot=%u source=%s", id, (unsigned)slot, source);
}

static void send_event(const char *source, uint8_t slot) {
    char id[160];
    skill_id(slot, id, sizeof(id));
    if (!id[0]) snprintf(id, sizeof(id), "slot:%u", (unsigned)slot);
    send_event_id(id, slot, source);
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

static void scan_mob_deaths(Il2CppDomain *dom, Il2CppImage *asmcs, uint64_t t) {
    if (!g_enable_deaths) return;
    if (t - g_last_mob_scan_ms < (uint64_t)g_mob_scan_ms) return;
    g_last_mob_scan_ms = t;
    g_scan_gen++;

    /* Mirror.NetworkClient.spawned : Dictionary<uint, NetworkIdentity>.
     * Entry IL2CPP: hashCode(4) + next(4) + key uint(4) + pad(4) + value ptr(8) = 24. */
    Il2CppObject *dict = static_field_from_assembly(dom, "Mirror", "Mirror",
                                                   "NetworkClient", "spawned");
    Il2CppClass *smk = asmcs ? il2cpp_class_from_name(asmcs, "", "SimpleMove") : NULL;
    Il2CppObject *set = static_object_field(smk, "areaMonsters");
    if (dict) {
        size_t esz = 0;
        int32_t count = int_instance_field(dict, "_count");
        Il2CppArray *entries = object_array_field(dict, "_entries", &esz);
        /* O IL2CPP relata element_size=8 para Dictionary.Entry[], mas o layout
         * real e: hashCode(4) + next(4) + key(4) + pad(4) + value ptr(8) = 24. */
        if (entries) {
            size_t n = il2cpp_array_length(entries);
            size_t limite = (count > 0 && count < 4096) ? (size_t)count + 64 : n;
            if (n > limite) n = limite;
            char *base = (char*)entries + sizeof(Il2CppArrayHeader);
            for (size_t i = 0; i < n; i++) {
                char *e = base + i * 24;
                if (*(int32_t*)e < 0) continue; /* entry livre */
                Il2CppObject *ni = *(Il2CppObject**)(e + 16);
                if (ni) scan_network_identity(ni, t);
            }
        }
    }

    /* SimpleMove.areaMonsters : HashSet<JadeMonster> (camera de perto).
     * Entry IL2CPP: hashCode(4) + next(4) + value ptr(8) = 16. */
    if (set) {
        size_t esz = 0;
        int32_t count = int_instance_field(set, "_count");
        Il2CppArray *entries = object_array_field(set, "_entries", &esz);
        /* HashSet.Entry: hashCode(4) + next(4) + valor ptr(8) = 16 bytes. */
        if (entries) {
            size_t n = il2cpp_array_length(entries);
            size_t limite = (count > 0 && count < 4096) ? (size_t)count + 64 : n;
            if (n > limite) n = limite;
            char *base = (char*)entries + sizeof(Il2CppArrayHeader);
            for (size_t i = 0; i < n; i++) {
                char *e = base + i * 16;
                if (*(int32_t*)e < 0) continue;
                Il2CppObject *m = *(Il2CppObject**)(e + 8);
                if (!m) continue;
                Il2CppClass *mk = il2cpp_object_get_class(m);
                const char *mn = mk && il2cpp_class_get_name ?
                                 il2cpp_class_get_name(mk) : NULL;
                if (!mn || strcmp(mn, "JadeMonster") != 0) continue;
                note_mob_health(m, t);
            }
        }
    }

    int tracked = 0;
    for (int i = 0; i < MAX_TRACKED_MOBS; i++) if (g_mob_ptrs[i]) tracked++;
    diag("mobs: spawned=%d areaSet=%d rastreados=%d",
         dict != NULL, set != NULL, tracked);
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

static void publish_bot_state(uint64_t t, Il2CppObject *player) {
    if (t - g_last_state_ms < 150) return;
    g_last_state_ms = t;
    if (!g_state_path[0]) return;
    /* Publica apenas uma vez por varredura, usando somente os ponteiros que
     * acabaram de ser validados nela. */
    if (g_scan_gen == g_last_published_gen) return;
    g_last_published_gen = g_scan_gen;
    float pp[3] = {0.f, 0.f, 0.f};
    state_vec(player, "state", pp);
    int alive = 0;
    float best = 1e30f, mx = 0.f, my = 0.f, mz = 0.f;
    int nearest_hp = 0, found = 0;
    for (int i = 0; i < MAX_TRACKED_MOBS; i++) {
        Il2CppObject *m = g_mob_ptrs[i];
        if (!m || g_mob_hp[i] <= 0 || g_mob_seen_gen[i] != g_scan_gen) continue;
        alive++;
        int ox, oy, oz;
        float x = mob_snapshot_float(m, 4, &ox);
        float y = mob_snapshot_float(m, 5, &oy);
        float z = mob_snapshot_float(m, 6, &oz);
        if (!ox || !oy || !oz) continue;
        float dx = x - pp[0], dz = z - pp[2];
        float d2 = dx * dx + dz * dz;
        if (d2 < best) {
            best = d2; mx = x; my = y; mz = z;
            nearest_hp = g_mob_hp[i]; found = 1;
        }
    }
    void *p_xp = get_instance_field_ptr(player, "<Experience>k__BackingField");
    long long xp2 = -1LL;
    void *pa = get_instance_field_ptr(player, "attributes");
    if (pa) {
        long long v = *(long long*)pa;
        if (v >= 0 && v < 1000000000LL) xp2 = v;
        else {
            Il2CppObject *a = *(Il2CppObject**)pa;
            if ((uintptr_t)a > 0x1000) {
                void *q = get_instance_field_ptr(a, "xp");
                if (q) {
                    v = *(long long*)q;
                    if (v >= 0 && v < 1000000000LL) xp2 = v;
                }
            }
        }
    }
    FILE *f = fopen(g_state_path, "w");
    if (!f) return;
    fprintf(f, "ok=1 t=%llu hp=%d maxhp=%d xp=%lld xp2=%lld "
               "px=%.3f py=%.3f pz=%.3f mx=%.3f my=%.3f mz=%.3f "
               "dist2=%.3f found=%d mobs=%d mhp=%d\n",
            (unsigned long long)t, player_int_field(player, "health"),
            player_int_field(player, "maximumHealth") > 0 &&
            player_int_field(player, "maximumHealth") < 1000000 ?
                player_int_field(player, "maximumHealth") : 0,
            p_xp ? (long long)*(long long*)p_xp : -1LL, xp2,
            pp[0], pp[1], pp[2], mx, my, mz,
            found ? best : -1.f, found, alive, nearest_hp);
    fclose(f);
}

static void* worker(void *arg) {
    (void)arg;
    if (g_start_delay > 0) SLEEP_S(g_start_delay);
    if (!is_game_process()) return NULL;

    const char *s = getenv("JADE_SOUND_DEBUG");
    if (s && (!strcmp(s, "0") || !strcasecmp(s, "false") || !strcasecmp(s, "no"))) g_debug = false;
#ifndef JADE_BOT_PROBE
#ifndef _WIN32
    s = getenv("JADE_SOUND_SOCKET");
    if (s && *s) snprintf(g_socket_path, sizeof(g_socket_path), "%s", s);
#endif
#endif
    s = getenv("JADE_SOUND_LOG");
    if (s && *s) snprintf(g_log_path, sizeof(g_log_path), "%s", s);
    {
        const char *st = getenv("JADE_SOUND_BOT_STATE");
        if (st && *st) snprintf(g_state_path, sizeof(g_state_path), "%s", st);
#ifdef _WIN32
        else {
            const char *tmp = getenv("TEMP");
            if (!tmp || !*tmp) tmp = getenv("TMP");
            snprintf(g_state_path, sizeof(g_state_path),
                     "%s\\jade-bot-state.txt", tmp ? tmp : ".");
        }
#else
        else snprintf(g_state_path, sizeof(g_state_path), "/tmp/jade-bot-state.txt");
#endif
    }
#ifndef JADE_BOT_PROBE
#ifdef _WIN32
    {
        const char *tmp = getenv("TEMP");
        if (!tmp || !*tmp) tmp = getenv("TMP");
        if (!g_log_path[0]) snprintf(g_log_path, sizeof(g_log_path), "%s\\jade_sound.log", tmp ? tmp : ".");
        g_port = (unsigned short)env_long("JADE_SOUND_PORT", 49777, 1024, 65535);
        WSADATA wsa;
        WSAStartup(MAKEWORD(2, 2), &wsa);
        g_socket_fd = (int)socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP);
    }
#else
    g_socket_fd = socket(AF_UNIX, SOCK_DGRAM | SOCK_NONBLOCK, 0);
#endif
#endif
    slog("init pid=%d poll=%ldms debounce=%ldms slot_cooldown=%ldms mouse_divisor=%ld rising=%d mouse_rate=%d debug=%d auto=%d deaths=%d auto_cd=%ld mob_scan=%ld",
         GETPID(), g_poll_ms, g_debounce_ms, g_slot_cooldown_ms,
         g_mouse_rate_divisor, g_require_rising ? 1 : 0,
         g_enable_mouse_rate ? 1 : 0, g_debug ? 1 : 0,
         g_enable_auto ? 1 : 0, g_enable_deaths ? 1 : 0,
         g_auto_cooldown_ms, g_mob_scan_ms);

    Il2CppObject *sm = NULL;
    double prev_req = 0, prev_mouse = 0, prev_buff = 0, prev_channel = 0;
    double prev_channel_req = 0;
    double prev_auto_pause = 0, prev_pending_hit = 0;
    bool prev_holding_basic = false, prev_auto_flag = false;
    int32_t prev_health = 100;
    uint8_t prev_slot = 0;
    bool prev_started = false, prev_client = false;
    uint32_t channel_tick = 0;
    bool have_baseline = false;
    bool reported_fields = false;
#ifdef _WIN32
    bool attached = false;
#endif
    uint64_t last_resolve = 0;

    for (;;) {
        if (!g_loaded && !load_il2cpp()) { SLEEP_S(2); continue; }
#ifdef _WIN32
        /* No Windows o IL2CPP exige attach da thread criada externamente. */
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
        if (!asmcs) { diag("il2cpp: imagem de Assembly-CSharp nula"); SLEEP_S(2); continue; }
        uint64_t t = now_ms();
        if (!sm || t - last_resolve >= 500) {
            Il2CppObject *found = find_local_simple_move(dom, asmcs);
            if (found != sm) {
                sm = found;
                have_baseline = false;
                if (sm) slog("local SimpleMove resolvido: %p", (void*)sm);
            }
            last_resolve = t;
        }
        if (!sm) {
            diag("jogador: localPlayer/SimpleMove ainda nao encontrado");
            SLEEP_MS(500);
            continue;
        }
        /* Varredura e publicacao do estado acontecem juntas: nenhum ponteiro
         * de mob fica pendurado entre uma e outra. */
        scan_mob_deaths(dom, asmcs, t);
        publish_bot_state(t, sm);
        void *p_req = get_instance_field_ptr(sm, "nextSkillRequest");
        void *p_mouse = get_instance_field_ptr(sm, "nextMouseSkillRequest");
        void *p_slot = get_instance_field_ptr(sm, "selectedSkill");
        void *p_started = get_instance_field_ptr(sm, "mouseSkillStarted");
        void *p_buff = get_instance_field_ptr(sm, "buffUntil");
        void *p_channel = get_instance_field_ptr(sm, "channelUntil");
        void *p_client = get_instance_field_ptr(sm, "clientChannel");
        void *p_channel_slot = get_instance_field_ptr(sm, "channelSlot");
        void *p_channel_req = get_instance_field_ptr(sm, "nextChannelRequest");
        void *p_held = get_instance_field_ptr(sm, "mouseSkillHeld");
        void *p_auto_pause = get_instance_field_ptr(sm, "basicAttackPauseUntil");
        void *p_pending_hit = get_instance_field_ptr(sm, "pendingBasicHitAt");
        void *p_holding_basic = get_instance_field_ptr(sm, "holdingBasicAttack");
        void *p_auto_flag = get_instance_field_ptr(sm, "autoAttacking");
        void *p_health = get_instance_field_ptr(sm, "health");
        void *p_xp_log = get_instance_field_ptr(sm, "<Experience>k__BackingField");
        if (!p_req || !p_slot || !p_started) {
            slog("campos nao encontrados no SimpleMove (req=%d mouse=%d slot=%d started=%d)",
                 p_req != NULL, p_mouse != NULL, p_slot != NULL, p_started != NULL);
            sm = NULL;
            SLEEP_S(2);
            continue;
        }

        if (!reported_fields) {
            reported_fields = true;
            slog("campos: req=%p mouse=%p slot=%p started=%p buff=%p channel=%p client=%p channelSlot=%p channelReq=%p held=%p",
                 p_req, p_mouse, p_slot, p_started, p_buff, p_channel, p_client,
                 p_channel_slot, p_channel_req, p_held);
            slog("campos combate: autoPause=%p pendingHit=%p holdingBasic=%p autoFlag=%p health=%p",
                 p_auto_pause, p_pending_hit, p_holding_basic, p_auto_flag, p_health);
        }

        double req = *(double*)p_req;
        double mouse = p_mouse ? *(double*)p_mouse : 0.0;
        double buff = p_buff ? *(double*)p_buff : 0.0;
        double channel = p_channel ? *(double*)p_channel : 0.0;
        double channel_req = p_channel_req ? *(double*)p_channel_req : 0.0;
        uint8_t slot = *(uint8_t*)p_slot;
        bool started = *(bool*)p_started;
        bool client = p_client ? *(bool*)p_client : false;
        double auto_pause = p_auto_pause ? *(double*)p_auto_pause : 0.0;
        double pending_hit = p_pending_hit ? *(double*)p_pending_hit : 0.0;
        bool holding_basic = p_holding_basic ? *(bool*)p_holding_basic : false;
        bool auto_flag = p_auto_flag ? *(bool*)p_auto_flag : false;
        int32_t health = p_health ? *(int32_t*)p_health : 100;

        if (have_baseline) {
            bool changed = false;

            /* Ataque basico (botao esquerdo). Nao existe ID de skill para ele:
             * usamos a chave "auto_attack" no JSON. basicAttackPauseUntil e um
             * SyncVar, por isso e o sinal mais confiavel no cliente. */
            if (g_enable_auto) {
                bool rising_auto_pause = p_auto_pause &&
                    memcmp(&auto_pause, &prev_auto_pause, sizeof(double)) != 0 &&
                    (!g_require_rising || auto_pause > prev_auto_pause);
                bool rising_pending_hit = p_pending_hit &&
                    memcmp(&pending_hit, &prev_pending_hit, sizeof(double)) != 0 &&
                    (!g_require_rising || pending_hit > prev_pending_hit);
                bool rising_holding = p_holding_basic && holding_basic && !prev_holding_basic;
                bool rising_auto_flag = p_auto_flag && auto_flag && !prev_auto_flag;
                if ((rising_auto_pause || rising_pending_hit ||
                     rising_holding || rising_auto_flag) &&
                    t - g_last_auto_ms >= (uint64_t)g_auto_cooldown_ms) {
                    const char *src = rising_auto_pause ? "basicAttackPauseUntil" :
                                      rising_pending_hit ? "pendingBasicHitAt" :
                                      rising_holding ? "holdingBasicAttack" : "autoAttacking";
                    send_event_id("auto_attack", 255, src);
                    g_last_auto_ms = t;
                }
            }

            /* Morte do jogador local: health (SyncVar) cai a zero. */
            if (g_enable_deaths && p_health && prev_health > 0 && health <= 0 &&
                t - g_last_player_death_ms >= (uint64_t)g_death_cooldown_ms) {
                send_event_id("player_death", 255, "SimpleMove.health");
                g_last_player_death_ms = t;
            }
            bool rising_req = memcmp(&req, &prev_req, sizeof(double)) != 0 &&
                              (!g_require_rising || req > prev_req);
            bool rising_mouse = g_enable_mouse_rate && p_mouse &&
                                memcmp(&mouse, &prev_mouse, sizeof(double)) != 0 &&
                                (!g_require_rising || mouse > prev_mouse);
            bool rising_started = started && !prev_started;
            bool rising_buff = p_buff && memcmp(&buff, &prev_buff, sizeof(double)) != 0 &&
                               (!g_require_rising || buff > prev_buff);
            bool rising_channel = p_channel && memcmp(&channel, &prev_channel, sizeof(double)) != 0 &&
                                  (!g_require_rising || channel > prev_channel);
            bool rising_client = p_client && client && !prev_client;
            bool rising_channel_req = p_channel_req && client &&
                                      memcmp(&channel_req, &prev_channel_req, sizeof(double)) != 0 &&
                                      (!g_require_rising || channel_req > prev_channel_req);

            if (rising_mouse) g_mouse_tick[slot]++;
            bool fire_mouse = rising_mouse &&
                              (g_mouse_tick[slot] % (uint32_t)g_mouse_rate_divisor == 0);
            if (rising_channel_req) channel_tick++;
            bool fire_channel_req = rising_channel_req &&
                                    (channel_tick % (uint32_t)g_mouse_rate_divisor == 0);
            bool channel_source = rising_channel || rising_client || fire_channel_req;

            if (rising_req || rising_started || fire_mouse || rising_buff || channel_source) {
                if (t - g_last_fire_ms >= (uint64_t)g_debounce_ms) {
                    const char *source = rising_req ? "nextSkillRequest" :
                                         rising_started ? "mouseSkillStarted" :
                                         fire_mouse ? "nextMouseSkillRequest" :
                                         rising_buff ? "buffUntil" :
                                         rising_channel ? "channelUntil" :
                                         rising_client ? "clientChannel" : "nextChannelRequest";
                    /* channelSlot fica 0 no cliente: usar selectedSkill para o ID. */
                    uint8_t use_slot = slot;
                    if (t - g_last_slot_ms[use_slot] >= (uint64_t)g_slot_cooldown_ms) {
                        send_event(source, use_slot);
                        g_last_slot_ms[use_slot] = t;
                        g_last_fire_ms = t;
                    } else {
                        slog("evento ignorado (cooldown do slot %u)", (unsigned)use_slot);
                    }
                } else {
                    slog("evento ignorado (debounce) slot=%u", (unsigned)slot);
                }
                changed = true;
            }
            if (changed || slot != prev_slot || t - g_last_log_ms > 2000) {
                slog("estado slot=%u chanSlot=%u req=%.3f mouse=%.3f started=%d buff=%.3f channel=%.3f client=%d channelReq=%.3f hp=%d auto=%d holdBasic=%d xp=%lld",
                     (unsigned)slot, p_channel_slot ? *(uint8_t*)p_channel_slot : 0,
                     req, mouse, started ? 1 : 0, buff, channel,
                     client ? 1 : 0, channel_req, health,
                     auto_flag ? 1 : 0, holding_basic ? 1 : 0,
                     p_xp_log ? (long long)*(int64_t*)p_xp_log : -1LL);
                g_last_log_ms = t;
            }
        }

        prev_req = req;
        prev_mouse = mouse;
        prev_buff = buff;
        prev_channel = channel;
        prev_channel_req = channel_req;
        prev_auto_pause = auto_pause;
        prev_pending_hit = pending_hit;
        prev_holding_basic = holding_basic;
        prev_auto_flag = auto_flag;
        prev_health = health;
        prev_slot = slot;
        prev_started = started;
        prev_client = client;
        have_baseline = true;

        SLEEP_MS(g_poll_ms);
    }
    return NULL;
}

static void init_sound_hook(void) {
    static bool started = false;
    if (started) return;
    started = true;
#ifndef _WIN32
    const char *pre = getenv("LD_PRELOAD");
    if (!pre || (strstr(pre, "jade_sound") == NULL &&
                 strstr(pre, "jade_bot_probe") == NULL)) return;
#endif
    g_poll_ms = env_long("JADE_SOUND_POLL_MS", 25, 5, 500);
    g_debounce_ms = env_long("JADE_SOUND_DEBOUNCE_MS", 120, 0, 5000);
    g_start_delay = env_long("JADE_SOUND_START_DELAY", 15, 0, 300);
    g_slot_cooldown_ms = env_long("JADE_SOUND_SLOT_COOLDOWN_MS", 200, 0, 30000);
    g_mouse_rate_divisor = env_long("JADE_SOUND_MOUSE_RATE_DIVISOR", 1, 1, 20);
    g_require_rising = getenv("JADE_SOUND_REQUIRE_RISING") == NULL ||
                       strcmp(getenv("JADE_SOUND_REQUIRE_RISING"), "0") != 0;
    g_enable_mouse_rate = getenv("JADE_SOUND_ENABLE_MOUSE_RATE") == NULL ||
                          strcmp(getenv("JADE_SOUND_ENABLE_MOUSE_RATE"), "0") != 0;
    g_enable_auto = env_bool("JADE_SOUND_ENABLE_AUTO_ATTACK", true);
    g_enable_deaths = env_bool("JADE_SOUND_ENABLE_DEATHS", true);
    g_auto_cooldown_ms = env_long("JADE_SOUND_AUTO_ATTACK_COOLDOWN_MS", 250, 0, 10000);
    g_death_cooldown_ms = env_long("JADE_SOUND_DEATH_COOLDOWN_MS", 1000, 0, 60000);
    g_mob_scan_ms = env_long("JADE_SOUND_MOB_SCAN_MS", 300, 100, 5000);
#ifdef _WIN32
    {
        const char *tmp = getenv("TEMP");
        if (!tmp || !*tmp) tmp = getenv("TMP");
        const char *custom = getenv("JADE_SOUND_LOG");
        if (custom && *custom) snprintf(g_log_path, sizeof(g_log_path), "%s", custom);
        else snprintf(g_log_path, sizeof(g_log_path), "%s\\jade_sound.log", tmp ? tmp : ".");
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
static void init_linux(void) { init_sound_hook(); }
#else
BOOL APIENTRY DllMain(HMODULE hMod, DWORD reason, LPVOID reserved) {
    (void)reserved;
    if (reason == DLL_PROCESS_ATTACH) {
        DisableThreadLibraryCalls(hMod);
        init_sound_hook();
    }
    return TRUE;
}
#endif
