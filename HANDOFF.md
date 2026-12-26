# Handoff notes (2026-11-13 evening: Spider-Man 2 freeze + frame-rate study; 2026-11-13: Spider-Man 2 flat ground fixed; 2026-11-12: battery saver + shader swap; 2026-11-01: library app + generic backend; 2026-10-31: symbiote stall root cause + pool fix)


## Red Dead Redemption 2: controller and screen size (2026-12-23 evening; checked from outside the game, the user has not yet confirmed by playing)

* **Controller dead in the game** while Steam, Wine and macOS all saw it. Presses reached Wine's XInput (a probe
  exe outside the game logged every change on slot 0 with the game in front), but inside `RDR2.exe` all four
  slots of Wine's xinput9_1_0 were empty (read with ReadProcessMemory: no device path in its `.data`). Cause:
  with Steam Input on (the default for this game), Steam's overlay hooks setupapi (`SetupDiGetClassDevs*`,
  `SetupDiEnumDeviceInterfaces`...), hid.dll and `DirectInput8Create` in the game to hide the pad, but did NOT
  hook `XInputGetState` in xinput9_1_0.dll, the only XInput library RDR2 imports (export bytes and the import
  table entry both untouched). Wine's XInput lists devices inside the game's own process, so it found none.
  Spider-Man 2 imports xinput1_4 and has `UseSteamControllerConfig "2"` in localconfig.vdf; it works.
  Fix: profile key `steam_input: False` -> `gameprofiles.set_steam_input` writes `UseSteamControllerConfig "0"`
  into the top-level `apps` block of localconfig.vdf (Steam stopped; `play` restarts Steam when it differs).
  After the relaunch slot 0 inside the game holds the pad's device path. If it ever fails again, the other
  untried value is "2" (forced on).
* **Screen "keeps getting messed up":** exclusive fullscreen (system.xml `windowed 0`) under global retina
  switches the display mode; after each switch to another app the window came back 1728x1118 at 0,66, which
  the shim's window guard does not treat as fullscreen. Fix: profile `retina: False` + `GAME_XML`
  (`prepare_game_xml`, formerly `force_dx12`) writes DX12, `windowed 2` (borderless) and 1728x1117 before
  every launch. Relaunch: window at 0,0-1728,1117. A size picked in the game's menu is overwritten next launch.
* `layover watch` followed `PlayRDR2.exe` (0 fps, 54 MB in the health lines): `game_host_pid` now takes the
  game process with the most memory and the loop re-checks it each minute; `shim_presents` takes the busiest
  writer in the shim log (Rockstar's launcher also writes `stats: presents=0` lines).
* Tools used, not kept in the repo (scratchpad): probe exes for XInput changes + foreground window, export-byte
  comparison (which functions Steam hooked), import-table reader, xinput `.data` dump.


## Red Dead Redemption 2 starts (2026-12-23; reached the menu and ran 11 minutes in a 1280x720 window, the user quit; no real play yet)

AppID 1174180, renderer d3dmetal. Launch chain: Steam -> PlayRDR2.exe -> Rockstar `Launcher.exe` ->
`SocialClubHelper.exe` (CEF, Chromium 143) -> `RDR2.exe`. Seven separate faults, in the order met:

1. Rockstar's installer (`Rockstar-Games-Launcher.exe /s /t`) hung at "preparing to install" after it had
   installed everything. Force-quit once by hand; Steam carried on. Not automated.
2. `Launcher.exe` draws with Direct2D; Wine's d2d1 needs `D3D11CoreCreateDevice`/ID3D10Device, which D3DMetal's
   d3d11 does not have ("Unable to launch game"). Fix: `wineenv.install_dxmt_helpers` puts DXMT's
   dxgi/d3d11/d3d10core (builtin marker stripped) into system32 and sets AppDefaults\Launcher.exe to native.
   Dead ends: a d3d10core bridge onto D3DMetal (GetBuffer fails), wined3d (no feature level).
3. `SocialClubHelper.exe` crashed (breakpoint in libcef): Chromium delay-loads `user32!IsWindowArranged`,
   missing in Wine 10. Fix: `layoverlib/pepatch.py` adds export aliases to the engine's user32.dll and
   uiautomationcore.dll (`wineenv.WINE_API_FILLS`, originals kept as `<dll>.orig`).
4. Its GPU process crashed three times, the page load timed out and sign-in failed. Fix: d3d11/d3d9/d3d12
   disabled for SocialClubHelper.exe (`NO_D3D_PROGRAMS`), so it draws in software.
5. The sign-in window existed but was empty: Chromium's GPU process draws into the browser process's window,
   which Wine's Mac driver never shows. Fix: `shims/cefinproc/version.dll`, copied next to the helper, edits
   the browser's command line in place to `--in-process-gpu --disable-gpu` (Wine's GetCommandLineW returns a
   saved pointer, so the text must change where it lies). Checked: no `--type=gpu-process` afterwards and the
   user could sign in.
6. After sign-in `Launcher.exe` called address 0 right after loading nvapi64.dll (Layover reports an NVIDIA
   card for DLSS). Fix: nvapi64 disabled for Launcher.exe (same table).
7. `RDR2.exe` picks Vulkan on first run and dies after 10 s (exit 0xc0000005). Fix:
   `gameprofiles.force_dx12` rewrites `Documents/Rockstar Games/Red Dead Redemption 2/Settings/system.xml`
   to `kSettingAPI_DX12` before each launch. The file only exists after the first run, so a fresh prefix still
   fails once. Not re-run since it was made automatic (the hand edit is what was tested).

Still open: launcher log shows "Code: 145" (ERROR_CATEGORY_LAUNCHER) on a net thread at every launch; the game
starts anyway. `[dx12] Failed to CreateDXGIFactory2` in launcher.log is the launcher's own probe on DXMT, harmless
so far. Rockstar's windows open behind others and on the Desktop space, not over a full-screen terminal:
`tools/dev/raisewin.c` raises one by title (used by hand here; `raise_steam_dialog` uses it for Steam's
Install/Uninstall boxes, untested in real use). Graphics settings untuned (safe defaults). Spider-Man 2 has
not been re-run since the system32 and user32 changes: run `./layover check 2651280`.


## Code split into layoverlib/, `layover check`, charger warning (2026-12-22 evening; start-up verified with `layover check`, play not yet)

The user approved two clean-ups and reported "during a fight it got slower". All three were done while the
user was away from the Mac; afterwards `./layover check 2651280` was run three times (19:12-19:17). Third run
passed: Steam started, game process after 24 s, launcher window up, "Successfully found GPU Driver Info", DLSS
init Success, no message window, game and Steam closed again. That confirms the split's `play`/`steam` path and
the shim-side GPU registration (shim log: `gpu identity: ... registered (enum 0, class 0)`): **the two warning
windows are gone**. The first two runs exposed two faults in the check itself, both fixed: Steam's
"waiting for user response" is passed through for a second at every launch (now it must last four looks, after
30 s), and the game's "[Settings]" lines only come after PLAY (marker replaced by "[NxUpscaler] ... init").
Still not run since the split: actual play past the launcher, `watch`'s long loop, `setup`, `app`, `shot`.

