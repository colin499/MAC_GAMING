#!/usr/bin/env python3
"""
Layover - play Windows Steam games on an Apple Silicon Mac, even at 30,000 ft.

Our own launcher built on free, open components:
  * Wine 10.0 (Sikarugir build by Gcenx, with Highball's msync/focus/audio fixes),
    runs x86_64 Windows apps under Rosetta 2
  * DXMT       Direct3D 10/11 -> Metal (Highball fork of 3Shain/dxmt)
  * D3DMetal   Apple's Direct3D 11/12 -> Metal from the Game Porting Toolkit
               (non-commercial license; shipped inside the Sikarugir runtime bundle)
  * Windows Steam client installed inside a Wine prefix

Everything lives in ~/Library/Application Support/Layover. Delete that folder
to uninstall completely. No sudo, nothing touches /usr or /Library.

Usage:  layover <command> [options]      (run `layover help` for the list)
"""

import hashlib
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request

# Layover.app starts this script with a short PATH (no /usr/sbin), and system_profiler, ioreg and sysctl
# live there: without them `flight --set-offline` died in the controller check before it reached the switch.
for _d in ("/usr/sbin", "/sbin"):
    if _d not in os.environ.get("PATH", "").split(":"):
        os.environ["PATH"] = os.environ.get("PATH", "") + ":" + _d

APP_NAME = "Layover"
VERSION = "0.1.0"

HOME = os.path.expanduser("~")
ROOT = os.path.join(HOME, "Library", "Application Support", APP_NAME)
CACHE = os.path.join(ROOT, "downloads")
ENGINES = os.path.join(ROOT, "engines")
RENDERERS = os.path.join(ROOT, "renderers")
PREFIX = os.path.join(ROOT, "prefixes", "steam")
LOGS = os.path.join(ROOT, "logs")
SHOTS = os.path.join(LOGS, "shots")
CONFIG_PATH = os.path.join(ROOT, "config.json")
TOOLS = os.path.join(ROOT, "tools")
SM2_SHADER_DIR = os.path.join(TOOLS, "sm2-shaders")   # the d3d12 shim's pool fix: rewritten Spider-Man 2 shaders (layover sm2-shaders)
DXC_DIR = os.path.join(TOOLS, "dxc")                   # Microsoft's shader tools built by tools/dev/build-dxc.sh
HERE = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))   # the repo folder (this file is layoverlib/core.py)
SCRIPT = os.path.join(HERE, "layover")                              # the command itself, for starting ourselves again

