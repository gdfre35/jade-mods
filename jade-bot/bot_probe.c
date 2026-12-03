/*
 * Project Jade MMO — detector passivo usado somente pelo bot (sem audio).
 * Compila em:
 *   Linux/Wine : jade_bot_probe.so  (LD_PRELOAD)
 *   Windows    : jade_bot_probe.dll (injetada por injetar_windows.py)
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
#include <sys/syscall.h>
#include <sys/un.h>
#include <unistd.h>
#else
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <process.h>
#include <winsock2.h>
#include <ws2tcpip.h>
#endif
#include <ctype.h>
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
static void* (*il2cpp_object_unbox)(Il2CppObject*) MSABI;
static uint32_t (*il2cpp_method_get_param_count)(MethodInfo*) MSABI;

/* Introspeccao usada apenas pelo modo de diagnostico (JADE_BOT_DUMP). */
static const Il2CppAssembly** (*il2cpp_domain_get_assemblies)(Il2CppDomain*, size_t*) MSABI;
static size_t (*il2cpp_image_get_class_count)(Il2CppImage*) MSABI;
static Il2CppClass* (*il2cpp_image_get_class)(Il2CppImage*, size_t) MSABI;
static const char* (*il2cpp_class_get_namespace)(Il2CppClass*) MSABI;
static Il2CppClass* (*il2cpp_class_get_parent)(Il2CppClass*) MSABI;
static Il2CppField* (*il2cpp_class_get_fields)(Il2CppClass*, void**) MSABI;
static const char* (*il2cpp_field_get_name)(Il2CppField*) MSABI;
static void* (*il2cpp_field_get_type)(Il2CppField*) MSABI;
static char* (*il2cpp_type_get_name)(void*) MSABI;
static void (*il2cpp_free)(void*) MSABI;
static const MethodInfo* (*il2cpp_class_get_methods)(Il2CppClass*, void**) MSABI;
static const char* (*il2cpp_method_get_name)(const MethodInfo*) MSABI;
static const void* (*il2cpp_method_get_return_type)(const MethodInfo*) MSABI;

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
static char g_dump_path[512] = "";
static volatile int g_dump_mode = 0;
static char g_live_path[512] = "";
static volatile int g_live_mode = 0;
/* Evita iniciar dois workers (LD_PRELOAD + injecao tardia). */
static volatile int g_bot_started = 0;
#define MAX_TRACKED_MOBS 512
static Il2CppObject *g_mob_ptrs[MAX_TRACKED_MOBS];
static int32_t g_mob_hp[MAX_TRACKED_MOBS];
/* So os mobs vistos na varredura mais recente podem ser lidos: ponteiros
 * antigos viram dangling quando o mob morre/despawna e derrubam oCliente. */
static uint64_t g_mob_seen_gen[MAX_TRACKED_MOBS];
static uint64_t g_scan_gen = 0;
static uint64_t g_last_published_gen = 0;

/* Locais recentes de morte de mobs. O JadeLootDrop nao tem NetworkTransform,
 * entao a posicao do drop vem do local onde o mob morreu. */
#define MAX_DEATH_SPOTS 12
static float g_death_x[MAX_DEATH_SPOTS];
static float g_death_z[MAX_DEATH_SPOTS];
static uint64_t g_death_ms[MAX_DEATH_SPOTS];
static int g_death_count = 0;
static int g_death_next = 0;

/* Drops vivos (netId + nome + posicao estimada) publicados para o bot. */
#define MAX_DROPS 24
#define DROP_NAME_MAX 96
static uint32_t g_drop_id[MAX_DROPS];
static char g_drop_name[MAX_DROPS][DROP_NAME_MAX];
static int g_drop_count = 0;
static float g_drop_x[MAX_DROPS];
static float g_drop_z[MAX_DROPS];
static int g_drop_has[MAX_DROPS];
/* Memoria entre varreduras: a mesma posicao continua valendo enquanto o
 * drop existir (as listas acima sao reconstruidas a cada varredura). */
#define MAX_DROP_MEM 64
typedef struct {
    uint32_t id;
    float x, z;
    int has;
    uint64_t ms;
} DropMemory;
static DropMemory g_drop_mem[MAX_DROP_MEM];
static int g_drop_mem_n = 0;

/* Canal de comandos bot -> detector (ex.: "pickup <netId>"). */
static char g_cmd_path[512] = "";
static uint64_t g_last_cmd_ms = 0;
static MethodInfo *g_pickup_method = NULL;
static MethodInfo *g_maxhp_method = NULL;