* **`layover` is now a 22-line entry script; the code is the `layoverlib/` package** (core, wineenv, steamdata,
  compatcheck, gameprofiles, shaderfix, watchdog, commands, macapp, startcheck, cli). The split was mechanical
  (a script cut the file at its section headings and rewrote every cross-module name to `module.NAME`; 919
  rewrites, checked against Python's own symbol table). No function body changed apart from those names and
  three `__file__` uses (now `core.HERE` / `core.SCRIPT`). Modules import the ones they need at the top when
  those come earlier in the list, at the bottom when they come later (they import each other). The entry
  script copies every name into itself, so `tools/dev/bench.sh`, `mbench.sh` and `run_in_prefix.py` (which
  load `layover` as a module) work unchanged. Verified: 24 read-only commands (library, library --json, compat,
  profile, game, config, flight, doctor, controller, logs, error paths, help texts) give the same output before
  and after, apart from clock, free-disk and battery values; every global name and every `module.NAME` resolves.
  NOT verified by running: `play`, `watch`, `steam`, `setup`, `app`, `shot`, `shaderfix` builds. The one-file
  version from before the split is at `~/Library/Application Support/Layover/backups/layover-before-split-2026-12-22.py`.
* **`layover check <game>`** (layoverlib/startcheck.py): runs `play`, then every 4 s looks at the game's
  processes, the prefix's windows (tools/dev/winlist.c now also prints each window's exe) and the game's own log;
  ends at the first message window (class #32770, not Steam's) or `fail` pattern, or passes once the window is
  up and all `expect` patterns were seen and 15 more seconds stayed quiet; then closes the game (WM_CLOSE first,
  taskkill /F for what remains; Steam too if the check started it). Per-game patterns are in
  `startcheck.STARTUP` (only Spider-Man 2 so far: "Successfully found GPU Driver Info", "[NxUpscaler] ... init"; fail on "Failed to get GPU Driver Info" and a DLSS init FAIL). Tested: the parser on a saved window
  list, winlist.exe built and run in the idle prefix (empty list), `check nosuch` -> exit 3. Real launches: see above.
* **The slowdown in the fight (17:24, user's report).** Shim log d3d12-2026-12-22_16-52-10.log + watch.log:
  fights ran at 36-48 fps (2056x1285, DLSS Quality) from 16:59; the battery went 29 % -> 6 % between 16:53 and
  17:26 while pmset said "charging"; at 6-7 % the frame rate fell to 20-25 fps and ExecuteCommandLists time
  tripled (0.5 -> 1.5 ms); the game was closed at 17:26:59. No STALL line, no thermal warning in the log.
  Reading (a correlation, not proven): the power source during that session gave roughly 35 W less than the
  Mac drew, and macOS slowed the machine near empty. Afterwards the Mac was on the 140 W Apple adapter and
  charging at ~106 W, and pmset's log shows plug events 17:45-17:52. The user confirmed afterwards: it was
  not their normal charger during that session. Added: the watchdog logs `power: battery fell from X% to Y% on the charger`
  and posts one notification when the level has dropped 5 points while plugged in (watchdog.adapter_watts()).
  Separately: 36-48 fps in fights at 2056x1285 DLSS Quality is the normal cost of that resolution (see the
  frame-rate table below); DLSS Performance or 1728x1117 brings fights back up.


## DLSS on MetalFX for Spider-Man 2 (2026-12-22): works, the user has not judged the picture yet

The user asked for better graphics. Done: the game runs DLSS through D3DMetal 3.0's NGX layer (MetalFX temporal
upscaler) instead of FSR, and Texture Quality / Filtering are at Very High / 16x (registry `TextureQuality` 3,
`TextureFiltering` 4; `UpscaleMethod` 2 = DLSS, 3 = FSR, 4 = XeSS). Game log with it on: "Upscale method: DLSS",
"Anti aliasing: DLAA", `DLSS init, code = 0x00000001`.

What it took (all in `layover`, per-game `d3dmetal_identity nvidia`, set for 2651280 in config.json):
* The game only starts NGX when the DXGI vendor is 0x10DE: `D3DM_VENDOR_ID=0x10de`, `D3DM_DEVICE_ID=0x2684`,
  `D3DM_ENABLE_METALFX=1` (the last one makes D3DMetal set up nvngx/nvapi64).
* DLSS init then failed with `NVSDK_NGX_Result_FAIL_FeatureNotSupported`. Cause (WINEDEBUG=+file,+wintrust): NVIDIA's
  SDK in the game verifies nvngx.dll's signature; this Wine's kernelbase redirects that open to
  `$CX_D3DMETALPATH/wine/x86_64-windows/nvngx.dll` (`redirect_nvngx_to_d3dmetal`), which is CrossOver's layout. Ours
  has `wine/` beside `external/`, so the redirect missed and the 1 KB system32 stub was checked. Fix:
  `ensure_nvngx_link()` makes `renderers/d3dmetal/external/wine -> ../wine`.
* With the NVIDIA vendor the "GPU Driver Info" step found no matching adapter ("No installed graphics card" plus an
  old-driver warning, minimum 566.36). The entry (Enum\PCI\VEN_10DE&DEV_2684... and
  Control\Class\{4D36E968-...}\0007, DriverVersion 32.0.15.7283) is written by the d3d12 shim in DllMain
  (`register_gpu_identity`, env `LAYOVER_GPU_REG=10DE:2684:<version>` from write_shim_env; log line "gpu identity:").
  The shim loads about 0.7 s before the game's lookup. First version (morning) imported a .reg from `layover play`
  a few seconds after Steam started: it worked in four test launches and then failed for the user at 16:52, because
  Wine deletes foreign display entries under Enum\PCI and the Class key when it rebuilds its device list during
  prefix boot, which can happen after the import. The game does not look at other enumerators (an Enum\LAYOVER
  entry was ignored).
* The identity is part of the launch fingerprint (`LAYOVER_D3DMETAL_IDENTITY`), so Steam restarts when it changes.

Measured only once, on battery, cap lifted, 2056x1285 DLSS Performance (1028x643 internal), in the city at the
autosave: 74 fps mean (64-85), GPU 86%, one 828 ms fence wait at the start. NOT compared with FSR: both FSR runs
of bench.sh stayed in the main menu (the posted Enter did not reach the game; the menu scene gave 47-50 fps, which
says nothing). On macOS 27 bench.sh's Continue press is unreliable; look at the SHOT picture before trusting a
RESULT line. In the DLSS frame grab the player's suit was light gray with cyan lines; not checked whether that is
the user's suit or missing textures: ask the user.
Not tried: ray tracing (D3DM_SUPPORT_DXR; the game already logs "Ray Tracing Tier 1.1 support detected"), D3DMetal
4.0b2 (present but unused in renderers/d3dmetal4), a post-processing pass in the shim.
Saves before the tests: `~/Library/Application Support/Layover/backups/sm2-saves-2026-12-22-before-dlss-test`.

## Pre-flight pass (2026-12-04): Flight mode switch fixed, Fallout 4 measured in play

* **Flight mode switch snapped back (two causes, both fixed in `layover`).** (1) Layover.app starts the script
  with PATH=/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin, so `system_profiler` (in /usr/sbin) was not found
  and `flight --set-offline` died in the controller check before the offline step. The script now appends
  /usr/sbin and /sbin to PATH itself (Backend.swift has them too, effective at the next app build; the app was
  NOT rebuilt). (2) A steam.exe had outlived its wineserver (300% CPU, parent 1), so `wineserver -k` could not
  reach it and flight waited its 30 s while the app's refresh flipped the switch back. `wineserver_kill()` now
  calls `kill_orphans()`: once no wineserver is left, SIGKILL every process whose command is a Windows path or
  lives in the prefix. Why Steam was orphaned is not known (the user had turned Wi-Fi off with Steam online).
* **Fallout 4 in play (first measurement outside the menu), Steam in offline mode.** Metal HUD log, charger:
  60.0 fps locked, every frame 16.7 ms, GPU 7-10 ms per frame in the Concord museum, on its roof and at the
  Diamond City gate (`coc DiamondCityExt`), game CPU 180-280%. Battery launch: 40.0 fps, 25.0 ms frames.
  Whole-Mac power at the gate (ioreg AppleSmartBattery PowerTelemetryData.SystemLoad, works on the charger;
  idle desktop was 20 W with Monk.app at 86-103% CPU): cap 60 = 62 W, cap 40 = 38 W, cap 30 = 35 W. Medium
  shadows (1024 / 8000) + SSR off + SAO off at cap 40 = 37 W, GPU ms unchanged: no battery profile, settings
  stay. Not measured: a fight, and the view over downtown (the test could not turn the camera).
* **Driving Fallout 4 without a controller or screen capture:** with `bGamepadEnable=1` the menus ignore the
  keyboard; set it to 0 for a test (and back). sendkey.exe `--focus Fallout4`: ENTER, ENTER = Continue +
  confirm, `0xC0` = console (not at the main menu), `0x2C` = PrintScreen -> ScreenShotN.png in the game folder
  (the only way to see a DXMT game; `layover shot` is D3D12 only), F9 = quickload. Mouse look is not possible.
  Saves and INIs of before the test: backups/fo4-2026-12-04_1925 (nothing was changed in the end; the HUD env
  that had been left on games.377160 since 2026-11-13 was removed, so the Metal HUD no longer shows).
* `layover flight` now prints hours per charge per game (PROFILES[..]["battery_watts"] / `battery_wh()`) and
  warns about apps at 30%+ CPU (`busy_apps()`).
* Spider-Man 2, the user's offline rehearsal 19:01-19:16: 41-50 fps on the charger, 40 on battery, shim log
  clean (pool fix on, shader swap failed 0, no FREEZE).

## Spider-Man 2 hard freeze + lag (2026-11-13 20:18; freeze cause NOT found, lag = resolution, see the table)

User: "it just froze" (sound kept playing), and "a little laggy" before that.
* Freeze: shim log d3d12-2026-11-13_19-39-58.log, FREEZE reports 1-3; presents and ExecuteCommandLists stop for
  good at ~20:18:28, GPU idle, 95 threads waiting, ONE thread (tid 2580) spinning at 110% CPU inside the game's
  own SSE float code (exe+0x518f99f / +0x518fa7d / +0x5190e35: a hull/support-point style loop whose exit test is
  `ucomiss; jbe` back to exe+0x518d480, which never exits on a NaN). So a game-side maths loop, not D3D, not the
  shim, not memory (13 GB free), not GPU sharing. First FREEZE line in any log. Whether Rosetta/our patches feed
  it the bad value is unknown. If it repeats: compare the tid 2580 RIPs and the place in the game.
* Lag: on the charger at cap 60 the game ran 23-33 fps all evening. The user's settings were 2992x1934, FSR
  Quality, Ultra shadows, VSync on. Saves backed up first: backups/sm2-saves-2026-11-13_2022.

### What the frame rate depends on (measured 2026-11-13 evening; tools/dev/bench.sh, mbench.sh)

Method: `layover game 2651280 env "MTL_HUD_ENABLED=1 MTL_HUD_LOG_ENABLED=1"` works for D3DMetal too; the HUD log
(logs/steam-*.log, tools/dev/hud.py) gives GPU ms per frame. `bench.sh TAG "Name=dword ..."` sets Graphics
registry values, launches, Continues the autosave, measures and restores the saves; `mbench.sh` does the same at
the main menu (a steady 3D scene, no save touched, 2 min per run). The autosave of that evening is a rainy fight
("Wake Up: Defeat the Hunters"); unattended, the player dies and reloads every ~25 s (a 1.5 s gap each time,
same model-load burst as the user's own 1 s hitches: those are deaths/checkpoint loads, not a fault).

GPU ms per frame in that fight (median; the game is GPU-bound, GPU 85-97% busy, game CPU ~480%):
| output | upscale | internal | GPU ms | fps |
| 2992x1934 | FSR Performance | 1496x967 | 29.2 | 34 |
| 2624x1640 | FSR Performance | 1312x820 | 24.2 | 41 |
| 1728x1117 | FSR Quality | 1152x744 | 21.2 | 47 |
| 1728x1117 | FSR Balanced | 1016x657 | 19.9 | 50 |
| 1728x1117 | FSR Performance | 864x558 | 18.7 | 53 |
Fits GPU ms = 14.3 + 6.7 x internal megapixels + 0.63 x output megapixels: **about 14 ms per frame is fixed**,
so 60 fps is out of reach in heavy scenes at any resolution, and Ultra -> Medium shadows + Quality -> Performance
alone bought only 26 -> 32 fps. Main menu: 24.5 ms at 2992 Performance, 16.6 ms at 1728 Performance, 49.8 ms
with no upscaling at 2992 (UpscaleMethod 0 and 2 both log "None"), 26.9 ms WITHOUT the shim (so the shim, pool
fix and shader swap cost nothing measurable). UpscaleMethod 3 = FSR, 4 = XeSS (renders nothing under D3DMetal).
Where the fixed part goes (shims/d3d12shim/prof.c, `LAYOVER_PROF=1`, switches work off through live.env; menu at
21.2 ms): no Dispatch 20.2, no DrawInstanced 19.9, no DrawIndexedInstanced 14.8, none of the three 5.6. So it is
not the 320-620 compute dispatches per frame and not one pass; it is spread over the frame. Not pursued further.

**Settings now in the registry (the user's own values, not a profile): 1728x1117, FSR Quality, Medium shadows,
VSync off.** Fight: 47 fps (was 23-33). Before: FullscreenWidth/Height 2992x1934, UpscaleQuality 3,
ShadowQuality 5, VSync 1.

### macOS background work during play (fixed in `layover watch`)

Unattended runs showed mediaanalysisd + Spotlight + textunderstandingd at ~300% CPU (mediaanalysisd holds a GPU
client): macOS counted the Mac as idle (HIDIdleTime 985 s; keys sent inside Wine do not count, and a controller
probably does not either) on the day of the OS update. `caffeinate -u` (declare user activity) brought them to 0%
within 20 s. `cmd_watch` now calls `user_active()` every 5 s while the game presents frames; verified: 0% for a
whole run. The health line shows "macOS background work N% CPU" when it is 50% or more. Whether this was part of
the user's lag is NOT known (mediaanalysisd's CPU time that day fits the unattended runs alone).
Pausing the daemons with SIGSTOP was refused by the permission system; do not retry.

### Frame limiter changes (shim, built and installed)

* A late frame starts a new grid (no debt). The old limiter shortened the waits after a late frame.
* The cap stands aside while the game runs under 93% of it (half-second windows; back on over 102%). Stats line:
  "presents=N (paced A, under the cap B)".
* `LAYOVER_AUTO_PACE=1` (default OFF): steps the cap 60 -> 40 -> 30 while the game cannot hold it and back up
  (GPU-finish time through a fence of our own on the swapchain queue). Works mechanically (settled on 40 at the
  menu and in the fight, no flapping), but showed no benefit with VSync off, so it stays an experiment.
* OPEN: frame-to-frame evenness. Three uncapped runs at 20:58-21:10 changed by ~1 ms from frame to frame (HUD
  intervals); every run after 21:10 changed by 7-8 ms (pairs like 39 + 6 ms) at the same average fps, with the
  old shim or the new one, cap 60 or no cap, indexing busy or at 0%. So it is not the limiter and not the
  indexing; what changed at 21:10 is not known (machine state?). First thing to re-measure on a fresh boot:
  `CAP=0 tools/dev/bench.sh X ""` then the frame-to-frame change of the HUD intervals.

## macOS 27.2.1 (2026-11-13 afternoon): first run after the OS update

The Mac went from macOS 15.7.9 to 27.2.1 (Darwin 27.2, build 26B131). Rosetta, Wine 10.0 Sikarugir, Steam login,
D3DMetal 3.0 and every shim fix (pool fix, shader swap, fence hook, frame limiter) work unchanged; Spider-Man 2
held the 40 fps battery cap from the first frames.

**One regression: the fullscreen picture was off centre.** The game's borderless window (class `GameNxApp`,
style 0x96080000) came up at rect -72,0-3384,2234 on the 3456x2234 Wine desktop (Mac window x = -36 pt), leaving
a strip on the right. Not seen on macOS 15. A plain WS_POPUP of the same size is placed correctly (tested), and
`SetWindowPos(0,0)` on the game's window sticks, so it comes from the game's own window start-up sequence under
the new macOS; which step does it is NOT known. Fix: `guard_thread` in `shims/d3d12shim/d3d12.c` checks once a
second and moves a caption-less, exactly monitor-sized window of the game back to the monitor origin (log line
`window guard:`; `LAYOVER_WINDOW_GUARD=0` turns it off). Built 15:31; it loads at the next launch, so the guard
itself is UNTESTED as of this note (the running session was corrected by hand with a throwaway exe). D3D11/DXMT
games (Fallout 4) do not load this shim: if they show the same shift, the guard has to move somewhere generic.
Mac-side window bounds can be read without Screen Recording permission through `CGWindowListCopyWindowInfo`
(owner name "wine", bounds only).

Second launch the same afternoon (15:41, through `layover play` + sendkey): the window came up at 0,0 by itself,
so the guard had nothing to do (no `window guard:` line) and stays unexercised. The shift is intermittent; the
first launch was started from the library app by the user.

**Frame-rate drops with other apps in front are GPU sharing, not macOS 27.** Sampled every 5 s with the front
app (`lsappinfo front`) and `ioreg -c IOAccelerator` "Device Utilization %": game in front = 40 fps in 42 of 42
samples; Monk or Hubble in front = 34-40 fps; the user's cadgang app in front and rendering = GPU 100% and the
game at 1-3 fps (shim prints STALL / RECOVERED around it, fence waits of 200-2000 ms). It recovers within
seconds. So a STALL line on this Mac needs the front app checked before anything else.
Also checked on 27.2.1: every read-only `layover` command, `layover shot`, `layover app --snapshot`, a rebuild of
the Swift app with the 15.5 SDK, no Wine crash reports. NOT yet run on 27: the controller.

Fallout 4 on 27.2.1 (15:49, launched by the user from the library app): Steam restarted for the DXMT fingerprint,
DXMT created its device (feature level 11_0), the game window is 1728x1117 at 0,0 on both the Windows and the Mac
side (centred, fills the screen), no crash report; about 23 W at the menu. Visual verdict from the user pending.
**Watchdog bug fixed:** `layover watch` latched onto Fallout4Launcher.exe and logged "exited" when the launcher
handed over to Fallout4.exe, so caffeinate and the live battery cap stopped 20 s into every Fallout 4 session.
`cmd_watch` now looks for a successor game process for 8 s before calling it an exit (`successor()`); the handover
path was exercised at 16:04 and 16:06 ("pid N ended (launcher); Fallout 4 continues as pid M").

**Fallout 4 ran at HALF its frame cap (found and fixed 2026-11-13 16:00).** User: "some things seem slow".
Measured with the Metal HUD log (see below): cap 40 (battery) -> every frame 50.0 ms = 20 fps; cap 60 -> 33.3 ms =
30 fps, with only ~5 ms of GPU work per frame at the menu. Cause: the game's vsync (`iPresentInterval=1`) stacked
on DXMT's `d3d11.preferredMaxFrameRate`. With `iPresentInterval=0` and cap 60: 16.7 ms frames, 59.8 fps. So the
game had been at 30 fps since October and at 20 fps on battery since the battery saver (2026-11-12).
`bAlwaysActive=1` made no difference (tried, reverted). Changes: PROFILES["377160"] sets `iPresentInterval=0`
and `"max_fps": 60`, which `effective_fps_cap()` enforces as a ceiling (vsync off = DXMT's limiter is the only
brake; physics break above 60). All of this was measured at the main menu with the game window BEHIND other apps;
in-game, in front, is still to be measured (the user's play session with the HUD log on).

**Measuring fps in DXMT games:** `layover game <id> env "MTL_HUD_ENABLED=1 MTL_HUD_LOG_ENABLED=1"`; the HUD then
prints one line per second on the game's stderr = logs/steam-<stamp>.log:
`metal-HUD: <first frame>,<?>,<memory MB>,<present interval ms>,<GPU ms>,...` (a pair per frame; in the unified
log the pairs are <private>). `tools/dev/hud.py [seconds]` summarises fps, frame-time percentiles and GPU ms.
Lines only appear while the game window is actually on screen (none while other apps cover it), and with
MTL_HUD_LOG_ENABLED alone none appeared (window was covered then too, so that case is undecided). Remove the
env again after measuring (`layover game 377160 env "MTL_HUD_ENABLED= MTL_HUD_LOG_ENABLED="`).

**Launcher click automated.** `tools/dev/clickwin.c` (built into TOOLS by the new `tool_exe()`) posts
WM_LBUTTONDOWN/UP to the launcher dialog itself (#32770 "Fallout 4", PLAY at client 697,50; the image buttons
are Statics without SS_NOTIFY, so the dialog handles the click). `cmd_watch` does it when the profile's
`launcher` has `click` (config `launcher_click`, default on); worked on three launches. A controller alone is
now enough to get into Fallout 4.
An agent cannot bring the game to the front on macOS 27: NSRunningApplication.activate returns true but does
nothing, System Events is not authorised. Keys sent with sendkey.exe still reach the game in the background.
A test run that loaded the save was closed with `taskkill /F` so the game wrote no exit save over the user's.

Read this first if you are a new agent (or future me) picking up Layover.

## Spider-Man 2 flat ground / missing mid-distance blocks: FIXED 2026-11-13 (impostor shaders)

Symptom (reproduced from a rooftop in Queens, open world): mid-distance city blocks are a flat pale plane
with only trees, props and the elevated rail on it; streets, grass and low buildings are missing; they fill
in up close. Same bug as "gray city blocks" (2026-10-17).

Cause: `VS_Impostor` / `VS_ImpostorCaster` (hashes f95452bda7cdc958, d5810f3b07502368, plus 8d33f0c207a64bea)
draw those blocks. Each vertex is ONE R10G10B10A2 texel read from `MainVBNrmTanView` (t95,space1), the
4-byte typed view of the 2046 MB pool that D3DMetal cuts at 2^28 elements = 1 GB. Impostor vertices stored
above 1 GB read as zero, the whole block collapses to a point. Steering impostor allocations low
(sm2_skin.c) never covered all of them. These shaders have no raw view (t97) to redirect to, which is why
the 2026-11-12 shader swap skipped exactly them.

Fix: the view itself becomes raw and the shaders read it in place.
* shim `pool_fix_srv`: `LAYOVER_RAW_FORMATS=24` creates wide (> 2^28 elements) SRVs of that format as raw.
* `layover`: `SHADERFIX[appid]` has `inplace` (fallback spec when the redirect has no raw view),
  `raw_formats`, `exe`. `shaderfix_seed()` scans the game's executable for DXBC containers that use a watched
  register and builds them before the first launch (13 in the exe, 3 in place; stamp swap/seed.json with
  the exe's size + mtime). `LAYOVER_RAW_FORMATS` is only set when that build was clean
  (`shaderfix_raw_ready`), because an unrewritten t95 reader would get garbage from a raw view. Every other
  t95 reader is redirected to t97 and never touches t95. After a game update the seed rebuilds by itself at
  the next `layover play`; `layover shaderfix` forces it.
* Verified by A/B in the same view (shots in the session scratchpad): before = flat plane, after = streets,
  lawns, houses. 129 replacement shaders, 0 failed, "not fixed yet 0".

Ruled out on the way (do not retry): relocation off (`LAYOVER_SKIN_MB=0`) still shows it; the 2026-11-12
paint/normal redirect alone does not change it; uint -> BC `CopyTextureRegion` (7,000+ per session, BC6H
reflection probes 64x64 uint -> 256x256) works under D3DMetal as it is (a buffer round trip gave the same
picture; removed); the city ground is not the terrain clip map / virtual texture system.
Still not looked at: UAV fmt 57 R16_UINT over the pool (`g_WetnessU16Uav`, `g_MeshSplatU16Uav`: writes above
512 MB are lost; rain wetness / splats on geometry stored high may be missing).
`LAYOVER_VIEW_SURVEY=1` (diag.c) logs one line per distinct texture view format.

How to get a test view without a free-roam save: load a mission save, pause, Abandon Mission (confirm) ->
open world. Keys need `KEY:60` holds and ~600 ms between presses; menu screenshots lag one frame. Always
back up the save folder first and restore after (done: backups/sm2-saves-2026-11-13_1135).

## Battery saver, shader swap, in-game screenshots (2026-11-12; the ground fix is in the section above)

User report: Spider-Man 2 "drains the battery super fast" and "still rendering problems with ground landscapes".

**Battery (done, measured).** The user raised the game to 2624x1640 FSR Quality + Ultra shadows on Nov 7;
that pegs the GPU (30-45 fps, ~95 W, 100% -> 8% in 58 min on Nov 9). New:
* `battery_saver` (default on) + `battery_fps_cap` (default 40), global or per game. `effective_fps_cap()`.
  The shim reads `LAYOVER_LIVE` (ROOT/live.env, "fps=N") every second; `layover watch` rewrites it when the
  power source changes (it loads the config once at start, so a config change needs a relaunch).
* `PROFILES[appid]["battery"]["registry"]`: values written at launch on battery; the user's own values are
  kept in `games.<appid>.power_saved` and restored at the next launch on the charger (`apply_power_profile`,
  both directions verified). Spider-Man 2: `UpscaleQuality` 1 = Performance (1312x820 internal),
  3 = Quality (1749x1093), 5 clamps to Quality; `ShadowQuality` 2 = Medium, 3 = High, 5 = Ultra. The game log
  prints "Upscale quality:", "Shadow Quality:", "ConvertScreenToRenderRes" at start.
* Power without sudo: `ioreg -rw0 -c AppleSmartBattery`, Voltage x InstantAmperage (updates every 30-60 s).
  Fish market, user's settings: uncapped 44 fps 60 W, cap 40 56-58 W, cap 30 44 W. Sandman interior with the
  battery profile: 40 fps 62 W (was 21-27 fps without the profile), 30 fps 47 W.

**Shader swap (built, works mechanically, visual effect NOT shown).** `shims/d3d12shim/shader_swap.c` +
`tools/typed2raw.py` + `layover shaderfix`. The 2046 MB pool has two more wide typed SRVs besides the R32
ones: fmt 28 RGBA8 (`MainPaintVBView`, t77 space1, vertex paint) and fmt 24 RGB10A2 (`MainVBNrmTanView`,
t95 space1); both stop at 2^28 elements = 1 GB under D3DMetal. The fix rewrites every shader that loads from
them to `rawBufferLoad` on the raw view the same shaders already declare (t97 space1) and decodes unorm in
the shader; the shim swaps by FNV-1 hash at pipeline creation, saves unknown users to a pending folder, and
`layover play` / `watch` build them (dxc -dumpbin -> rewrite -> dxa -> dxv). 118 shaders fixed, 2 impostor
VSes skipped (no t97), 2159 pipelines swapped, 0 failed. BUT: A/B in the Sandman interior (save "Manual 4")
and the fish market shows no visible difference between fix on and fix off, and there is no save in the open
city on this Mac to reproduce the user's symptom. So it is not known whether this is the ground bug. The
format-to-register mapping (paint = RGBA8, nrmtan = RGB10A2) is inferred, not proven. Disable for one game
with `layover game 2651280 env "LAYOVER_SHADER_SWAP=x"`.
Not looked at yet: UAV fmt 57 R16_UINT over the pool (1,072,693,248 elements: writes above 512 MB are
lost; user unknown); `g_MainVBRawView` t34 typed shaders (2ce6ae4f, 66f5573a, 6ec1223f); DS/HS shaders.
Next step: get a screenshot of the defect from the user (`layover shot` while it is on screen) or a save
in the open city, then A/B there.

**Diagnostics.** `shims/d3d12shim/diag.c`: `LAYOVER_DUMP_SHADERS=<win dir>` dumps every shader as
`<stage>-<hash>.dxbc`; `LAYOVER_SHOT_DIR` + a `request` file = back-buffer copy to BMP (no Screen Recording
permission needed); `layover shot [out]` wraps it. Driving the game: tools/dev sendkey.exe; in the save
list never press R (delete). Loading a save overwrites the autosave: back up the save folder first
(done this session; backup in ROOT/backups/sm2-saves-2026-11-12_1951, autosave restored).

## Library app + "any game" backend (2026-11-01)

The pinball menu (app/menu.swift) is gone (git history 61ecc8f); Layover.app is now a long-lived AppKit library
window, `app/LayoverApp/*.swift` (Model, Theme, Backend, Covers, GameTile, DetailPane, LibraryView, AppDelegate,
Snapshot, main), built by `app_binary()` in `layover` (CLT swiftc, `-swift-version 5 -target arm64-apple-macosx14.0`,
SDK fallback MacOSX15* because the CLT default SDK 26.2 is newer than swiftc 6.1.2). The bundle's zsh shim exports
LAYOVER_SCRIPT/LAYOVER_PYTHON and execs LayoverApp; without it, `layover app-launch` (AppleScript list) is the
fallback. The app polls `layover library --json --include-free` (2 s while something downloads or an action is
pending, 10 s idle, on activate) and runs actions as subprocesses (`play/install/remove/game/profile/compat ... --json`,
`steam`, `kill`, `flight --set-offline|--online`); everything it runs is appended to logs/app.log.
Headless check: `./layover app --snapshot out.png`, or `LayoverApp --mock app/LayoverApp/fixtures/downloading.json
--snapshot out.png --select 440 --pending 480:install` (fixtures = saved library documents, hand-edited for states).

Backend facts (all local, no API key): `appcache/packageinfo.vdf` (magic 0x06565528; package 0 = Steam's
complimentary set of 196 appids, other packages = purchases: 103387 -> Fallout 4, 1219797 -> Spider-Man 2 + DLC
3172650) is the ownership source; `appcache/appinfo.vdf` is v29 (magic 0x07564429, string table at the int64 at
byte 8, record header 60 bytes = 40 + the 20-byte hash added in v28, then binary KeyValues with u32 string-table
keys; `launch` entries carry a BetaKey list on EVERY entry and "default" marks the public ones);
`librarycache/assetcache.vdf` maps appid -> {0f capsule, 1f hero, 2f logo, 3f header, 4f icon, 5f hero_blur},
newer Steam stores them in sha-named subfolders. Parsed once per file mtime into cache/appinfo.json and
cache/packageinfo.json. This account owns 2 paid games + the free tier (TF2, Dota 2, Spacewar, SFM, FiveM, RedM).
Covers missing locally come from cdn.cloudflare.steamstatic.com/steam/apps/<id>/library_600x900.jpg (then
shared.cloudflare.steamstatic.com/store_item_assets/...), into covers/<appid>/<kind>.jpg, by Python
(`layover covers --fetch`) or by the app (URLSession); 404s are remembered in covers/<appid>/missing.json for 7 days.

`layover compat`: `scan_game_binaries()` (the old game_uses_dx12 generalised: d3d9/10/11/12, vulkan, opengl,
mscoree, anti-cheat folders/files, *launcher*.exe), cached per buildid in cache/compat/<appid>.json together with
the store API (appdetails: platforms, DirectX in pc_requirements, drm_notice) and ProtonDB's summary endpoint
(unofficial), both at most weekly; verdict rules in `compat_verdict()`. `library --json` only reads that cache.
`PROFILES` (keyed by AppID or "exe:<glob>"): settings/env/ini/launch_options/launcher/notes/checks;
`apply_profile_if_pending()` runs from cmd_play; user-set values win unless `profile --reset`; INI edits via
`ini_set()` (order/CRLF preserving, .bak-layover once) under the prefix's Documents (a real folder now, not the
old symlink); launch options need Steam fully stopped (`set_launch_options`, exit code 6). Exit codes: 3 not
found/not installed, 4 Steam needs the user, 5 not set up, 6 Steam must be closed; JSON mode moves ok/warn/info
to stderr. Not done yet: DX9/10 games (no DXVK renderer), external-drive libraries, Fallout 4's launcher click,
and the Spider-Man 2 gray mid-distance blocks (below).


## Spider-Man 2: the cinematic stalls are the symbiote's lost GPU writes (2026-10-31, FIXED: pool fix ON)

RESULT 2026-10-31 17:10: the user built the DXC tools (tools/dev/build-dxc.sh, ~4 min on the M4 Pro once the
build folder had no space in its path) and `layover sm2-shaders` produced the four shaders, byte-identical to
SpiderMan2Fix's verified ones. Verification run (drive3.sh poolfix1, log d3d12-2026-10-31_17-10-23.log): `pool fix:
ON`, 4 shaders replaced ok, wide SRV + UAV made raw, and a flat 60 fps for the whole 170 s after Continue, through
both windows where the three baseline runs of the same save collapsed to 4-6 fps. The user watched; ask about the
look of the tendrils. The watchdog now ignores a 0 fps window when the game is exiting (shutdown false positive).
Before the fix, the details:

**Hard freeze 2026-10-31 17:54:29 (OPEN, first ever; different from the stall).** 35 min into the user's first real
session with the pool fix on (log d3d12-2026-10-31_17-19-08.log; symbiote scenes fine at 60 fps all session): "glitched
while play was about to start", then frozen. Shim: presents AND ExecuteCommandLists AND fence polls all stopped at
once (counters identical in every 5 s window afterwards), i.e. the game made no D3D12 calls at all; one thread at
~100 % CPU (ps 107 %); the game's own per-minute Render line stopped (17:54:22 was the last); macOS log has no GPU
fault/restart/AGX line at all (checked with /usr/bin/log; NOTE: `log` in zsh is a builtin that prints nothing);
MTLCompilerService idle; memory fine (14.7 GB free). Right before it (17:54:25) a burst of ~30 model arrivals (new
area/cutscene loading). LAYOVER_SKIN_LOG=2 (survey, one log line per arrival) was still on in that session; removed.
`sample` (stall capture 17-54-41) is symbol-less under Rosetta, so the shim now has a FREEZE reporter: after two 5 s
windows with no presents and no submissions it logs every thread's RIP and stack return addresses as module+offset
(exe+0x..., ntdll, d3d12_d3dmetal...) three times, 5 s apart. Next freeze: read those lines; a thread stuck at one
exe+offset is the hang, a small cycling set is the spinner. Fix candidates depend on where it is (game job system,
Wine msync, D3DMetal). The stall-era multi-second "fence wait max" values at 60 fps are a background thread and
appear equally with the fix off (Oct 26: 89 of 606 windows) and on (81 of 421): not related.

Symptom (three times: 2026-10-24 22:00, 10-26 14:58/15:00/15:01, 10-31 16:25): during a cinematic where Harry
uses the symbiote, Spider-Man "glitches out" and the game drops from 60 to 2 fps and lower (shim `frame:` lines:
GPU fence waits grow 0.5 s -> 0.8 s -> 1.8 s per frame; draws per frame only ~2x normal; no new PSOs, heaps or
failures; working set 8.2 GB with 16+ GB free; RT off). The Oct 26 stalls recovered by themselves after 15-40 s
(shot changes); Oct 24 and 31 the user quit.

Root cause (documented and fixed publicly by macprotips/SpiderMan2Fix, public domain; its vendor report is the
clearest write-up): D3DMetal on M1-M4 backs typed buffer views with Metal texture buffers, capped at 2^28
elements. The game views its 2046 MB ManagedBuffer pool through typed R32_UINT SRVs/UAVs of 536,346,624
elements. Typed READS above element 2^28 (1 GB) return 0 (the T-pose; sm2_skin.c works around it by moving the
DATA low) and typed WRITES there are silently LOST. Two compute shaders, CS_AnimSplineMeshGenIndices and its
Finalize, write the symbiote spline meshes' triangle indices into the pool every frame through such a UAV; above
1 GB nothing lands, and the tendrils are drawn from whatever bytes are there: spikes/sheets/giant triangles that
cost the GPU seconds per frame. That is both the glitch and the stall, and why it recovers when the shot ends.

Fix (implemented, NOT yet active because its shaders are not built):
- `shims/d3d12shim/pool_fix.c` (on by default for Spider-Man2.exe, `LAYOVER_POOL_FIX=0` off): typed 32-bit
  buffer views wider than 2^28 elements are created as RAW views, and the four shaders that use them are
  swapped at pipeline creation (CreateComputePipelineState and the stream API) by 64-bit FNV-1 hash for
  rewritten copies whose typed loads/stores are raw loads/stores at index*4:
  3d50acdb571dce22 CS_ModelSkinning (SRV t1), 14902794dd7134e4 vertex morph (SRV t0),
  9538ca33c087a84c CS_AnimSplineMeshGenIndices (UAV u1), 125a4957ab64d24d ...Finalize (UAV u1).
  Both halves go together (a raw view under a typed shader reads garbage), so the fix is active ONLY when the
  exe is the known build and all four files `sm2-pool-<hash>.dxil` load from LAYOVER_POOL_SHADERS
  (`~/Library/Application Support/Layover/tools/sm2-shaders`, set by write_shim_env). Otherwise the 5 s stats
  carry `pool-fix: off (shaders not built) | wide typed views seen srv N uav N`. All four hashes were verified
  present in this exe (v2.810.0.0, hashcheck over all 2061 DXBC containers).
- `layover sm2-shaders` builds the copies from the game's own exe: extract container by hash ->
  `dxc -dumpbin` -> `tools/sm2shaderfix rewrite` (their C rewriter, vendored verbatim, Unlicense) ->
  `dxa` -> `dxv` (validate + sign) -> hash check against their verified results -> install. `--status` shows.
- The DXC tools (dxc, dxa, dxv) must be built from source once: `tools/dev/build-dxc.sh` (pinned to the DXC
  commit they verified with, so the hashes match; 30-60 min; installs cmake + ninja via brew; output
  `~/Library/Application Support/Layover/tools/dxc`). The agent sandbox refused to clone/build external code
  and to compile+run the vendored rewriter, so THE USER has to run: `tools/dev/build-dxc.sh` then
  `layover sm2-shaders`, then play. `layover flight` warns while the shaders are missing.
- Expectations once ON: shim log `pool fix: ON`, `pool fix: <name> replaced by its raw-access copy: ok` x4
  during loading, `raw views srv N uav N` counting up, no stall in Harry's scenes, symbiote tendrils drawn
  properly. sm2_skin steering stays on (harmless, proven); it could be retired later by setting
  LAYOVER_SKIN_MB=0 and checking the city for T-poses and gray buildings.
- Fallback (steer the spline-mesh data low like skinned models) was tried 2026-10-31 evening in three unattended
  runs (tools/dev/drive3.sh: `layover play`, Play, Continue; the slot-1 save replays the Harry cinematic and the
  stall reproduces every time ~95 s after Continue, 60 -> 4-6 fps for 20-40 s, twice per run). `LAYOVER_ALLOC_SURVEY=1`
  (sm2_skin.c; model names "[hash]" skipped, embedded hashes collapsed) saw only ~15 distinct AllocateBuffer names
  besides models and "Lean LoD From *": WaterManager::Initialize, BasicPrim, Default Model *, Weather Particle
  Indices (fmt 57), AnimVertSmoothInfo2::m_Stitch*, ModelStitchInst::AllocAssetData, Asset, VFX Key-frames data,
  "(null)" (impostors), and the hero_spiderman_miles_venomxray / _up models (skinned, already moved low). Nothing
  spline-mesh-like: the symbiote index buffer is NOT an AllocateBuffer allocation (frame/transient allocator or a
  region inside a model blob), so steering is not available without more reverse engineering. The shader
  rewrite (pool fix) is the path. The stall capture (logs/stall-2026-10-31_16-51-43.txt) showed MTLCompilerService
  at 0 % and every thread waiting: GPU-bound, not a compile storm.
- The user ran tools/dev/build-dxc.sh once at 17:00: cmake configured, ninja stopped after ~7 s (a few TableGen
  objects; cause unknown, no log then). The script now tees to logs/build-dxc.log; read it if it fails again.

Also fixed today: the watchdog (`layover watch`) never attached to the game (both 10-26 and 10-31 said "the
game did not start") because it matched `steamapps/common` while Wine shows the Windows command line with
backslashes; `is_game_process()` now handles both, so stall captures (logs/stall-*.txt with `sample`) work.
The health line and the stall capture now include MTLCompilerService CPU (a stall with it high is a shader
compile storm, not the GPU). The shim's STALL line reports commit instead of the garbage "private" value.
The game's gray mid-distance blocks (below) may well be the same typed-view bug in another shader; check them
again once the pool fix is on.

## Spider-Man 2 stall during a cinematic (2026-10-24 22:00:58, cause NOT found; diagnostics added)

What happened: a clean 91-minute session (logs d3d12-2026-10-24_20-30-07.log, the game's own
Documents/Marvel's Spider-Man 2/Marvel's Spider-Man 2.log): 60 fps paced for 55 min, 48-58 fps in the city,
sm2_skin `failed 0`, no minidump. At 22:00:58 presents went from 300 per 5 s to 9 per 5 s (about 2 fps) within
one second and stayed there until the user killed the game at 22:02 (no "Quit requested" line = killed).
The user saw "slow and glitchy, lost the view". Checked and ruled out: shim log (no new heaps/PSOs/failures at
that moment; draws per frame normal, so the game was rendering full frames very slowly), the game's log
(working set 7.0 GB, Video Usage 2.6 GB, fps 59.1 at 22:00:42 then 16.8 average at 22:01:42), Steam's logs
(controller stayed on the game config until 22:01:51 = the user alt-tabbing afterwards; the overlay's audio
client re-init at 22:02:03 is the same thing), the unified log (no kernel/GPU/thermal/memorystatus lines;
Spotlight's burst is 22:02 = the user launching something), display sleep (last event 21:14), free disk
(356 GB), swap (0 now), thermals (no throttle recorded), Low Power Mode (off). Only coincidences at 22:00:57:
coreaudiod's periodic RMS report (6/min all night, not a signal) and an mds.index power assertion (2 s long).
Context that is real: Mac uptime 48 days (boot Sep 6), "Avail RAM = 20.0 GB" of 48 at game start (Zoom,
WhatsApp, Chrome, Spotify, Monk, ShipStation, several Claude desktop helpers), the user played on battery
80 % -> 34 % from 20:30 to 21:26 (then plugged in; Steam logged the power-profile change 21:26:04 and fps
dropped from 60 paced to 48-58 right then: GPU-bound city or charging heat, not separable). In-game settings:
Fullscreen 1496x967 (a Wine scaled mode, 120 Hz reported), FSR Quality (997x644 render), Custom preset.
The fence histogram during the stall adds ~1.5 waits per second in the ">256 ms" bucket: the GPU side (or
whatever Present waits on) took ~500 ms per frame.

Added so the next one is diagnosable (all committed, shim rebuilt + installed, nothing changes rendering):
- Shim: `frame:` line every 5 s (fps, avg/max ms inside real Present, max gap between presents, avg/max ms
  inside ExecuteCommandLists, max fence-wait episode) and a stall detector: after 30 s above 20 fps, a 5 s
  window below LAYOVER_STALL_FPS (8) logs `STALL: x fps | host: load/avail/commit | game: working set/private`
  (GlobalMemoryStatusEx + K32GetProcessMemoryInfo, which Wine maps to host numbers) and `RECOVERED`.
- Launcher: `layover watch <appid>` (hidden; `cmd_play` spawns it detached, pid in ROOT/watch.pid). Waits for
  the game's host pid, runs `caffeinate -d -i -w <pid>` (display awake while the game runs), reads the shim
  log's `stats:` presents every 5 s, writes a health line per minute to logs/watch.log, and on a stall (same
  rule as the shim) saves logs/stall-<stamp>.txt = pmset therm, memory_pressure, top, `sample <pid> 3` and
  notifies (max 3 per session, 10 files kept). Replayed against tonight's log it fires at 22:01:02.
- `layover flight`: uptime (warn >= 7 days), available memory (warn < 20 GB) + big background apps, Low Power
  Mode, battery estimate (2 h at 60 fps), and a note that the watchdog exists.
Next time: read logs/stall-*.txt (the sample shows which thread is stuck where: D3DMetal nextDrawable / GPU
wait / page faults / shader compile), the shim's `STALL` line (memory), and watch.log's trend before it.
Also worth considering with the user (visual, needs their eyes): the fullscreen 1496x967 mode is a display
mode switch under winemac; borderless at the desktop size avoids mode switches on focus changes.

## Spider-Man 2 gray city blocks (2026-10-17, OPEN: first theory ruled out)

RESULT: with LAYOVER_LOW_FLAGS=0x200000000 all 94 such models were moved below 1 GB (log
d3d12-2026-10-17_12-33-38.log: `static-low: moved 94 (79 MB) left-high 0`) and the user saw no change, so the
default is back to 0 (knob kept). Next lead: macprotips/SpiderMan2Fix (public domain) shows D3DMetal also
LOSES WRITES past element 2^28 and fixes it by rewriting the shaders' typed buffer access to raw
(dxc -dumpbin -> sf_typed_to_raw -> dxa -> dxv, swapped in by hash in their d3d12.dll). Their four shaders
cover skinning, vertex morph and the symbiote; the gray blocks may be another shader with typed access to
the pool (likely GPU-written or GPU-culled block geometry). 2061 DXBC containers extract from
Spider-Man2.exe; scanning them needs dxc (not installed here; running their bundled copy was not allowed).

Original notes:

Symptom (user screenshot): from a rooftop, some mid-distance city blocks are flat light-gray ground with only
small props on them; they fill in up close, and a higher in-game Level of Detail shrinks them a bit.
Survey run (LAYOVER_SKIN_LOG=2 via `layover game 2651280 env`, log d3d12-2026-10-17_12-21-54.log, 13,201
model arrivals): static models whose Model Built flags carry bit 33 (0x200000000; typically flags
0000000200941800, ~1 MB each) are the only group that sits above 1 GB almost entirely (94 of 96, 79 MB
of arrivals). Theory: they are the mid-distance block models and, like skinned models and impostors, are
read through the 4-byte typed views that Metal caps at 1 GB. Fix: sm2_skin.c moves static models with
LAYOVER_LOW_FLAGS bits (default 0x200000000; 0 = off) into the shared low heap at data arrival, the same
relocation as skinned models, but only while the heap keeps LAYOVER_LOW_RESERVE_MB (160) free. The stats
line now starts with `static-low: moved N (MB) left-high N`.
Next steps by outcome: blocks gone -> done. Fewer but some remain -> add the next candidate bits
(0x40000: 146 MB of arrivals above 1 GB, 0x20000: 100 MB, 0x800: 94 MB; watch the reserve). No change ->
revert to LAYOVER_LOW_FLAGS=0 and look at the shaders that draw those blocks instead.
Also: write_shim_env now lets per-game env values replace the defaults (before, the first line won, so a
per-game LAYOVER_SKIN_LOG was ignored), and the survey is no longer capped at 6000 arrivals
(LAYOVER_SURVEY_MAX, default 40000) and logs each record's DXGI format.

## Fallout 4 (AppID 377160, installed 2026-10-10, 27 GB; status 2026-10-11 evening: smoothed, awaiting the user's verdict)

DirectX 11 -> Layover picks DXMT. History: first launch (2026-10-10 19:57) from Steam's own window in
D3DMetal mode looked right but had no frame cap (the d3d12 shim never loads in a D3D11 game). Launched
through Layover (DXMT, 2026-10-11 15:14) exclusive fullscreen at 3456x2234 under RetinaMode=y did a
display-mode switch ("Setting display mode: 3456x2234@60") = picture in a quarter of the screen;
bFull Screen=0 (borderless) fixed that, and the user then played 15:18-15:42 (Vault 111 -> Commonwealth)
and reported "laggy and glitchy". Cause: the game's launcher had picked the Ultra preset at the full
3456x2234 panel (god rays Ultra, 4096 shadow maps, 20000 shadow distance) - too much GPU work through
translation; Fallout Silicon (Nexus 107246) also names god rays as the source of volumetric flicker on
Apple Silicon. DXMT's shader cache is fine (DARWIN_USER_CACHE_DIR/dxmt/Fallout4.exe, shaders_320.db
8.8 MB after one session; the "Failed to set Metal cache path" line is harmless).

**Fix (2026-10-11 ~16:00), three parts:**
1. `layover game 377160 retina off` + `layover game 377160 metalfx 2` (new per-game overrides, config
   games.377160). DXMT's MetalFX spatial swapchain (DXMT_METALFX_SPATIAL_SWAPCHAIN=1 +
   d3d11.metalSpatialUpscaleFactor=2 in DXMT_CONFIG) keeps the game's backbuffer at the requested size
   and makes the Metal layer 2x bigger (d3d11_swapchain.cpp: layer = desc.Width*scale_factor), so with
   RetinaMode=n a 1728x1117 window = the whole 1728x1117 Wine desktop = 3456x2234 panel pixels, filled
   by a MetalFX image from a 1728x1117 render (1/4 of the pixel work). Keeping retina on would make the
   layer 6912x4468 or leave the window in a quarter of the screen, so retina off is required here.
2. Fallout4Prefs.ini (backup Fallout4Prefs.ini.bak-ultra-3456 = the Ultra/3456 state; .bak-fullscreen =
   the original fullscreen state): iSize 1728x1117, bFull Screen=0, bBorderless=1, bVolumetricLightingEnable=0
   (iVolumetricLightingQuality=1 if re-enabled), fShadowDistance/fDirShadowDistance 14000 (High),
   iShadowMapResolution 2048 (High). Everything else still Ultra (TAA, SSR, LOD, decals). iPresentInterval=1
   + DXMT cap 60 (Creation Engine physics need <= 60).
3. Launcher: `launch_fingerprint()` (renderer, effective retina, DXMT env) is stored in running.json and
   `layover play` restarts Steam when a game's fingerprint differs (before, a per-game fps_cap or env was
   silently not applied when Steam was already up for another game). Switching SM2 <-> FO4 therefore
   restarts Steam (retina on/off) - about 20 s.

**Verified unattended (15:53-15:58):** window class 'Fallout4' at 0,0-1728,1117 (full desktop, no
display-mode switch), `sample` of the game shows winemetal.so -> MetalFX
`-[_MFXSpatialScalingEffect encodeToCommandBuffer:]` on the present path, no DXMT warning ("MetalFX spatial
scaler is not supported" would be logged otherwise), game CPU 17-19 % at the intro/menu, 2.8 GB RSS.
NOT verified (no screenshots possible): sharpness of the MetalFX output and the actual fps in the
Commonwealth. If the user finds it soft: with retina off the panel is 2x the Wine desktop, so factor 2
at 1728x1117 is the only setting that maps 1:1; a sharper picture means more render work (god rays back to
Low via the launcher's Options is the cheaper visual win). If still laggy: the launcher's Options -> High
preset (keep the resolution), then Medium shadows.

**Fallout 4's launcher (Fallout4Launcher.exe, dialog class #32770, 835x400, image buttons = Static
controls):** needs a mouse click on PLAY; Enter via sendkey only took effect after ~90 s (unclear why).
With a controller only (plane) that is a problem; options: Steam launch option to start Fallout4.exe
directly, or a Layover per-game "post-launch click" using tools/dev clickwin (scratch, not in repo yet).
Steam's DLC assertion "BGetDLCDataByIndex: unexpected appID 377160" in the log is harmless noise.

Layover.app's menu (2026-10-11 16:15) gained "Flight mode (Steam offline)" and "Back online" (same as
`layover flight --go` without launching Steam, and `--online`), so a trip needs no Terminal.

**Layover.app menu (2026-10-11 17:30):** `app/menu.swift`, an AppKit window styled as a pinball backglass
(128x32 dot-matrix "LAYOVER" + scrolling status line, pop-bumper numbers, insert-light game buttons with a
pulsing glow, rollover-style action buttons, flippers). `menu_binary()` compiles it into
~/Applications/Layover.app/Contents/MacOS/LayoverMenu when missing or older than the source (the CLT's
default SDK 26.2 is newer than swiftc 6.1.2 here, so it falls back to the MacOSX15*.sdk folders);
`pick_in_menu()` runs it (--game/--action/--status args, chosen name on stdout, rc 1 = cancel) and
cmd_app_launch falls back to the old `choose from list` dialog if the binary is unavailable.
`LayoverMenu --snapshot out.png` renders the window to a PNG without showing it: the only way to see it
from an agent session (no Screen Recording permission). Not yet confirmed by the user on screen.

DXMT config keys available (strings of d3d11.dll): d3d11.preferredMaxFrameRate, d3d11.metalSpatialUpscaleFactor,
d3d11.maxFeatureLevel, d3d11.maxTessFactor, d3d11.ignoreMapFlagNoWait, d3d11.sampleNaNToZero, d3d11.defuseFma,
dxgi.customVendorId/DeviceId/DeviceDesc, dxgi.forceSDR, dxgi.handleAltTab, dxmt.shaderMetalVersion; env
DXMT_CONFIG (highest priority), DXMT_CONFIG_FILE / dxmt.conf (cwd-relative, [Exe.exe] sections),
DXMT_LOG_LEVEL, DXMT_LOG_PATH, DXMT_SHADER_CACHE=0 (off), DXMT_SHADER_CACHE_PATH, DXMT_METALFX_SPATIAL_SWAPCHAIN,
DXMT_USE_DEFAULT_METAL_CACHE. Fallout 76 was discussed (no kernel anti-cheat, Proton Gold, D3D11,
online-only) but is not installed.

## Sixth session (2026-10-10): efficiency and "button it up" pass

**Why:** the user asked for a full run-through for efficiency, long-term robustness and less heat,
without losing the quality reached before. Everything below was measured, not guessed.

**State of the T-pose fix:** an 18-hour session (2026-10-09 15:42 to 2026-10-10 09:33, including a
laptop sleep) ended with `failed 0`, `heap-failed-bytes 0`, allocator bytes/blocks == record table
(526 MB / 685), no minidump, clean "Quit requested from pause menu". Nothing to change there.

**Frame cap was a no-op:** `fps_cap` used to export `D3DM_MAX_FPS`, which D3DMetal 3.0 does not have
(`strings` on the framework: no such knob). Replaced by a frame limiter in our shim: `LAYOVER_MAX_FPS`
(written into `system32/d3d12shim.env` at every launch from config `fps_cap`, game override honoured;
no Steam restart needed). Mechanism: `install_fps_limiter()` runs at the first successful
D3D12CreateDevice, makes a DXGI factory of its own, patches the shared factory vtable's CreateSwapChain*
slots, and when the game's swapchain appears patches its Present/Present1 slots; after each real present
`fps_pace()` sleeps to the next slot of a 1/n grid (accumulating target, resync after stalls, Sleep for
all but the last ms, then yield-spin). Verified: the intro/loading phase, which runs uncapped at 100+ fps,
holds exactly 300 presents per 5 s (60.0 fps) with the stats line's `presents=N (paced M)`. The user's
config now has `fps_cap 60`. Note the main menu and gameplay at the user's current settings (3456x2160
windowed, FSR Quality = 2304x1400 internal) are GPU-bound at 12-35 fps, so the cap only acts in menus,
loading and light scenes; the real heat lever is the in-game render resolution (FSR Balanced/Performance).

**Fence-wait relief (the CPU finding, and a lesson in measuring):** `sample` on the game at the main
menu showed the "Render Thread" at ~97 % of a core in a loop at exe+0x2cca320..0x2ccc2fb calling
`D3D12Fence::GetCompletedValue`. First attempt: from the third identical poll on, `Sleep(1)` and re-read.
One run looked great (CPU 220 % -> 55 %, fps 20-22), the alternating A/B (off, on, off, on, 60 s settle,
3 fps readings each, display held awake) did not: off 32/26 fps, on 4.5/32 fps. Then a measure-only mode
(LAYOVER_FENCE_SLEEP=2, histogram of "wait episodes" = runs of identical answers per thread) showed WHY:
~12 wait episodes per frame, per 5 s at 28 fps: 213 <50 us, 114 <200 us, 144 <1 ms, 971 1-4 ms, 315
4-16 ms; ~140k polls/s. Twelve waits per frame times a 1-2 ms sleep granularity eats the frame, and when
the other side of the handshake waits too it cascades (the 4 fps runs). Final design (mode 3, default):
spin like the game for LAYOVER_FENCE_SPIN_US (300) us, then `SetEventOnCompletion(value+1, per-thread
event)` + `WaitForSingleObject(event, 4 ms)`, re-read, repeat: wakes exactly when the fence advances.
All main-menu runs of the day (fps / process CPU / hottest thread), 60 s settle, 3 one-minute fps
readings, display awake: off1 32.5 / 283-420 / 97 %; off2 26.3 / 370-390 / 97 %; off3 32.0 / 306-388 /
97 %; measure-only 28.5 / 273-320 / 97 %; event3 26.0 / 303-320 / 25 %; event3b 28.7 / 203-215 / 18 %.
The menu scene itself drifts between 26 and 32 fps from run to run (same build, relief off), so the
event mode shows no fps cost, and about one core less CPU. Mode 1 (nap LAYOVER_FENCE_NAP_US=250 us via NtDelayExecution after
the spin) is kept for experiments only. Stats line additions: `fence waits: episodes=.. hist(..)` and
`fence-polls=N (slept M)` where "slept" counts event waits in mode 3. The remaining ~3 cores at the menu
are the game's other threads (Submit Thread lock contention inside D3DMetal's ExecuteCommandLists, Coherent
UI, streaming/prefetch) and were not touched.

**Robustness:**
- `sm2_known_build()` (sm2_skin.c): compares the exe's PE link timestamp (0x6a79a155) and SizeOfImage
  (0xd069000) with the build the addresses come from; on mismatch every game-specific patch is skipped
  with a clear log line (T-pose would return after a game update instead of a crash through wrong code).
- `layover play` with Steam running now waits (up to 45 s) for Steam's connection_log.txt to say
  "Logged On" before `steam://rungameid/...` (skipped in offline mode), and warns + notifies when
  console_log.txt shows the launch "waiting for user response" (a dialog). Cause seen today: a launch
  requested 90 s before Steam had reconnected after sleep -> "SynchronizingControllerConfig syncfailed"
  -> a "Launching..." CEF dialog nobody sees, and the next rungameid is ignored until it is answered
  (Steam had to be restarted: `layover kill` then `layover play`).
- Layover.app's launcher script no longer bakes in one python binary (brew's python@3.14 path would
  break at the next brew upgrade); it tries /opt/homebrew/bin/python3, /usr/local/bin/python3,
  /usr/bin/python3 (the program is plain stdlib; compiles on 3.9 and 3.14). app.log is truncated past 1 MB.
- Old engines (wine-staging-11.18, cx26.3, ROOT/renderers; 2.1 GB) are removed at the next Steam launch
  while nothing runs in the prefix (setup could never do it because Steam was always up).
- `layover steam` while Steam runs brings its window up (`steam://open/main`) instead of doing nothing.
- `layover config` coerces integer settings (fps_cap was being saved as the string "60").
- `layover logs` shows the newest log by mtime. CheckFeatureSupport hexdumps only when logging.
- tools/dev/sendkey.c: `--title TITLE` (Steam's CEF dialogs all have class SDL_app) and note that the
  game's launcher (GameNxApp) only takes Enter via `--post` (PostMessage), not SendInput, on some runs.
  Scratch drivers used today: drive2.sh (press Play, wait for the menu), abtest.sh/ab4.sh (A/B harness).

**Measured background cost of Steam idle:** CEF renderer ~13 %, webhelper ~7 %, wineserver ~6 %,
steam.exe ~2 % of a core, continuously. Not fixed in code (the user needs the Steam UI); README recommends
Steam's Low Performance Mode. `-silent` was considered and not tried.

**Display sleep trap for unattended runs:** displaysleep is 5 min; once the screen sleeps the game drops
to ~5 fps (no drawables), which looks like a performance regression in the logs. Hold it with
`caffeinate -d -u` during measurements.

## Fifth session (2026-10-09 afternoon): the "froze in the skills menu" report, retina, tidy-up

**What the user saw:** the game "froze while trying to see the skills menu" (run 12, 15:06-15:14).
**What the logs say:** no crash, no minidump. The game kept rendering at 104-116 fps (menu
signature) from 15:11 until the user closed the window at 15:14:39, and the main thread handled
that close ("[GameWindow] Window close requested" on the main thread). Steam's
`Steam/logs/controller.txt` + `console_log.txt` show the Xbox Series X pad (the user plays through
Steam Input) switched from the game's config to app 413080 (Steam's desktop/overlay config) at
15:11:28, back to the game at 15:14:30, to 413080 again at 15:14:36, then the close. That is the
Steam in-game overlay opening (Xbox/guide button, or Shift+Tab): under Wine it takes the pad and
pauses the game while drawing nothing visible = a "freeze". Reproduced the mechanics in run 13:
Shift+Tab in the game made the overlay initialise (a burst of `CheckFeatureSupport feature=4`
B8G8R8A8 lines in the shim log, execlists/s up 20 %); the game's menu itself does NOT switch the
controller config (checked while driving the menu with the keyboard).
**Tried and REVERTED:** blocking the overlay DLL (`WINEDLLOVERRIDES gameoverlayrenderer64=d`,
config `steam_overlay` off). It does stop the overlay (no "GameOverlay: started", Shift+Tab inert),
but Steam Input needs that DLL in-process to know the game has focus: without it Steam loaded the
413080 desktop config every few seconds and the game logged "XInput controller connected" every
3 s (run 15, 15:39-15:41) = no usable pad. `steam_overlay` now defaults to ON; leave it.
So the 15:11:28 switch to 413080 was a FOCUS LOSS of the game window as seen by Steam, most likely
the pad's Xbox button (macOS handles it system-wide: Launchpad/Game Center; the pad is on USB,
"XboxUSBDevice") or Shift+Tab. The user later said the second "freeze" was not one; the real one
is still unexplained beyond "something took focus"; next time check `controller.txt` for the
413080 line and ask what was pressed.