# Pinned components, taken from Highball's engine manifest x64-sikarugir10.0_6-r19
# (github.com/gauthierpiarrette/highball, spike/engines; that project's default engine, where
# Windows Steam is verified). Every archive is a public GitHub release asset; the sha256 is
# checked before anything is unpacked.
ENGINE_ID = "sikarugir10.0_6"
COMPONENTS = {
    "wine": {"label": "Wine 10.0 (Sikarugir build by Gcenx)", "url": 'https://github.com/Sikarugir-App/Engines/releases/download/v1.0/WS12WineSikarugir10.0_6.tar.xz', "sha256": '9da7ee0cbf386522f3a9906943726d9c3c125dbbd9ab120e3cde80e88d6091b2', "size": 166304096},
    "runtime": {"label": "runtime libraries + D3DMetal 3.0 (Sikarugir Template 1.0.11)", "url": 'https://github.com/Sikarugir-App/Wrapper/releases/download/v1.0/Template-1.0.11.tar.xz', "sha256": '9fa15479e7ff6abd99c1d07be285fb95f41fc6991586502427152b1f7d6ccb8a', "size": 84533420},
    "dxmt": {"label": "DXMT (Highball fork, 2026-09-30)", "url": 'https://github.com/gauthierpiarrette/highball-engine/releases/download/dxmt-highball-20260930T161516Z-a444716/dxmt-highball-20260930T161516Z-a444716.tar.gz', "sha256": '96feaf5d98d3c6cdc3edea9503e2891d435df8d5bfdf7d3f6998a56ec62bbd58', "size": 18923969},
    "moltenvk": {"label": "MoltenVK 1.4.1 (Highball patch)", "url": 'https://github.com/gauthierpiarrette/highball/releases/download/engine-components/moltenvk-1.4.1-shadow-import-1-x86_64.tar.gz', "sha256": 'fbed7b80d6dc2aeaba6fa7047c1fe64827d5004c28029fb43c2bc34f80c35228', "size": 1674937},
    "msync": {"label": "msync leak fix for wineserver/ntdll (Highball)", "url": 'https://github.com/gauthierpiarrette/highball-engine/releases/download/wine10-msync-20261001/wine10-msync-20261001.tar.xz', "sha256": 'c5f47326fab52d92bd072225c385365da12e615ac2b732dd51c6d085570fcac9', "size": 434740},
    "winemac": {"label": "Mac driver focus fix (Highball)", "url": 'https://github.com/gauthierpiarrette/highball-engine/releases/download/winemac-focus-20260930/winemac-focus-20260930.tar.xz', "sha256": '0192214d7d5c7cc8acd13dcacb0c27e8313ef0c64c51b91a93deff0a851a8974', "size": 162192},
    "audiobuf": {"label": "audio buffer fix (Highball)", "url": 'https://github.com/gauthierpiarrette/highball-engine/releases/download/audiobuf-20261001/audiobuf-20261001.tar.xz', "sha256": '037da88d5da0226b3e06778a2038a40d13bb278b8ff859b07eb0261b63a6f268', "size": 2232},
}
STEAM_SETUP_URL = "https://cdn.fastly.steamstatic.com/client/installer/SteamSetup.exe"

ENGINE_DIR = os.path.join(ENGINES, ENGINE_ID)
WINE_RES = os.path.join(ENGINE_DIR, "engine")            # bin/, lib/, share/
FRAMEWORKS = os.path.join(ENGINE_DIR, "frameworks")       # dylibs, GStreamer, MoltenVK
ENGINE_RENDERERS = os.path.join(ENGINE_DIR, "renderers")  # dxmt/wine, d3dmetal/{wine,external}
WINE_BIN = os.path.join(WINE_RES, "bin")
WINE = os.path.join(WINE_BIN, "wine")
WINESERVER = os.path.join(WINE_BIN, "wineserver")
LEGACY_ENGINES = [os.path.join(ENGINES, "wine-staging-11.18"), os.path.join(ENGINES, "cx26.3")]  # earlier engines; removed by setup

STEAM_DIR_WIN = r"C:\Program Files (x86)\Steam"
STEAM_DIR = os.path.join(PREFIX, "drive_c", "Program Files (x86)", "Steam")
STEAM_EXE = os.path.join(STEAM_DIR, "steam.exe")
APPCACHE = os.path.join(STEAM_DIR, "appcache")                  # Steam's local knowledge: apps, licenses, library art
APPINFO_VDF = os.path.join(APPCACHE, "appinfo.vdf")
PACKAGEINFO_VDF = os.path.join(APPCACHE, "packageinfo.vdf")
LIBRARYCACHE = os.path.join(APPCACHE, "librarycache")
ASSETCACHE_VDF = os.path.join(LIBRARYCACHE, "assetcache.vdf")
USERDATA = os.path.join(STEAM_DIR, "userdata")
CACHE_DIR = os.path.join(ROOT, "cache")                         # parsed appcache + compatibility lookups (CACHE above = downloads)
COVERS = os.path.join(ROOT, "covers")                           # cover art fetched from Steam's CDN (covers/<appid>/<kind>.jpg)
NATIVE_STEAM_DIR = os.path.join(HOME, "Library", "Application Support", "Steam")
NATIVE_STEAM_APP = "/Applications/Steam.app"

