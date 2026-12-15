#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <wincrypt.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <math.h>
#include "MinHook.h"

/* Pinned Steam build. Commands are consumed only inside CNavigator's existing
   display-update callback, never on this DLL's file-watching thread. */
#define NAVIGATOR_RVA 0x17f54a8
#define ROAD_MANAGER_RVA 0x17f5248
#define DISPLAY_RVA 0x17f8054
#define UPDATE_RVA 0x1c461b0
#define SETTER_RVA 0x1c4d1f0

static const BYTE executable_hash[32] = {
    0xcd,0x71,0x9a,0x72,0x1d,0xb9,0x25,0x75,0xaa,0x32,0xff,0x01,0xe0,0x7a,0x59,0x0f,
    0x47,0xdd,0x34,0xb7,0x02,0xb1,0xbc,0xd9,0x8e,0xc6,0x98,0xa0,0x73,0x58,0xbb,0x0d
};
static const BYTE update_signature[] = {0x48,0x81,0xec,0xd8,0,0,0,0x48,0xc7,0x44,0x24,0x20,0xfe,0xff,0xff,0xff};
static const BYTE setter_signature[] = {0x48,0x89,0xe0,0x57,0x48,0x81,0xec,0x90,0,0,0,0x48,0xc7,0x44,0x24,0x30,0xfe,0xff,0xff,0xff,0x48,0x89,0x58,0x08};

typedef void (*UpdateFn)(void *);
typedef void (*SetWaypointFn)(void *, const float *);
typedef HRESULT (WINAPI *DirectInput8CreateFn)(HINSTANCE, DWORD, REFIID, LPVOID *, void *);
static UpdateFn original_update;
static BYTE *image;
static HMODULE real_dinput;
static INIT_ONCE dinput_once = INIT_ONCE_STATIC_INIT;
static SRWLOCK bridge_lock = SRWLOCK_INIT;
static char command_path[MAX_PATH], status_path[MAX_PATH], status_temporary[MAX_PATH];
static volatile LONG bridge_ready;
static const char *bridge_error = "initializing";

typedef struct {
    unsigned long long sequence, expires;
    float destination[3];
    int queued, waiting;
    DWORD native_state, route_edges, callback_thread;
    const char *result;
} Request;
static Request request = {.result = "idle"};

static unsigned long long unix_time(void) {
    FILETIME time;
    ULARGE_INTEGER value;
    GetSystemTimeAsFileTime(&time);
    value.LowPart = time.dwLowDateTime;
    value.HighPart = time.dwHighDateTime;
    return value.QuadPart / 10000000ULL - 11644473600ULL;
}

static int readable(const void *pointer, SIZE_T length) {
    MEMORY_BASIC_INFORMATION region;
    if (!pointer || VirtualQuery(pointer, &region, sizeof(region)) != sizeof(region)) return 0;
    if (region.State != MEM_COMMIT || region.Protect & (PAGE_NOACCESS | PAGE_GUARD)) return 0;
    return (uintptr_t)pointer >= (uintptr_t)region.BaseAddress &&
        length <= region.RegionSize - ((uintptr_t)pointer - (uintptr_t)region.BaseAddress);
}

static int correct_executable(void) {
    char path[MAX_PATH];
    DWORD count = GetModuleFileNameA(NULL, path, sizeof(path));
    if (!count || count >= sizeof(path)) return 0;
    HANDLE file = CreateFileA(path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_DELETE, NULL, OPEN_EXISTING, 0, NULL);
    if (file == INVALID_HANDLE_VALUE) return 0;
    HCRYPTPROV provider = 0;
    HCRYPTHASH hash = 0;
    BYTE buffer[65536], digest[32];
    DWORD size, digest_size = sizeof(digest);
    int ok = CryptAcquireContextA(&provider, NULL, NULL, PROV_RSA_AES, CRYPT_VERIFYCONTEXT) &&
        CryptCreateHash(provider, CALG_SHA_256, 0, 0, &hash);
    while (ok) {
        if (!ReadFile(file, buffer, sizeof(buffer), &size, NULL)) { ok = 0; break; }
        if (!size) break;
        ok = CryptHashData(hash, buffer, size, 0);
    }
    if (ok) ok = CryptGetHashParam(hash, HP_HASHVAL, digest, &digest_size, 0) &&
        digest_size == sizeof(digest) && memcmp(digest, executable_hash, sizeof(digest)) == 0;
    if (hash) CryptDestroyHash(hash);
    if (provider) CryptReleaseContext(provider, 0);
    CloseHandle(file);
    return ok;
}