**Retina / "higher definition":** `retina` was only applied at prefix creation. Now
`apply_retina()` runs at every launch (reg add only when user.reg differs), `layover config
retina on|off` applies immediately, Steam gets `-forcedesktopscaling 2` when on, and `layover play`
restarts Steam if it was started with the other setting (running.json records it). Verified run 14:
the game enumerates "Mode 42: 3456 x 2234 @ 120 Hz". The user still has to pick the resolution
and an upscaler in the game's display settings (the prefs are a binary DAT1 blob under the prefix's
Documents/Marvel's Spider-Man 2/<steamid>/prefs-autosave.save; not worth decoding). The user's
current in-game settings are everything on Low (left over from the T-pose hunt), windowed
1728x1080, FSR Quality: that is why it looks soft. Recommended: fullscreen 3456x2234, FSR/XeSS
Performance or Balanced, preset Medium/High, VSync off + `layover config fps_cap 60` if it tears.

**Tidy-ups:** the shim logged `GetTimestampFrequency -> 60` every frame (47k lines/run); now 3x.
`layover` writes `system32/d3d12shim.env` at every launch with a fresh `logs/d3d12-<stamp>.log`
plus `games.<appid>.env` entries (keys LAYOVER_*/D3DM_*/HB_*), so the old hand-edited env file
(sm2-skin-run12.log, grew forever) is gone. Log pruning now keeps the 20 newest by mtime (it used
to sort by name and would have deleted d3d12-* first). Shim deploys are atomic (temp + rename) so a
running game keeps its mapped copy. `layover kill` (and the Quit Steam menu item) first sends
WM_CLOSE to running game exes (`wine taskkill /IM`), which makes the game exit cleanly in ~5 s
("Quit request confirmed by user") and avoids Steam's cloud-sync prompt on the next launch.
`tools/dev/sendkey.c` gained `+KEY`/`-KEY` (hold/release) for chords. **Screenshots still do not
work** from the agent (wallpaper only / "could not create image"); the memory note that said
otherwise was wrong and is corrected.