RENDERER_CHOICES = ("auto", "dxmt", "d3dmetal", "wined3d")
RENDERER_HELP = {
    "auto": "Pick per game: D3DMetal if the game uses DirectX 12, else DXMT (the default).",
    "dxmt": "DirectX 10/11 → Metal. Best for most DirectX 11 games.",
    "d3dmetal": "Apple's DirectX 11/12 → Metal. Needed for DirectX-12-only games.",
    "wined3d": "Wine's own OpenGL path. Slow; last resort when a game shows nothing.",
}

DEFAULT_CONFIG = {
    "renderer": "auto",        # auto | dxmt | d3dmetal | wined3d
    "msync": True,             # Mach semaphore sync (faster), with esync as fallback
    "metal_hud": False,        # Apple's FPS overlay
    "advertise_avx": True,     # Rosetta: tell games AVX exists (needed by some engines)
    "retina": False,           # games see the full 3456x2234 panel instead of 1728x1117 (`layover config retina on`)
    # Steam's in-game overlay DLL. Keep it ON: Steam Input needs it inside the game to know the game
    # has focus. Without it (tried 2026-10-09) Steam hands the pad to its desktop profile every few
    # seconds and the game sees the controller connect/disconnect in a loop = no input at all.
    "steam_overlay": True,
    # -cef-disable-gpu: Steam's web UI can't GPU-render under Wine (otherwise 15 crash/retry cycles).
    # -noverifyfiles etc: stop Steam's startup self-check from overwriting the web-helper wrapper
    # (see WRAPPER below). `layover update-steam` runs an update with these off.
    "steam_args": ["-cef-disable-gpu"],
    "fps_cap": 0,              # cap frame rate (0 = off): cooler and quieter. D3DMetal games: our d3d12 shim paces
                               # Present (LAYOVER_MAX_FPS, applied at the next game launch); DXMT games: DXMT's own cap.
    # On battery the cap drops to this (0 = keep fps_cap). D3D12 games follow the power source live: unplug
    # mid-game and the shim's limiter switches within a second (`layover watch` rewrites live.env); D3D11
    # games (DXMT) take it at launch. Games with a battery profile (PROFILES[..]["battery"]) also get their
    # own lighter graphics settings for a battery launch and their normal ones back on the charger.
    "battery_fps_cap": 40,
    "battery_saver": True,     # the switch for all of the above
    "launcher_click": True,    # click PLAY in a known launcher window (profiles with launcher.click; Fallout 4)
    "audiobuf": True,          # insert Highball's CoreAudio buffer fix (off if it causes trouble)
    "webhelper_wrapper": False,  # single-process CEF wrapper: needed on the old Wine Staging engine, not on this one
    # What D3DMetal calls the GPU. "apple": the adapter Wine registered in the prefix's registry
    # (vendor 0x106B "Apple M4 Pro"), so games that cross-check DXGI against the registry's
    # display-adapter driver entry (Spider-Man 2: "No installed graphics card has been detected")
    # find it. "amd": D3DMetal's own "AMD Compatibility Mode" (vendor 0x1002), for games that
    # insist on an AMD/NVIDIA/Intel vendor; our AGS replacement covers AMD's driver library then.
    "d3dmetal_identity": "apple",
    "d3d12_shim": True,        # our d3d12.dll in front of D3DMetal (per-game fixes, see GAME_FIXES)
    # per-appid overrides (`layover game <game> <key> <value>`): renderer, msync, fps_cap, metal_hud,
    # steam_overlay, retina, metalfx (DXMT games: render at the window size / factor and let MetalFX
    # spatial upscaling fill the panel; 2 with retina off = full-panel output from a 1728x1117 render),
    # env {...}. A game whose settings differ from the running Steam's gets Steam restarted first.
    "games": {},
    "steam_api_key": "",       # optional: exact owned-games list via the Steam Web API (steamcommunity.com/dev/apikey)
    "online_lookups": True,    # `layover compat` may ask the Steam store and ProtonDB (cached 7 days; never on the library path)
}
GAME_KEYS = ("renderer", "msync", "fps_cap", "battery_fps_cap", "battery_saver", "metal_hud", "steam_overlay", "retina", "metalfx", "advertise_avx", "d3dmetal_identity", "native_vcrun")

