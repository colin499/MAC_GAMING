"""The game watchdog (`layover watch`): follows a running game, logs it and reacts."""

import datetime as _dt
import glob
import os
import re
import subprocess
import sys
import time

from . import core, wineenv, gameprofiles, shaderfix

# --------------------------------------------------------------------------- game watchdog
# `layover play` starts a detached `layover watch <appid>` next to every game. It (1) keeps the display
# awake while the game runs (Wine games never tell macOS they are busy, so a long cinematic with no
# input lets the screen sleep after 5 min on battery), (2) writes a health line every minute (fps from
# the shim log, the game's memory, the host's free memory, battery, CPU throttle) to logs/watch-*.log,
# and (3) when the shim's fps collapses (< 8 fps after the game ran at 20+) it saves a `sample` of the
# game plus memory/thermal state to logs/stall-*.txt and posts a notification. 2026-10-24: Spider-Man 2
# went from 60 fps to 2 fps in one second during a cinematic with nothing in any log; next time there
# will be a stack sample of the moment. It exits with the game.
WATCH_PID = os.path.join(core.ROOT, "watch.pid")


def game_host_pid():
    """Host pid of the game exe running in our prefix (the Wine process for steamapps/common/...exe). With several
    (Red Dead Redemption 2: PlayRDR2.exe stays alive next to RDR2.exe) the one using the most memory is the game."""
    out = core.sh(["ps", "-axo", "pid=,rss=,command="])
    best = None
    for line in out.splitlines():
        parts = line.split(None, 2)
        if len(parts) == 3 and wineenv.is_game_process(parts[0] + " " + parts[2]):
            try:
                cand = (int(parts[1]), int(parts[0]))
            except ValueError:
                continue
            if best is None or cand > best:
                best = cand
    return best[1] if best else None


def background_cpu():
    """CPU % of macOS's own background workers (media analysis, Spotlight, text understanding, photo analysis).
    They run when the Mac counts as idle and take CPU and GPU time from a game; see user_active() in cmd_watch."""
    try:
        out = subprocess.run(["ps", "-axo", "pcpu=,comm="], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.TimeoutExpired):
        return 0.0
    total = 0.0
    for line in out.splitlines():
        parts = line.split(None, 1)
        if len(parts) == 2 and re.search(r"mediaanalysisd|spotlightknowledged|textunderstandingd|photoanalysisd|/mdworker|/mds_stores", parts[1]):
            try:
                total += float(parts[0])
            except ValueError:
                pass
    return total


def metal_compiler_cpu():
    """CPU % of Apple's Metal shader compiler services right now (MTLCompilerService processes). High while
    the game runs = shaders being compiled (a stall with this high is a compile storm, not the GPU)."""
    out = core.sh(["ps", "-axo", "pcpu=,comm="])
    total = 0.0
    for line in out.splitlines():
        parts = line.split(None, 1)
        if len(parts) == 2 and "MTLCompilerService" in parts[1]:
            try:
                total += float(parts[0])
            except ValueError:
                pass
    return total


def shim_log_path():
    try:
        with open(wineenv.SHIM_ENV_PATH) as f:
            for line in f:
                if line.startswith("LAYOVER_D3D12_LOG="):
                    return line.split("=", 1)[1].strip()[2:].replace("\\", "/")
    except OSError:
        pass
    return None


def shim_presents(path):
    """(presents, timestamp) from the last `stats:` line of a shim log, or None."""
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 65536))
            tail = f.read().decode(errors="replace")
    except OSError:
        return None
    # One log can hold several processes' lines (Rockstar's launcher loads the shim too and reports presents=0
    # every five seconds): keep each writer's last line and take the one that presents the most.
    lastby = {}
    for m in re.finditer(r"^(\d\d:\d\d:\d\d)\.\d+ \[(\d+)\] stats: presents=(\d+)", tail, re.M):
        lastby[m.group(2)] = (int(m.group(3)), m.group(1))
    return max(lastby.values()) if lastby else None