static int same_position(const float *a, const float *b) {
    return fabsf(a[0] - b[0]) < 0.02f && fabsf(a[1] - b[1]) < 0.02f && fabsf(a[2] - b[2]) < 0.02f;
}

static void navigation_update(void *navigator) {
    unsigned long long sequence = 0;
    if (TryAcquireSRWLockExclusive(&bridge_lock)) {
        if ((request.queued || request.waiting) && unix_time() > request.expires) {
            request.queued = request.waiting = 0;
            request.result = "expired";
        }
        if (request.queued && navigator == *(void **)(image + NAVIGATOR_RVA)) {
            void *manager = *(void **)(image + ROAD_MANAGER_RVA);
            if (readable(manager, 0x18) && *(void **)((BYTE *)manager + 0x10)) {
                request.queued = 0;
                request.waiting = 1;
                request.callback_thread = GetCurrentThreadId();
                ((SetWaypointFn)(image + SETTER_RVA))(navigator, request.destination);
                request.result = "pending";
            }
        }
        if (request.waiting) sequence = request.sequence;
        ReleaseSRWLockExclusive(&bridge_lock);
    }
    original_update(navigator);
    if (!sequence || !TryAcquireSRWLockExclusive(&bridge_lock)) return;
    if (sequence == request.sequence && request.waiting && navigator == *(void **)(image + NAVIGATOR_RVA)) {
        BYTE *nav = navigator;
        uintptr_t begin = *(uintptr_t *)(nav + 0x88), end = *(uintptr_t *)(nav + 0x90);
        request.native_state = *(DWORD *)(nav + 0x10);
        request.route_edges = end >= begin && end - begin <= 131070 ? (DWORD)((end - begin) / 2) : 0;
        if (!same_position((float *)(nav + 0x6c), request.destination)) {
            request.waiting = 0;
            request.result = "superseded";
        } else if (request.native_state == 1) {
            request.waiting = 0;
            request.result = "no_route";
        } else if ((request.native_state == 2 || (request.native_state == 3 && request.route_edges)) &&
                   nav[0x64] && same_position((float *)(image + DISPLAY_RVA), request.destination)) {
            request.waiting = 0;
            request.result = "applied";
        }
    }
    ReleaseSRWLockExclusive(&bridge_lock);
}