MICROSOFT_VID = 0x045E


# --------------------------------------------------------------------------- helpers
class C:
    B = "\033[1m"; G = "\033[32m"; Y = "\033[33m"; R = "\033[31m"; D = "\033[2m"; X = "\033[0m"


JSON_MODE = False   # set by main() for `--json` runs: stdout carries one JSON document, messages go to stderr


def tty():
    return sys.stdout.isatty()


def _out():
    return sys.stderr if JSON_MODE else sys.stdout


def paint(s, col):
    return f"{col}{s}{C.X}" if tty() else s


def ok(msg): print(paint("  ✓ ", C.G) + msg, file=_out())
def warn(msg): print(paint("  ! ", C.Y) + msg, file=_out())
def bad(msg): print(paint("  ✗ ", C.R) + msg, file=_out())
def info(msg): print(paint("  · ", C.D) + msg, file=_out())
def head(msg): print("\n" + paint(msg, C.B), file=_out())


def die(msg, code=1):
    """Exit codes: 1 error, 3 not found / not installed, 4 Steam needs the user, 5 not set up, 6 Steam must be closed."""
    if JSON_MODE:
        print(json.dumps({"ok": False, "error": msg, "code": code}))
    else:
        bad(msg)
    sys.exit(code)


def emit(payload):
    """The result document of an action in `--json` mode (nothing otherwise: the human lines were printed)."""
    if JSON_MODE:
        print(json.dumps(payload))


def run(cmd, **kw):
    kw.setdefault("text", True)
    kw.setdefault("capture_output", True)
    return subprocess.run(cmd, **kw)


def sh(cmd):
    r = run(cmd)
    return r.stdout.strip()


def human(n):
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024:
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} PB"


def load_config():
    cfg = dict(DEFAULT_CONFIG)
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH) as f:
                cfg.update(json.load(f))
        except (OSError, ValueError) as e:
            warn(f"config.json unreadable ({e}); using defaults")
    return cfg


def save_config(cfg):
    os.makedirs(ROOT, exist_ok=True)
    with open(CONFIG_PATH, "w") as f:
        json.dump(cfg, f, indent=2)


def ensure_dirs():
    for d in (ROOT, CACHE, ENGINES, RENDERERS, LOGS, TOOLS, CACHE_DIR, COVERS, os.path.dirname(PREFIX)):
        os.makedirs(d, exist_ok=True)


# --------------------------------------------------------------------------- system facts
def mac_version():
    return sh(["sw_vers", "-productVersion"])


def chip():
    return sh(["sysctl", "-n", "machdep.cpu.brand_string"])


def is_apple_silicon():
    return sh(["uname", "-m"]) == "arm64"


def rosetta_installed():
    return subprocess.run(["/usr/bin/pgrep", "-q", "oahd"]).returncode == 0 or \
        os.path.exists("/Library/Apple/usr/share/rosetta/rosetta")


def free_disk(path=HOME):
    st = os.statvfs(path)
    return st.f_bavail * st.f_frsize


def battery():
    out = sh(["pmset", "-g", "batt"])
    m = re.search(r"(\d+)%;\s*(\w[\w ]*?);", out)
    return (int(m.group(1)), m.group(2)) if m else (None, None)


def battery_wh():
    """What a full charge holds today, in Wh (the battery's current full capacity x its nominal voltage); None if unknown."""
    t = sh(["ioreg", "-rw0", "-c", "AppleSmartBattery"])
    m = re.search(r'"AppleRawMaxCapacity" ?= ?(\d+)', t)
    v = re.search(r'"Voltage" ?= ?(\d+)', t)
    if not m or not v:
        return None
    volts = int(v.group(1)) / 1000
    cells = max(1, round(volts / 3.9))          # 3 cells in series in a MacBook Pro, 3.82 V nominal each
    return int(m.group(1)) * cells * 3.82 / 1000