def host_memory():
    """(free MB, used-by-apps MB) from vm_stat; free counts inactive and speculative pages too."""
    out = core.sh(["vm_stat"])
    pages = {k.strip(): int(v.strip(" .")) for k, v in (l.split(":", 1) for l in out.splitlines() if ":" in l and l.split(":", 1)[1].strip(" .").isdigit())}
    pg = 16384
    free = (pages.get("Pages free", 0) + pages.get("Pages inactive", 0) + pages.get("Pages speculative", 0) + pages.get("Pages purgeable", 0)) * pg
    used = (pages.get("Pages active", 0) + pages.get("Pages wired down", 0) + pages.get("Pages occupied by compressor", 0)) * pg
    return free >> 20, used >> 20


def cpu_throttle():
    """CPU speed limit in % from pmset (100 = no throttling), or None when macOS has nothing recorded."""
    out = core.sh(["pmset", "-g", "therm"])
    m = re.search(r"CPU_Speed_Limit\s*=\s*(\d+)", out)
    return int(m.group(1)) if m else None


def process_rss_mb(pid):
    out = core.sh(["ps", "-o", "rss=", "-p", str(pid)])
    return int(out) // 1024 if out.strip().isdigit() else 0


def big_apps(min_mb=400, limit=8):
    """[(MB, name)] of the biggest user processes, one entry per app, over min_mb."""
    out = core.sh(["ps", "-axo", "rss=,comm="])
    apps = {}
    for line in out.splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) != 2 or not parts[0].isdigit():
            continue
        mb = int(parts[0]) // 1024
        cmd = parts[1]
        if "/Applications/" in cmd or "/Library/" in cmd:
            m = re.search(r"/([^/]+)\.app/", cmd)
            name = m.group(1) if m else os.path.basename(cmd)
        else:
            name = os.path.basename(cmd)
        if name.lower() in ("kernel_task", "windowserver", "python3", "wine", "wine64-preloader", "wineserver", "caffeinate") or name.startswith("Layover"):
            continue
        apps[name] = apps.get(name, 0) + mb
    return sorted(((mb, n) for n, mb in apps.items() if mb >= min_mb), reverse=True)[:limit]


def busy_apps(min_cpu=30, limit=5):
    """[(% of one core, name)] of apps that keep a CPU core busy in the background: on battery that is play time."""
    apps = {}
    for line in core.sh(["ps", "-axo", "%cpu=,comm="]).splitlines():
        parts = line.strip().split(None, 1)
        try:
            cpu = float(parts[0].replace(",", "."))
        except (ValueError, IndexError):
            continue
        if len(parts) != 2:
            continue
        cmd = parts[1]
        m = re.search(r"/([^/]+)\.app/", cmd)
        name = m.group(1) if m else os.path.basename(cmd)
        if name.lower() in ("kernel_task", "windowserver", "python3", "wine", "wine64-preloader", "wineserver", "ps", "top") \
                or name.startswith("Layover") or re.match(r"[A-Za-z]:\\", cmd):
            continue
        apps[name] = apps.get(name, 0) + cpu
    return sorted(((round(c), n) for n, c in apps.items() if c >= min_cpu), reverse=True)[:limit]


def adapter_watts():
    """What the connected charger can deliver, in watts (pmset -g ac); None on battery or when unknown."""
    m = re.search(r"Wattage = (\d+)W", core.sh(["pmset", "-g", "ac"]))
    return int(m.group(1)) if m else None


def stall_capture(pid, name, fps, reason):
    os.makedirs(core.LOGS, exist_ok=True)
    stamp = _dt.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    path = os.path.join(core.LOGS, f"stall-{stamp}.txt")
    free, used = host_memory()
    pct, state = core.battery()
    parts = [f"Layover stall capture {stamp}: {name} (pid {pid}) at {fps:.1f} fps; {reason}",
             f"host memory: {free} MB free, {used} MB in use; game RSS {process_rss_mb(pid)} MB; battery {pct}% ({state}); CPU speed limit {cpu_throttle()}",
             f"Metal shader compiler (MTLCompilerService) CPU: {metal_compiler_cpu():.0f}%  (high = shaders compiling, not a GPU stall)",
             "", "== pmset -g therm", core.sh(["pmset", "-g", "therm"]), "", "== memory_pressure", core.sh(["memory_pressure"])[-800:],
             "", "== top (cpu)", core.sh(["top", "-l", "1", "-o", "cpu", "-n", "15", "-stats", "pid,cpu,mem,command"])[-2500:],
             "", "== sample of the game (3 s)"]
    r = core.run(["sample", str(pid), "3", "-mayDie"], timeout=60)
    parts.append(r.stdout if r.returncode == 0 else f"sample failed ({r.returncode}): {r.stderr.strip()[:300]}")
    with open(path, "w") as f:
        f.write("\n".join(parts) + "\n")
    old = sorted(glob.glob(os.path.join(core.LOGS, "stall-*.txt")), key=os.path.getmtime)
    for p in old[:-10]:
        try:
            os.remove(p)
        except OSError:
            pass
    return path


