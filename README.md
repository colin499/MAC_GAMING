# ✈ Layover

Play Windows Steam games on your Apple Silicon MacBook, including offline on a plane,
with an Xbox controller. Our own launcher, built from free and open components.
No CrossOver, no subscriptions, nothing needs an admin password.

## What it is made of

| Piece | What it does | Source |
|---|---|---|
| Wine 10.0 (Sikarugir build by Gcenx) + Highball's msync, focus and audio fixes | Runs x86_64 Windows programs on macOS via Rosetta 2 (LGPL) | github.com/Sikarugir-App/Engines, github.com/gauthierpiarrette/highball-engine |
| DXMT (Highball fork) | Translates Direct3D 10/11 to Metal; what most games use | github.com/3Shain/dxmt |
| D3DMetal 3.0 | Apple's Direct3D 11/12 → Metal, from the Game Porting Toolkit; needed for DirectX-12-only games. Non-commercial license. | shipped in the Sikarugir runtime bundle |
| Runtime bundle | GStreamer (video), MoltenVK, gnutls and friends | github.com/Sikarugir-App/Wrapper |
| Windows Steam client | Downloaded from Valve and installed into the Wine prefix | steampowered.com |
| AMD AGS replacement (`shims/amd_ags/`) | 100 KB stand-in for AMD's `amd_ags_x64.dll`. D3DMetal poses as an AMD GPU, so games that bundle AGS (Spider-Man 2, other Nixxes ports) call it; the real one needs AMD's driver and fails, which the game reports as "No installed graphics card". Installed into the D3DMetal overlay and forced with `WINEDLLOVERRIDES amd_ags_x64=b`. | Layover's own, against AMD's MIT header |
| Web-helper wrapper (`wrapper/`, optional) | 150 KB shim that starts Steam's Chromium UI in single-process mode; needed on plain WineHQ builds, off by default on this engine (`layover config webhelper_wrapper on`) | from notpop/steam-on-m1-wine (MIT) |

Everything is installed under `~/Library/Application Support/Layover`.
Delete that folder (or run `layover uninstall`) and it is gone.

## Quick start

```bash
cd ~/Documents/BRAIN_FOOD/MAC_GAMING
./layover setup        # one time, needs Wi-Fi: ~440 MB of downloads, about two minutes to install
./layover steam        # opens Windows Steam; first launch self-updates (1–3 min) then shows sign-in
```