static void* get_instance_field_ptr(Il2CppObject *obj, const char *name);
static float mob_snapshot_float(Il2CppObject *mob, int index, int *ok);
static void pct_string(Il2CppString *s, char *out, size_t outsz);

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
    S(il2cpp_object_unbox);
    S(il2cpp_method_get_param_count);
    S(il2cpp_domain_get_assemblies); S(il2cpp_image_get_class_count);
    S(il2cpp_image_get_class); S(il2cpp_class_get_namespace);
    S(il2cpp_class_get_parent); S(il2cpp_class_get_fields);
    S(il2cpp_field_get_name); S(il2cpp_field_get_type);
    S(il2cpp_type_get_name); S(il2cpp_free);
    S(il2cpp_class_get_methods); S(il2cpp_method_get_name);
    S(il2cpp_method_get_return_type);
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
    if (!klass) return NULL;
    Il2CppField *f = il2cpp_class_get_field_from_name(klass, name);
    if (!f) return NULL;
    size_t off = il2cpp_field_get_offset(f);
    if (off > 100000) return NULL;
    return (void*)((char*)obj + off);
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

/* UTF-16 (IL2CPP string) -> UTF-8 com percent-encoding (%XX) para caber em
 * uma linha de estado sem espacos. O bot decodifica com urllib.parse.unquote. */
