"""The start-up check (`layover check <game>`): start a game, watch its first minute, say what happened, close it."""

import argparse
import os
import re
import tempfile
import time

from . import core, wineenv, steamdata, gameprofiles, watchdog, commands

# What a healthy start looks like in a game's own log, per appid. `expect`: every pattern must show up;
# `fail`: any of them ends the check. Kept apart from gameprofiles.PROFILES on purpose: a change there
# makes `layover play` apply the profile's settings again.
STARTUP = {
    "2651280": {   # Marvel's Spider-Man 2: its launcher writes all of this before PLAY is pressed
        "log": "Documents/Marvel's Spider-Man 2/Marvel's Spider-Man 2.log",
        "expect": {
            "the game found its graphics driver": r"Successfully found GPU Driver Info",
            "the game set up its upscalers": r"\[NxUpscaler\] \w+ init, code",   # ([Settings] lines come only after PLAY)
        },
        "fail": {
            "the game found no graphics driver (it shows two warning windows then)": r"Failed to get GPU Driver Info",
            "DLSS did not start": r"DLSS init, code = \w+, info: NVSDK_NGX_Result_FAIL",
        },
    },
}

_WINDOW = re.compile(r"^hwnd \S+ pid (\d+) class='(.*?)' title='(.*?)' rect (-?\d+),(-?\d+)-(-?\d+),(-?\d+)( \[FOREGROUND\])? exe='(.*?)'$", re.M | re.S)
_CHILD = re.compile(r"^    child \S+ class='(.*?)' text='(.*?)'$", re.M | re.S)


def parse_windows(text):
    """winlist.exe's output as [{pid, cls, title, rect, exe, texts}] (visible top-level windows of the prefix;
    texts = what their child controls say, which for a message box is the message)."""
    wins = []
    marks = [m for m in _WINDOW.finditer(text)]
    for i, m in enumerate(marks):
        body = text[m.end():marks[i + 1].start() if i + 1 < len(marks) else len(text)]
        wins.append({"pid": int(m[1]), "cls": m[2], "title": m[3], "rect": tuple(int(m[k]) for k in (4, 5, 6, 7)),
                     "exe": m[9], "texts": [c[2].strip() for c in _CHILD.finditer(body) if c[2].strip()]})
    return wins


def list_windows(cfg):
    """The prefix's visible windows, or None when the helper is missing (no mingw compiler to build it)."""
    exe = wineenv.tool_exe("winlist")
    if not exe:
        return None
    fd, path = tempfile.mkstemp(prefix="layover-winlist-", suffix=".txt")
    os.close(fd)
    try:
        wineenv.wine(cfg, [exe], log=path)
        with open(path, errors="replace") as f:
            return parse_windows(f.read())
    finally:
        os.remove(path)


def is_game_exe(path):
    return "/steamapps/common/" in path.lower().replace("\\", "/")


def dialogs_in(wins):
    """Message boxes (window class #32770) that are not Steam's: a game's warning, a crash report, an error."""
    out = []
    for w in wins:
        base = w["exe"].replace("\\", "/").rsplit("/", 1)[-1].lower()
        if w["cls"] == "#32770" and not base.startswith("steam"):
            out.append(w)
    return out


