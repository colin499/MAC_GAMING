"""Building Layover.app, the Finder app."""

import argparse
import glob
import os
import shutil
import subprocess
import sys
import time

from . import core, wineenv, steamdata, commands

# --------------------------------------------------------------------------- the Finder app
APP_DIR = os.path.expanduser("~/Applications/Layover.app")
APP_SRC_ICON = os.path.join(core.HERE, "app", "Layover.icns")
APP_SRC_DIR = os.path.join(core.HERE, "app", "LayoverApp")                  # the library window (AppKit, Swift)
APP_BIN = os.path.join(APP_DIR, "Contents", "MacOS", "LayoverApp")
APP_BUILD_STAMP = os.path.join(APP_DIR, "Contents", "Resources", "LayoverApp.sources")
MENU_ACTIONS = ["Open Steam", "Quit Steam", "Flight mode", "Back online"]   # the no-Swift fallback dialog


def app_sources():
    return sorted(glob.glob(os.path.join(APP_SRC_DIR, "*.swift")))


def app_binary(quiet=True):
    """Compile app/LayoverApp/*.swift into the bundle when missing or stale (newest source, or a changed file
    list). Returns the path or None. The Command Line Tools' newest SDK can be ahead of their swiftc (seen
    2026-10-11: SDK 26.2 vs Swift 6.1.2 -> "this SDK is not supported by the compiler"), so the MacOSX15+
    SDKs in the same folder are tried from newest to oldest."""
    srcs = app_sources()
    if not srcs:
        return None
    stamp = "\n".join(os.path.basename(p) for p in srcs)
    try:
        newest = max(os.path.getmtime(p) for p in srcs)
        with open(APP_BUILD_STAMP) as f:
            same_list = f.read() == stamp
        if same_list and os.path.exists(APP_BIN) and os.path.getmtime(APP_BIN) >= newest:
            return APP_BIN
    except OSError:
        pass
    os.makedirs(os.path.dirname(APP_BIN), exist_ok=True)
    os.makedirs(os.path.dirname(APP_BUILD_STAMP), exist_ok=True)
    if not quiet:
        core.info("building the library app (swiftc, about 20 s)")
    sdks = [None] + sorted(glob.glob("/Library/Developer/CommandLineTools/SDKs/MacOSX1[5-9]*.sdk"), reverse=True)
    last_err = ""
    for sdk in sdks:
        cmd = ["xcrun", "swiftc", "-O", "-swift-version", "5", "-target", "arm64-apple-macosx14.0", "-module-name", "LayoverApp"] \
            + (["-sdk", sdk] if sdk else []) + ["-framework", "AppKit", "-o", APP_BIN] + srcs
        r = core.run(cmd)
        if r.returncode == 0 and os.path.exists(APP_BIN):
            with open(APP_BUILD_STAMP, "w") as f:
                f.write(stamp)
            for old in ("LayoverMenu",):   # the pre-2026-11 pinball menu binary
                try:
                    os.remove(os.path.join(os.path.dirname(APP_BIN), old))
                except OSError:
                    pass
            if not quiet:
                core.ok("library app built" + (f" (SDK {os.path.basename(sdk)})" if sdk else ""))
            return APP_BIN
        errs = [l for l in (r.stderr or "").splitlines() if "error:" in l]
        if errs and "not supported by the compiler" not in r.stderr:
            last_err = errs[0]
            break   # a real compile error: other SDKs will not help
    if not quiet:
        core.warn("could not build the library app (swiftc)" + (f": {last_err[:160]}" if last_err else "") + "; Layover.app falls back to a plain list dialog")
    return None


def osa(script):
    """Run AppleScript, return its stdout (empty string if the user cancelled)."""
    r = core.run(["osascript", "-e", script])
    return r.stdout.strip() if r.returncode == 0 else ""


def notify(title, text):
    core.run(["osascript", "-e", f'display notification "{text}" with title "{title}"'])


