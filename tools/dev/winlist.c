#include <windows.h>
#include <stdio.h>
static BOOL CALLBACK child(HWND h, LPARAM lp) {
    char cls[64], txt[2048]; DWORD_PTR n = 0; GetClassNameA(h, cls, sizeof cls); txt[0] = 0;
    /* WM_GETTEXT, not GetWindowText: that one never returns another process's control text (message-box bodies) */
    SendMessageTimeoutA(h, WM_GETTEXT, sizeof txt, (LPARAM)txt, SMTO_ABORTIFHUNG, 1000, &n);
    printf("    child %p class='%s' text='%s'\n", (void *)h, cls, txt); return TRUE;
}
static BOOL CALLBACK top(HWND h, LPARAM lp) {
    char cls[64], txt[256], exe[MAX_PATH] = ""; DWORD pid = 0, n = sizeof exe; RECT r; HANDLE p;
    if (!IsWindowVisible(h)) return TRUE;
    GetClassNameA(h, cls, sizeof cls); GetWindowTextA(h, txt, sizeof txt); GetWindowThreadProcessId(h, &pid); GetWindowRect(h, &r);
    /* the program the window belongs to: `layover check` tells a game's windows from Steam's by it */
    if ((p = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, pid))) { if (!QueryFullProcessImageNameA(p, 0, exe, &n)) exe[0] = 0; CloseHandle(p); }
    printf("hwnd %p pid %lu class='%s' title='%s' rect %ld,%ld-%ld,%ld%s exe='%s'\n", (void *)h, pid, cls, txt, r.left, r.top, r.right, r.bottom, h == GetForegroundWindow() ? " [FOREGROUND]" : "", exe);
    EnumChildWindows(h, child, 0); return TRUE;
}
int main(void) { EnumWindows(top, 0); fflush(stdout); return 0; }
