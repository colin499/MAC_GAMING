"""Wine: the environment a game runs in, the registry, the engine's assembly and the Steam web-helper wrapper."""

import datetime as _dt
import json
import os
import re
import shutil
import struct
import subprocess
import time

from . import core, pepatch

# --------------------------------------------------------------------------- wine plumbing
D3DMETAL_IDENTITIES = ("apple", "amd", "nvidia")
# The "nvidia" identity is what makes a game offer DLSS, which D3DMetal runs on Apple's MetalFX upscaler
# (D3DM_ENABLE_METALFX). The IDs are a GeForce RTX 4090's; the driver version is what a game reads from the
# registry (32.0.15.7283 = NVIDIA 572.83; Spider-Man 2 warns below 566.36).
NVIDIA_GPU = (0x10DE, 0x2684)
NVIDIA_DRIVER_VERSION = "32.0.15.7283"


def d3dmetal_identity(cfg, game=None):
    g = cfg["games"].get(str(game), {}) if game else {}
    return g.get("d3dmetal_identity", cfg.get("d3dmetal_identity", "apple"))


def ensure_nvngx_link():
    """This Wine build checks nvngx.dll's signature on the copy at $CX_D3DMETALPATH/wine/x86_64-windows (CrossOver's
    folder layout); ours has wine/ next to external/, so without this link the game's DLSS start-up reads the
    unsigned stub in system32 and fails with NVSDK_NGX_Result_FAIL_FeatureNotSupported."""
    link = os.path.join(core.ENGINE_RENDERERS, "d3dmetal", "external", "wine")
    if not os.path.lexists(link) and os.path.isdir(os.path.join(core.ENGINE_RENDERERS, "d3dmetal", "wine")):
        try:
            os.symlink("../wine", link)
        except OSError:
            pass


