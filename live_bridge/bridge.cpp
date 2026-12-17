#include <windows.h>
#include <cwchar>
#include "modloader.h"

static const MLApi* api;
static wchar_t request_path[32768], response_path[32768], temp_path[32768];
static wchar_t area_request_path[32768], area_response_path[32768], area_temp_path[32768];

template<size_t limit>
static int read_request(void* L, const wchar_t* path) {
    if (api->Session(nullptr)) return 0;
    HANDLE file = CreateFileW(path, GENERIC_READ,
        FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, nullptr,
        OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (file == INVALID_HANDLE_VALUE) return 0;
    FILETIME modified, now;
    GetSystemTimeAsFileTime(&now);
    if (!GetFileTime(file, nullptr, nullptr, &modified)) {
        CloseHandle(file);
        return 0;
    }
    ULARGE_INTEGER then_value{}, now_value{};
    then_value.LowPart=modified.dwLowDateTime;
    then_value.HighPart=modified.dwHighDateTime;
    now_value.LowPart=now.dwLowDateTime;
    now_value.HighPart=now.dwHighDateTime;
    if (now_value.QuadPart-then_value.QuadPart > 80000000ULL) {
        CloseHandle(file);
        return 0;
    }
    char data[limit];
    DWORD size = 0;
    BOOL ok = ReadFile(file, data, sizeof(data), &size, nullptr);
    CloseHandle(file);
    if (!ok || size == 0 || size == sizeof(data)) return 0;
    api->luau->pushlstring(L, data, size);
    return 1;
}

static int write_response(void* L, const wchar_t* path, const wchar_t* temporary, size_t limit) {
    if (api->Session(nullptr)) return 0;
    size_t size;
    const char* data = api->luau->checklstring(L, 1, &size);
    if (size == 0 || size > limit) return 0;
    for (size_t i = 0; i < size; ++i) {
        char c = data[i];
        if ((c < '0' || c > '9') && (c < 'a' || c > 'f') &&
            c != '-' && c != '.' && c != ' ' && c != ',') return 0;
    }
    HANDLE file = CreateFileW(temporary, GENERIC_WRITE, 0, nullptr,
        CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (file == INVALID_HANDLE_VALUE) return 0;
    DWORD written = 0;
    BOOL ok = WriteFile(file, data, static_cast<DWORD>(size), &written, nullptr);
    CloseHandle(file);
    if (ok && written == size) {
        MoveFileExW(temporary, path, MOVEFILE_REPLACE_EXISTING);
    }
    return 0;
}

static int request(void* L) { return read_request<256>(L, request_path); }
static int publish(void* L) { return write_response(L, response_path, temp_path, 4096); }
static int area_request(void* L) { return read_request<65536>(L, area_request_path); }
static int area_publish(void* L) { return write_response(L, area_response_path, area_temp_path, 32768); }

BOOL WINAPI DllMain(HINSTANCE dll, DWORD reason, LPVOID) {
    if (reason != DLL_PROCESS_ATTACH) return TRUE;
    DisableThreadLibraryCalls(dll);
    api = MLBind();
    if (!api || api->version < 5 || !api->luau) return TRUE;
    wchar_t roaming[32768];
    const DWORD size = GetEnvironmentVariableW(L"APPDATA", roaming, ARRAYSIZE(roaming));
    if (!size || size >= ARRAYSIZE(roaming) ||
        swprintf_s(request_path, L"%ls\\Dirt Town\\grade-assist-live-request.txt", roaming) < 0 ||
        swprintf_s(response_path, L"%ls\\Dirt Town\\grade-assist-live-response.txt", roaming) < 0 ||
        swprintf_s(temp_path, L"%ls\\Dirt Town\\grade-assist-live-response.tmp", roaming) < 0 ||
        swprintf_s(area_request_path, L"%ls\\Dirt Town\\grade-assist-area-request.txt", roaming) < 0 ||
        swprintf_s(area_response_path, L"%ls\\Dirt Town\\grade-assist-area-response.txt", roaming) < 0 ||
        swprintf_s(area_temp_path, L"%ls\\Dirt Town\\grade-assist-area-response.tmp", roaming) < 0) return TRUE;
    const int read_ok = api->LuauFunction("ga_live_bridge", "grade_assist", "request", request);
    const int write_ok = api->LuauFunction("ga_live_bridge", "grade_assist", "publish", publish);
    api->Log("ga_live_bridge", "live profile bridge registration read=%d write=%d", read_ok, write_ok);
    const int area_read_ok = api->LuauFunction("ga_live_bridge", "grade_assist", "area_request", area_request);
    const int area_write_ok = api->LuauFunction("ga_live_bridge", "grade_assist", "area_publish", area_publish);
    api->Log("ga_live_bridge", "live earthwork bridge registration read=%d write=%d", area_read_ok, area_write_ok);
    return TRUE;
}