def cmd_app(args):
    """Build ~/Applications/Layover.app: a double-clickable app (no Terminal) that launches a game."""
    macos = os.path.join(APP_DIR, "Contents", "MacOS"); res = os.path.join(APP_DIR, "Contents", "Resources")
    os.makedirs(macos, exist_ok=True); os.makedirs(res, exist_ok=True)
    with open(os.path.join(APP_DIR, "Contents", "Info.plist"), "w") as f:
        f.write(f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>Layover</string>
  <key>CFBundleDisplayName</key><string>Layover</string>
  <key>CFBundleIdentifier</key><string>local.layover.launcher</string>
  <key>CFBundleVersion</key><string>1</string>
  <key>CFBundleShortVersionString</key><string>1.0</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleExecutable</key><string>Layover</string>
  <key>CFBundleIconFile</key><string>Layover</string>
  <key>LSMinimumSystemVersion</key><string>14.0</string>
  <key>LSApplicationCategoryType</key><string>public.app-category.games</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>LayoverScript</key><string>{os.path.join(core.HERE, 'layover')}</string>
  <key>LayoverPython</key><string>{sys.executable}</string>
</dict></plist>
""")
    launcher = os.path.join(macos, "Layover")
    with open(launcher, "w") as f:
        f.write(f"""#!/bin/zsh
# Layover.app: opens the library window (LayoverApp, Swift) which drives `layover` from the repo; without the
# Swift build it falls back to `layover app-launch` (a plain list dialog). Any python3 will do (stdlib only).
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
export LAYOVER_SCRIPT="{os.path.join(core.HERE, 'layover')}"
for py in /opt/homebrew/bin/python3 /usr/local/bin/python3 /usr/bin/python3; do
  [ -x "$py" ] && export LAYOVER_PYTHON="$py" && break
done
APP="$(dirname "$0")/LayoverApp"
[ -x "$APP" ] && exec "$APP" >> "{os.path.join(core.LOGS, 'app.log')}" 2>&1
[ -n "$LAYOVER_PYTHON" ] && exec "$LAYOVER_PYTHON" "$LAYOVER_SCRIPT" app-launch >> "{os.path.join(core.LOGS, 'app.log')}" 2>&1
osascript -e 'display dialog "Layover needs python3 (install the Xcode Command Line Tools or Homebrew python)." buttons {{"OK"}} with icon stop'
""")
    os.chmod(launcher, 0o755)
    if os.path.exists(APP_SRC_ICON):
        shutil.copy2(APP_SRC_ICON, os.path.join(res, "Layover.icns"))
    binary = app_binary(quiet=False)
    core.run(["touch", APP_DIR])   # make Finder notice the icon
    if getattr(args, "snapshot", None):
        if not binary:
            core.die("no library app binary to snapshot")
        r = core.run([binary, "--snapshot", args.snapshot, "--wait-covers", "5"])
        print(r.stdout.strip() or r.stderr.strip())
        return
    core.ok(f"{APP_DIR} built (double-click it, or Spotlight → Layover)")
    core.info("the library window shows every game you own; Install, Play and Remove from there. Steam starts on its own if needed")


def cmd_app_launch(args):
    """What Layover.app runs: pick a game in a dialog, then play it. Errors go to a dialog, not a terminal."""
    try:
        app_log = os.path.join(core.LOGS, "app.log")
        if os.path.exists(app_log) and os.path.getsize(app_log) > (1 << 20):
            open(app_log, "w").close()   # the launcher appends forever; start over past 1 MB
    except OSError:
        pass
    try:
        cfg = core.load_config()
        if not (core.engine_ready() and core.steam_installed()):
            osa('display dialog "Layover is not set up yet. Open Terminal in the MAC_GAMING folder and run:  ./layover setup" buttons {"OK"} default button 1 with icon stop')
            return
        games = [g for g in steamdata.all_games() if g["where"] == "windows"]
        games.sort(key=lambda g: g["name"].lower())
        names = [g["name"] for g in games if g["ready"]]
        status = f"STEAM {'ON' if core.steam_running() else 'OFF'} · {'FLIGHT MODE' if steamdata.wants_offline() else 'ONLINE MODE'} · {len(names)} GAME{'S' if len(names) != 1 else ''} READY"
        # the plain dialog: only reached when the Swift library app could not be built (see cmd_app)
        items = names + MENU_ACTIONS
        lst = ", ".join('"' + n.replace('"', "'") + '"' for n in items)
        default = '"' + (names[0].replace('"', "'") if names else "Open Steam") + '"'
        pick = osa(f'choose from list {{{lst}}} with title "Layover" with prompt "What do you want to play? ({status.lower()})" default items {{{default}}} OK button name "Launch"')
        if not pick or pick == "false":
            return
        if pick == "Open Steam":
            commands.cmd_steam(argparse.Namespace(offline=False, online=False, extra=[]))
            notify("Layover", "Steam is starting")
            return
        if pick == "Quit Steam":
            commands.cmd_kill(argparse.Namespace())
            notify("Layover", "Steam closed")
            return
        if pick in ("Flight mode", "Back online"):
            offline = pick.startswith("Flight")
            if core.steam_running() or core.native_steam_running():
                if core.steam_running():
                    wineenv.wineserver_kill(cfg)
                if core.native_steam_running():
                    subprocess.run(["osascript", "-e", 'tell application "Steam" to quit'], capture_output=True)
                for _ in range(30):
                    if not core.steam_running() and not core.native_steam_running():
                        break
                    time.sleep(1)
            for where in ("windows", "mac"):
                steamdata.set_offline_mode(where, offline)
            if offline:
                missing = [g["name"] for g in games if not g["ready"]]
                msg = "Steam will start in OFFLINE mode (no internet needed). Open Layover again and pick a game to play."
                if missing:
                    msg += " Not ready for offline play (launch once while online): " + ", ".join(missing)
                osa(f'display dialog "{msg}" buttons {{"OK"}} default button 1 with title "Layover"')
            else:
                osa('display dialog "Steam will start in online mode again (cloud saves sync at the next launch)." buttons {"OK"} default button 1 with title "Layover"')
            return
        g = next((g for g in games if g["name"].replace('"', "'") == pick), None)
        if not g:
            core.die(f"game '{pick}' not found")
        notify("Layover", f"Launching {g['name']}" + ("" if core.steam_running() else " (starting Steam first, about 20 s)"))
        commands.cmd_play(argparse.Namespace(game=g["appid"], offline=False))
    except SystemExit as e:
        if e.code not in (0, None):
            osa(f'display dialog "Layover could not launch that. See {core.LOGS}/app.log" buttons {{"OK"}} default button 1 with icon stop')
        raise
    except Exception as e:
        msg = str(e).replace('"', "'")[:300]
        osa(f'display dialog "Layover hit an error: {msg}" buttons {{"OK"}} default button 1 with icon stop')
        raise


def cmd_menu(args):
    items = [
        ("Launch Steam (Windows games)", lambda: commands.cmd_steam(argparse.Namespace(offline=False, online=False, extra=[]))),
        ("Launch Steam OFFLINE (on the plane)", lambda: commands.cmd_steam(argparse.Namespace(offline=True, online=False, extra=[]))),
        ("List installed games", lambda: commands.cmd_games(None)),
        ("Play a game", lambda: commands.cmd_play(argparse.Namespace(game=input("  game name: "), offline=False))),
        ("Controller check", lambda: commands.cmd_controller(argparse.Namespace(test=False, seconds=15, open_settings=False))),
        ("Controller input test (15 s)", lambda: commands.cmd_controller(argparse.Namespace(test=True, seconds=15, open_settings=False))),
        ("Pre-flight checklist", lambda: commands.cmd_flight(argparse.Namespace(go=False, set_offline=False, online=False))),
        ("Pre-flight + set offline + launch", lambda: commands.cmd_flight(argparse.Namespace(go=True, set_offline=True, online=False))),
        ("Back online (after the flight)", lambda: commands.cmd_flight(argparse.Namespace(go=False, set_offline=False, online=True))),
        ("Doctor (health check)", lambda: commands.cmd_doctor(None)),
        ("Setup / repair", lambda: commands.cmd_setup(argparse.Namespace(reinstall=False, d3dmetal=False, no_launch=True))),
        ("Stop Steam", lambda: commands.cmd_kill(None)),
    ]
    while True:
        core.head(f"✈  {core.APP_NAME}")
        for i, (label, _) in enumerate(items, 1):
            print(f"  {i:>2}. {label}")
        print("   q. quit")
        try:
            choice = input("\n  > ").strip().lower()
        except EOFError:
            return
        if choice in ("q", "quit", "exit", ""):
            return
        if choice.isdigit() and 1 <= int(choice) <= len(items):
            try:
                items[int(choice) - 1][1]()
            except SystemExit:
                pass
            except KeyboardInterrupt:
                print()
        else:
            core.warn("pick a number")
