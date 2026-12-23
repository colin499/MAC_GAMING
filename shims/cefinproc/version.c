/* cefinproc: stands in for version.dll in a Chromium (CEF) program and adds "--in-process-gpu --disable-gpu"
 * to the browser process's command line before Chromium reads it.
 *
 * Why: Chromium draws a window's pixels from its GPU process, a different process from the one that owns the
 * window. Wine's Mac driver only puts on screen what the owning process draws, so the window stays empty
 * (Rockstar's sign-in window, 2026-12-23: the window existed, nothing was ever visible in it). With the GPU
 * work on a thread of the browser process the drawing happens in the process that owns the window.
 * The helper processes (--type=...) are left alone. Every export forwards to kernelbase, where Wine keeps
 * the same functions. */
#include <windows.h>
#include <winternl.h>
#include <wchar.h>

/* Wine's GetCommandLineW returns a pointer it saved at process start, so a new string hung on the PEB is
 * never seen: the text has to change where it lies. A switch that means nothing without GPU drawing is
 * overwritten with ours and the rest of its space filled with blanks. */
static const WCHAR *const victims[] = {
    L"--gpu-rasterization-msaa-sample-count=0",   /* 39 characters */
    L"--disable-spell-checking --disable-extensions",
};
static const WCHAR extra[] = L"--in-process-gpu --disable-gpu";   /* 30 characters */

BOOL WINAPI DllMain(HINSTANCE inst, DWORD reason, void *reserved)
{
    if (reason == DLL_PROCESS_ATTACH) {
        WCHAR *cl = GetCommandLineW();
        DisableThreadLibraryCalls(inst);
        if (cl && !wcsstr(cl, L"--type=") && !wcsstr(cl, L"--in-process-gpu")) {
            size_t add = sizeof(extra) / sizeof(WCHAR) - 1, i, k;
            for (i = 0; i < sizeof(victims) / sizeof(victims[0]); i++) {
                WCHAR *at = wcsstr(cl, victims[i]);
                size_t room = wcslen(victims[i]);
                if (!at || room < add) continue;
                memcpy(at, extra, add * sizeof(WCHAR));
                for (k = add; k < room; k++) at[k] = L' ';
                break;
            }
        }
    }
    return TRUE;
}