static void pct_string(Il2CppString *s, char *out, size_t outsz) {
    if (!out || outsz == 0) return;
    out[0] = 0;
    if (!s) return;
    static const char hex[] = "0123456789ABCDEF";
    size_t j = 0;
    int32_t len = s->length;
    for (int32_t i = 0; i < len && j + 7 < outsz; i++) {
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
                (uc >= '0' && uc <= '9') || uc == '_' || uc == '-') {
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

static DropMemory* drop_mem_find(uint32_t id) {
    for (int i = 0; i < g_drop_mem_n; i++)
        if (g_drop_mem[i].id == id) return &g_drop_mem[i];
    return NULL;
}

static DropMemory* drop_mem_add(uint32_t id, uint64_t t) {
    DropMemory *m = drop_mem_find(id);
    if (m) return m;
    if (g_drop_mem_n >= MAX_DROP_MEM) {
        /* Descarta a entrada mais antiga. */
        int oldest = 0;
        for (int i = 1; i < g_drop_mem_n; i++)
            if (g_drop_mem[i].ms < g_drop_mem[oldest].ms) oldest = i;
        memmove(&g_drop_mem[oldest], &g_drop_mem[oldest + 1],
                sizeof(DropMemory) * (size_t)(g_drop_mem_n - oldest - 1));
        g_drop_mem_n--;
    }
    m = &g_drop_mem[g_drop_mem_n++];
    memset(m, 0, sizeof(*m));
    m->id = id;
    m->ms = t;
    return m;
}

/* A posicao do drop vem do local da morte do mob: associa o drop a morte
 * mais recente (o spawn do drop e a morte chegam com poucos segundos de
 * diferenca). */
static void associate_drop_with_death(DropMemory *m, uint64_t t) {
    if (!m || m->has) return;
    uint64_t best_age = (uint64_t)4000;
    int best = -1;
    for (int i = 0; i < MAX_DEATH_SPOTS; i++) {
        if (!g_death_ms[i]) continue;
        uint64_t age = t > g_death_ms[i] ? t - g_death_ms[i] : 0;
        if (age <= best_age) { best_age = age; best = i; }
    }
    if (best >= 0) {
        m->x = g_death_x[best];
        m->z = g_death_z[best];
        m->has = 1;
    }
}

static void record_mob_death(float x, float z, uint64_t t) {
    g_death_x[g_death_next] = x;
    g_death_z[g_death_next] = z;
    g_death_ms[g_death_next] = t;
    g_death_next = (g_death_next + 1) % MAX_DEATH_SPOTS;
    if (g_death_count < MAX_DEATH_SPOTS) g_death_count++;
    /* Drops que apareceram um pouco antes da morte tambem recebem a posicao. */
    for (int i = 0; i < g_drop_mem_n; i++) {
        DropMemory *m = &g_drop_mem[i];
        if (m->has) continue;
        uint64_t age = t > m->ms ? t - m->ms : 0;
        if (age <= 4000) {
            m->x = x; m->z = z; m->has = 1;
        }
    }
}

/* Guarda um JadeLootDrop (netId + nome) para o bot decidir a coleta. */
static void note_drop(Il2CppObject *ni, Il2CppObject *drop, uint64_t t) {
    if (g_drop_count >= MAX_DROPS) return;
    void *pc = get_instance_field_ptr(drop, "claimed");
    if (pc && *(bool*)pc) return;
    void *pid = get_instance_field_ptr(ni, "<netId>k__BackingField");
    uint32_t id = pid ? *(uint32_t*)pid : 0;
    if (!id) return;
    for (int i = 0; i < g_drop_count; i++)
        if (g_drop_id[i] == id) return;
    Il2CppString *name = NULL;
    void *pn = get_instance_field_ptr(drop, "displayName");
    if (pn) name = *(Il2CppString**)pn;
    DropMemory *mem = drop_mem_add(id, t);
    associate_drop_with_death(mem, t);
    int idx = g_drop_count++;
    g_drop_id[idx] = id;
    g_drop_has[idx] = mem->has;
    g_drop_x[idx] = mem->x;
    g_drop_z[idx] = mem->z;
    pct_string(name, g_drop_name[idx], DROP_NAME_MAX);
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
        /* Antes de descartar o ponteiro, guarda onde o drop vai nascer. */
        int ox = 0, oz = 0;
        float x = mob_snapshot_float(m, 4, &ox);
        float z = mob_snapshot_float(m, 6, &oz);
        if (ox && oz) record_mob_death(x, z, t);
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

#define CLASS_CACHE_MAX 64
static void *g_class_cache_ptr[CLASS_CACHE_MAX];
static uint8_t g_class_cache_kind[CLASS_CACHE_MAX]; /* 1=monster,2=loot,3=other */
static int g_class_cache_n = 0;

static uint8_t class_kind(Il2CppClass *k) {
    if (!k) return 3;
    for (int i = 0; i < g_class_cache_n; i++)
        if (g_class_cache_ptr[i] == (void*)k) return g_class_cache_kind[i];
    uint8_t kind = 3;
    const char *bn = il2cpp_class_get_name ? il2cpp_class_get_name(k) : NULL;
    if (bn && strcmp(bn, "JadeMonster") == 0) kind = 1;
    else if (bn && strcmp(bn, "JadeLootDrop") == 0) kind = 2;
    if (g_class_cache_n < CLASS_CACHE_MAX) {
        g_class_cache_ptr[g_class_cache_n] = (void*)k;
        g_class_cache_kind[g_class_cache_n] = kind;
        g_class_cache_n++;
    }
    return kind;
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
        uint8_t kind = class_kind(bk);
        if (kind == 1) note_mob_health(b, t);
        else if (kind == 2) note_drop(ni, b, t);
    }
}

static void scan_mob_deaths(Il2CppDomain *dom, Il2CppImage *asmcs, uint64_t t) {
    if (!g_enable_deaths) return;
    if (t - g_last_mob_scan_ms < (uint64_t)g_mob_scan_ms) return;
    g_last_mob_scan_ms = t;
    g_scan_gen++;
    g_drop_count = 0;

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

static int32_t player_max_hp(Il2CppObject *player) {
    /* maximumHealth pode ser campo ou getter (get_MaximumHealth). */
    if (g_maxhp_method) {
        void *exc = NULL;
        Il2CppObject *boxed =
            il2cpp_runtime_invoke(g_maxhp_method, player, NULL, &exc);
        if (!exc && boxed) {
            int32_t v = *(int32_t*)il2cpp_object_unbox(boxed);
            if (v > 0 && v < 1000000) return v;
        }
    }
    if (!g_maxhp_method && il2cpp_class_get_method_from_name) {
        Il2CppClass *k = il2cpp_object_get_class(player);
        if (k) {
            MethodInfo *m =
                il2cpp_class_get_method_from_name(k, "get_MaximumHealth", 0);
            if (!m)
                m = il2cpp_class_get_method_from_name(k, "get_MaxHealth", 0);
            if (m) {
                g_maxhp_method = m;
                void *exc = NULL;
                Il2CppObject *boxed =
                    il2cpp_runtime_invoke(m, player, NULL, &exc);
                if (!exc && boxed) {
                    int32_t v = *(int32_t*)il2cpp_object_unbox(boxed);
                    if (v > 0 && v < 1000000) return v;
                }
            }
        }
    }
    int32_t v = player_int_field(player, "maximumHealth");
    if (v > 0 && v < 1000000) return v;
    v = player_int_field(player, "maxHealth");
    if (v > 0 && v < 1000000) return v;
    return 0;
}

static void state_vec(Il2CppObject *obj, const char *field, float out[3]) {
    out[0] = out[1] = out[2] = 0.f;
    void *p = get_instance_field_ptr(obj, field);
    if (p) memcpy(out, p, sizeof(float) * 3);
}

/* Posicao do mob vem do historico de snapshots de rede do NetworkTransform:
 * clientSnapshots e um Dictionary; o array de valores tem 16 floats (2
 * snapshots de 8 floats). indice 4=x, 5=y, 6=z. */
static float net_transform_float(Il2CppObject *nt, int index, int *ok) {
    *ok = 0;
    if (!nt) return 0.f;
    void *pl = get_instance_field_ptr(nt, "clientSnapshots");
    if (!pl) return 0.f;
    Il2CppObject *dict = *(Il2CppObject**)pl;
    if (!dict) return 0.f;
    Il2CppArray *vals = *(Il2CppArray**)((char*)dict + 24);
    if (!vals || !il2cpp_array_length || il2cpp_array_length(vals) <= index) return 0.f;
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

/* FPS do Unity sem nenhum hook extra: Time.frameCount e uma propriedade
 * estatica ja existente no motor. A thread do detector ja esta anexada ao
 * IL2CPP (ver worker), entao runtime_invoke e seguro aqui. */
static MethodInfo *g_frame_count_method = NULL;

static int game_frame_count(void) {
    if (!il2cpp_runtime_invoke || !il2cpp_object_unbox) return -1;
    if (!g_frame_count_method) {
        Il2CppDomain *dom = il2cpp_domain_get();
        if (!dom) return -1;
        Il2CppAssembly *a = il2cpp_domain_assembly_open(dom, "UnityEngine.CoreModule");
        if (!a) return -1;
        Il2CppImage *img = il2cpp_assembly_get_image(a);
        if (!img) return -1;
        Il2CppClass *k = il2cpp_class_from_name(img, "UnityEngine", "Time");
        if (!k) return -1;
        g_frame_count_method =
            il2cpp_class_get_method_from_name(k, "get_frameCount", 0);
        if (!g_frame_count_method) return -1;
        diag("fps: UnityEngine.Time.get_frameCount resolvido");
    }
    void *exc = NULL;
    Il2CppObject *boxed =
        il2cpp_runtime_invoke(g_frame_count_method, NULL, NULL, &exc);
    if (exc || !boxed) return -1;
    int fc = *(int *)il2cpp_object_unbox(boxed);
    return fc >= 0 && fc < 2000000000 ? fc : -1;
}

static uint32_t net_id_of(Il2CppObject *behaviour) {
    void *pn = get_instance_field_ptr(behaviour, "<netIdentity>k__BackingField");
    if (!pn) return 0;
    Il2CppObject *ni = *(Il2CppObject**)pn;
    if (!ni) return 0;
    void *pid = get_instance_field_ptr(ni, "<netId>k__BackingField");
    return pid ? *(uint32_t*)pid : 0;
}

/* 1 se o mob esta mirando/atacando o jogador local. */
static int mob_has_player_target(Il2CppObject *m, Il2CppObject *player) {
    void *pt = get_instance_field_ptr(m, "target");
    if (pt && *(Il2CppObject**)pt == player) return 1;
    void *pa = get_instance_field_ptr(m, "attackTarget");
    if (pa && *(Il2CppObject**)pa == player) return 1;
    return 0;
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
    /* Detalhes dos mobs proximos: posicao, vida, se esta no jogador e netId.
     * O bot usa isso para priorizar quem causa dano e para nao sair do raio. */
    #define MAX_MOB_DETAIL 12
    float mdx[MAX_MOB_DETAIL], mdy[MAX_MOB_DETAIL], mdz[MAX_MOB_DETAIL];
    int mdhp[MAX_MOB_DETAIL], mdtgt[MAX_MOB_DETAIL];
    uint32_t mdid[MAX_MOB_DETAIL];
    int mdcount = 0;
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
        if (mdcount < MAX_MOB_DETAIL) {
            mdx[mdcount] = x; mdy[mdcount] = y; mdz[mdcount] = z;
            mdhp[mdcount] = g_mob_hp[i];
            mdtgt[mdcount] = mob_has_player_target(m, player);
            mdid[mdcount] = net_id_of(m);
            mdcount++;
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
    char tmp_path[600];
    snprintf(tmp_path, sizeof(tmp_path), "%s.tmp", g_state_path);
    FILE *f = fopen(tmp_path, "w");
    if (!f) return;
    int32_t hp = player_int_field(player, "health");
    int32_t maxhp = player_max_hp(player);
    fprintf(f, "ok=1 t=%llu hp=%d maxhp=%d xp=%lld xp2=%lld "
               "px=%.3f py=%.3f pz=%.3f mx=%.3f my=%.3f mz=%.3f "
               "dist2=%.3f found=%d mobs=%d mhp=%d fc=%d\n",
            (unsigned long long)t, hp, maxhp,
            p_xp ? (long long)*(long long*)p_xp : -1LL, xp2,
            pp[0], pp[1], pp[2], mx, my, mz,
            found ? best : -1.f, found, alive, nearest_hp,
            game_frame_count());
    fprintf(f, "mlist=%d\n", mdcount);
    for (int i = 0; i < mdcount; i++)
        fprintf(f, "mob%d=%.2f:%.2f:%.2f:%d:%d:%u\n", i,
                mdx[i], mdy[i], mdz[i], mdhp[i], mdtgt[i], mdid[i]);
    fprintf(f, "drops=%d\n", g_drop_count);
    for (int i = 0; i < g_drop_count; i++)
        fprintf(f, "drop%d=%u:%d:%.2f:%.2f:%s\n", i, g_drop_id[i],
                g_drop_has[i], g_drop_x[i], g_drop_z[i], g_drop_name[i]);
    int dn = 0;
    fprintf(f, "deaths=%d\n", g_death_count);
    for (int i = 0; i < MAX_DEATH_SPOTS; i++) {
        int slot = (g_death_next - 1 - i + MAX_DEATH_SPOTS * 2) % MAX_DEATH_SPOTS;
        if (!g_death_ms[slot]) continue;
        uint64_t age = t > g_death_ms[slot] ? t - g_death_ms[slot] : 0;
        fprintf(f, "death%d=%.2f:%.2f:%llu\n", dn++,
                g_death_x[slot], g_death_z[slot], (unsigned long long)age);
    }
    fflush(f);
    fclose(f);
    rename(tmp_path, g_state_path);
}

/* --- Diagnostico: lista classes e campos reais do jogo ------------------ */

static int contains_ci(const char *hay, const char *needle) {
    size_t nl = strlen(needle);
    if (!nl) return 1;
    for (; *hay; hay++) {
        size_t i = 0;
        while (i < nl && hay[i] &&
               tolower((unsigned char)hay[i]) == tolower((unsigned char)needle[i]))
            i++;
        if (i == nl) return 1;
    }
    return 0;
}

static int dump_interesting(const char *name) {
    static const char *kw[] = {
        "loot", "drop", "pickup", "collect", "item", "inventory",
        "monster", "enemy", "health", "damage", "aggro", "threat",
        "attacker", "combattarget", "combatinfo", "combatthreat",
        "simplemove", "player", "death", "respawn", "spawner", "area",
        "networktransform", "networkidentity", "networkbehaviour",
        "keybind", "shortcut", "snapshot", "mob",
        NULL
    };
    for (int i = 0; kw[i]; i++)
        if (contains_ci(name, kw[i])) return 1;
    return 0;
}

static void dump_classes(const char *path) {
    FILE *f = fopen(path, "w");
    if (!f) return;
    Il2CppDomain *dom = il2cpp_domain_get ? il2cpp_domain_get() : NULL;
    if (!dom || !il2cpp_domain_get_assemblies || !il2cpp_image_get_class_count ||
        !il2cpp_image_get_class) {
        fprintf(f, "erro: APIs de introspeccao ausentes\n");
        fclose(f);
        return;
    }
    size_t na = 0;
    const Il2CppAssembly **asms = il2cpp_domain_get_assemblies(dom, &na);
    for (size_t a = 0; a < na; a++) {
        Il2CppImage *img = asms[a] && il2cpp_assembly_get_image ?
                           il2cpp_assembly_get_image((Il2CppAssembly*)asms[a]) : NULL;
        if (!img) continue;
        size_t nc = il2cpp_image_get_class_count(img);
        for (size_t c = 0; c < nc; c++) {
            Il2CppClass *k = il2cpp_image_get_class(img, c);
            if (!k) continue;
            const char *name = il2cpp_class_get_name ? il2cpp_class_get_name(k) : NULL;
            if (!name || !dump_interesting(name)) continue;
            const char *ns = il2cpp_class_get_namespace ?
                             il2cpp_class_get_namespace(k) : "";
            Il2CppClass *parent = il2cpp_class_get_parent ?
                                  il2cpp_class_get_parent(k) : NULL;
            const char *pname = parent && il2cpp_class_get_name ?
                                il2cpp_class_get_name(parent) : "";
            fprintf(f, "CLASS %s%s%s : %s\n",
                    ns && *ns ? ns : "", ns && *ns ? "." : "", name, pname);
            if (!il2cpp_class_get_fields || !il2cpp_field_get_name) continue;
            void *iter = NULL;
            Il2CppField *fld;
            while ((fld = il2cpp_class_get_fields(k, &iter))) {
                const char *fn = il2cpp_field_get_name(fld);
                void *ft = il2cpp_field_get_type ? il2cpp_field_get_type(fld) : NULL;
                char *tn = ft && il2cpp_type_get_name ? il2cpp_type_get_name(ft) : NULL;
                size_t off = il2cpp_field_get_offset ? il2cpp_field_get_offset(fld) : 0;
                fprintf(f, "  +%-4zu %-38s %s\n", off, tn ? tn : "?", fn ? fn : "?");
                if (tn && il2cpp_free) il2cpp_free(tn);
            }
            /* Metodos de classes-chave (para descobrir como o pickup e pedido). */
            if (il2cpp_class_get_methods && il2cpp_method_get_name) {
                void *miter = NULL;
                const MethodInfo *mi;
                while ((mi = il2cpp_class_get_methods(k, &miter))) {
                    const char *mn = il2cpp_method_get_name(mi);
                    uint32_t pc = il2cpp_method_get_param_count ?
                                  il2cpp_method_get_param_count((MethodInfo*)mi) : 0;
                    fprintf(f, "  M %-46s (%u params)\n", mn ? mn : "?", pc);
                }
            }
            fprintf(f, "\n");
        }
    }
    fclose(f);
}

static const char* class_name_of(Il2CppObject *o) {
    if (!o || !il2cpp_object_get_class || !il2cpp_class_get_name) return "";
    Il2CppClass *k = il2cpp_object_get_class(o);
    return k ? il2cpp_class_get_name(k) : "";
}

static void dump_live(FILE *f, Il2CppDomain *dom, Il2CppImage *asmcs) {
    Il2CppObject *sm = find_local_simple_move(dom, asmcs);
    fprintf(f, "PLAYER ptr=%p\n", (void*)sm);
    if (sm) {
        void *p = get_instance_field_ptr(sm, "health");
        fprintf(f, "  health=%d\n", p ? *(int32_t*)p : -1);
        p = get_instance_field_ptr(sm, "pickupTarget");
        fprintf(f, "  pickupTarget=%p\n", p ? *(void**)p : NULL);
        p = get_instance_field_ptr(sm, "pickupApproaching");
        fprintf(f, "  pickupApproaching=%d\n", p ? *(bool*)p : -1);
        p = get_instance_field_ptr(sm, "pendingLootId");
        fprintf(f, "  pendingLootId=%u\n", p ? *(uint32_t*)p : 0);
        p = get_instance_field_ptr(sm, "nextPickupRequest");
        fprintf(f, "  nextPickupRequest=%.1f\n", p ? *(double*)p : -1.0);
        Il2CppClass *smk = il2cpp_class_from_name(asmcs, "", "SimpleMove");
        Il2CppObject *set = static_object_field(smk, "areaMonsters");
        p = set ? get_instance_field_ptr(set, "_count") : NULL;
        fprintf(f, "  areaMonsters=%d\n", p ? *(int32_t*)p : -1);
        set = static_object_field(smk, "areaPlayers");
        p = set ? get_instance_field_ptr(set, "_count") : NULL;
        fprintf(f, "  areaPlayers=%d\n", p ? *(int32_t*)p : -1);
    }

    /* Keybinds ativos (acao -> tecla do Unity Input System). */
    Il2CppClass *kbk = il2cpp_class_from_name(asmcs, "", "JadeActiveKeybinds");
    Il2CppObject *keys = kbk ? static_object_field(kbk, "keys") : NULL;
    Il2CppObject *labels = kbk ? static_object_field(kbk, "labels") : NULL;
    if (keys && labels) {
        size_t kn = il2cpp_array_length((Il2CppArray*)keys);
        size_t ln = il2cpp_array_length((Il2CppArray*)labels);
        size_t kesz = il2cpp_class_array_element_size(il2cpp_object_get_class(keys));
        size_t lesz = il2cpp_class_array_element_size(il2cpp_object_get_class(labels));
        char *kbase = (char*)keys + sizeof(Il2CppArrayHeader);
        char *lbase = (char*)labels + sizeof(Il2CppArrayHeader);
        fprintf(f, "KEYBINDS keys=%zu labels=%zu\n", kn, ln);
        size_t n = kn < ln ? kn : ln;
        for (size_t i = 0; i < n && i < 64; i++) {
            int key = *(int*)(kbase + i * kesz);
            Il2CppString *lab = *(Il2CppString**)(lbase + i * lesz);
            char buf[160];
            json_string(lab, buf, sizeof(buf));
            fprintf(f, "  [%d] %s\n", key, buf);
        }
    } else {
        fprintf(f, "KEYBINDS indisponiveis (keys=%p labels=%p)\n",
                (void*)keys, (void*)labels);
    }

    /* Drops vivos: percorre Mirror.NetworkClient.spawned e identifica
     * JadeLootDrop nos NetworkBehaviours (mesma tecnica dos mobs). */
    Il2CppObject *dict = static_field_from_assembly(dom, "Mirror", "Mirror",
                                                   "NetworkClient", "spawned");
    int drops = 0, mobs = 0;
    if (dict) {
        size_t esz = 0;
        int32_t count = int_instance_field(dict, "_count");
        Il2CppArray *entries = object_array_field(dict, "_entries", &esz);
        if (entries) {
            size_t n = il2cpp_array_length(entries);
            size_t limite = (count > 0 && count < 4096) ? (size_t)count + 64 : n;
            if (n > limite) n = limite;
            char *base = (char*)entries + sizeof(Il2CppArrayHeader);
            for (size_t i = 0; i < n; i++) {
                char *e = base + i * 24;
                if (*(int32_t*)e < 0) continue;
                Il2CppObject *ni = *(Il2CppObject**)(e + 16);
                if (!ni) continue;
                Il2CppObject *behaviours = NULL;
                void *pb = get_instance_field_ptr(ni, "<NetworkBehaviours>k__BackingField");
                if (!pb) pb = get_instance_field_ptr(ni, "NetworkBehaviours");
                if (pb) behaviours = *(Il2CppObject**)pb;
                if (!behaviours) continue;
                size_t bn = il2cpp_array_length((Il2CppArray*)behaviours);
                size_t besz = il2cpp_class_array_element_size(
                    il2cpp_object_get_class(behaviours));
                char *bbase = (char*)behaviours + sizeof(Il2CppArrayHeader);
                for (size_t b = 0; b < bn; b++) {
                    Il2CppObject *comp = *(Il2CppObject**)(bbase + b * besz);
                    const char *cn = class_name_of(comp);
                    if (!cn) continue;
                    if (strcmp(cn, "JadeLootDrop") == 0) {
                        drops++;
                        char id[256], name[256];
                        Il2CppString *sid = NULL, *sname = NULL;
                        void *p = get_instance_field_ptr(comp, "itemId");
                        if (p) sid = *(Il2CppString**)p;
                        p = get_instance_field_ptr(comp, "displayName");
                        if (p) sname = *(Il2CppString**)p;
                        json_string(sid, id, sizeof(id));
                        json_string(sname, name, sizeof(name));
                        int amount = 0;
                        p = get_instance_field_ptr(comp, "amount");
                        if (p) amount = *(int32_t*)p;
                        bool claimed = false;
                        p = get_instance_field_ptr(comp, "claimed");
                        if (p) claimed = *(bool*)p;
                        fprintf(f, "DROP id=%s name=%s amount=%d claimed=%d\n",
                                id, name, amount, claimed ? 1 : 0);
                        for (size_t b2 = 0; b2 < bn; b2++) {
                            Il2CppObject *c2 = *(Il2CppObject**)(bbase + b2 * besz);
                            const char *cn2 = class_name_of(c2);
                            fprintf(f, "  COMP %s\n", cn2 ? cn2 : "?");
                            if (cn2 && (strstr(cn2, "NetworkTransform") ||
                                        strstr(cn2, "PlayerNetworkTransform"))) {
                                int ox, oy, oz;
                                float x = net_transform_float(c2, 4, &ox);
                                float y = net_transform_float(c2, 5, &oy);
                                float z = net_transform_float(c2, 6, &oz);
                                fprintf(f, "    POS ok=%d x=%.2f y=%.2f z=%.2f\n",
                                        ox && oy && oz, x, y, z);
                            }
                        }
                        break;
                    }
                    if (strcmp(cn, "JadeMonster") == 0) {
                        mobs++;
                        void *pt = get_instance_field_ptr(comp, "target");
                        void *pa = get_instance_field_ptr(comp, "attackTarget");
                        Il2CppObject *tgt = pt ? *(Il2CppObject**)pt : NULL;
                        Il2CppObject *atk = pa ? *(Il2CppObject**)pa : NULL;
                        void *ph = get_instance_field_ptr(comp, "health");
                        if (mobs <= 12) {
                            int ox, oy, oz;
                            float x = mob_snapshot_float(comp, 4, &ox);
                            float y = mob_snapshot_float(comp, 5, &oy);
                            float z = mob_snapshot_float(comp, 6, &oz);
                            fprintf(f, "MOB hp=%d target=%p attackTarget=%p "
                                       "isPlayerTarget=%d isPlayerAttack=%d "
                                       "pos_ok=%d x=%.1f y=%.1f z=%.1f\n",
                                    ph ? *(int32_t*)ph : -1, (void*)tgt, (void*)atk,
                                    tgt == sm, atk == sm, ox && oy && oz, x, y, z);
                        }
                        break;
                    }
                }
            }
        }
    }
    fprintf(f, "TOTAL drops=%d mobs=%d\n", drops, mobs);
}

/* --- Coleta: pedido de pickup vindo do bot ----------------------------- */

static void invoke_pickup(Il2CppObject *player, uint32_t id) {
    if (!il2cpp_class_get_method_from_name || !il2cpp_runtime_invoke) return;
    if (!g_pickup_method) {
        Il2CppClass *k = il2cpp_object_get_class(player);
        if (!k) return;
        g_pickup_method =
            il2cpp_class_get_method_from_name(k, "CmdPickupLoot", 1);
        if (!g_pickup_method) {
            diag("pickup: CmdPickupLoot nao encontrado");
            return;
        }
        diag("pickup: CmdPickupLoot resolvido");
    }
    uint32_t arg = id;
    void *params[1] = { &arg };
    void *exc = NULL;
    Il2CppObject *ret = il2cpp_runtime_invoke(g_pickup_method, player,
                                              params, &exc);
    (void)ret;
    if (exc) diag("pickup %u: excecao do jogo", id);
    else diag("pickup: CmdPickupLoot(%u)", id);
}

/* Le comandos do bot (arquivo texto). O bot grava de forma atomica; aqui
 * renomeamos antes de ler para nao apagar um comando recem-escrito. */
static void process_commands(Il2CppObject *player, uint64_t t) {
    if (!g_cmd_path[0]) return;
    if (t - g_last_cmd_ms < 120) return;
    g_last_cmd_ms = t;
    char claimed[600];
    snprintf(claimed, sizeof(claimed), "%s.probe", g_cmd_path);
    if (rename(g_cmd_path, claimed) != 0) return;
    FILE *f = fopen(claimed, "r");
    if (f) {
        char line[128];
        int n = 0;
        while (n < 4 && fgets(line, sizeof(line), f)) {
            unsigned id = 0;
            if (sscanf(line, "pickup %u", &id) == 1 && id) {
                invoke_pickup(player, (uint32_t)id);
                n++;
            }
        }
        fclose(f);
    }
    remove(claimed);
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
        /* jade_bot_start() pode ter definido o caminho antes de criar a
         * thread; nesse caso ele tem prioridade sobre ambiente/padrao. */
        const char *st = getenv("JADE_SOUND_BOT_STATE");
        if (!g_state_path[0] && st && *st)
            snprintf(g_state_path, sizeof(g_state_path), "%s", st);
#ifdef _WIN32
        if (!g_state_path[0]) {
            const char *tmp = getenv("TEMP");
            if (!tmp || !*tmp) tmp = getenv("TMP");
            snprintf(g_state_path, sizeof(g_state_path),
                     "%s\\jade-bot-state.txt", tmp ? tmp : ".");
        }
#else
        if (!g_state_path[0])
            snprintf(g_state_path, sizeof(g_state_path), "/tmp/jade-bot-state.txt");
#endif
    }
    if (!g_cmd_path[0]) {
        const char *cp = getenv("JADE_SOUND_BOT_CMD");
        if (cp && *cp) snprintf(g_cmd_path, sizeof(g_cmd_path), "%s", cp);
        else if (g_state_path[0])
            snprintf(g_cmd_path, sizeof(g_cmd_path), "%s.cmd", g_state_path);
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
        if (g_dump_mode) {
            dump_classes(g_dump_path[0] ? g_dump_path :
                         "/tmp/opencode/jade-classes.txt");
            return NULL;
        }
        Il2CppAssembly *asmcsA = il2cpp_domain_assembly_open(dom, "Assembly-CSharp");
        if (!asmcsA) { diag("il2cpp: Assembly-CSharp nao encontrado"); SLEEP_S(2); continue; }
        Il2CppImage *asmcs = il2cpp_assembly_get_image(asmcsA);
        if (!asmcs) { diag("il2cpp: imagem de Assembly-CSharp nula"); SLEEP_S(2); continue; }
        if (g_live_mode) {
            FILE *lf = fopen(g_live_path[0] ? g_live_path :
                             "/tmp/opencode/jade-live.txt", "w");
            if (lf) { dump_live(lf, dom, asmcs); fclose(lf); }
            return NULL;
        }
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
        process_commands(sm, t);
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
    /* "ntdll.so" primeiro: o Windows em execucao ja tem o proprio ntdll.so
     * carregado (Wine nativo ou Proton/Steam), entao o loader devolve esse
     * objeto em vez de carregar uma segunda copia de outro Wine. */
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

#ifdef JADE_BOT_PROBE
/* Entrada para injecao tardia (jogo ja aberto via Wine/Proton/Steam).
 * O injetor carrega este .so e chama jade_bot_start() via dlsym. */
__attribute__((visibility("default")))
int jade_bot_start(const char *state_path) {
    if (state_path && *state_path)
        snprintf(g_state_path, sizeof(g_state_path), "%s", state_path);
    if (!g_state_path[0])
        snprintf(g_state_path, sizeof(g_state_path), "/tmp/jade-bot-state.txt");
    /* Canal de comandos do bot (pickup) ao lado do arquivo de estado. */
    snprintf(g_cmd_path, sizeof(g_cmd_path), "%s.cmd", g_state_path);
    if (g_bot_started) return 1;
    g_start_delay = 0; /* o jogo ja esta rodando */
    if (spawn_wine_thread() == NULL) return 0;
    g_bot_started = 1;
    return 1;
}

/* Diagnostico: lista classes/campos do jogo em `path` e encerra a thread. */
__attribute__((visibility("default")))
int jade_bot_dump_classes(const char *path) {
    if (path && *path)
        snprintf(g_dump_path, sizeof(g_dump_path), "%s", path);
    g_dump_mode = 1;
    g_start_delay = 0;
    if (spawn_wine_thread() == NULL) return 0;
    return 1;
}

/* Diagnostico: estado ao vivo (drops, mobs, alvos e keybinds). */
__attribute__((visibility("default")))
int jade_bot_dump_live(const char *path) {
    if (path && *path)
        snprintf(g_live_path, sizeof(g_live_path), "%s", path);
    g_live_mode = 1;
    g_start_delay = 0;
    if (spawn_wine_thread() == NULL) return 0;
    return 1;
}
#endif
#endif

static void init_sound_hook(void) {
    static bool started = false;
    if (started) return;
    started = true;
#if !defined(_WIN32) && !defined(JADE_BOT_PROBE)
    /* No mod de som, só ativa quando o .so foi carregado via LD_PRELOAD.
     * O detector do bot (JADE_BOT_PROBE) também é carregado por injeção
     * tardia, então não exige LD_PRELOAD. */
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
    /* A thread e criada pelo hook clock_gettime abaixo, na thread principal
     * do jogo. pthread_create aqui deixaria a thread sem TEB do Windows. */
#endif
}

#ifndef _WIN32
/* Dispara a criacao da thread uma unica vez, na thread principal do jogo.
 * Nao le IL2CPP dentro do hook: apenas cria a thread Wine e devolve. */
static volatile int g_clock_hook_done = 0;
static volatile int g_clock_hook_busy = 0;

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
    if (!g_clock_hook_done && !g_bot_started && !g_clock_hook_busy &&
        (long)syscall(SYS_gettid) == (long)GETPID() && is_game_process()) {
        g_clock_hook_busy = 1;
        void *handle = spawn_wine_thread();
        if (handle) { g_clock_hook_done = 1; g_bot_started = 1; }
        g_clock_hook_busy = 0;
    }
    return rc;
}
#endif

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