def spawn_watch(appid, name):
    """Start the detached watchdog for a game launch (one per game; an older one is told to quit)."""
    try:
        with open(WATCH_PID) as f:
            old = int(f.read().strip() or 0)
        if old and old != os.getpid():
            os.kill(old, 15)
    except (OSError, ValueError):
        pass
    try:
        os.makedirs(core.LOGS, exist_ok=True)
        log = open(os.path.join(core.LOGS, "watch.log"), "ab")
        subprocess.Popen([sys.executable, core.SCRIPT, "watch", str(appid), "--name", name],
                         stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)
    except OSError as e:
        core.warn(f"could not start the game watchdog: {e}")


def cmd_watch(args):
    name = args.name or str(args.game)
    try:
        with open(WATCH_PID, "w") as f:
            f.write(str(os.getpid()))
    except OSError:
        pass
    log_path = os.path.join(core.LOGS, "watch.log")
    try:
        if os.path.getsize(log_path) > (1 << 20):
            open(log_path, "w").close()
    except OSError:
        pass

    def w(msg):
        print(_dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), msg, flush=True)

    w(f"watch: waiting for {name} to start")
    pid = None
    for _ in range(args.wait):
        pid = game_host_pid()
        if pid:
            break
        time.sleep(1)
    if not pid:
        w("watch: the game did not start within the wait; giving up")
        try:
            os.remove(WATCH_PID)
        except OSError:
            pass
        return
    shim = shim_log_path()
    w(f"watch: {name} is pid {pid}; shim log {shim or 'none'}")
    spec = (gameprofiles.PROFILES.get(str(args.game)) or {}).get("launcher") or {}
    if spec.get("click") and core.load_config().get("launcher_click", True):
        # A launcher dialog with image buttons (Fallout 4): post a mouse click on PLAY so a controller is enough.
        exe = wineenv.tool_exe("clickwin")
        if exe:
            target = spec.get("class") or ("title=" + spec.get("title", ""))
            for _ in range(30):
                if wineenv.wine(core.load_config(), [exe, target, str(spec["click"][0]), str(spec["click"][1]), "top"]) == 0:
                    w(f"watch: clicked PLAY in the launcher ({spec.get('exe', '')})")
                    break
                time.sleep(2)
            else:
                w("watch: launcher window not found; click PLAY yourself")
    def keep_awake(p):
        try:
            return subprocess.Popen(["caffeinate", "-d", "-i", "-w", str(p)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            return None

    def user_active():
        """Tell macOS the user is at the machine (IOPMAssertionDeclareUserActivity through caffeinate -u) for the
        next few seconds. Controller input and keys sent inside Wine do not reset macOS's idle timer, and an "idle"
        Mac on the charger starts its background work in the middle of a game: on 2026-11-13 (the day of the
        macOS 27 update) mediaanalysisd + Spotlight ran at ~300% CPU with a GPU client during unattended test
        runs and dropped to 0% within 20 s of this call. Called every 5 s while the game presents frames."""
        try:
            subprocess.Popen(["caffeinate", "-u", "-t", "7"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            pass

    def successor():
        """A launcher (Fallout4Launcher.exe) hands over to the game's own exe and exits: the watched pid dies
        while the game goes on. Look for the game's process for a few seconds before calling it an exit."""
        for _ in range(8):
            p = game_host_pid()
            if p and p != pid:
                return p
            time.sleep(1)
        return None

    caf = keep_awake(pid)
    if caf:
        w("watch: display kept awake while the game runs (caffeinate)")
    wcfg = core.load_config()
    live_cap = None
    last = None
    good = 0            # consecutive 5 s windows at 20+ fps
    stalled = False
    captures = 0
    minute = 0
    fps = 0.0
    ac_peak = None      # highest battery level seen since the charger was plugged in
    ac_warned = False
    while True:
        time.sleep(5)
        try:
            os.kill(pid, 0)
        except OSError:
            nxt = successor()
            if not nxt:
                break
            w(f"watch: pid {pid} ended (launcher); {name} continues as pid {nxt}")
            pid = nxt
            if caf and caf.poll() is None:
                caf.terminate()
            caf = keep_awake(pid)
            last = None; good = 0; stalled = False
            continue
        if minute % 12 == 1:   # a wrapper exe that stays alive (PlayRDR2.exe): move on to the real game once it runs
            big = game_host_pid()
            if big and big != pid:
                w(f"watch: following {name} as pid {big} (pid {pid} is its starter)")
                pid = big
                if caf and caf.poll() is None:
                    caf.terminate()
                caf = keep_awake(pid)
        batt = wineenv.on_battery()
        cap = wineenv.effective_fps_cap(wcfg, args.game, batt)
        if cap != live_cap:
            wineenv.write_live(cap)
            if live_cap is not None:
                w(f"power: {'on battery' if batt else 'on the charger'} -> frame cap {cap or 'off'}")
            live_cap = cap
        cur = shim_presents(shim) if shim else None
        if cur and last and cur[1] != last[1]:
            fps = (cur[0] - last[0]) / 5.0
            if fps >= 5:
                user_active()
            if fps >= 20:
                good = min(good + 1, 6)
                if stalled:
                    w(f"recovered: {fps:.1f} fps")
                    stalled = False
            elif fps < args.stall_fps and good >= 6 and not stalled:
                if fps == 0:   # no presents at all: usually the game shutting down, not a stall; give it a moment
                    time.sleep(3)
                    try:
                        os.kill(pid, 0)
                    except OSError:
                        break
                stalled = True
                reason = f"after {good * 5}+ s above 20 fps"
                w(f"STALL: {fps:.1f} fps {reason}")
                if captures < 3:
                    captures += 1
                    path = stall_capture(pid, name, fps, reason)
                    w(f"saved {path}")
                    macapp.notify("Layover", f"{name} dropped to {fps:.0f} fps; diagnostics saved to logs/{os.path.basename(path)}")
        if cur:
            last = cur
        minute += 1
        if minute % 12 == 0:
            free, used = host_memory()
            pct, state = core.battery()
            # A charger that delivers less than the game draws: the battery empties while "charging", and near
            # empty the Mac slows down (2026-12-22: 29% -> 6% in half an hour of Spider-Man 2 on the charger,
            # then 45 -> 20 fps). Say so once per time on the charger, while there is still charge left.
            if batt or pct is None:
                ac_peak = None; ac_warned = False
            else:
                ac_peak = pct if ac_peak is None else max(ac_peak, pct)
                if not ac_warned and ac_peak - pct >= 5:
                    ac_warned = True
                    watts = adapter_watts()
                    w(f"power: battery fell from {ac_peak}% to {pct}% on the charger" + (f" ({watts} W)" if watts else ""))
                    macapp.notify("Layover", f"The charger is not keeping up: battery {ac_peak}% → {pct}% while plugged in"
                                  + (f" ({watts} W charger)" if watts else "") + ". The game slows down when it runs low; a stronger charger or a lower frame cap stops the drain.")
            thr = cpu_throttle()
            mtl = metal_compiler_cpu()
            bg = background_cpu()
            w(f"health: {fps:.1f} fps | game {process_rss_mb(pid)} MB | host free {free} MB | battery {pct}% {state or ''}" + (f" | cpu limit {thr}%" if thr not in (None, 100) else "") + (f" | shader compiler {mtl:.0f}%" if mtl >= 5 else "") + (f" | macOS background work {bg:.0f}% CPU" if bg >= 50 else ""))
    w(f"watch: {name} exited")
    if str(args.game) in shaderfix.SHADERFIX:
        try:
            b, u, f = shaderfix.shaderfix_build(args.game)
            if b or u or f:
                w(f"shader fixes: built {b}, unchanged {u}, failed {f} (ready for the next launch)")
        except Exception as e:   # never let a build problem take the watchdog down
            w(f"shader fixes: build error {e}")
    if caf and caf.poll() is None:
        caf.terminate()
    try:
        os.remove(WATCH_PID)
    except OSError:
        pass


# These modules are used by the functions above and import this one themselves, so they come last.
from . import macapp   # noqa: E402