static void poll_command(void) {
    HANDLE file = CreateFileA(command_path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_DELETE,
                              NULL, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
    if (file == INVALID_HANDLE_VALUE) return;
    char text[256] = {0}, extra;
    DWORD size = 0;
    BOOL read_ok = ReadFile(file, text, sizeof(text) - 1, &size, NULL);
    CloseHandle(file);
    Request incoming = {0};
    unsigned version, target_pid;
    if (!read_ok || size == sizeof(text) - 1 ||
        sscanf(text, "%u %u %llu %llu %f %f %f %c", &version, &target_pid, &incoming.sequence, &incoming.expires,
               &incoming.destination[0], &incoming.destination[1], &incoming.destination[2], &extra) != 7 ||
        version != 1 || target_pid != GetCurrentProcessId())
        return;
    unsigned long long now = unix_time();
    if (!incoming.sequence || incoming.expires < now || incoming.expires > now + 15 ||
        !isfinite(incoming.destination[0]) || !isfinite(incoming.destination[1]) || !isfinite(incoming.destination[2]) ||
        fabsf(incoming.destination[0]) > 16384 || fabsf(incoming.destination[2]) > 16384 ||
        incoming.destination[1] < -5000 || incoming.destination[1] > 10000) return;
    AcquireSRWLockExclusive(&bridge_lock);
    if (incoming.sequence != request.sequence && !request.queued && !request.waiting) {
        incoming.queued = 1;
        incoming.result = "queued";
        request = incoming;
    }
    ReleaseSRWLockExclusive(&bridge_lock);
}

static void publish_status(void) {
    Request snapshot;
    AcquireSRWLockShared(&bridge_lock);
    snapshot = request;
    ReleaseSRWLockShared(&bridge_lock);
    char text[768];
    int length = snprintf(text, sizeof(text),
        "{\"version\":1,\"ready\":%s,\"pid\":%lu,\"updated_at\":%llu,\"error\":\"%s\","
        "\"sequence\":\"%llu\",\"result\":\"%s\",\"native_state\":%lu,\"route_edges\":%lu,"
        "\"callback_thread\":%lu,\"destination\":{\"x\":%.9g,\"y\":%.9g,\"z\":%.9g}}\n",
        bridge_ready ? "true" : "false", GetCurrentProcessId(), unix_time(), bridge_error,
        snapshot.sequence, snapshot.result, snapshot.native_state, snapshot.route_edges,
        snapshot.callback_thread, snapshot.destination[0], snapshot.destination[1], snapshot.destination[2]);
    if (length <= 0 || (size_t)length >= sizeof(text)) return;
    HANDLE file = CreateFileA(status_temporary, GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_DELETE,
                              NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    if (file == INVALID_HANDLE_VALUE) return;
    DWORD written = 0;
    BOOL ok = WriteFile(file, text, length, &written, NULL);
    CloseHandle(file);
    if (ok && written == (DWORD)length) MoveFileExA(status_temporary, status_path, MOVEFILE_REPLACE_EXISTING);
}

static DWORD WINAPI bridge_worker(void *unused) {
    (void)unused;
    HMODULE pin;
    GetModuleHandleExA(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_PIN,
                      (LPCSTR)bridge_worker, &pin);
    if (!correct_executable()) {
        bridge_error = "unsupported_executable";
        publish_status();
        return 0;
    }
    image = (BYTE *)GetModuleHandleA(NULL);
    while (!readable(image + UPDATE_RVA, sizeof(update_signature)) ||
           !readable(image + SETTER_RVA, sizeof(setter_signature)) ||
           memcmp(image + UPDATE_RVA, update_signature, sizeof(update_signature)) ||
           memcmp(image + SETTER_RVA, setter_signature, sizeof(setter_signature))) {
        publish_status();
        Sleep(500);
    }
    if (MH_Initialize() != MH_OK ||
        MH_CreateHook(image + UPDATE_RVA, navigation_update, (void **)&original_update) != MH_OK ||
        MH_EnableHook(image + UPDATE_RVA) != MH_OK) {
        bridge_error = "hook_failed";
        publish_status();
        return 0;
    }
    bridge_error = "";
    InterlockedExchange(&bridge_ready, 1);
    for (;;) {
        poll_command();
        publish_status();
        Sleep(100);
    }
}

static BOOL CALLBACK load_dinput(PINIT_ONCE once, PVOID parameter, PVOID *context) {
    (void)once; (void)parameter; (void)context;
    char path[MAX_PATH];
    UINT length = GetSystemDirectoryA(path, sizeof(path));
    if (!length || length + sizeof("\\dinput8.dll") > sizeof(path)) return FALSE;
    strcat(path, "\\dinput8.dll");
    real_dinput = LoadLibraryA(path);
    return real_dinput != NULL;
}

__declspec(dllexport) HRESULT WINAPI DirectInput8Create(HINSTANCE instance, DWORD version, REFIID iid, LPVOID *output, void *outer) {
    InitOnceExecuteOnce(&dinput_once, load_dinput, NULL, NULL);
    union { FARPROC address; DirectInput8CreateFn create; } original;
    original.address = real_dinput ? GetProcAddress(real_dinput, "DirectInput8Create") : NULL;
    return original.create ? original.create(instance, version, iid, output, outer) : E_FAIL;
}

BOOL WINAPI DllMain(HINSTANCE instance, DWORD reason, LPVOID reserved) {
    (void)reserved;
    if (reason == DLL_PROCESS_ATTACH) {
        DisableThreadLibraryCalls(instance);
        char directory[MAX_PATH];
        DWORD length = GetModuleFileNameA(NULL, directory, sizeof(directory));
        if (!length || length >= sizeof(directory)) return FALSE;
        while (length && directory[length - 1] != '\\' && directory[length - 1] != '/') --length;
        directory[length] = 0;
        if (length + sizeof("ScrapRouteWaypointStatus.json.tmp") > sizeof(directory)) return FALSE;
        snprintf(command_path, sizeof(command_path), "%sScrapRouteWaypoint.txt", directory);
        snprintf(status_path, sizeof(status_path), "%sScrapRouteWaypointStatus.json", directory);
        snprintf(status_temporary, sizeof(status_temporary), "%sScrapRouteWaypointStatus.json.tmp", directory);
        HANDLE thread = CreateThread(NULL, 0, bridge_worker, NULL, 0, NULL);
        if (thread) CloseHandle(thread);
        else return FALSE;
    }
    return TRUE;
}
