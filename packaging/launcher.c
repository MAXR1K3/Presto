// Presto（原名「鼠标场景切换」）启动器：用自带的 Python 运行界面程序，不弹控制台窗口
#define UNICODE
#define _UNICODE
#include <windows.h>
#include <shlobj.h>
#include <wchar.h>

static void fail(const wchar_t *msg) {
    MessageBoxW(NULL, msg, L"Presto", MB_ICONERROR | MB_OK);
}

static const wchar_t *skip_argv0(const wchar_t *cmd) {
    if (*cmd == L'"') {
        cmd++;
        while (*cmd && *cmd != L'"') cmd++;
        if (*cmd) cmd++;
    } else {
        while (*cmd && *cmd != L' ' && *cmd != L'\t') cmd++;
    }
    while (*cmd == L' ' || *cmd == L'\t') cmd++;
    return cmd;
}

int WINAPI wWinMain(HINSTANCE h, HINSTANCE p, LPWSTR lp, int show) {
    wchar_t exe[MAX_PATH], dir[MAX_PATH], py[MAX_PATH], script[MAX_PATH], data[MAX_PATH];
    if (!GetModuleFileNameW(NULL, exe, MAX_PATH)) return 1;
    wcscpy(dir, exe);
    wchar_t *slash = wcsrchr(dir, L'\\');
    if (slash) *slash = 0;

    swprintf(py, MAX_PATH, L"%ls\\runtime\\pythonw.exe", dir);
    swprintf(script, MAX_PATH, L"%ls\\app\\mouse_switcher.pyw", dir);
    if (GetFileAttributesW(py) == INVALID_FILE_ATTRIBUTES || GetFileAttributesW(script) == INVALID_FILE_ATTRIBUTES) {
        fail(L"程序文件不完整（缺少 runtime 或 app 文件夹），请重新解压或重新安装。");
        return 1;
    }

    // 便携版：exe 旁边有 data 文件夹就把配置放在那里；否则放到 %APPDATA%\MouseSceneSwitcher
    swprintf(data, MAX_PATH, L"%ls\\data", dir);
    DWORD a = GetFileAttributesW(data);
    if (a == INVALID_FILE_ATTRIBUTES || !(a & FILE_ATTRIBUTE_DIRECTORY)) {
        wchar_t appdata[MAX_PATH];
        if (SHGetFolderPathW(NULL, CSIDL_APPDATA, NULL, 0, appdata) != S_OK) {
            fail(L"找不到 APPDATA 目录");
            return 1;
        }
        swprintf(data, MAX_PATH, L"%ls\\MouseSceneSwitcher", appdata);
        CreateDirectoryW(data, NULL);
    }
    SetEnvironmentVariableW(L"MSW_DATA_DIR", data);
    SetEnvironmentVariableW(L"MSW_LAUNCHER", exe);
    // 隔离用户自己装的 Python 环境
    SetEnvironmentVariableW(L"PYTHONHOME", NULL);
    SetEnvironmentVariableW(L"PYTHONPATH", NULL);
    SetEnvironmentVariableW(L"PYTHONNOUSERSITE", L"1");
    SetEnvironmentVariableW(L"PYTHONUTF8", L"1");

    const wchar_t *args = skip_argv0(GetCommandLineW());
    size_t n = wcslen(py) + wcslen(script) + wcslen(args) + 16;
    wchar_t *cmd = (wchar_t *)HeapAlloc(GetProcessHeap(), 0, n * sizeof(wchar_t));
    swprintf(cmd, n, L"\"%ls\" \"%ls\" %ls", py, script, args);

    STARTUPINFOW si = {sizeof(si)};
    PROCESS_INFORMATION pi;
    if (!CreateProcessW(py, cmd, NULL, NULL, FALSE, 0, NULL, dir, &si, &pi)) {
        fail(L"无法启动程序（pythonw.exe 启动失败）。");
        return 1;
    }
    CloseHandle(pi.hThread);
    CloseHandle(pi.hProcess);
    return 0;
}