def uptime_days():
    m = re.search(r"sec = (\d+)", sh(["sysctl", "-n", "kern.boottime"]))
    return (time.time() - int(m.group(1))) / 86400 if m else None


def low_power_mode():
    m = re.search(r"lowpowermode\s+(\d)", sh(["pmset", "-g"]))
    return bool(m and m.group(1) == "1")


def engine_ready():
    return os.path.isfile(WINE) and os.access(WINE, os.X_OK)


def engine_version():
    if not engine_ready():
        return None
    return sh([WINE, "--version"])


def steam_installed():
    return os.path.isfile(STEAM_EXE)


def prefix_running():
    """True if wineserver for our prefix is alive."""
    r = run(["pgrep", "-f", WINESERVER])
    return r.returncode == 0


def steam_running():
    r = run(["pgrep", "-f", "steam.exe"])
    return r.returncode == 0


def native_steam_running():
    r = run(["pgrep", "-x", "steam_osx"])
    return r.returncode == 0


# --------------------------------------------------------------------------- downloads
def download(url, dest, expected_sha=None, label=None):
    """Download with a progress line. Reuses the cached file if its hash matches."""
    label = label or os.path.basename(dest)
    if os.path.exists(dest) and (expected_sha is None or sha256(dest) == expected_sha):
        ok(f"{label} already downloaded")
        return dest
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    tmp = dest + ".part"
    info(f"downloading {label}")
    req = urllib.request.Request(url, headers={"User-Agent": f"{APP_NAME}/{VERSION}"})
    with urllib.request.urlopen(req) as resp, open(tmp, "wb") as f:
        total = int(resp.headers.get("Content-Length") or 0)
        got = 0
        last = 0
        while True:
            chunk = resp.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
            got += len(chunk)
            if tty() and (time.time() - last > 0.2):
                pct = f"{got * 100 // total}%" if total else ""
                sys.stdout.write(f"\r    {human(got)} / {human(total) if total else '?'} {pct}   ")
                sys.stdout.flush()
                last = time.time()
    if tty():
        sys.stdout.write("\r" + " " * 60 + "\r")
    if expected_sha:
        actual = sha256(tmp)
        if actual != expected_sha:
            os.remove(tmp)
            die(f"{label}: checksum mismatch\n      expected {expected_sha}\n      got      {actual}\n"
                "    The upstream file changed or the download was corrupted. Not installing it.")
    os.replace(tmp, dest)
    ok(f"{label} downloaded ({human(os.path.getsize(dest))})")
    return dest


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def extract(archive, dest):
    os.makedirs(dest, exist_ok=True)
    # macOS tar handles .xz and .gz and keeps symlinks/permissions intact.
    r = run(["tar", "-xf", archive, "-C", dest])
    if r.returncode != 0:
        die(f"extract failed: {r.stderr.strip()}")


# --------------------------------------------------------------------------- renderer choice
def resolve_renderer(cfg, game=None, games=None):
    """Turn 'auto' into a concrete renderer. With a specific game: that game's need. Without
    one (plain `layover steam`): D3DMetal if any installed game needs DirectX 12, so that
    launching from inside Steam's own UI works for everything installed."""
    g = cfg["games"].get(str(game), {}) if game else {}
    choice = g.get("renderer") or cfg.get("renderer") or "auto"
    if choice != "auto":
        return choice
    games = games if games is not None else [x for x in steamdata.all_games() if x["where"] == "windows"]
    targets = [x for x in games if str(x["appid"]) == str(game)] if game else games
    for x in targets:
        cached = cfg["games"].get(x["appid"], {}).get("dx12")
        if cached is None:
            cached = compatcheck.game_uses_dx12(x)
            if cached is not None:
                cfg["games"].setdefault(x["appid"], {})["dx12"] = cached
                save_config(cfg)
        if cached:
            return "d3dmetal"
    return "dxmt"


# These modules are used by the functions above and import this one themselves, so they come last.
from . import steamdata, compatcheck   # noqa: E402