**Driving notes:** `tools/dev/drive.sh` starts the game via a running Steam; after `layover play`
(Steam started with -applaunch) use the same loop minus the launch step (scratch drive2.sh). Keyboard
in the game: TAB opens the hub menu (draw-indexed rate halves, fps ~110); after that my E/ESC/TAB
presses did not change the rendering signature. It is NOT a hang: two `winedbg bt 0x<main tid>`
snapshots 10 s apart show the main thread running different frames of its loop (exe+0x2afa6df);
the hub UI just does not react to SendInput keys (keys or input path, not investigated; the user
plays on the pad). Close a test run cleanly with `wine taskkill /IM Spider-Man2.exe`. The game's threads
of interest (winedbg `info threads`): main 0x8b0, "Render Thread", "Coherent Thread" (Gameface HTML
UI = menus), "File Video Stream" x4 (Bink), "Pipeline creation thread" x6.


## 2026-11-14: Unreal Engine 5 games start (Hellraiser: Revival Demo, AppID 5184670)

Two start-up blockers, both general to UE5 games, both fixed in Layover:

1. **"Microsoft Visual C++ 2015-2022 Redistributable ... required"** from `<Game>.exe` (UE's
   BootstrapPackagedGame). It reads the version resource of `system32\msvcp140_2.dll`; this engine maps
   Wine's builtin (no version resource) even though Microsoft's 14.51 files are on disk. Fix:
   `scan_game_binaries` flags the check (`vcredist_check`, UTF-16 "vc_redist." in a small exe; the scan now
   walks 3 levels so `<Project>/Binaries/Win64` is seen and DX12 is detected) and `wine_env` adds
   `<VCRUN_DLLS>=n,b` for that game. Manual switch: `layover game <game> native_vcrun on|off`.