def registered_gpu():
    """(vendor, device, description) of the display adapter Wine registered in the prefix
    registry (HKLM\\System\\CurrentControlSet\\Enum\\PCI). Parsed from system.reg so no
    Wine process is needed. None if the prefix has not booted yet."""
    try:
        with open(os.path.join(core.PREFIX, "system.reg"), encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return None
    for m in re.finditer(r"^\[System\\\\(?:CurrentControlSet|ControlSet001)\\\\Enum\\\\PCI\\\\VEN_([0-9A-Fa-f]{4})&DEV_([0-9A-Fa-f]{4})[^\]]*\] \d+\n((?:[^\n]*\n)*?)\n", text, re.M):
        body = m.group(3)
        if '"Class"="Display"' not in body or (int(m.group(1), 16), int(m.group(2), 16)) == NVIDIA_GPU:
            continue   # not our own "nvidia" identity entry (written by the d3d12 shim)
        desc = re.search(r'"DeviceDesc"="([^"]*)"', body)
        return int(m.group(1), 16), int(m.group(2), 16), (desc.group(1) if desc else "Apple GPU")
    return None


def wine_env(cfg, game=None, extra=None):
    """Environment for running anything in the Steam prefix.

    Mirrors what Highball does for this engine: runtime dylibs come from frameworks/ via the
    DYLD fallback paths, and a renderer is an overlay directory put in front of the engine's
    own DLLs with WINEDLLPATH_PREPEND (a CrossOver feature this build keeps)."""
    g = cfg["games"].get(str(game), {}) if game else {}
    renderer = (extra or {}).pop("LAYOVER_RENDERER", None) or core.resolve_renderer(cfg, game)
    if renderer not in core.RENDERER_CHOICES or renderer == "auto":
        renderer = "dxmt"
    msync = g.get("msync", cfg["msync"])
    gst = os.path.join(core.FRAMEWORKS, "GStreamer.framework", "Versions", "1.0")
    env = dict(os.environ)
    env.update({
        "WINEPREFIX": core.PREFIX,
        "WINEDEBUG": "-all",
        "WINE_LARGE_ADDRESS_AWARE": "1",
        "GST_DEBUG": "1",
        "DYLD_FALLBACK_FRAMEWORK_PATH": core.FRAMEWORKS,
        "DYLD_FALLBACK_LIBRARY_PATH": core.FRAMEWORKS + ":" + os.path.join(gst, "lib"),
        "GST_PLUGIN_PATH": os.path.join(gst, "lib", "gstreamer-1.0"),
        "CX_FWD_COMPAT_GL_CTX": "1",
        "DXMT_ALLOW_CROSS_PROCESS_SWAPCHAIN": "1",   # Steam overlay + DXMT
        "MVK_CONFIG_LOG_LEVEL": "0",
        "WINEDLLOVERRIDES": "winemenubuilder.exe=d",
        "PATH": core.WINE_BIN + ":" + env.get("PATH", ""),
    })
    env["WINEMSYNC"] = "1" if msync else "0"
    env["WINEESYNC"] = "0"
    audiobuf = os.path.join(core.FRAMEWORKS, "libhbaudiobuf.dylib")
    if cfg.get("audiobuf", True) and os.path.exists(audiobuf):
        env["DYLD_INSERT_LIBRARIES"] = audiobuf   # caps CoreAudio buffer: fixes crackling at 48 kHz
    if g.get("metal_hud", cfg["metal_hud"]):
        env["MTL_HUD_ENABLED"] = "1"
    if g.get("advertise_avx", cfg["advertise_avx"]):
        env["ROSETTA_ADVERTISE_AVX"] = "1"
    if not g.get("steam_overlay", cfg.get("steam_overlay", True)):
        env["WINEDLLOVERRIDES"] += ";gameoverlayrenderer64=d;gameoverlayrenderer=d"   # Steam can't inject its overlay
    vcrun = native_vcrun_dlls(cfg, game)
    if vcrun:
        env["WINEDLLOVERRIDES"] += ";" + ",".join(vcrun) + "=n,b"   # Microsoft's own copies, where a game insists on them
    overlays = []
    if renderer == "dxmt":
        overlays = [os.path.join(core.ENGINE_RENDERERS, "dxmt", "wine")]
    elif renderer == "d3dmetal":
        ext = os.path.join(core.ENGINE_RENDERERS, "d3dmetal", "external")
        overlays = [os.path.join(core.ENGINE_RENDERERS, "d3dmetal", "wine"), os.path.join(core.ENGINE_RENDERERS, "dxmt", "wine")]
        env["CX_D3DMETALPATH"] = ext
        env["DYLD_FALLBACK_LIBRARY_PATH"] += ":" + ext
        env["DYLD_FALLBACK_FRAMEWORK_PATH"] += ":" + ext
        if os.path.isfile(ags_shim_overlay_path()):
            env["WINEDLLOVERRIDES"] += ";amd_ags_x64=b"   # our AGS replacement beats the game's copy
        if d3d12_shim_installed() and cfg.get("d3d12_shim", True):
            overlays.insert(0, D3D12_SHIM_OVERLAY)
            env["WINEDLLOVERRIDES"] += ";d3d12=b;d3d12_d3dmetal=b"
            for fixes in GAME_FIXES.values():
                env.update(fixes)
        ident = d3dmetal_identity(cfg, game)
        if ident in ("apple", "nvidia"):
            gpu = registered_gpu()
            if gpu:
                env["D3DM_VENDOR_ID"] = "0x%04x" % gpu[0]
                env["D3DM_DEVICE_ID"] = "0x%04x" % gpu[1]
                env["D3DM_DEVICE_DESCRIPTION"] = gpu[2]
        if ident == "nvidia":   # the game offers DLSS; D3DMetal runs it on MetalFX
            ensure_nvngx_link()
            env["D3DM_VENDOR_ID"] = "0x%04x" % NVIDIA_GPU[0]
            env["D3DM_DEVICE_ID"] = "0x%04x" % NVIDIA_GPU[1]
            env["D3DM_ENABLE_METALFX"] = "1"
    if overlays:
        env["WINEDLLPATH_PREPEND"] = ":".join(overlays)
    if renderer in ("dxmt", "d3dmetal"):
        env.update(dxmt_env(cfg, game))
    env["LAYOVER_RENDERER"] = renderer
    for k, v in (g.get("env") or {}).items():
        env[k] = str(v)
    if extra:
        env.update(extra)
    return env


# Visual C++ 2015-2022 runtime. Steam installs Microsoft's redistributable into the prefix, but this engine
# still loads Wine's own builds of these DLLs, and those carry no version number. Unreal Engine's start-up
# program (<Game>.exe -> BootstrapPackagedGame) reads the version of system32\msvcp140_2.dll and refuses to
# start the game without one ("The following component(s) are required to run this program: Microsoft Visual
# C++ 2015-2022 Redistributable"; found with Hellraiser: Revival Demo, 2026-11-14). For a game whose files
# contain that check (scan_game_binaries: "vcredist_check"), or with `layover game <game> native_vcrun on`,
# the Microsoft copies are loaded instead, as a complete set so the runtime is never half Wine, half Microsoft.
VCRUN_DLLS = ("concrt140", "msvcp140", "msvcp140_1", "msvcp140_2", "msvcp140_atomic_wait", "msvcp140_codecvt_ids",
              "vcruntime140", "vcruntime140_1", "vcruntime140_threads")


def is_wine_builtin(path):
    """True for a DLL built by Wine (its DOS header carries a marker), False for a real Windows one, None if unreadable."""
    try:
        with open(path, "rb") as f:
            return b"Wine builtin DLL" in f.read(0x80)
    except OSError:
        return None


def native_vcrun_dlls(cfg, game=None):
    """Names of the Visual C++ runtime DLLs to load from Microsoft's redistributable for this game ([] = Wine's own)."""
    if not game:
        return []
    want = cfg["games"].get(str(game), {}).get("native_vcrun")
    if want is None:
        try:
            g = next((x for x in steamdata.all_games() if str(x["appid"]) == str(game) and x["where"] == "windows"), None)
            want = bool(g and (compatcheck.local_scan(g) or {}).get("vcredist_check"))
        except Exception:
            want = False
    if not want:
        return []
    sys32 = os.path.join(core.PREFIX, "drive_c", "windows", "system32")
    return [d for d in VCRUN_DLLS if is_wine_builtin(os.path.join(sys32, d + ".dll")) is False]


def wine(cfg, args, game=None, wait=True, log=None, extra_env=None, cwd=None):
    env = wine_env(cfg, game, extra_env)
    out = open(log, "ab") if log else subprocess.DEVNULL
    p = subprocess.Popen([core.WINE] + args, env=env, stdout=out, stderr=subprocess.STDOUT,
                         cwd=cwd, start_new_session=not wait)
    if wait:
        p.wait()
        return p.returncode
    return p


def wineserver_wait(cfg):
    subprocess.run([core.WINESERVER, "-w"], env=wine_env(cfg), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def close_games(cfg, wait=20):
    """Ask running games to close (WM_CLOSE, like clicking the window's close button) and wait a little.
    A game that is killed instead leaves Steam's "cloud sync failed" prompt for the next launch."""
    exes = running_game_exes()
    if not exes:
        return
    for exe in exes:
        wine(cfg, ["taskkill", "/IM", exe])
    for _ in range(wait):
        if not running_game_exes():
            return
        time.sleep(1)


def is_game_process(cmdline):
    """True for a Mac process line that is a game exe from a Steam library running in our prefix. Wine shows
    the Windows command line, so the path has backslashes (steamapps\\common\\...), not slashes; the watchdog
    matched only the slash form until 2026-10-31 and never attached (no stall capture on 10-24 and 10-26)."""
    low = cmdline.lower().replace("\\", "/")
    return "steamapps/common/" in low and ".exe" in low and "crs-" not in low and "gameoverlayui" not in low and "steamwebhelper" not in low


def running_game_exes():
    """Basenames of game executables running in our prefix (from the Mac process list)."""
    out = core.sh(["ps", "-axo", "command"])
    found = set()
    for line in out.splitlines():
        if is_game_process(line):
            exe = line.split(".exe")[0].rsplit("/", 1)[-1].rsplit("\\", 1)[-1] + ".exe"
            found.add(exe)
    return sorted(found)


def wineserver_kill(cfg):
    close_games(cfg)
    subprocess.run([core.WINESERVER, "-k"], env=wine_env(cfg), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    kill_orphans()


def kill_orphans(wait=5):
    """Windows processes that outlived their wineserver cannot be reached by `wineserver -k` any more
    (2026-12-04: a steam.exe left at 300 % CPU with no wineserver, so "quit Steam" and Flight mode did
    nothing). Once no wineserver is left, force-quit whatever Windows process still runs. Returns the count."""
    name = os.path.basename(core.WINESERVER)
    for _ in range(wait * 2):
        if core.run(["pgrep", "-x", name]).returncode != 0:
            break
        time.sleep(0.5)
    else:
        return 0    # a wineserver still runs: its processes are not orphans
    n = 0
    for line in core.sh(["ps", "-axww", "-o", "pid=,command="]).splitlines():
        pid, _, cmd = line.strip().partition(" ")
        cmd = cmd.strip()
        if not pid.isdigit() or int(pid) == os.getpid():
            continue
        if re.match(r"[A-Za-z]:\\", cmd) or cmd.startswith(core.PREFIX + "/"):
            try:
                os.kill(int(pid), 9)
                n += 1
            except OSError:
                pass
    if n:
        time.sleep(1)
    return n


def reg_add(cfg, key, name, value, kind="REG_SZ"):
    return wine(cfg, ["reg", "add", key, "/v", name, "/t", kind, "/d", str(value), "/f"])


def registry_value(key_path, name):
    """Read a string value from the prefix's user.reg without starting Wine (None if absent)."""
    try:
        with open(os.path.join(core.PREFIX, "user.reg"), errors="replace") as f:
            text = f.read()
    except OSError:
        return None
    # user.reg writes the key with doubled backslashes: [Software\\Wine\\Mac Driver] <timestamp>
    m = re.search(r'^\[' + re.escape(key_path.replace("\\", "\\\\")) + r'\][^\n]*\n(.*?)(?=^\[|\Z)', text, re.M | re.S)
    if not m:
        return None
    v = re.search(r'^"' + re.escape(name) + r'"="([^"]*)"', m.group(1), re.M)
    return v.group(1) if v else None


def apply_retina(cfg, game=None):
    """Make Wine's Mac driver match config `retina` (3456x2234 vs 1728x1117 on this MacBook), or the
    game's own override. Each Wine process reads the key at start."""
    want = "y" if effective_retina(cfg, game) else "n"
    if registry_value(r"Software\Wine\Mac Driver", "RetinaMode") == want:
        return False
    reg_add(cfg, r"HKCU\Software\Wine\Mac Driver", "RetinaMode", want)
    return True


SHIM_ENV_PATH = os.path.join(core.PREFIX, "drive_c", "windows", "system32", "d3d12shim.env")


def game_fps_cap(cfg, game=None):
    g = cfg["games"].get(str(game), {}) if game else {}
    try:
        return int(g.get("fps_cap", cfg.get("fps_cap", 0)) or 0)
    except (TypeError, ValueError):
        return 0


def on_battery():
    """True when the Mac runs from its battery (pmset's first line names the power source)."""
    return "Battery Power" in core.sh(["pmset", "-g", "batt"]).split("\n", 1)[0]


def battery_saver_on(cfg, game=None):
    g = cfg["games"].get(str(game), {}) if game else {}
    return bool(g.get("battery_saver", cfg.get("battery_saver", True)))


def effective_fps_cap(cfg, game=None, battery=None):
    """The cap for the current power source: fps_cap on the charger, the lower of fps_cap and battery_fps_cap
    on battery (battery_saver on)."""
    cap = game_fps_cap(cfg, game)
    try:
        ceiling = int((gameprofiles.PROFILES.get(str(game)) or {}).get("max_fps") or 0)
    except (TypeError, ValueError):
        ceiling = 0
    if ceiling and (not cap or cap > ceiling):
        cap = ceiling          # a profile's hard ceiling (Fallout 4: physics break above 60 and its vsync is off)
    if battery is None:
        battery = on_battery()
    if not battery or not battery_saver_on(cfg, game):
        return cap
    g = cfg["games"].get(str(game), {}) if game else {}
    try:
        b = int(g.get("battery_fps_cap", cfg.get("battery_fps_cap", 0)) or 0)
    except (TypeError, ValueError):
        b = 0
    return min(cap, b) if cap and b else (b or cap)


LIVE_ENV = os.path.join(core.ROOT, "live.env")   # read by the d3d12 shim once a second while a game runs (LAYOVER_LIVE)


def write_live(fps):
    try:
        with open(LIVE_ENV + ".tmp", "w") as f:
            f.write(f"fps={int(fps)}\n")
        os.replace(LIVE_ENV + ".tmp", LIVE_ENV)
    except OSError:
        pass


def game_metalfx(cfg, game=None):
    """MetalFX spatial upscale factor for a DXMT game (0 = off). DXMT keeps the game's backbuffer at the
    size the game asked for and makes the Metal layer `factor` times larger, so with retina off a game
    at 1728x1117 fills the 3456x2234 panel with a MetalFX-upscaled picture at a quarter of the GPU work."""
    g = cfg["games"].get(str(game), {}) if game else {}
    try:
        f = float(g.get("metalfx", 0) or 0)
    except (TypeError, ValueError):
        return 0
    return f if f > 1.0 else 0


def dxmt_env(cfg, game=None):
    """DXMT settings for a launch (the game inherits them from Steam, so Steam is restarted when they
    change; see launch_fingerprint). D3D12 games under D3DMetal get their cap from our d3d12 shim
    (LAYOVER_MAX_FPS in d3d12shim.env, see write_shim_env)."""
    env = {}
    conf = []
    fps = effective_fps_cap(cfg, game)
    if fps:
        conf.append(f"d3d11.preferredMaxFrameRate={fps}")   # DXMT's limiter (D3D11 games); D3DMetal has none
    f = game_metalfx(cfg, game)
    if f:
        env["DXMT_METALFX_SPATIAL_SWAPCHAIN"] = "1"
        conf.append(f"d3d11.metalSpatialUpscaleFactor={f:g}")
    if conf:
        env["DXMT_CONFIG"] = ";".join(conf) + ";"
    return env


def effective_retina(cfg, game=None):
    g = cfg["games"].get(str(game), {}) if game else {}
    return bool(g.get("retina", cfg.get("retina")))


def launch_fingerprint(cfg, game=None):
    """What a game's launch needs from the Steam process it is started by: the renderer, Wine's retina
    mode and the environment the game inherits. Steam is restarted when a game's fingerprint differs
    from the one Steam was started with (running.json)."""
    g = cfg["games"].get(str(game), {}) if game else {}
    env = dxmt_env(cfg, game)
    env.update({k: str(v) for k, v in (g.get("env") or {}).items()})
    if native_vcrun_dlls(cfg, game):
        env["LAYOVER_NATIVE_VCRUN"] = "1"   # not a real variable: makes Steam restart when a game needs Microsoft's runtime
    if core.resolve_renderer(cfg, game) == "d3dmetal" and d3dmetal_identity(cfg, game) != cfg.get("d3dmetal_identity", "apple"):
        env["LAYOVER_D3DMETAL_IDENTITY"] = d3dmetal_identity(cfg, game)   # same: the GPU identity is in Steam's environment
    return {"renderer": core.resolve_renderer(cfg, game), "retina": effective_retina(cfg, game), "env": env}


def write_shim_env(cfg, game=None):
    """Settings file the d3d12 shim reads in DllMain (KEY=VALUE; only sets variables that are unset).
    Needed because a Steam-launched game inherits Steam's environment, not ours. Rewritten at every
    launch: a fresh log per run (logs/d3d12-<stamp>.log) plus games.<appid>.env from config.json."""
    if not os.path.isdir(os.path.dirname(SHIM_ENV_PATH)):
        return None
    log = new_log("d3d12")
    cap = effective_fps_cap(cfg, game)
    write_live(cap)
    os.makedirs(core.SHOTS, exist_ok=True)
    win = lambda p: "Z:" + p.replace("/", "\\")
    env = {"LAYOVER_D3D12_LOG": win(log), "LAYOVER_SKIN_LOG": "1", "LAYOVER_MAX_FPS": str(cap),
           "LAYOVER_LIVE": win(LIVE_ENV),            # the cap follows the power source while the game runs (layover watch)
           "LAYOVER_SHOT_DIR": win(core.SHOTS),           # `layover shot`: a frame grabbed inside the game (no Screen Recording permission needed)
           "LAYOVER_POOL_SHADERS": win(core.SM2_SHADER_DIR)}   # the pool fix's rewritten shaders (layover sm2-shaders)
    fix = shaderfix.SHADERFIX.get(str(game)) if game else None
    if fix:   # typed-view shader fixes: replacements built by `layover shaderfix`, unknown users saved to pending
        swap, pending = shaderfix.shaderfix_dirs(game)
        os.makedirs(swap, exist_ok=True); os.makedirs(pending, exist_ok=True)
        env.update({"LAYOVER_SHADER_SWAP": win(swap), "LAYOVER_SHADER_PENDING": win(pending),
                    "LAYOVER_SHADER_WATCH": ",".join(f"{sp}:{reg}" for sp, reg in fix["watch"])})
        if shaderfix.shaderfix_raw_ready(game):
            env["LAYOVER_RAW_FORMATS"] = ",".join(str(x) for x in fix["raw_formats"])
    if game and d3dmetal_identity(cfg, game) == "nvidia":
        # the shim writes this adapter's driver entry into the registry as the game starts (register_gpu_identity in
        # d3d12.c): Spider-Man 2 looks it up and otherwise shows "No installed graphics card" + an old-driver warning
        env["LAYOVER_GPU_REG"] = "%04X:%04X:%s" % (NVIDIA_GPU + (NVIDIA_DRIVER_VERSION,))
    g = cfg["games"].get(str(game), {}) if game else {}
    for k, v in (g.get("env") or {}).items():   # per-game values replace the defaults (the shim keeps the first value it reads)
        if k.startswith(("LAYOVER_", "D3DM_", "HB_")):
            env[k] = str(v)
    lines = [f"{k}={v}" for k, v in env.items()]
    try:
        with open(SHIM_ENV_PATH, "w") as f:
            f.write("\n".join(lines) + "\n")
    except OSError:
        return None
    return log


def new_log(name):
    os.makedirs(core.LOGS, exist_ok=True)
    stamp = _dt.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    path = os.path.join(core.LOGS, f"{name}-{stamp}.log")
    # keep the 20 most recent logs (any kind: steam-*, d3d12-*, setup-*)
    old = sorted((p for p in os.listdir(core.LOGS) if p.endswith(".log")), key=lambda p: os.path.getmtime(os.path.join(core.LOGS, p)))
    for p in old[:-20]:
        try:
            os.remove(os.path.join(core.LOGS, p))
        except OSError:
            pass
    return path


# --------------------------------------------------------------------------- engine assembly
def renderer_installed(renderer):
    if renderer == "auto":
        return renderer_installed("dxmt") and renderer_installed("d3dmetal")
    if renderer == "wined3d":
        return core.engine_ready()
    if renderer == "dxmt":
        return os.path.isfile(os.path.join(core.ENGINE_RENDERERS, "dxmt", "wine", "x86_64-windows", "d3d11.dll"))
    if renderer == "d3dmetal":
        return os.path.isfile(os.path.join(core.ENGINE_RENDERERS, "d3dmetal", "wine", "x86_64-windows", "d3d12.dll")) and \
            os.path.isdir(os.path.join(core.ENGINE_RENDERERS, "d3dmetal", "external", "D3DMetal.framework"))
    return False


def _same_content(a, b):
    try:
        if os.path.getsize(a) != os.path.getsize(b):
            return False
        return core.sha256(a) == core.sha256(b)
    except OSError:
        return False


def replace_file(src, dst):
    """Copy src over dst atomically (temp file + rename). A game that has the old dst mapped keeps
    running on the old inode instead of seeing its code change under it."""
    tmp = dst + ".new"
    shutil.copy2(src, tmp)
    os.replace(tmp, dst)


def _same_file(a, b):
    try:
        with open(a, "rb") as fa, open(b, "rb") as fb:
            return fa.read(1 << 16) == fb.read(1 << 16)
    except OSError:
        return False


def assemble_engine():
    """Download (cached) and lay out the engine the way Highball's installer does:
         engines/<id>/engine/        Wine (bin, lib, share)  [+ patched wineserver, ntdll.so, winemac.so]
         engines/<id>/frameworks/    runtime dylibs, GStreamer, MoltenVK, audiobuf
         engines/<id>/renderers/     dxmt/wine, d3dmetal/{wine,external}
    """
    paths = {}
    for key, comp in core.COMPONENTS.items():
        paths[key] = core.download(comp["url"], os.path.join(core.CACHE, os.path.basename(comp["url"])), comp["sha256"], comp["label"])
    staging = core.ENGINE_DIR + ".partial"
    shutil.rmtree(staging, ignore_errors=True)
    os.makedirs(os.path.join(staging, "renderers"), exist_ok=True)
    core.info("unpacking the engine (about a minute)")
    for key in core.COMPONENTS:
        core.extract(paths[key], os.path.join(staging, ".x-" + key))
    x = lambda key, *rest: os.path.join(staging, ".x-" + key, *rest)
    # Wine (Sikarugir engine tarballs wrap it in wswine.bundle/)
    shutil.move(x("wine", "wswine.bundle"), os.path.join(staging, "engine"))
    # runtime frameworks (+ D3DMetal) from the Sikarugir template
    tpl = next(d for d in os.listdir(x("runtime")) if d.endswith(".app"))
    shutil.move(x("runtime", tpl, "Contents", "Frameworks"), os.path.join(staging, "frameworks"))
    d3dm = os.path.join(staging, "frameworks", "renderer", "d3dmetal")
    if os.path.isdir(d3dm):
        shutil.move(d3dm, os.path.join(staging, "renderers", "d3dmetal"))
    shutil.rmtree(os.path.join(staging, "frameworks", "renderer"), ignore_errors=True)
    i386 = os.path.join(staging, "renderers", "d3dmetal", "wine", "i386-windows")
    if os.path.islink(i386):
        os.remove(i386)   # pointed at a sibling renderer we dropped; 32-bit D3DMetal is not a thing anyway
    # DXMT (Highball fork)
    os.makedirs(os.path.join(staging, "renderers", "dxmt"), exist_ok=True)
    shutil.move(x("dxmt", "highball"), os.path.join(staging, "renderers", "dxmt", "wine"))
    # patched MoltenVK, audio buffer library, msync fix, Mac driver fix
    shutil.copy2(x("moltenvk", "libMoltenVK.dylib"), os.path.join(staging, "frameworks", "libMoltenVK.dylib"))
    shutil.copy2(x("audiobuf", "libhbaudiobuf.dylib"), os.path.join(staging, "frameworks", "libhbaudiobuf.dylib"))
    shutil.copy2(x("msync", "wineserver"), os.path.join(staging, "engine", "bin", "wineserver"))
    shutil.copy2(x("msync", "ntdll.so"), os.path.join(staging, "engine", "lib", "wine", "x86_64-unix", "ntdll.so"))
    shutil.copy2(x("winemac", "winemac.so"), os.path.join(staging, "engine", "lib", "wine", "x86_64-unix", "winemac.so"))
    os.chmod(os.path.join(staging, "engine", "bin", "wineserver"), 0o755)
    # link runtime dylibs into engine/lib like Highball does (belt and braces next to DYLD fallback)
    lib = os.path.join(staging, "engine", "lib")
    for base in (os.path.join(staging, "frameworks"), os.path.join(staging, "frameworks", "GStreamer.framework", "Versions", "1.0", "lib")):
        if not os.path.isdir(base):
            continue
        rel = os.path.relpath(base, lib)
        for name in os.listdir(base):
            if name.endswith(".dylib") and not os.path.lexists(os.path.join(lib, name)):
                os.symlink(os.path.join(rel, name), os.path.join(lib, name))
    for key in core.COMPONENTS:
        shutil.rmtree(x(key), ignore_errors=True)
    shutil.rmtree(core.ENGINE_DIR, ignore_errors=True)
    os.rename(staging, core.ENGINE_DIR)
    core.run(["xattr", "-dr", "com.apple.quarantine", core.ENGINE_DIR])
    with open(os.path.join(core.ENGINE_DIR, "manifest.json"), "w") as f:
        json.dump({"id": core.ENGINE_ID, "components": core.COMPONENTS, "assembled": _dt.datetime.now().isoformat()}, f, indent=2)


# --------------------------------------------------------------------------- steam web-helper wrapper
# Steam's UI is a Chromium (CEF) process. Under Wine on Apple Silicon its renderer paints
# the window black and its network service trips over winsock. Forcing CEF into
# "--disable-gpu --single-process" fixes both (finding from notpop/steam-on-m1-wine, MIT).
# Steam ignores its own -cef-single-process flag nowadays, so we rename Valve's
# steamwebhelper.exe to steamwebhelper_real.exe and drop in a tiny wrapper that adds the
# flags and execs the real one. Steam's startup verification would restore the original,
# hence the -noverifyfiles family of flags in steam_args.
WRAPPER_SRC_DIR = os.path.join(core.HERE, "wrapper")
WRAPPER_EXE = os.path.join(WRAPPER_SRC_DIR, "steamwebhelper.exe")
WRAPPER_MAX_SIZE = 500_000   # Valve's helper is ~7 MB; ours is ~150 KB
MINGW_GCC = "/opt/homebrew/bin/x86_64-w64-mingw32-gcc"


WRAPPER_INSTALLED = os.path.join(core.TOOLS, "steamwebhelper.exe")

# AMD AGS replacement. D3DMetal presents itself as an AMD GPU, so games that bundle AMD's
# AGS runtime (amd_ags_x64.dll) initialise it; the real one needs AMD's ADL driver library and
# fails under Wine, which Spider-Man 2 reports as "No installed graphics card has been
# detected". Our build answers from DXGI and creates DX12 devices with plain D3D12CreateDevice.
# It is marked as a Wine builtin and selected with WINEDLLOVERRIDES amd_ags_x64=b when D3DMetal
# is the renderer (see shims/amd_ags).
AGS_SHIM_SRC_DIR = os.path.join(core.HERE, "shims", "amd_ags")
AGS_SHIM_DLL = os.path.join(AGS_SHIM_SRC_DIR, "amd_ags_x64.dll")
AGS_SHIM_INSTALLED = os.path.join(core.TOOLS, "amd_ags_x64.dll")
MINGW_GXX = "/opt/homebrew/bin/x86_64-w64-mingw32-g++"


def ags_shim_binary():
    """Path to the AGS replacement DLL, kept under Application Support like the wrapper."""
    os.makedirs(core.TOOLS, exist_ok=True)
    try:
        if not os.path.exists(AGS_SHIM_DLL) and os.path.exists(MINGW_GXX) and os.path.isdir(AGS_SHIM_SRC_DIR):
            subprocess.run(["make", "-s", "-C", AGS_SHIM_SRC_DIR], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if os.path.exists(AGS_SHIM_DLL) and os.path.getsize(AGS_SHIM_DLL) > 0:
            if not os.path.exists(AGS_SHIM_INSTALLED) or os.path.getsize(AGS_SHIM_INSTALLED) != os.path.getsize(AGS_SHIM_DLL):
                shutil.copy2(AGS_SHIM_DLL, AGS_SHIM_INSTALLED)
    except PermissionError:
        pass   # Documents not readable from this session; use whatever copy exists
    return AGS_SHIM_INSTALLED if os.path.exists(AGS_SHIM_INSTALLED) else None


# d3d12shim: our d3d12.dll in front of D3DMetal's (shims/d3d12shim). It carries per-game fixes and an
# optional D3D12 call trace. Laid out like Highball's tsshim: an overlay dir listed FIRST in
# WINEDLLPATH_PREPEND holding d3d12.dll (ours) and d3d12_d3dmetal.dll (D3DMetal's, renamed; Wine
# resolves builtins by base name), x86_64-unix/d3d12_d3dmetal.so -> libd3dshared.dylib, a system32
# placeholder of that name in the prefix, and WINEDLLOVERRIDES d3d12=b;d3d12_d3dmetal=b.
D3D12_SHIM_SRC_DIR = os.path.join(core.HERE, "shims", "d3d12shim")
D3D12_SHIM_DLL = os.path.join(D3D12_SHIM_SRC_DIR, "d3d12.dll")
D3D12_SHIM_INSTALLED = os.path.join(core.TOOLS, "d3d12shim.dll")
D3D12_SHIM_OVERLAY = os.path.join(core.ENGINE_RENDERERS, "d3d12shim", "wine")
MINGW_GCC = "/opt/homebrew/bin/x86_64-w64-mingw32-gcc"
# Per-game environment applied whenever D3DMetal is the renderer (the shim checks the exe name itself).
# 2651280 Marvel's Spider-Man 2: its 2046 MB "ManagedBuffer" pool is viewed through typed buffers of
# more than 2^28 elements, which Metal cannot do; D3DMetal clamps them and every character whose data
# lands above the clamp stays in its bind pose (T-pose). The shim shrinks the pool to 1022 MB.
# Status 2026-10-08 evening: the shim now fixes this by itself (sm2_skin.c, on by default for
# Spider-Man2.exe): skinned models' GPU blobs are moved into a subheap in the first 1 GB of the pool.
# Nothing to set here; knobs LAYOVER_SKIN_MB / LAYOVER_IMPOSTOR_MB / LAYOVER_PLUG / LAYOVER_SKIN_LOG
# can go into games.2651280.env in config.json or the prefix's windows/system32/d3d12shim.env.
# (LAYOVER_MANAGED_MB=1022 was the earlier experiment: animates, but the city overflows 1 GB.)
GAME_FIXES = {}


def tool_exe(name):
    """A small Windows helper from tools/dev/<name>.c, built with mingw into TOOLS when missing or older than
    its source. Returns the path or None."""
    src = os.path.join(core.HERE, "tools", "dev", name + ".c")
    exe = os.path.join(core.TOOLS, name + ".exe")
    try:
        os.makedirs(core.TOOLS, exist_ok=True)
        if os.path.exists(MINGW_GCC) and os.path.isfile(src) and (not os.path.exists(exe) or os.path.getmtime(exe) < os.path.getmtime(src)):
            subprocess.run([MINGW_GCC, "-O1", "-o", exe, src], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        pass
    return exe if os.path.exists(exe) else None


def d3d12_shim_binary():
    os.makedirs(core.TOOLS, exist_ok=True)
    try:
        if os.path.exists(MINGW_GCC) and os.path.isdir(D3D12_SHIM_SRC_DIR):
            # make is a no-op when d3d12.dll is newer than its sources
            subprocess.run(["make", "-s", "-C", D3D12_SHIM_SRC_DIR], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if os.path.exists(D3D12_SHIM_DLL) and os.path.getsize(D3D12_SHIM_DLL) > 0 and not _same_content(D3D12_SHIM_DLL, D3D12_SHIM_INSTALLED):
            replace_file(D3D12_SHIM_DLL, D3D12_SHIM_INSTALLED)
    except PermissionError:
        pass
    return D3D12_SHIM_INSTALLED if os.path.exists(D3D12_SHIM_INSTALLED) else None


def d3d12_shim_installed():
    w = os.path.join(D3D12_SHIM_OVERLAY, "x86_64-windows")
    return os.path.isfile(os.path.join(w, "d3d12.dll")) and os.path.isfile(os.path.join(w, "d3d12_d3dmetal.dll")) and \
        os.path.islink(os.path.join(D3D12_SHIM_OVERLAY, "x86_64-unix", "d3d12_d3dmetal.so"))


def install_d3d12_shim(quiet=True):
    """Lay the d3d12 shim overlay out next to the D3DMetal renderer. Safe to call before every launch."""
    real = os.path.join(core.ENGINE_RENDERERS, "d3dmetal", "wine", "x86_64-windows", "d3d12.dll")
    dylib = os.path.join(core.ENGINE_RENDERERS, "d3dmetal", "external", "libd3dshared.dylib")
    if not (os.path.isfile(real) and os.path.isfile(dylib)):
        return False
    src = d3d12_shim_binary()
    if not src:
        if not quiet:
            core.warn("d3d12 shim not available (needs mingw-w64 to build); Spider-Man 2 characters will T-pose")
        return False
    w = os.path.join(D3D12_SHIM_OVERLAY, "x86_64-windows"); u = os.path.join(D3D12_SHIM_OVERLAY, "x86_64-unix")
    os.makedirs(w, exist_ok=True); os.makedirs(u, exist_ok=True)
    for dst, from_ in ((os.path.join(w, "d3d12.dll"), src), (os.path.join(w, "d3d12_d3dmetal.dll"), real)):
        if not _same_content(from_, dst):
            replace_file(from_, dst)
    so = os.path.join(u, "d3d12_d3dmetal.so")
    if not os.path.islink(so):
        if os.path.exists(so):
            os.remove(so)
        os.symlink(os.path.relpath(dylib, u), so)
    placeholder = os.path.join(core.PREFIX, "drive_c", "windows", "system32", "d3d12_d3dmetal.dll")
    stock = os.path.join(core.PREFIX, "drive_c", "windows", "system32", "d3d12.dll")
    if not os.path.isfile(placeholder) and os.path.isfile(stock):
        shutil.copy2(stock, placeholder)   # Wine only finds a builtin that has a system32 placeholder
    if not quiet:
        core.ok("d3d12 shim in place (in front of D3DMetal: Spider-Man 2 T-pose fix)")
    return True


# Programs that draw their window with Direct2D while the game they start runs on D3DMetal. Wine's Direct2D
# opens a Direct3D 10 device, D3DMetal's d3d11.dll has no D3D11CoreCreateDevice for it ("Call to unimplemented
# function D3D11.DLL.D3D11CoreCreateDevice, aborting": the Rockstar Games Launcher died that way on 2026-12-23,
# the game then says "Unable to launch game"), its device does not answer ID3D10Device and its swap chain has
# no IDXGISurface, so Direct2D cannot run on D3DMetal at all. DXMT has all of it.
# Such a program gets DXMT's dxgi/d3d11/d3d10core as native DLLs: copies without the "Wine builtin DLL" mark in
# system32 (the launcher loads them from there; copies in its own folder were ignored) plus a per-program
# "native" override. Every other program has no override, and Wine then prefers the builtin of that name,
# which is the renderer's DLL from WINEDLLPATH_PREPEND as before; the game the launcher starts has another
# exe name and keeps D3DMetal. Keyed by exe name (PlayRDR2.exe in the game's folder only starts Launcher.exe).
DXMT_HELPERS = ("Launcher.exe",)
DXMT_HELPER_DLLS = ("dxgi", "d3d11", "d3d10core")
# Programs that must not find Direct3D at all. SocialClubHelper.exe (Chromium, Rockstar's sign-in page and
# overlay) starts a GPU process that draws into the browser process's window; on the Mac driver that crashed
# three times in a row in native code (null pointer, the window belongs to another process) before Chromium
# fell back to software drawing, and by then the page load had timed out. With the DLLs "disabled" the GPU
# process gives up at once and Chromium draws in software from the start, as Steam's own browser does with
# -cef-disable-gpu.
CEF_INPROC_PROGRAMS = {"SocialClubHelper.exe": ("Program Files", "Rockstar Games", "Social Club")}
NO_D3D_PROGRAMS = {"SocialClubHelper.exe": ("d3d11", "d3d9", "d3d12"),
                   # Same table, other reason: DLLs a program must not find. After sign-in Rockstar's Launcher.exe
                   # loads nvapi64.dll (Layover reports an NVIDIA card, for DLSS) and calls a function this
                   # Wine's nvapi64 does not have: a call to address 0, "Unable to launch game". Without the
                   # DLL the launcher skips its NVIDIA questions.
                   "Launcher.exe": ("nvapi64", "nvapi")}


def install_dxmt_helpers(cfg):
    """Put DXMT's Direct3D 10/11 DLLs into system32 as native DLLs and point the programs in DXMT_HELPERS at
    them. Safe to call before every launch (a prefix update puts Wine's placeholders back); does nothing once
    in place. Returns True when it changed something."""
    src_dir = os.path.join(core.ENGINE_RENDERERS, "dxmt", "wine", "x86_64-windows")
    sys32 = os.path.join(core.PREFIX, "drive_c", "windows", "system32")
    changed = False
    for name in DXMT_HELPER_DLLS:
        try:
            with open(os.path.join(src_dir, name + ".dll"), "rb") as f:
                data = bytearray(f.read())
        except OSError:
            return False
        data[0x40:0x51] = bytes(17)   # without the mark Wine treats the file as a native DLL
        dst = os.path.join(sys32, name + ".dll")
        try:
            with open(dst, "rb") as f:
                same = f.read() == data
        except OSError:
            same = False
        if not same:
            with open(dst + ".new", "wb") as f:
                f.write(data)
            os.replace(dst + ".new", dst)
            changed = True
    for exe in DXMT_HELPERS:
        key = "Software\\Wine\\AppDefaults\\" + exe + "\\DllOverrides"
        if registry_value(key, "dxgi") != "native":
            for name in DXMT_HELPER_DLLS:
                reg_add(cfg, "HKCU\\" + key, name, "native")
            changed = True
    # shims/cefinproc: Chromium programs whose window stays empty because the GPU process draws it (see
    # version.c). Our version.dll goes next to the program and is loaded in place of Wine's.
    shim = os.path.join(core.HERE, "shims", "cefinproc", "version.dll")
    for exe, folder in CEF_INPROC_PROGRAMS.items():
        dst_dir = os.path.join(core.PREFIX, "drive_c", *folder)
        if not (os.path.isfile(shim) and os.path.isdir(dst_dir)):
            continue
        dst = os.path.join(dst_dir, "version.dll")
        with open(shim, "rb") as f:
            data = f.read()
        if not os.path.isfile(dst) or open(dst, "rb").read() != data:
            with open(dst, "wb") as f:
                f.write(data)
            changed = True
        key = "Software\\Wine\\AppDefaults\\" + exe + "\\DllOverrides"
        if registry_value(key, "version") != "native,builtin":
            reg_add(cfg, "HKCU\\" + key, "version", "native,builtin")
            changed = True
    for exe, dlls in NO_D3D_PROGRAMS.items():
        key = "Software\\Wine\\AppDefaults\\" + exe + "\\DllOverrides"
        if registry_value(key, dlls[0]) != "":
            for name in dlls:
                reg_add(cfg, "HKCU\\" + key, name, "")
            changed = True
    return changed


# Windows functions that newer programs call and this Wine build (10.0) does not have. Each becomes another
# name for a function the DLL already has that takes its arguments the same way and answers "no":
# user32's IsWindowRedirectedForPrint is a stub that returns FALSE without touching its arguments.
# 2026-12-23: Chromium 143 inside Rockstar's SocialClubHelper.exe (the launcher's sign-in page) delay-loads
# user32!IsWindowArranged when it creates its window; the import failed and the browser crashed ("Program
# Error: SocialClubHelper.exe"). GetPointerDevice and GetPointerPenInfo are the other two it imports that way.
WINE_API_FILLS = {
    "user32.dll": {"IsWindowArranged": "IsWindowRedirectedForPrint", "GetPointerDevice": "IsWindowRedirectedForPrint",
                   "GetPointerPenInfo": "IsWindowRedirectedForPrint"},
    # no arguments, returns 1 (a success code as an HRESULT); the same browser and socialclub.dll import it
    "uiautomationcore.dll": {"UiaDisconnectAllProviders": "UiaClientsAreListening"},
}


def install_api_fills():
    """Add the WINE_API_FILLS exports to the engine's 64-bit DLLs (pepatch keeps <dll>.orig). Does nothing once
    they are there. Programs that are already running keep the old file. Returns the names added."""
    added = []
    for dll, aliases in WINE_API_FILLS.items():
        path = os.path.join(core.WINE_RES, "lib", "wine", "x86_64-windows", dll)
        try:
            added += pepatch.add_export_aliases(path, aliases)
        except (OSError, ValueError, struct.error) as e:
            core.warn(f"could not add missing Windows functions to {dll}: {e}")
    return added


def ags_shim_overlay_path():
    return os.path.join(core.ENGINE_RENDERERS, "d3dmetal", "wine", "x86_64-windows", "amd_ags_x64.dll")


def install_ags_shim(quiet=True):
    """Put the AGS replacement into the D3DMetal overlay. Safe to call before every launch."""
    target = ags_shim_overlay_path()
    if not os.path.isdir(os.path.dirname(target)):
        return False
    src = ags_shim_binary()
    if not src:
        if not quiet:
            core.warn("AGS replacement DLL not available; DX12 games that bundle AMD AGS may complain about the graphics card")
        return False
    if not os.path.isfile(target) or os.path.getsize(target) != os.path.getsize(src):
        shutil.copy2(src, target)
    if not quiet:
        core.ok("AMD AGS replacement in place (D3DMetal overlay)")
    return True


def wrapper_binary():
    """Path to the compiled wrapper. A copy is kept under Application Support because macOS
    may refuse Terminal access to files in Documents (Files & Folders privacy); builds it with
    mingw-w64 if no prebuilt copy exists."""
    os.makedirs(core.TOOLS, exist_ok=True)
    try:
        if os.path.exists(WRAPPER_EXE) and 0 < os.path.getsize(WRAPPER_EXE) < WRAPPER_MAX_SIZE:
            if not os.path.exists(WRAPPER_INSTALLED) or os.path.getsize(WRAPPER_INSTALLED) != os.path.getsize(WRAPPER_EXE):
                shutil.copy2(WRAPPER_EXE, WRAPPER_INSTALLED)
    except PermissionError:
        if not os.path.exists(WRAPPER_INSTALLED):
            core.warn("macOS blocked reading the wrapper from the Documents folder.")
            core.warn("Allow Terminal in System Settings → Privacy & Security → Files and Folders → Documents, or run `layover setup` once from the original session.")
    if os.path.exists(WRAPPER_INSTALLED):
        return WRAPPER_INSTALLED
    src = os.path.join(WRAPPER_SRC_DIR, "src", "steamwebhelper-wrapper.c")
    if not os.path.exists(src):
        return None
    if not os.path.exists(MINGW_GCC):
        core.info("installing the mingw-w64 cross compiler to build the Steam web-helper wrapper (one time, ~1.5 GB)")
        subprocess.run(["brew", "install", "mingw-w64"])
    if not os.path.exists(MINGW_GCC):
        return None
    r = core.run([MINGW_GCC, "-O2", "-municode", "-DUNICODE", "-D_UNICODE", "-o", WRAPPER_INSTALLED, src,
             "-static", "-lshell32", "-mwindows"])
    if r.returncode != 0:
        core.warn("wrapper build failed: " + r.stderr[-400:])
        return None
    return WRAPPER_INSTALLED


def install_webhelper_wrapper(quiet=True):
    """Make sure every cef.win* dir has: steamwebhelper.exe = our wrapper, steamwebhelper_real.exe = Valve's.
    Safe to call before every launch; it heals whatever state Steam's updater left behind."""
    cef_root = os.path.join(core.STEAM_DIR, "bin", "cef")
    if not os.path.isdir(cef_root):
        return False
    wrapper = wrapper_binary()
    if not wrapper:
        core.warn("no web-helper wrapper available; Steam's window may be black")
        return False
    done = False
    for d in os.listdir(cef_root):
        cef = os.path.join(cef_root, d)
        target = os.path.join(cef, "steamwebhelper.exe")
        real = os.path.join(cef, "steamwebhelper_real.exe")
        if not os.path.isfile(target):
            continue
        target_is_valve = os.path.getsize(target) > WRAPPER_MAX_SIZE
        real_is_valve = os.path.isfile(real) and os.path.getsize(real) > WRAPPER_MAX_SIZE
        if target_is_valve:
            # Steam restored/updated its helper: keep the newest Valve copy as _real.
            shutil.move(target, real)
            real_is_valve = True
        if not real_is_valve:
            core.warn(f"{d}: Valve's steamwebhelper is missing; run `layover update-steam` to restore it")
            continue
        if not os.path.isfile(target) or not _same_file(wrapper, target) or os.path.getsize(target) != os.path.getsize(wrapper):
            shutil.copy2(wrapper, target)
        done = True
    if done and not quiet:
        core.ok("Steam web-helper wrapper in place")
    return done


def remove_webhelper_wrapper():
    cef_root = os.path.join(core.STEAM_DIR, "bin", "cef")
    if not os.path.isdir(cef_root):
        return
    for d in os.listdir(cef_root):
        cef = os.path.join(cef_root, d)
        target = os.path.join(cef, "steamwebhelper.exe")
        real = os.path.join(cef, "steamwebhelper_real.exe")
        if os.path.isfile(real) and os.path.getsize(real) > WRAPPER_MAX_SIZE:
            shutil.move(real, target)


# These modules are used by the functions above and import this one themselves, so they come last.
from . import steamdata, compatcheck, gameprofiles, shaderfix   # noqa: E402
