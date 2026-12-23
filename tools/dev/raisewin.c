// raisewin: wait for a visible top-level window whose title starts with one of the given prefixes and put it
// in front of everything else in the prefix. Steam's confirmation dialogs (Install, Uninstall) often open
// behind its main window, where they are never seen.
// usage: raisewin.exe WAIT_MS PREFIX [PREFIX ...]   -> exit 0 when a window was raised, 1 when none showed up
#include <windows.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
static int nprefix; static char **prefix; static HWND found;
static BOOL CALLBACK each(HWND h, LPARAM lp) {
    char t[256];
    if (!IsWindowVisible(h) || !GetWindowTextA(h, t, sizeof t)) return TRUE;
    for (int i = 0; i < nprefix; i++) if (!strncmp(t, prefix[i], strlen(prefix[i]))) { found = h; return FALSE; }
    return TRUE;
}
int main(int argc, char **argv) {
    if (argc < 3) return 2;
    int wait = atoi(argv[1]); nprefix = argc - 2; prefix = argv + 2;
    for (int t = 0; t <= wait && !found; t += 250) { EnumWindows(each, 0); if (!found) Sleep(250); }
    if (!found) { printf("no window\n"); return 1; }
    char t[256]; GetWindowTextA(found, t, sizeof t);
    ShowWindow(found, SW_SHOWNORMAL);
    SetWindowPos(found, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW);
    SetForegroundWindow(found); SetActiveWindow(found);
    printf("raised %p '%s'\n", (void *)found, t); fflush(stdout);
    return 0;
}