def read_new(path, since):
    """A log's text if it was written after `since` (games start a new log at each launch), else ''."""
    try:
        if os.path.getmtime(path) < since:
            return ""
        with open(path, errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def close_after_check(cfg, steam_was_running):
    """Leave things as they were. The game is asked to close first, like a click on its window's close button:
    a game that is killed leaves Steam's "cloud sync failed" prompt for the next launch. The check never loads a
    save, so there is nothing a clean exit could overwrite. What ignores the request is ended by force."""
    wineenv.close_games(cfg)
    for exe in wineenv.running_game_exes():
        wineenv.wine(cfg, ["taskkill", "/F", "/IM", exe])
    if not steam_was_running:
        wineenv.wineserver_kill(cfg)


def cmd_check(args):
    cfg = core.load_config()
    g = steamdata.find_game(args.game, steamdata.all_games())
    if not g:
        core.die(f"no installed game matches '{args.game}' (layover library)", 3)
    if g["where"] == "mac":
        core.die(f"{g['name']} runs in native Mac Steam; there is nothing for Layover to check", 2)
    commands.require_setup()
    if wineenv.running_game_exes():
        core.die("a game is running: close it first (the check starts and closes the game itself)", 2)
    appid = str(g["appid"])
    spec = STARTUP.get(appid) or {}
    game_log = gameprofiles.profile_ini_path(spec["log"], g) if spec.get("log") else None
    steam_was_running = core.steam_running()
    t0 = time.time()
    core.head(f"Start-up check: {g['name']}")
    commands.cmd_play(argparse.Namespace(game=appid, offline=args.offline, install=False))

    problems = []          # what went wrong, in words
    seen = {"process": None, "window": None, "frames": 0, "expect": set()}
    dialogs = []
    passed_at = None
    have_winlist = True
    gone = 0
    asking = 0
    while time.time() - t0 < args.timeout:
        time.sleep(4)
        now = time.time() - t0
        running = wineenv.running_game_exes()
        if running and seen["process"] is None:
            seen["process"] = now
            core.ok(f"game process started after {now:.0f} s ({', '.join(sorted(running))})")
        if seen["process"] is not None:
            gone = 0 if running else gone + 1
            if gone >= 2:
                problems.append(f"the game ended by itself {now:.0f} s after the launch")
                break
        elif not steamdata.steam_launch_prompt(appid):
            asking = 0
        elif now > 30 and (asking := asking + 1) >= 4:
            # four looks in a row, and not in the first seconds: Steam's log still ends with the previous
            # session until it has started, and a launch passes through "waiting" for a second by itself
            problems.append("Steam is asking something before it starts the game: answer it in Steam's window, then run the check again")
            break
        if seen["process"] is None:
            continue
        wins = list_windows(cfg) if have_winlist else None
        if wins is None:
            have_winlist = False
        else:
            dialogs = dialogs_in(wins)
            if dialogs:
                for d in dialogs:
                    problems.append(f"a message window came up: \"{d['title']}\" — " + (" / ".join(t.replace("\n", " ") for t in d["texts"] if len(t) > 3)[:400] or "no text"))
                break
            if seen["window"] is None and any(is_game_exe(w["exe"]) and w["rect"][2] - w["rect"][0] > 50 for w in wins):
                seen["window"] = now
                core.ok(f"game window up after {now:.0f} s")
        text = read_new(game_log, t0) if game_log else ""
        for label, pat in (spec.get("fail") or {}).items():
            if re.search(pat, text):
                problems.append(label)
        if problems:
            break
        for label, pat in (spec.get("expect") or {}).items():
            if label not in seen["expect"] and re.search(pat, text):
                seen["expect"].add(label)
                core.ok(label)
        shim = watchdog.shim_log_path()
        if shim and os.path.exists(shim) and os.path.getmtime(shim) >= t0:
            p = watchdog.shim_presents(shim)
            seen["frames"] = p[0] if p else 0
        ready = (seen["window"] is not None or not have_winlist) and len(seen["expect"]) == len(spec.get("expect") or {})
        if ready and passed_at is None:
            passed_at = now
            core.info(f"looks started; watching {args.hold} s more for late message windows")
        if passed_at is not None and now - passed_at >= args.hold:
            break
    else:
        if passed_at is None:
            if seen["process"] is None:
                problems.append(f"no game process within {args.timeout} s (is Steam waiting for something? look at its window)")
            else:
                if have_winlist and seen["window"] is None:
                    problems.append(f"no game window within {args.timeout} s")
                for label in (spec.get("expect") or {}):
                    if label not in seen["expect"]:
                        problems.append(f"not seen in the game's log: {label}")

    if not have_winlist:
        core.warn("could not look at the game's windows (the helper needs the mingw compiler): message windows would go unnoticed")
    if seen["frames"]:
        core.ok(f"{seen['frames']} frames drawn through Layover's Direct3D 12 layer")
    elif seen["process"] is not None and not problems:
        core.info("no frames counted (normal for a DirectX 11 game, or while a launcher waits for a click)")
    if not spec and not problems:
        core.info("no game-specific checks are known for this game: process, window and message windows only")
    if args.keep:
        core.info("left running (--keep)")
    elif seen["process"] is not None or not steam_was_running:
        close_after_check(cfg, steam_was_running)
        core.info("game closed" + ("" if steam_was_running else ", Steam quit (it was not running before)"))
    if problems:
        for p in problems:
            core.bad(p)
        core.die(f"{g['name']} did not start cleanly", 1)
    core.ok(f"{g['name']} starts cleanly")