**No Terminal needed after setup:** `./layover app` (setup does this too) puts **Layover.app** in
`~/Applications`. Double-click it, or Cmd-Space → "Layover": a library window (app/LayoverApp/*.swift, AppKit,
compiled into the app by `layover app`) shows every game you own on Steam as cover art, installed or not, with
Install / Play / Update / Remove buttons, download progress, size on disk, free disk space, a compatibility
verdict per game, search, filters (All / Installed / Not installed), and a detail pane with per-game launch
settings (renderer, fps cap, retina, MetalFX) and Layover's recommended-settings profile. The status bar shows
Steam's state and account, and has the Flight mode switch. Arrows move, Enter plays or installs, Delete removes,
Cmd-F searches, Cmd-R refreshes. Install and Remove go through Steam, which asks you to confirm in its own window;
the app keeps polling Steam's files and updates the tile as the download runs. Drag the app to the Dock to keep
it there. If the window cannot be built (no Swift compiler) the app falls back to a plain list dialog.
`Layover.command` still opens the text menu in Terminal. `./layover app --snapshot out.png` renders the window
to a PNG without showing it (how an agent session checks the UI; `--mock`, `--select`, `--pending` exist too).

Where the list comes from: Steam's own local caches in the Wine prefix (`appcache/packageinfo.vdf` = your
licenses, `appinfo.vdf` = names/types/launch entries, `librarycache/` = art), so no API key is needed; an
optional `layover config steam_api_key <key>` adds the Web API's exact list (`layover library --refresh`).

Sign in to Steam, install games as usual (they download into the Wine prefix),
then:

```bash
./layover library               # everything you own: installed or not, size, renderer, compatibility
./layover games                 # what is installed (Windows prefix + native Mac Steam)
./layover play "elden ring"     # launch by name or AppID (applies the game's profile the first time)
./layover install 1245620       # start a download by AppID or name (Steam asks where to put it)
./layover remove "fallout 4"    # uninstall through Steam (it asks to confirm)
./layover compat "elden ring"   # will it run? DirectX version, anti-cheat, Steam Deck rating, ProtonDB tier
./layover profile "fallout 4"   # Layover's recommended settings for a game (--apply / --reset)
./layover covers --fetch        # cover art for the library window (the app also fetches on its own)
```

**From purchase to playing:** buy the game in Steam (or `layover store <appid>`), open Layover.app, press
Install on its tile, confirm Steam's dialog, watch the download, press Play. The first launch applies the game's
profile if Layover has one (Spider-Man 2 and Fallout 4 today; `PROFILES` in `layover`: settings, INI edits,
notes, keyed by AppID or launch-exe pattern), the renderer is picked from the game's DirectX version, and
`layover compat` tells you beforehand whether it is worth downloading: games with kernel anti-cheat (Easy
Anti-Cheat, BattlEye, Vanguard) are marked "Won't run", DirectX 9-only games "Likely issues" (no DX9 path yet).

To run `layover` from anywhere: `ln -s ~/Documents/BRAIN_FOOD/MAC_GAMING/layover /opt/homebrew/bin/layover`

## Before a flight

Steam's offline mode only works for games that have already been launched once
online (that caches the license, config and shaders). So, while you still have Wi-Fi:

```bash
./layover flight               # checklist: login remembered, games ready, controller, battery, disk,
                               # days since the last restart, memory headroom + big background apps, Low Power Mode
./layover flight --go          # switches Steam to offline mode and launches it
```

The machine checks come from the 2026-10-24 session (Spider-Man 2 fell from 60 to 2 fps in one second during a
cinematic): the Mac had been up 48 days and background apps (Zoom, Chrome, WhatsApp, Spotify, Claude...) had
28 of the 48 GB before the game started. Restart the Mac the day of the flight and quit what the checklist
lists. Battery (the checklist prints the hours for your battery as it is today): Spider-Man 2 draws about
59 W at the 40 fps battery cap and 46 W at 30 (`./layover config battery_fps_cap 30`), Fallout 4 about 38 W at 40
and 62 W at 60, with the screen at half brightness. On an 88 Wh charge that is about 1.5 h, 1.9 h and 2.3 h.
An app that keeps a CPU core busy in the background costs play time; the checklist names those too.

`flight --go` closes Steam if it is open, flips the saved *WantsOfflineMode* flag for
both Windows Steam and native Mac Steam, and starts Windows Steam offline.
After landing: `./layover flight --online` (or Steam menu → Go Online).

Without a Terminal: Layover.app's menu has **Flight mode** and **Back online**. Pick
Flight mode while you still have Wi-Fi (it closes Steam and flips the offline flag), then pick the game
as usual at the gate or in the air. If you forget, Windows Steam shows "Couldn't connect" with a *Start
in Offline Mode* button when it starts; that works too as long as the login is remembered.

## Xbox controller

```bash
./layover controller           # detect; prints pairing steps and opens Bluetooth settings
./layover controller --test    # live button/stick test (uses Apple's GameController framework)
```

* **USB-C cable**: just plug it in. macOS 15 has a native driver; approve the prompt
  the first time. Charges the pad too.
* **Bluetooth**: hold the Pair button until the Xbox light flashes fast, then
  System Settings → Bluetooth → Connect. Bluetooth is allowed on planes.
* Inside Windows Steam: Settings → Controller → enable Xbox controller support.
  Steam Input then handles mapping for every game.

## Graphics backends

```bash
./layover renderer                        # show the choices and per-game settings
./layover renderer default auto           # auto | dxmt | d3dmetal | wined3d
./layover config d3dmetal_identity apple  # apple (default) | amd | nvidia: what D3DMetal calls the GPU
./layover renderer "cyberpunk" wined3d    # force one game (Steam restarts if needed)
```

`auto` (the default) looks at each installed game's executable: DirectX 12 games get
D3DMetal, everything else gets DXMT. When Steam is launched without naming a game, it runs
with D3DMetal if any installed game needs it, so launching from Steam's own UI works for
all of them. The renderer is chosen when Steam starts; `layover play` restarts Steam
automatically if a game needs a different one. If a game shows nothing or crashes on
launch, try the other Metal renderer first, then `wined3d`.

Under D3DMetal the GPU is reported as the adapter Wine registered in the prefix (vendor 0x106B,
"Apple M4 Pro") rather than D3DMetal's stock "AMD Compatibility Mode". Spider-Man 2 cross-checks
the DXGI adapter against the registry's display-adapter driver entry and otherwise stops with
"No installed graphics card has been detected"; the Apple identity makes that lookup succeed.
`./layover config d3dmetal_identity amd` restores the AMD identity for games that insist on a
known desktop vendor (Layover's AGS replacement then stands in for AMD's driver library).

**DLSS on MetalFX.** `./layover game "spider-man 2" d3dmetal_identity nvidia` reports the GPU as an NVIDIA card
and sets `D3DM_ENABLE_METALFX=1`, so the game offers DLSS and D3DMetal runs it on Apple's MetalFX temporal
upscaler instead of FSR. Two things Layover does for this identity: it links `renderers/d3dmetal/external/wine`
to `../wine` (this Wine build checks `nvngx.dll`'s signature at CrossOver's path; without the link DLSS start-up
fails with `NVSDK_NGX_Result_FAIL_FeatureNotSupported`), and the d3d12 shim writes an NVIDIA display-adapter
driver entry into the prefix registry as the game starts (`LAYOVER_GPU_REG`; Wine drops foreign display entries
whenever it rebuilds its device list; without the entry Spider-Man 2 shows "No installed graphics card" and an
old-driver warning). In Spider-Man 2 the upscaler is the registry value `UpscaleMethod`
(2 = DLSS, 3 = FSR) or Display settings in the game. `d3dmetal_identity default` goes back to FSR.

Other settings (`./layover config`): `msync` (faster sync, on), `metal_hud` (FPS overlay), `fps_cap`
(see "Heat" below), `advertise_avx` (some engines refuse to start without it, on), `retina` (see below),
`steam_overlay` (off: Steam's in-game overlay is kept out of games, see below),
`steam_args` (extra flags for steam.exe).

## Heat, noise and battery

A 2024 AAA game on a laptop is going to be warm; what Layover can do is stop the *wasted* work:

* **`./layover config fps_cap 60`** (set by default on this Mac). DirectX 12 games under D3DMetal get
  the cap from Layover's own d3d12 shim, which paces the swapchain's Present to a fixed grid (D3DMetal 3.0
  has no cap of its own, and the game's VSync only ties it to the 120 Hz panel). Verified in Spider-Man 2:
  loading and menus that ran at 100+ fps now sit at exactly 60. It takes effect at the next game launch,
  no Steam restart. `0` turns it off. DirectX 11 games get the same number through DXMT's limiter.
* **Battery saver** (on by default; `./layover config battery_saver off`). On battery the cap drops to
  `battery_fps_cap` (default 40; `./layover config battery_fps_cap 30` for the longest play time), and it
  follows the power source live: plug in or unplug mid-game and the cap changes within 5 seconds, no
  restart. A game profile can also carry lighter graphics settings for battery; Spider-Man 2's sets FSR
  Performance and Medium shadows at launch on battery and puts your own values back at the next launch on
  the charger. Measured on this Mac in Spider-Man 2 (95 Wh battery): the user's settings uncapped drew
  about 95 W (one hour); battery saver at 40 fps 56-62 W (about 1.5 h); at 30 fps 44-47 W (about 2 h).
* **Fence-wait relief** (on by default, shim knob `LAYOVER_FENCE_SLEEP=0` turns it off): Spider-Man 2's
  render thread polls a GPU fence in a tight loop about a dozen times per frame while it waits for the
  GPU, which pegged a whole CPU core at all times. After 0.3 ms of polling the shim blocks on the fence's
  own completion event instead, so the thread wakes exactly when the GPU gets there. Measured at the main
  menu over six runs: that thread 97 % -> about 20 % of a core, the whole game about one core less,
  frame rate unchanged (26-32 fps with and without; the scene itself drifts that much).
* **In the game's settings** is where the real heat lives: Spider-Man 2 at 3456x2160 with FSR *Quality*
  renders 2304x1400 internally and is GPU-bound at 25-35 fps, i.e. the GPU is flat out. FSR *Balanced* or
  *Performance* (render ~1700x1080 or ~1150x720) is the biggest lever; Medium preset next. Dynamic
  resolution with a target of 60 also works. Lower render work = less heat *and* smoother play.
* **Steam itself** costs about a quarter of a core in the background (its Chromium UI keeps
  animating). In Steam: Settings → Library → *Low Performance Mode*, and Interface → turn off smooth
  scrolling and GPU rendering (GPU rendering is already off via `-cef-disable-gpu`).

**Sharper picture (`./layover config retina on`, the default is off):** games then see the
MacBook's full 3456x2234 panel instead of the 1728x1117 "looks like" size, and Steam is started
with 2x UI scaling so its window stays readable. Applied at the next launch (Steam restarts by
itself if it was started with the other setting). Once in the game, pick the native resolution in
its display settings and use its upscaler (FSR/XeSS Balanced or Performance): the game then
renders around 1728x1117 internally, as before, but the HUD, text and the final image are output
at the panel's real resolution. Running a 2024 AAA game at 3456x2234 *without* an upscaler is too
much for this GPU.

**Per-game settings (`./layover game <game> <key> <value>`):** `renderer`, `fps_cap`, `retina`,
`metalfx`, `metal_hud`, `msync`, `steam_overlay` and `env KEY=VALUE` override the global settings for
one game; `./layover game <game>` shows them, `default` as the value removes one. `layover play`
restarts Steam when the game needs settings Steam was not started with (renderer, retina, DXMT
environment). **`metalfx` is the upscaler for DirectX 11 games that have none of their own:** DXMT
renders at the resolution the game asks for and MetalFX spatial upscaling enlarges only the output by
that factor. With `retina off` and `metalfx 2`, a game set to 1728x1117 borderless fills the panel
with a 3456x2234 MetalFX image at a quarter of the GPU work. Fallout 4 is set up this way (its own
prefs: 1728x1117 borderless, god rays off, High shadows; the launcher's Ultra preset at 3456x2234
played laggy and glitchy, 2026-10-11).

**Steam overlay (`steam_overlay`, on):** leave it on. Steam Input needs the overlay DLL inside the
game to know the game is in front; with it blocked, Steam hands the controller to its desktop
profile every few seconds and the game gets no input at all. What *does* steal the controller is
anything that takes macOS focus away from the game window: the Xbox button on the pad (macOS opens
Launchpad or Game Center for it), Shift+Tab (Steam's overlay), or clicking outside the game. The
game then sits paused with the picture still updating, which looks like a freeze; bring the game
window back to the front to continue.

## Spider-Man 2 fixes that build themselves

Three rendering bugs in this game come from one D3DMetal limit (a typed view of a buffer stops at 1 GB of
the game's 2 GB mesh pool): characters in a T-pose, the symbiote stall, and mid-distance city blocks drawn
as a flat plane without streets or buildings. Layover fixes all three. The last one needs rewritten copies
of some of the game's shaders; `layover play` builds them from the game's files with Microsoft's shader
tools (`tools/dev/build-dxc.sh`, once) and rebuilds after a game update. `./layover shaderfix --status`
shows the state; `./layover shot` saves a frame from inside the game.

## Honest limitations

* **Anti-cheat multiplayer games** (EAC, BattlEye, Vanguard) will not run. Nothing on macOS fixes this.
* **After the Mac sleeps**, Steam takes a minute to reconnect. `layover play` (and Layover.app) now
  waits for it to be logged on before asking for a game, because a launch requested earlier makes
  Steam's controller-config sync fail and it then sits on a "Launching..." dialog behind everything.
  If that still happens, click the dialog in Steam's window (or pick "Open Steam" in Layover.app).
* **A game update** (Spider-Man 2 patches) changes the executable; the shim checks the exe's build
  stamp and turns its game-specific patches off instead of patching the wrong code. Characters would
  T-pose again until the shim is updated for the new build (see HANDOFF.md).
* **Spider-Man 2's symbiote scenes** (Harry's or Venom's tendrils) glitch and drop to 2 fps until the
  pool fix is on: D3DMetal on M1-M4 loses typed buffer writes past 1 GB of the game's mesh pool, so the
  tendrils are drawn from garbage. The shim's pool fix (`shims/d3d12shim/pool_fix.c`, after
  macprotips/SpiderMan2Fix) makes those views raw and swaps the four shaders involved for raw-access copies
  built from your own copy of the game: run `tools/dev/build-dxc.sh` once (Microsoft's shader tools, 30-60
  min) and then `layover sm2-shaders`. `layover flight` says whether the shaders are built.
* **Performance** is below a Windows PC. DX11 games through DXMT are generally good on an M4 Pro;
  DX12 games vary a lot.
* **Steam's UI** runs with GPU rendering off (`-cef-disable-gpu`), so store pages are a bit
  slower than on Windows; games are unaffected. If the Steam window ever comes up black, turn
  on the single-process wrapper with `./layover config webhelper_wrapper on` (then Steam's
  self-verification is skipped so the wrapper survives; use `./layover update-steam` for updates).
* Apple has said Rosetta 2 goes away after macOS 27. Everything here needs Rosetta.
  (That is also true of CrossOver, Whisky and every other Wine-based option.)

## Troubleshooting

```bash
./layover doctor      # health check
./layover check <game>  # start the game, watch its first minute for message windows and errors, close it again
./layover logs        # newest log (launch or per-run d3d12 shim); Steam's own logs are in the prefix under Steam/logs
./layover kill        # close running games cleanly, then stop Steam and everything in the Windows prefix
./layover update-steam  # let the Steam client update itself, then re-install the wrapper
./layover winecfg     # Wine's settings window (drives, audio, Windows version)
./layover setup --reinstall
```

**A game stutters or stalls:** every `layover play` starts a watchdog next to the game. It keeps the display
awake (Wine games never tell macOS they are busy; a long cinematic with no input used to let the screen
sleep), writes a health line every minute to `logs/watch.log` (fps, the game's memory, free memory, battery,
CPU throttling) and, when the shim's frame rate collapses below 8 fps after the game ran at 20+, saves a
3-second `sample` of the game plus memory/thermal state to `logs/stall-<time>.txt` and posts a
notification. The shim itself logs a `frame:` line every 5 s (time per frame inside Present,
ExecuteCommandLists and fence waits) and a `STALL`/`RECOVERED` line with host memory and the game's working
set. Send those two files along when it happens.

**A game gets slower the longer you play on the charger:** look at the battery. A charger or cable that
delivers less than the game draws lets the battery empty while it says "charging", and near empty the Mac
slows down (Spider-Man 2 went from 45 to 20 fps at 6 %). The watchdog posts a notification when the battery
has fallen 5 points while plugged in; use the 140 W charger with its own cable, or lower the frame cap.

**After changing a setting or the shim:** `layover check <game>` starts the game, waits for its process and
window, reads what the game's own log says about its start (for Spider-Man 2: graphics driver found, upscalers
set up, DLSS not failed), reports any message window with its text, and closes the game again (Steam too, if it
was not running before). It never loads a save.

Compatibility lookups: codeweavers.com/compatibility (same Wine code), applegamingwiki.com,
and dxmt.report for DXMT-specific game notes.

## Layout

```
layover            the command (Python 3, no dependencies beyond macOS); `library --json` is what Layover.app reads
layoverlib/        its code, one module per subject: core (constants, config, messages), wineenv (the Wine
                   environment, registry, engine), steamdata (Steam's files, library, covers), compatcheck,
                   gameprofiles, shaderfix, watchdog (`layover watch`), commands, macapp (Layover.app),
                   startcheck (`layover check`), cli (the argument parser). A name from another module is
                   written module.NAME; the `layover` file re-exports every name for the scripts in tools/dev
app/LayoverApp/    the library window (Swift, AppKit; `layover app` compiles it into ~/Applications/Layover.app);
                   fixtures/ holds saved library documents for `LayoverApp --mock ... --snapshot`
wrapper/           steamwebhelper wrapper: prebuilt .exe plus C source (rebuilds with brew's mingw-w64)
shims/amd_ags/     AMD AGS replacement DLL: prebuilt .dll plus C++ source and AMD's header (make rebuilds it)
shims/d3d12shim/   our d3d12.dll in front of D3DMetal: Spider-Man 2 T-pose fix (sm2_skin.c), pool fix (pool_fix.c:
                   typed pool views -> raw + rewritten shaders, fixes the symbiote), frame limiter, fence spin-wait
                   relief, frame timing + stall detector, optional D3D12 trace. `make` rebuilds it; every launch deploys it
tools/sm2shaderfix/ the shader rewriter behind `layover sm2-shaders` (C, from macprotips/SpiderMan2Fix, public domain)
tools/dev/         agent tooling: drive the game unattended, disassembly helpers, minidump reader
Layover.command    double-click launcher for the menu
~/Library/Application Support/Layover/
  engines/sikarugir10.0_6/  engine/ (Wine), frameworks/ (runtime), renderers/ (dxmt, d3dmetal)
  prefixes/steam/  the Windows environment; games live in drive_c/Program Files (x86)/Steam/steamapps
  downloads/       cached archives (checksums pinned in `layover`)
  logs/            launch logs (steam-*), per-run d3d12 shim logs (d3d12-*), app.log (Layover.app); the 20 newest are kept
                   watch.log (game watchdog health lines), stall-*.txt (process sample + memory/thermal state at a stall)
  cache/           parsed Steam app info + licenses (appinfo.json, packageinfo.json), compat/<appid>.json verdicts
  covers/<appid>/  cover art fetched from Steam's CDN (capsule.jpg, header.jpg, hero.jpg)
  config.json      your settings
```
