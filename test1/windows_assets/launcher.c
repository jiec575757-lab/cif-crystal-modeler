#ifndef UNICODE
#define UNICODE
#endif
#define _UNICODE
#include <windows.h>
#include <wchar.h>
#include <stdlib.h>

/* A Unicode GUI launcher; Python and all packages stay private to this app. */
int WINAPI wWinMain(HINSTANCE instance, HINSTANCE previous, LPWSTR args, int show) {
    wchar_t base[32768], python[32768], script[32768];
    if (!GetModuleFileNameW(NULL, base, 32768)) return 1;
    wchar_t *slash = wcsrchr(base, L'\\');
    if (!slash) return 1;
    *slash = L'\0';
    if (wcslen(base) > 32000) return 1;
    swprintf(python, 32768, L"%ls\\runtime\\pythonw.exe", base);
    swprintf(script, 32768, L"%ls\\app\\windows_launcher.pyw", base);
    if (GetFileAttributesW(python) == INVALID_FILE_ATTRIBUTES ||
        GetFileAttributesW(script) == INVALID_FILE_ATTRIBUTES) {
        MessageBoxW(NULL, L"程序文件不完整，请重新安装，或完整解压便携包。",
                    L"CIF晶体结构建模软件 V1.0", MB_OK | MB_ICONERROR);
        return 1;
    }
    size_t length = wcslen(python) + wcslen(script) + wcslen(args) + 32;
    wchar_t *command = calloc(length, sizeof(wchar_t));
    if (!command) return 1;
    swprintf(command, length, L"\"%ls\" -I \"%ls\" %ls", python, script, args);
    STARTUPINFOW startup = {0};
    PROCESS_INFORMATION process = {0};
    startup.cb = sizeof(startup);
    BOOL ok = CreateProcessW(python, command, NULL, NULL, FALSE, 0,
                            NULL, base, &startup, &process);
    free(command);
    if (!ok) {
        wchar_t message[256];
        swprintf(message, 256, L"无法启动内置运行环境，Windows 错误代码：%lu。请重新安装。", GetLastError());
        MessageBoxW(NULL, message, L"CIF晶体结构建模软件 V1.0", MB_OK | MB_ICONERROR);
        return 1;
    }
    CloseHandle(process.hThread);
    CloseHandle(process.hProcess);
    return 0;
}