2. **"DirectX 12 is not supported on your system"** under D3DMetal. The game delay-loads d3d12.dll **by
   ordinal** (#101 = D3D12CreateDevice); our shim's exports had no ordinals. `shims/d3d12shim/d3d12.def`
   now carries Windows' ordinals 100-110. Found with a filtered relay trace
   (HKCU\Software\Wine\Debug RelayInclude/RelayFromInclude + WINEDEBUG=+relay; values removed again).

State: the demo reaches its EULA screen at 3456x2234, ~46 fps while shaders compile, no failed pipelines.
Gameplay itself is untested. Spider-Man 2 was not relaunched after the shim's export change.
First cutscene at 3456x2234 (Quality preset, upscaler 77%): 23 fps, GPU-bound (fence waits in the 16-64 ms
bucket every frame). A profile for 5184670 was added (retina off -> 1728x1117, fps_cap 60, GameUserSettings.ini
resolution; new `LocalAppData/` INI path prefix). NOT yet measured: it applies at the next `layover play`.
`tools/dev/winlist.c` now reads other processes' control text (message-box bodies) with WM_GETTEXT.

## START HERE: where things stand on 2026-10-09

**Status in one paragraph.** Layover (our own Wine/D3DMetal launcher) runs Marvel's Spider-Man 2
on the user's M4 Pro. The characters-frozen-in-T-pose bug is FIXED by the d3d12 shim module
`shims/d3d12shim/sm2_skin.c`, on by default for Spider-Man2.exe; the user confirmed animation in
gameplay, confirmed distant buildings look right with the shared-heap layout, and the last known
defect (T-pose during cinematics, caused by a leak that filled the shared heap) was fixed at
09:16 today and verified by counters but NOT yet by the user's eyes. The user launches the game
from `~/Applications/Layover.app` (a chooser dialog; no Terminal). Everything is committed and
pushed (github.com/colin499/MAC_GAMING, main).

**If the user reports anything wrong, read these first:**
- The shim log: `~/Library/Application Support/Layover/logs/sm2-skin-run12.log` (name set in the
  prefix's `drive_c/windows/system32/d3d12shim.env`; change it per run). Every 5 s it prints a
  `pool:` line and a `live MB:` line. Healthy = `failed 0`, `heap-failed-bytes 0`, and
  `alloc-internal: bytes/blocks` equal to the record table's `skin N (M)` figures.
- The game's own log: prefix `drive_c/users/colinlysik/Documents/Marvel's Spider-Man 2/Marvel's
  Spider-Man 2.log` (fps line once a minute, save/cloud lines).
- Steam cloud: prefix `Program Files (x86)/Steam/logs/cloud_log.txt` ("login=false" after sleep
  = Steam not reconnected yet; it syncs once "Logged On" appears in `connection_log.txt`).

**Current design of the fix (details and addresses in the "Fourth session" section below):**
pool = 2046 MB; Metal can only index the first 1 GB through 4-byte typed views. Layout now:
[0,132) small allocations (game's own), [132,1008) OUR shared subheap (876 MB) holding every
GPU-skinned model's blob (relocated at the model "data arrived" hook when the blob sits above
1 GB; skinned = CPU segment has section tag 0xc5354b60) AND all impostor (distant building) data
(the impostor system's global heap pointer exe+0xbf2dd80 is overwritten with our heap after the
game creates its own, which we shrink to a 16 MB stub at [1008,1024)); static geometry above 1 GB
where raw reads work. Knobs: LAYOVER_SKIN_MB (876), LAYOVER_IMPOSTOR_MB (16), LAYOVER_PLUG (0; the
plug layout broke distant buildings, do not use), LAYOVER_SKIN_RESERVE_MB (48, dormant),
LAYOVER_SKIN_LOG (1; 2 = survey every model). Measured need in the city: shared heap peaks around
550-620 MB of 876. Do NOT cap the impostor heap below what the game asks (a refused impostor
allocation is retried every frame: 7M requests, fps halves) and do NOT let the shared heap fill.

**Things still worth doing (none blocking):**
1. Get the user to confirm cinematics animate with run 12's build (expected yes).
2. Longer play soak: watch the shared heap peak; if it approaches 876 MB, there is no room left in
   the first GB (small region 132 is the game's). Options then: shrink the small region at init
   (`[0x14c359760]*0x46/100` in exe+0x2c59ff9..) or accept rare T-poses.
3. Layover.app could wait for Steam to be logged on before launching (cloud-sync dialog after
   sleep); `drive.sh` (dev only) sometimes needs several Play presses on the launcher.
4. Nice-to-haves from before: controller pairing/test, offline "flight" mode rehearsal, fps_cap.

**Tools:** `tools/dev/drive.sh TAG [continue]` runs the game unattended (launch via Steam, press
Play, wait for the menu, press Enter = Continue). `tools/dev/pe.py` (capstone disassembler, needs
a venv with capstone pefile numpy), `xref.py`, `ctx.py`, `winlist.c`/`sendkey.c` (build with
mingw), `wincap/main.swift` (window list; captures fail without Screen Recording permission, so
visuals always need the user). The shim builds with `make` in `shims/d3d12shim`; deploy by copying
`d3d12.dll` to `~/Library/Application Support/Layover/tools/d3d12shim.dll` AND to
`.../engines/sikarugir10.0_6/renderers/d3d12shim/wine/x86_64-windows/d3d12.dll` (the game loads
the overlay copy). Restart the game to load a new build.

## Fourth session (evening): the T-pose fix is implemented and running; needs the user's eyes

**What was built (committed as "Spider-Man 2 T-pose fix"):** `shims/d3d12shim/sm2_skin.c`, a new module
of the d3d12 shim, on by default for Spider-Man2.exe. It keeps every GPU-skinned model's GPU data in
the first 1 GB of the 2046 MB ManagedBuffer pool so the 4-byte typed views (Metal limit 2^28
elements) can read it. Mechanism, all through the game's own allocator:
- Inline detours (jmp rel32 to trampolines allocated below the exe image; `install_hook` checks the
  expected 5 bytes first) on: the model handler's "data arrived" step exe+0x2b24750 (args: mgr,
  model, slot), `D3DBufferManager::CreateSubHeap` exe+0x2c5a0d0, `AllocateBuffer` exe+0x2c59d80,
  `FreeBuffer` exe+0x2c5a860. No INT3 logpoints any more; the hooks are stable at full speed.
- At the game's first CreateSubHeap (its 526 MB impostor heap, right after pool creation) we first
  create our own 640 MB subheap (pool offset [132 MB, 772 MB)), then allocate a temporary "plug"
  that fills up to 1 GB so the impostor heap lands at [1024 MB, 1550 MB); the plug is freed at the
  next AllocateBuffer. Resulting layout: [0,132) small allocs, [132,772) skinned models, [772,1024)
  general carve, [1024,1550) impostors, [1550,2046) general carve.
- Model loading pre-allocates a blob per model before the data is read (nothing says "skinned"
  there). The loader DMA's the asset's GPU segment into a CPU mirror of the pool ([mgr+0xb20] +
  offset). When the data has arrived (exe+0x2b24750) the CPU segment (a DAT1 section table) is
  loaded and the blob is NOT yet uploaded: the function registers subsets from the blob's mirror
  address and then calls UploadToGpu. Our pre-hook looks for section tag 0xc5354b60 ("Model Skin
  Data"; comes with joints 0x15df9d3b and skin batches 0xdcc88a19); if present and the blob ends
  above 1 GB, it allocates a new blob from our subheap (AllocateBuffer with the heap as preferred
  D3DHeapAlloc), memcpy's the mirror bytes, frees the old record (deferred, exe+0x2c5a800) and
  patches slot+0x90 (IABuffer*) and [slot+0x28]+0x18 (mirror address). Frees resolve the owning
  allocator by address, so relocated blobs free back into our heap.
- NOT skinned-flag based: the "Model Built" flags word (first qword of section 0x283d0383) has bit 1
  = skinned only after the build; at arrival time it is never set. The tag test is what works.

**Measured (run 6, save loaded, standing in the city):** 972 skinned of 11656 model arrivals; 412
moved, 560 already below 1 GB, 0 failed. Live bytes: small 126/132 MB, skin heap 299/640 MB (275
blobs), carve-low 251/252, impostor 69 (high-water 174) of 526, carve-high 413/496. Stable at
~79 fps for 10+ minutes, no minidumps. The pool's "high-water 2045 MB" line is just the top carve
region being used; when the main allocator is exhausted the game's AllocSmall falls back to the
subheaps, so the skin heap's spare space is not lost.

**Verified by the user (2026-10-08 evening): "so far it looks like it works super well".** Then
the user reported distant buildings looking bad: the impostor data is read through the typed views
as well, so the plug layout (impostor heap above 1 GB) was wrong. CURRENT LAYOUT (run 10, 22:36):
[0,132) small region, [132,1008) one shared 876 MB heap holding skinned models AND impostor data
(the AllocateBuffer hook redirects impostor requests, which the game aims at its own heap, into
ours while it keeps LAYOVER_SKIN_RESERVE_MB=48 free; the FreeBuffer hook clears the owner the
impostor code passes so the record resolves by address), [1008,1024) the game's own impostor heap
shrunk to 16 MB (fallback), static geometry above 1 GB. Measured at the save load: shared heap
live 521-526 MB (peak 603), 528 skinned moved + 862 impostor blocks redirected, 0 refusals, 0
failures, 69 fps. Lessons: a refused impostor allocation makes the game retry it every frame (run 9:
850k requests, fps 47), so the shared heap must never refuse; live bytes must come from the record
table (failed requests are never freed, an estimate drifts). The user confirmed characters AND distant buildings look right with this layout (morning of
2026-10-09), BUT cinematics T-posed: the shared heap had filled up for real. Root cause (run 11,
allocator-internal counters at heap+0xd0 bytes / +0x114 blocks vs the record table): the impostor
system frees its records through FreeBufferDeferred with ITS heap as the owner, and the manager's
frame function (ring processor inlined around exe+0x2c5b5ea) frees owned records straight through
that owner's allocator, bypassing FreeBuffer and our hook; so every impostor block that we had
redirected into our heap was "freed" against the 16 MB stub and leaked. Owner-less records (our
relocated model blobs) are resolved by address there, so they were fine.
FIX (run 12, 09:16): after the game creates its impostor subheap, the shim overwrites the impostor
system's global heap pointer (exe+0xbf2dd80) with our heap, so impostor allocation and free both
use the same allocator; the request-redirect code is now dormant. Verified: allocator bytes/blocks
== record table (538 MB, 727 blocks), 0 failures. Also check by eye (impostor heap now above 1 GB; if they look wrong, try
`LAYOVER_PLUG=0` with `LAYOVER_IMPOSTOR_MB=320`, which keeps impostors low but caps them; the
observed impostor request was 416 MB in run 4, so expect trouble there).

**Knobs (d3d12shim.env in the prefix's windows/system32, or env):** LAYOVER_SKIN_MB (default 640,
0 = off), LAYOVER_IMPOSTOR_MB (0 = don't cap), LAYOVER_PLUG (1), LAYOVER_SKIN_LOG (1 = per-model
lines, 2 = survey of every model: name, flags, size, offset, section tags). Stats every 5 s in the
`pool:` line plus a `live MB:` line per region (from the manager's record table at [mgr+0x538],
index allocator at mgr+0x510 with capacity @+0x18 / used @+0x1c).

**Driving the game without the user:** `scratch drive.sh` pattern (see tools/dev/drive.sh): launch
`start steam://rungameid/2651280` via run_in_prefix.py --no-shim, poll winlist.exe for class
GameNxApp, `sendkey.exe --focus GameNxApp ENTER` (Play), wait for "[Save] Processing Slot 1" in
the game log (main menu), then a plain ENTER loads the save (Continue is the default item). A
kill with pkill does not block the next launch. Screenshots: the game's window is a `wine`
1728x1079 window (list with tools/dev/wincap, Swift) but `screencapture -l` fails without Screen
Recording permission, so visuals still need the user.

**Corrections to earlier notes:** the "four reserved class subheaps 32/32/96/416 MB" never run in
this configuration (only one CreateSubHeap call happens: the impostor heap), which is why
LAYOVER_SUBHEAP_MB had no effect. The stock layout is [0,128) small region, [128,654) impostor
heap, carve from ~658 MB.

## Third session (evening): what changed, what was learned, what is next

**State of the game:** runs stably through Steam with the stock 2046 MB pool; characters still T-pose.
No shim knobs are active (no `d3d12shim.env` files). The shim DLL in the engine overlay and in
`tools/d3d12shim.dll` is the new build from this session (inert without knobs).

**Environment facts that cost an hour:**
- Wine processes started from an agent/terminal session cannot see `~/Documents` at all (macOS
  folder access on the Wine binary), so the game said "Unable to write to the game's user folder"
  and Steam cloud sync failed with I/O errors. Fix in place: the prefix's `users/colinlysik/Documents`
  is now a REAL folder (the old symlink was renamed to `Documents.orig-link`) holding a copy of
  `Marvel's Spider-Man 2/` (saves, prefs, log). Steam cloud sync works again. The game's log and
  minidumps are now under the prefix, not `~/Documents`. Decide later whether to keep this.
- Launch the game through the running Steam (`wine start steam://rungameid/2651280`, as
  `run_in_prefix.py ... start steam://rungameid/2651280 --no-shim`), then drive the windows with
  `winlist.exe`/`sendkey.exe` (Enter on "Steam Dialog" dismisses the launch notice; Enter on the
  `GameNxApp` launcher = Play). The direct `Spider-Man2.exe` launch fails on the user-folder dialog.
- Wine reports builtin DLLs under `C:\windows\system32`, so the shim's new settings file
  `d3d12shim.env` (KEY=VALUE lines, read in DllMain, only sets variables that are unset) must be
  placed in the prefix's `drive_c/windows/system32/`, not beside the DLL in the overlay. This is how
  knobs reach a Steam-launched game (Steam's environment cannot be changed after launch).

**Shim additions (shims/d3d12shim/d3d12.c):** settings file (above); `LAYOVER_SUBHEAP_MB=<n>`
rewrites the four class-subheap sizes (32/32/96/416 MB) that the DX12 buffer manager reserves at
pool start, in both setup functions; the logpoint byte-flip is now serialized by a lock (the crash
at the logpoint address was a write to a code page another thread had just set back to read-only).
Logpoints on the allocation hot path are still unusable: with the lock the game stalls (zero GPU
work for minutes); without it the game crashes within a minute. Use them only on rare paths.

**Measurements (single ManagedBuffer manager, object at exe+0xc0dc960, menu load, 6459 allocations,
log in tools/dev/alloc-log-menu-2026-10-08.txt.gz, parser tools/dev/analyze2.py):**
- caller exe+0x2b24936 (ModelManager / "Model Subset Gpu Registry", hash-named buffers): 2158
  allocations, 532 MB, 444 of them end above 1 GB. All memloc 0, format 0. Size mix: 1177 < 64 KB,
  444 in 64-256 KB, 357 in 256 KB-1 MB, 180 >= 1 MB. Nothing at the call distinguishes skinned
  from static meshes.
- caller exe+0x2e3d09e ("Heap Set", name "Asset"): 1362 allocations, 65 MB, 286 above 1 GB.
- R16_UINT (format 57) allocations: 489, 2.2 MB total, all below 660 MB. Not involved.
- Pool high-water with the stock layout: 1656 MB after the save loads (stable, no past-end copies).
  With LAYOVER_SUBHEAP_MB=64 the four reserved subheaps shrink (16/16/64 MB effective), the game
  still runs stably, high-water is still 1656 MB, and the user still sees T-pose: compaction of the
  reserved region does not move the skinned data below 1 GB.
- D3DMetal side is closed: `D3DMDevice::GetTextureBufferSizeLimit` uses a fixed
  `kMaxTexBufferSize`; raw-load emulation exists only for RGB32 (`EnableRGB32TypedBuffersWA`).

**The remaining plan (unchanged in substance, better targeted):** skinned-character meshes are a
small fraction of the pool but are interleaved with static geometry by the same allocator. The fix
is to recognise skinned models one level above the allocation call (the ModelManager code around
exe+0x2b24700..0x2b24940 that builds a model's GPU data; the model object is in rbp there, with
byte flags at +0x184 and +0x1a4 worth checking) and give their buffers a reserved region below
1 GB, leaving static geometry free to use the rest of the 2046 MB. Verify by eye at the main menu
(T-poses with the stock layout), then a save load and a few minutes of play.

**Tools:** tools/dev/pe.py (capstone/pefile disassembler with string annotation; `python3 pe.py
VA [nbytes]`), xref.py (rel32/rip-relative reference finder), ctx.py (call-site context),
analyze2.py (allocation-log parser). Make a venv with `pip install capstone pefile numpy`.

## (Historical, third session) The plan that was followed for the T-pose fix

**What you inherit.** The game runs on Layover (Wine + D3DMetal). Characters are frozen in their bind
pose. The cause is known and proven (section "ROOT CAUSE FOUND" below): the game puts all geometry
in one 2046 MB pool and reads skinning inputs through 4-byte *typed* buffer views over the whole
pool; Metal hardware caps such a view at 2^28 elements = the first 1 GB, so anything placed above
1 GB reads zeros. Shrinking the pool to 1 GB (the shim can do it) animates everything but the city
load needs more than 1 GB and the game crashes. Every other shortcut has been tried and is listed
under "Where it stands"; do not repeat them.

**The plan (path 1): keep the 2046 MB pool, make the typed-read data land in its first 1 GB.**
The engine's `D3DBufferManager` sub-allocates the pool itself, so the placement is decided by game
code we can patch in memory from `shims/d3d12shim` (it already patches the game's budget table and
hooks D3DMetal's vtables; it has an INT3 logpoint facility and a D3D12 call trace). Steps:

1. Map the allocator. Set logpoints (env `LAYOVER_LOGPOINTS=rva,rva,...`, hex RVAs relative to the
   exe base 0x140000000; `LAYOVER_LOGPOINTS_MAX=200` to log more hits) on:
   - `0x2c5b8b0` AllocateBuffer(mgr, D3DHeapAlloc* req, DXGI_FORMAT fmt=r8d, data=r9, name=[rsp+0x28]
     (logged as s5), DataCopy, MemoryLocation) - the public entry; logs the FORMAT and NAME of each
     allocation. Expect names like the g_GlobalSrv_* view names or asset names.
   - `0x2c59720` AllocSmall(request*) where rcx -> {mgr @0, subheap ptr @8, size ptr @0x10,
     align ptr @0x18}; it returns the pool offset in rax. Log entry and the return (set a logpoint on
     the `ret` at the end of the function, or on its callers' return addresses) to learn offset per
     (format, name).
   - `0x2c5a0d0` subheap creation (mgr, size=edx, flags=r8d, r9d) -> `0x2c5b3b0`; subheaps are the
     per-class regions carved from the pool (list at mgr+0xb78, count mgr+0xb80).
   Run the game (see "Tooling" for the direct launch; the user presses Play and Continue), load the
   save, and correlate: which formats/names get offsets above 0x40000000 (1 GB) and which subheap
   they come from. Pool offsets are also visible from the shim's CopyBufferRegion tracker
   (`pool high-water mark` lines; add per-copy logging if offsets are needed).
2. Pick the steering patch. Likely options, cheapest first:
   a. If skinned-mesh vertex data has its own subheap class: pre-create / enlarge that class's
      subheaps at init so they are carved first (low offsets). A logpoint at 0x2c5b3b0 shows the
      creation order and sizes; the shim could call the game's own subheap-create function early.
   b. If classes are mixed: hook AllocSmall and, for requests whose format is a 4-byte typed one
      (DXGI 28/24/42 or whatever step 1 shows), retry from a reserved low region (reserve the first
      N MB at pool creation by issuing a dummy allocation that is freed into a private free list).
   c. Fallback: two pools. Patch the pool-creation path (0x142c5ae84, CreateHeap at 0x1431dd14c)
      so the typed SRVs/UAVs are created over a second 1 GB buffer and typed allocations go there.
      Harder: GPU virtual addresses must stay consistent for raw views.
3. Verify with the user: pool stays 2046 MB in the shim log, no "limiting size" effect on skinned
   data (characters animate), save loads, 5+ minutes of play, suit switch still fine.

Everything you need to run this loop: `tools/dev/run_in_prefix.py` (direct launch with the shim and
env; put `steam_appid.txt` containing 2651280 beside Spider-Man2.exe first and remove it after),
`tools/dev/sendkey.c` (Enter = Play on the launcher window, class GameNxApp), `tools/dev/minidump.py`
(crash registers + stack from ~/Documents/Marvel's Spider-Man 2/*.mdmp), `objdump -d --start-address`
on the 194 MB exe (~30 s per call), and the shim's `LAYOVER_D3D12_LOG=Z:\path` trace. The user sits at
the machine, presses Play/Continue when asked and reports "T-pose" or "animates" by eye; screenshots
from this session capture the wrong Space. Keep Steam running (the wineserver is up with msync OFF;
the launch script copies that). Each run costs 2-3 minutes.

Traps: the vramcap dxgi wrapper crashes the game (don't use; the shim's LAYOVER_VRAM_MB replaced it);
a `ps | grep` pattern that matches your own shell's command line kills your shell; a stray Enter at
the main menu hits Quit; the game's crash dialog needs `crs-handler.exe` killed too.

## State right now (written 2026-10-08 afternoon; see START HERE above for today)

- `layover` works end to end on this Mac (M4 Pro, 48 GB, macOS 15.7.9): setup, Steam sign-in,
  game download, controller detection, offline "flight" mode.
- Engine in use: `~/Library/Application Support/Layover/engines/sikarugir10.0_6` =
  Highball's default engine manifest `x64-sikarugir10.0_6-r19` (Gcenx Wine 10.0 Sikarugir build +
  Highball patches for msync/winemac/audio + Sikarugir Template runtime with D3DMetal 3.0 + Highball DXMT fork).
  `layover setup` assembles it from pinned, sha256-verified public GitHub assets.
- Verified with a mingw-built DirectX test program (`d3dtest`, not in repo): dxmt → "Apple M4 Pro" FL 11_0,
  d3dmetal → "AMD Compatibility Mode" + D3D12 device OK, wined3d → fake GeForce fallback.
- Steam signs in within ~15 s on this engine with NO web-helper wrapper. The wrapper (`wrapper/`) is kept
  as an opt-in (`layover config webhelper_wrapper on`) because the first engine needed it.
- Marvel's Spider-Man 2 (AppID 2651280, DirectX-12-only, 108 GB installed) **runs** as of 2026-10-08 13:35:
  the user saw the game on screen under D3DMetal after the two start-up fixes below (DX12 detection,
  D3DMetal identity). First start is slow (shader compile; D3DMetal caches under
  ~/Library/Caches/d3dm/Spider-Man2.exe). D3DMetal logs a few unsupported calls (pipeline-statistics
  queries, EnumerateMetaCommands, R32G32B32 typed buffers) that are harmless.
- Two older engine folders may still exist under `engines/` (`wine-staging-11.18`, `cx26.3`, ~2.3 GB);
  `layover setup` deletes them when Steam is not running.

## Next steps (as of 2026-10-08 afternoon; items 0-1 are done)

0. Spider-Man 2 T-pose: root cause found, fix blocked; see the section below for the two strategies.
   The d3d12 shim is installed by `layover setup`/every launch and inert unless games.2651280.env sets
   LAYOVER_MANAGED_MB / LAYOVER_VRAM_MB / LAYOVER_LOGPOINTS / LAYOVER_D3D12_LOG / LAYOVER_TSSHIM.
   Dev tools: tools/dev (run_in_prefix.py direct launch, sendkey.c, winlist.c, minidump.py).
1. Spider-Man 2 runs; next: play-test performance/stability, fps_cap, controller, offline mode.
   `./layover play "spider"` auto-detects DX12 → D3DMetal and restarts Steam with that renderer.
   - If Steam shows a "controller recommended" interstitial and the launch hangs, Highball's
     `SteamLaunchNotice.swift` documents a workaround: mark notices as seen in the user's
     `localconfig.vdf` under `UserLocalConfigStore/WebStorage` while Steam is closed.
   - If the game shows nothing: `./layover renderer "spider" dxmt` is not an option (DX12); try
     `./layover config fps_cap 60`, check `~/Library/Application Support/Layover/logs`, and
     Steam's own logs in the prefix under `Steam/logs`.
2. Xbox controller: user has not paired one yet. `./layover controller` / `--test`.
3. Pre-flight: `./layover flight --go` (closes Steam, flips WantsOfflineMode in loginusers.vdf for both
   Windows and Mac Steam, relaunches offline).
4. Nice-to-haves not done: single Dock icon / proper .app bundle, external-drive Steam library support,
   D3DMetal timestamp shim (Highball's `d3dmetal-tsshim`, needs `apd12.dll` patch), per-game launch
   without restarting Steam (Highball launches game exes directly with their own env).

## Hard-won facts (don't re-learn these)

- Renderer selection = `WINEDLLPATH_PREPEND` overlay dirs (CrossOver feature present in this build).
  Dropping DLLs into the prefix's system32 does NOT beat the engine's copy. Wine still needs a
  placeholder file in system32 for a builtin to be found at all.
- D3DMetal needs `CX_D3DMETALPATH` and DYLD fallback paths pointing at `renderers/d3dmetal/external`;
  the `*.so` next to its DLLs are symlinks to `libd3dshared.dylib` and must stay symlinks.
- Gcenx's "Game Porting Toolkit 3.0-3" binary is Wine 7.7; its D3DMetal shims import the old
  `ntdll.__wine_unix_call` and do not load on Wine 10/11. Current Steam does not boot on Wine 7.7.
- Highball's CrossOver-26.3 Wine 11 engine (`x64-crossover26.3-r23`): Steam's login window never
  appears (their notes call it an open Wine 11 problem). Networking there was fine; it is CEF.
- On plain WineHQ Staging 11.18, Steam's window is black unless steamwebhelper runs with
  `--disable-gpu --single-process` (wrapper) AND Steam is launched with `-noverifyfiles
  -nobootstrapupdate -skipinitialbootstrap -norepairfiles` (else it restores its own helper).
  Steam ignores `-cef-single-process` nowadays.
- Two Steam clients on one account → "Session Replaced" → installs fail with "no internet".
- The agent host app has no Screen Recording permission: `screencapture`/ScreenCaptureKit return the
  wrong Space or TCC errors. Verify via Steam's logs (`webhelper.txt` "WasHidden 0" = window shown,
  `connection_log.txt` "Logged On") and the user's eyes.
- Terminal.app lacks Files & Folders access to Documents; anything Layover needs at runtime must be
  copied under `~/Library/Application Support/Layover` (the wrapper exe is, see `tools/`).
- `brew install mingw-w64` (1.5 GB) is installed; use it for tiny Windows test programs.
- Spider-Man 2's second start-up dialog, "No installed graphics card has been detected ... monitor
  connected", is an OK/Cancel WARNING (MB_OKCANCEL; OK continues) from the game's "Querying GPU
  Driver Info" step: it builds PCI\VEN_xxxx&DEV_xxxx&SUBSYS_...&REV_.. from the DXGI adapter desc
  and looks for that device's driver entry in HKLM\System\CurrentControlSet (Enum\PCI →
  Control\Class\{4d36e968-...}\0000 → DriverVersion). Wine registers the real GPU there
  (VEN_106B&DEV_03F1 "Apple M4 Pro", DriverVersion 31.0.10.1000) while D3DMetal's DXGI reports
  VEN_1002&DEV_66AF "AMD Compatibility Mode", so the lookup fails. Fix: D3DMetal honours
  D3DM_VENDOR_ID / D3DM_DEVICE_ID / D3DM_DEVICE_DESCRIPTION (hex strings); Layover now sets them
  from system.reg (`registered_gpu()`, config `d3dmetal_identity` = apple|amd). With the Apple
  identity the game creates its device, loads Streamline/FidelityFX/XeSS and the PlayStation pad
  library and continues; the DirectX 12 check (D3D12CreateDevice at FL 11_0) passes either way.
  Found with WINEDEBUG=+relay (RelayInclude in HKCU\Software\Wine\Debug), objdump of the function
  around the MessageBoxW return address, and the exe's own log strings.
- shims/amd_ags is a replacement for AMD's AGS 6.1 runtime (builtin-signed, forced with
  WINEDLLOVERRIDES amd_ags_x64=b under D3DMetal). It was built while chasing the dialog; it was
  not the cause but it does make agsInitialize succeed (verified with a test exe) and is kept for
  the `amd` identity. D3DMetal writes its diagnostics to stderr as "[D3DMetal:LOG:...]" lines.
- Direct launches for debugging: put `steam_appid.txt` (2651280) next to Spider-Man2.exe and run
  the exe with `wine` under wine_env() while Steam is up; no Steam restart or cloud-sync click
  per iteration. Remove the file afterwards.
- One Steam-launched start (13:29) sat idle at 736 MB for 3+ minutes with no window, every thread
  parked in a wait, before data loading began; the next starts (direct and via Steam) reached 4 GB
  within 25 s. Not understood; if it recurs, `layover quit` and relaunch.
- Steam shows a "cloud sync failed" prompt for a game whose previous process was killed (every
  `layover quit` while a game runs); the next launch waits for a click on it.
- DX12 auto-detection must scan WHOLE executables: Spider-Man2.exe is 194 MB and its `d3d12.dll`
  import string sits at byte ~140 M. A 64 MB cap missed it, Steam started under DXMT, and the game
  showed "DirectX 12 support not detected ... Apple M4 Pro". The `D3D12/` Agility SDK folder and
  `*_dx12.dll` files are also treated as DX12 markers now. Scanning a half-downloaded game yields
  nothing, which is fine because unknown results are not cached.

- Spider-Man 2 writes its own log to `~/Documents/Marvel's Spider-Man 2/Marvel's Spider-Man 2.log`
  (the prefix's Documents is a symlink to the real ~/Documents). It records the adapter, every
  graphics setting, and a `[Render] Working set ... fps:` line once a minute. Read this before
  Layover's own logs: D3DMetal's stderr is empty on Steam-launched runs. The game's prefs live in
  `~/Documents/Marvel's Spider-Man 2/<steamid>/prefs-autosave.save` (binary; change them in-game).
- First play session (2026-10-08 13:36): menu 86 fps, then 30 → 10 → 10 → 22 → 39 → 43 fps per minute
  through the opening cinematic and first gameplay at the game's defaults (1728x1117 fullscreen,
  preset High, RT off, FSR "Dynamic" upscale with a 30 fps dynamic-resolution target, VSync on at
  120 Hz). ioreg showed the GPU at 83-99 % and one game thread pegged at ~98 % CPU: GPU-bound, with
  the render thread spinning. D3DMetal's shader cache (`$TMPDIR/../C/d3dm/Spider-Man2.exe/
  shaders.cache`, 255 MB after the session, bytecode/stage caches still growing at 13:42) was
  being filled the whole time, so the first run of any scene also stalls on pipeline compiles.
  Fixes are in-game: preset Medium, fixed FSR Quality instead of Dynamic, dynamic-res target off or
  60, VSync off (or `layover config fps_cap 30` for even pacing via D3DM_MAX_FPS).
- The game logs `[NxStorage] DirectStorage initialization failed` (dstorage.dll, after "Graphics
  device supports GPU decompression") and falls back to Win32 I/O + CPU decompression under
  Rosetta. Not diagnosed yet; a candidate cause for streaming hitches/pop-in. D3DMetal also
  reports "Is UMA: No" and no tiled resources.
- D3DMetal 3.0 env knobs (from `strings` on the framework): D3DM_ALLOW_HOOKING, D3DM_BOUNDS_CHECK,
  D3DM_DEVICE_DESCRIPTION/ID/REVISION/SUBSYS, D3DM_VENDOR_ID, D3DM_DXIL_PROCESS_DEBUG_INFORMATION,
  D3DM_ENABLE_ASYNC_COMMIT, D3DM_ENABLE_METALFX, D3DM_NVNGX_PATH, D3DM_EXE_OVERRIDE,
  D3DM_FLUSH_POS_INF_TO_NAN, D3DM_FORCE_RTZ_TEXWRITE, D3DM_IGNORE_D3D11_RENDER_BARRIERS,
  D3DM_LOD_BIAS, D3DM_MIN_LOD_CLAMP, D3DM_MULTITHREADED_INTERFACE_ENABLE, D3DM_NO_WINDOW,
  D3DM_NOT_IMPLEMENTED, D3DM_POSITION_INVARIANCE, D3DM_RETAIN_REFERENCES, D3DM_SAMPLE_NAN_TO_ZERO,
  D3DM_SHOW_HUD_STATS, D3DM_SUPPORT_DXR, D3DM_WAIT_ON_RESET. Untested except the identity ones;
  D3DM_SHOW_HUD_STATS and D3DM_ENABLE_METALFX (+ D3DM_NVNGX_PATH, DLSS→MetalFX?) are the ones to try.

## Spider-Man 2 T-pose: ROOT CAUSE FOUND (2026-10-08 ~16:30, second session)

Symptom: skinned characters stuck in their bind pose under D3DMetal (all of them on every launch by
the end of the first session; intermittent at first; CodeWeavers' tip page says switching suits
brings animation back).

### Cause
The game (Nixxes/Insomniac engine, build v2.810.0.0) creates ONE 2046 MB default-heap buffer, its
"ManagedBuffer" pool (vertex/index/skin data, joint remaps ...), and at start-up creates typed
buffer views over the WHOLE pool: SRVs R32G32B32A32_UINT, R8G8B8A8_UNORM, R16G16B16A16_SINT,
R16G16B16A16_FLOAT, R10G10B10A2_UNORM, R32_UINT, R32G32_UINT, a RAW view, and UAVs R32_UINT,
R16_UINT, R32G32B32A32_UINT (shim log, run1). A typed buffer is a Metal texture buffer, whose width
is capped at 2^28 = 268,435,456 elements. The 4-byte views over 2046 MB have 536 M elements and the
R16_UINT UAV 1073 M, so D3DMetal clamps them ("Texture buffer size larger than device limit,
limiting size") to the first 1 GB (512 MB for R16). Any mesh whose vertex data the game's
sub-allocator places above the clamp reads zeros for its RGBA8 weights/indices and RGB10A2
normals -> bind pose. Allocation placement explains the intermittency and the suit-switch cure.
A/B with the user's eyes: pool 2046 MB -> menu characters T-pose; pool 1022 MB -> they animate.

### Fix mechanism (works; stability still open, see below)
`shims/d3d12shim/d3d12.c` = our d3d12.dll in front of D3DMetal's, derived from Highball's tsshim
(same export forwarding + in-place vtable patching of ID3D12Device / command list / queue; the
timestamp serving is kept behind LAYOVER_TSSHIM=1). With LAYOVER_MANAGED_MB=<n> it rewrites the
game's named-budget table in memory before the pool is created. Facts about that table:
- The size comes from `D3DBufferManager` looking up "ManagedBuffer" (string at 0x145d63210) via a
  CRC32-keyed table at exe+0xc3d9838: entries 0x20 bytes {name ptr @0, ?, hash @0xc, value @0x10,
  shared ptr @0x18}; count at table+8; the table pointer may be stored as a negative offset relative
  to the table (the game's accessor at 0x14309ef30). Only two code sites reference the name
  (0x142c5aea0 pool creation, 0x142c59ed5 the [mgr+0xbb4]!=0 re-read path); no other hard-coded
  2046 MB in .text. Other budgets seen: TextureAlloc 2858, AssetHeap 1548, InitAllocator 1050,
  XMemGpuWC 2750, ModelSkinMatrixBuffer 32, Physics 512 (dump in the shim log).
- The shim patches at D3D12CreateDevice (also retried from CreateCommandQueue/Signature/QueryHeap),
  only in Spider-Man2.exe, only when the entry's name string is "ManagedBuffer"; it refuses values
  outside 256..2046 MB. With 1022 the heap is 1022 MB and every 4-byte view has 267,911,168
  elements (< 2^28); the R16_UINT UAV is still clamped at 512 MB.
- `layover` installs the overlay (renderers/d3d12shim/wine: d3d12.dll + d3d12_d3dmetal.dll copy of
  D3DMetal's + x86_64-unix/d3d12_d3dmetal.so symlink + system32 placeholder) via
  install_d3d12_shim() and sets WINEDLLOVERRIDES d3d12=b;d3d12_d3dmetal=b plus GAME_FIXES env
  (LAYOVER_MANAGED_MB=1022) whenever D3DMetal is the renderer (config `d3d12_shim`).

### Where it stands (17:15): fix mechanism proven, full fix blocked by a hardware limit
Runs with the user watching (pool size via LAYOVER_MANAGED_MB; "system-memory mode" = LAYOVER_VRAM_MB=2048,
which makes the engine print "Managed Buffer Location: System Memory", put the pool in a CPU-visible
custom heap and create a SEPARATE 120 MB "Managed UAV buffer" for GPU-written data, so the R32_UINT /
R16_UINT UAVs then fit):

| pool | GPU-write UAVs | save load | characters |
| 2046 (stock) | on the pool, clamped | fine | T-pose |
| 1535 | on the pool, clamped | fine | T-pose |
| 1022 / 1024 (also with Very Low LOD, also system-memory mode) | fit | crash 10-30 s in (3x same site) | animate (menu) |
| 2046, system-memory mode | separate, fit | fine, 1-3 min of play | T-pose |
| 4092, system-memory mode | separate, fit | fine | T-pose (8-byte views now clamped too) |

Conclusions:
- The T-pose comes from the skinning INPUT side: a 4-byte typed SRV over the pool (RGBA8 weights/
  indices, RGB10A2 or R32_UINT; the engine's view names are MainVBPosView/MainVBNrmTanView/
  MainColorVBView/MainPaintVBView/GlobalManagedBufferRaw; SkinVBPosView/SkinVBNrmTanView are the
  skinned outputs). Static geometry renders fine above 1 GB, so it is fetched raw or through 8-byte views.
- The pool cannot be <= 1 GB: with 1024 the shim's high-water tracker shows the pool fully spanned at
  the main menu and the city load then corrupts memory (crash at exe+0x2942416 in a joint-remap builder
  reading a skeleton object full of 0xAAAA/0x5556 vertex-like data, or exe+0x3081a60 in a binary search
  over a garbage table). No OOM text reaches the game log: the allocator's failure branches print
  through 0x143084b40 ("D3DManagedBufferAuditPrintReport disabled."), not the log file.
- Metal's 2^28-element texture-buffer limit is HARDWARE: with -[MTLTextureDescriptorInternal
  validateWithDevice:] swizzled to a no-op, a 2^29-wide texture buffer is created but reads above
  element 2^28 return 0 and widths that are not a power of two break in-range reads too (scratch
  mtltest/texbuf.swift). D3DMetal queries -[MTLDevice maxTextureBufferWidth] (268435456) in
  D3DMDevice::GetTextureBufferSizeLimit and clamps in D3DMBuffer::GetView. The D3DMetal binary HAS
  symbols (nm works): IRCompilerSupportRGB32TypedBuffers / IRCompilerSupportUnAlignedTypedBuffers
  are Apple shader-converter options; no generic "typed buffer via raw loads" emulation exists.
- The game's named budgets are NOT derived from the DXGI video-memory figures (same table with a 4 GB
  cap). The in-game LOD/crowd/hair settings do not shrink the pool need below 1 GB.

### What a full fix needs (pick one)
1. Steer the typed-read data into the first 1 GB of a 2046 MB pool: the engine's D3DBufferManager
   allocates per request with a DXGI_FORMAT and a name (AllocateBuffer(D3DHeapAlloc*, DXGI_FORMAT,
   size, data, name, DataCopy, MemoryLocation)); AllocSmall (0x142c59720) takes a request struct
   {mgr, preferred subheap ptr, size ptr, align ptr}: < 64 KB -> small region at mgr+0x540 (when
   [mgr+0xbb9]), else mgr->vtbl[+0x30] (carve from the pool), else the subheap list [mgr+0xb78]/
   [mgr+0xb80]. Subheaps are created by 0x142c5a0d0 -> 0x142c5b3b0(mgr, subheap, size, flags)
   (failure logs "D3D Managed Buffer was unable to allocate %d bytes for SubHeap"). If 4-byte-typed
   allocations use their own subheap class, pre-creating that class's subheaps at init (low offsets)
   would pin them under 1 GB. Use the shim's logpoints (LAYOVER_LOGPOINTS=rva,rva; LAYOVER_LOGPOINTS_MAX)
   to log rcx/rdx/r8/r9 and the 5th stack arg as a string at those entries first.
2. Move the typed window instead of the data: patch D3DMetal's GetView so an oversized view's texture
   starts at (size - 1 GB) and the descriptor's textureViewOffsetInElements wraps negative (the
   converter adds it to the index). Covers [1 GB, 2 GB) only; content streamed into holes below 1 GB
   would T-pose again, so it needs (1) anyway.
3. Ask Apple: D3DMetal needs typed buffer views above 2^28 elements emulated through raw loads.

### Tooling built this session (scratchpad tools/, disposable; the shim source is in the repo)
- tools/run.py: direct launch of any exe in the prefix with D3DMetal + the shim; --env K=V; it copies
  the running wineserver's WINEMSYNC (Steam was started with msync off at 13:53, so a mismatched
  launch fails with "msync_init Failed to open msync shared memory").
- The game shows a LAUNCHER window first (class GameNxApp, 792x447, idle in NtUserWaitMessage until
  Play). tools/sendkey.exe presses keys via SendInput inside Wine (needs the window foreground;
  `--focus GameNxApp` + SetForegroundWindow did not find the fullscreen window); Enter = Play.
  A stray Enter at the main menu once hit "Quit".
- tools/winlist.exe lists visible Wine windows (class/title/children) - the way to see dialogs.
- `screencapture` captures the wrong Space when the game is fullscreen; `osascript` key events are
  not authorized for this host app. The user sits at the machine and reports by eye.
- Minidumps (~/Documents/Marvel's Spider-Man 2/*.mdmp) parse with a 40-line python (streams 4/5/6)
  for registers + return addresses; objdump -d --start-address on the 194 MB exe takes ~30 s.
- shims/vramcap (dxgi wrapper) DOES reach the game but the game then crashes at Play inside Wine's
  RtlVirtualUnwind2 (ntdll+0x38314) whenever it is loaded. Superseded: the d3d12 shim's
  LAYOVER_VRAM_MB patches D3DMetal's shared IDXGIAdapter vtable in place at DLL load (the game resolves
  CreateDXGIFactory dynamically, so IAT hooks miss) and works.
- Logging mode of the shim (LAYOVER_D3D12_LOG=<win path>, LAYOVER_D3D12_VERBOSE=1): feature
  queries (hex), pools, views >= 2^24 elements or RGB32, pipelines (failures), command signatures,
  ExecuteIndirect, 5-second counters. Findings from it: no PSO failures, no mesh shaders, no
  stream PSOs; the RGB32 typed SRV is an 8 MB buffer (699,050 x float3), unrelated; command
  signatures are plain DRAW/DRAW_INDEXED/DISPATCH; timestamp heap 1 M entries, frequency 60.

## Useful references

- Highball (MIT): github.com/gauthierpiarrette/highball — `spike/engines/*.json` manifests,
  `Sources/HighballKit/Bottle.swift` (env construction), `SteamRestart.swift`, `SteamLaunchNotice.swift`.
- notpop/steam-on-m1-wine (MIT): the web-helper wrapper source and Steam-on-Wine notes.
- DXMT: github.com/3Shain/dxmt (wiki "Installation Guide for Geeks"), dxmt.report for per-game issues.
- Sikarugir engines: github.com/Sikarugir-App/Engines releases; runtime: github.com/Sikarugir-App/Wrapper.
