"""The commands behind `layover <command>`."""

import argparse
import datetime as _dt
import json
import os
import shutil
import subprocess
import time

from . import core, wineenv, steamdata, compatcheck, gameprofiles, shaderfix, watchdog

# --------------------------------------------------------------------------- commands
def cmd_doctor(args):
    core.head(f"{core.APP_NAME} {core.VERSION} — doctor")
    cfg = core.load_config()
    if core.is_apple_silicon():
        core.ok(f"{core.chip()}, macOS {core.mac_version()}")
    else:
        core.bad("Intel Mac detected — Layover is built for Apple Silicon")
    core.ok("Rosetta 2 installed") if core.rosetta_installed() else core.bad("Rosetta 2 missing → softwareupdate --install-rosetta --agree-to-license")
    ver = core.engine_version()
    core.ok(f"engine: {ver}") if ver else core.bad("engine not installed → layover setup")
    for r in core.RENDERER_CHOICES:
        (core.ok if wineenv.renderer_installed(r) else core.bad)(f"renderer {r}: " + core.RENDERER_HELP[r])
    (core.ok if os.path.isfile(wineenv.ags_shim_overlay_path()) else core.warn)("AMD AGS replacement in D3DMetal overlay (DX12 games that bundle amd_ags_x64.dll)")
    (core.ok if wineenv.d3d12_shim_installed() else core.warn)("d3d12 shim in front of D3DMetal (per-game fixes; Spider-Man 2 T-pose work, see HANDOFF.md)")
    if os.path.isdir(os.path.join(core.PREFIX, "drive_c")):
        core.ok("Steam prefix exists")
    else:
        core.bad("Steam prefix missing → layover setup")
    if core.steam_installed():
        accts = steamdata.steam_accounts("windows")
        who = ", ".join(v.get("PersonaName") or v.get("AccountName") or "?" for v in accts.values()) or "nobody logged in yet"
        core.ok(f"Windows Steam installed ({who})")
    else:
        core.bad("Windows Steam not installed → layover setup")
    if core.steam_installed():
        real = os.path.join(core.STEAM_DIR, "bin", "cef", "cef.win64", "steamwebhelper_real.exe")
        core.info("Steam web-helper wrapper " + ("active" if os.path.isfile(real) else "off") + " (layover config webhelper_wrapper on|off)")
    if os.path.isdir(core.NATIVE_STEAM_APP):
        core.ok("native Mac Steam also present (for Mac-native games)")
    fd = core.free_disk()
    (core.ok if fd > 50 << 30 else core.warn)(f"free disk: {core.human(fd)}")
    pads = compatcheck.xbox_controllers()
    if pads:
        for p in pads:
            core.ok(f"controller: {p['name']} via {p['link']}" + (f", battery {p['battery']}" if p['battery'] else ""))
    else:
        core.info("no Xbox controller connected right now (layover controller)")
    core.info(f"renderer default: {cfg['renderer']}, msync: {'on' if cfg['msync'] else 'off'}")
    gpu = wineenv.registered_gpu()
    core.info(f"D3DMetal identity: {cfg.get('d3dmetal_identity', 'apple')}" + (f" (registry GPU: {gpu[2]}, {gpu[0]:04x}:{gpu[1]:04x})" if gpu else " (no GPU registered in the prefix yet)"))
    core.info(f"data: {core.ROOT}")
    print()


def cmd_setup(args):
    core.head(f"{core.APP_NAME} setup")
    if not core.is_apple_silicon():
        core.die("Layover needs an Apple Silicon Mac.")
    major = int(core.mac_version().split(".")[0])
    if major < 14:
        core.die("macOS 14 Sonoma or newer is required (DXMT needs Metal 3).")
    core.ensure_dirs()
    cfg = core.load_config()
    core.save_config(cfg)

    # 1. Rosetta
    if core.rosetta_installed():
        core.ok("Rosetta 2 present")
    else:
        core.info("installing Rosetta 2 (Apple will ask you to agree to its license)")
        r = subprocess.run(["softwareupdate", "--install-rosetta", "--agree-to-license"])
        if r.returncode != 0 or not core.rosetta_installed():
            core.die("Rosetta install failed. Run manually:  softwareupdate --install-rosetta --agree-to-license")
        core.ok("Rosetta 2 installed")

    # 2. Engine (Wine + runtime + DXMT + D3DMetal in one go)
    if core.engine_ready() and wineenv.renderer_installed("dxmt") and wineenv.renderer_installed("d3dmetal") and not args.reinstall:
        core.ok(f"engine present: {core.engine_version()}")
    else:
        core.info("D3DMetal (inside the runtime bundle) is Apple-licensed for non-commercial use only:")
        core.info("  https://github.com/user-attachments/files/23971305/License.pdf")
        wineenv.assemble_engine()
        if not core.engine_ready():
            core.die("engine layout unexpected after extraction")
        core.ok(f"engine installed: {core.engine_version()}")
    for r in core.RENDERER_CHOICES:
        (core.ok if wineenv.renderer_installed(r) else core.bad)(f"renderer {r}")
    for old in core.LEGACY_ENGINES:
        if os.path.isdir(old):
            if core.steam_running():
                core.info(f"old engine {os.path.basename(old)} still in use by the running Steam; removed on the next setup")
            else:
                shutil.rmtree(old, ignore_errors=True)
                shutil.rmtree(core.RENDERERS, ignore_errors=True)
                core.info(f"removed old engine {os.path.basename(old)}")

    # 4. Prefix
    if os.path.isdir(os.path.join(core.PREFIX, "drive_c")) and not args.reinstall:
        core.ok("Steam prefix present")
    else:
        core.info("creating the Windows environment (prefix) — about 30 seconds")
        os.makedirs(core.PREFIX, exist_ok=True)
        log = wineenv.new_log("setup")
        env = wineenv.wine_env(cfg)
        r = subprocess.run([core.WINE, "wineboot", "--init"], env=env, stdout=open(log, "ab"), stderr=subprocess.STDOUT)
        wineenv.wineserver_wait(cfg)
        if r.returncode != 0 or not os.path.isdir(os.path.join(core.PREFIX, "drive_c")):
            core.die(f"prefix creation failed, see {log}")
        wineenv.reg_add(cfg, r"HKCU\Software\Wine\Mac Driver", "RetinaMode", "y" if cfg["retina"] else "n")
        # Steam's web UI is happier at Windows 10; wineboot default is already win10, set explicitly.
        wineenv.wine(cfg, ["winecfg", "-v", "win10"])
        wineenv.wineserver_wait(cfg)
        core.ok("prefix ready")

    # 5. Steam
    wineenv.install_ags_shim(quiet=False)
    wineenv.install_d3d12_shim(quiet=False)

    if core.steam_installed() and not args.reinstall:
        core.ok("Windows Steam present")
    else:
        setup_exe = core.download(core.STEAM_SETUP_URL, os.path.join(core.CACHE, "SteamSetup.exe"), None, "Steam installer")
        core.info("installing Steam silently")
        log = wineenv.new_log("steam-install")
        wineenv.wine(cfg, [setup_exe, "/S"], log=log)
        wineenv.wineserver_wait(cfg)
        if not core.steam_installed():
            core.die(f"Steam install failed, see {log}")
        core.ok("Windows Steam installed")
    if cfg.get("webhelper_wrapper", False):
        wineenv.install_webhelper_wrapper(quiet=False)

    print()
    core.ok(core.paint("Setup complete.", core.C.B))
    macapp.cmd_app(args)   # keep ~/Applications/Layover.app in sync
    core.info("Next:  layover steam        (first launch downloads Steam's update, then shows the login window)")
    core.info("Then:  install games in Steam as usual, and `layover games` / `layover play <name>`")
    core.info("Before a flight:  layover flight")
    print()
    if not args.no_launch and core.tty():
        try:
            ans = input("  Launch Steam now? [Y/n] ").strip().lower()
        except EOFError:
            ans = "n"
        if ans in ("", "y", "yes"):
            cmd_steam(argparse.Namespace(offline=False, online=False, game=None, extra=[]))


def require_setup():
    if not core.engine_ready() or not core.steam_installed():
        core.die("not set up yet → run: layover setup", 5)


STATE_PATH = os.path.join(core.ROOT, "running.json")


def running_state():
    try:
        with open(STATE_PATH) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def running_renderer():
    return running_state().get("renderer")


def remove_legacy_engines():
    """Delete engine folders from earlier experiments (2+ GB). Only while nothing runs in the prefix."""
    if core.steam_running() or core.prefix_running():
        return
    for old in core.LEGACY_ENGINES + [core.RENDERERS]:
        if os.path.isdir(old):
            shutil.rmtree(old, ignore_errors=True)
            core.info(f"removed old engine files {os.path.basename(old)}")


def launch_steam(cfg, game=None, offline=None, extra_args=None):
    """Start Windows Steam in our prefix (detached). Returns log path."""
    remove_legacy_engines()
    if offline is not None:
        steamdata.set_offline_mode("windows", offline)
    renderer = core.resolve_renderer(cfg, game)
    if not wineenv.renderer_installed(renderer):
        core.die(f"renderer '{renderer}' is not installed → layover setup")
    args = [core.STEAM_EXE] + list(cfg.get("steam_args") or []) + list(extra_args or [])
    if cfg.get("webhelper_wrapper", False):
        wineenv.install_webhelper_wrapper()
        # keep Steam's self-check from putting its own helper back over the wrapper
        args += ["-noverifyfiles", "-nobootstrapupdate", "-skipinitialbootstrap", "-norepairfiles"]
    else:
        wineenv.remove_webhelper_wrapper()
    wineenv.install_ags_shim()
    wineenv.install_d3d12_shim()
    wineenv.install_dxmt_helpers(cfg)
    wineenv.install_api_fills()
    wineenv.apply_retina(cfg, game)
    fp = wineenv.launch_fingerprint(cfg, game)
    if fp["retina"] and not any(a.startswith("-forcedesktopscaling") for a in args):
        args += ["-forcedesktopscaling", "2"]   # keep Steam's UI readable on the 2x desktop
    wineenv.write_shim_env(cfg, game)
    log = wineenv.new_log("steam")
    if game:
        args += ["-applaunch", str(game)]
    wineenv.wine(cfg, args, game=game, wait=False, log=log, cwd=core.STEAM_DIR, extra_env={"LAYOVER_RENDERER": renderer})
    with open(STATE_PATH, "w") as f:
        json.dump(dict(fp, started=_dt.datetime.now().isoformat(), game=game), f)
    return log


def cmd_steam(args):
    require_setup()
    cfg = core.load_config()
    offline = True if args.offline else (False if args.online else None)
    if core.steam_running():
        if offline is not None:
            core.warn("Steam is already running; offline/online can only be set on launch. Use Steam's menu → Go Offline.")
        else:
            wineenv.wine(cfg, ["start", "steam://open/main"], wait=False)
            core.ok("Steam is already running; bringing its window up")
        return
    if core.native_steam_running():
        core.warn("native Mac Steam is running. Two Steam clients on one account kick each other offline")
        core.warn("('Session Replaced' → installs fail with 'no internet connection'). Quit Mac Steam first.")
    log = launch_steam(cfg, offline=offline, extra_args=args.extra)
    core.ok(f"Steam starting ({'offline' if offline else 'online' if offline is False else 'last mode'}), renderer {running_renderer()}")
    core.info("first launch after setup: Steam updates itself (1–3 min) and then shows the sign-in window")
    core.info(f"log: {log}")


def cmd_update_steam(args):
    """Let Steam verify/update itself (the normal launch skips that so our wrapper survives)."""
    require_setup()
    cfg = core.load_config()
    if core.steam_running():
        core.info("closing Steam")
        wineenv.wineserver_kill(cfg)
        time.sleep(3)
    wineenv.remove_webhelper_wrapper()
    log = wineenv.new_log("steam-update")
    core.info("running Steam's updater; this can take a few minutes. Close Steam when it finishes.")
    wineenv.wine(cfg, [core.STEAM_EXE, "-forcesteamupdate", "-cef-disable-gpu"], log=log)
    wineenv.wineserver_wait(cfg)
    wineenv.install_webhelper_wrapper(quiet=False)
    core.ok("Steam updated; wrapper reinstalled")


def cmd_games(args):
    cfg = core.load_config()
    games = steamdata.all_games()
    if not games:
        core.info("no games installed yet. Open Steam (layover steam) and install some.")
        return
    core.head("Installed games")
    for g in sorted(games, key=lambda x: x["name"].lower()):
        state = core.paint("ready", core.C.G) if g["ready"] else core.paint("needs update/validation", core.C.Y)
        where = "Windows" if g["where"] == "windows" else "Mac   "
        rend = ""
        if g["where"] == "windows":
            dx = cfg["games"].get(g["appid"], {}).get("dx12")
            rend = f"  [{core.resolve_renderer(cfg, g['appid'], games)}" + (" (DX12)" if dx else "") + "]"
        print(f"  {where}  {g['appid']:>8}  {g['name']:<45} {core.human(g['size']):>9}  {state}{rend}")
    print()


def cmd_play(args):
    cfg = core.load_config()
    games = steamdata.all_games()
    g = steamdata.find_game(args.game, games)
    if not g:
        o = steamdata.find_owned(args.game)
        if o and getattr(args, "install", False):
            cmd_install(argparse.Namespace(appid=o["appid"], json=core.JSON_MODE))
            return
        if o:
            core.die(f"{o['name']} is not installed (layover install {o['appid']})", 3)
        core.die(f"no game matches '{args.game}' (layover library)", 3)
    if g["where"] == "mac":
        core.ok(f"launching {g['name']} in native Mac Steam")
        subprocess.run(["open", f"steam://rungameid/{g['appid']}"])
        core.emit({"ok": True, "appid": g["appid"], "where": "mac"})
        return
    require_setup()
    gameprofiles.apply_profile_if_pending(cfg, g["appid"])
    gameprofiles.prepare_game_xml(g["appid"])
    if g["appid"] in shaderfix.SHADERFIX:
        seeded = shaderfix.shaderfix_seed(g["appid"], g)
        b, _, f = shaderfix.shaderfix_build(g["appid"])
        if seeded:
            b, f = b + seeded[0], f + seeded[2]
        if b or f:
            core.info(f"shader fixes: {b} built" + (f", {f} failed" if f else ""))
        if shaderfix.SHADERFIX[g["appid"]].get("raw_formats") and not shaderfix.shaderfix_raw_ready(g["appid"], g):
            core.warn("shader fixes are incomplete: distant ground and blocks may be missing this session (layover shaderfix)")
    battery_now = wineenv.on_battery()
    if battery_now and wineenv.battery_saver_on(cfg, g["appid"]):
        cap = wineenv.effective_fps_cap(cfg, g["appid"], True)
        core.info("on battery: " + (f"{cap} fps cap" if cap else "no cap set") + " (layover config battery_saver off to play at full power)")
    renderer = core.resolve_renderer(cfg, g["appid"])
    restart = None
    fp = wineenv.launch_fingerprint(cfg, g["appid"])
    state = running_state()
    if core.steam_running() and running_renderer() not in (None, renderer):
        restart = f"{g['name']} uses the {renderer} renderer; Steam is running with {running_renderer()}"
    elif core.steam_running() and state.get("retina") not in (None, fp["retina"]):
        restart = f"{g['name']} needs retina {'on' if fp['retina'] else 'off'}; Steam was started with it {'on' if state.get('retina') else 'off'}"
    elif core.steam_running() and state and state.get("env", {}) != fp["env"]:
        restart = f"{g['name']}'s renderer settings differ from the ones Steam was started with"
    want_si = gameprofiles.steam_input_wanted(g["appid"])
    fix_si = want_si is not None and gameprofiles.steam_input_setting(g["appid"]) != ("2" if want_si else "0")
    if fix_si and core.steam_running() and not restart:
        restart = f"{g['name']} needs Steam Input {'on' if want_si else 'off'}, which Steam only reads when it starts"
    if restart:
        core.info(restart + ". Restarting Steam.")
        wineenv.wineserver_kill(cfg)
        for _ in range(30):
            if not core.steam_running():
                break
            time.sleep(1)
    if fix_si and not core.steam_running() and not core.prefix_running():
        if gameprofiles.set_steam_input(g["appid"], want_si):
            core.ok(f"Steam Input turned {'on' if want_si else 'off'} for {g['name']}")
    if core.steam_running():
        wineenv.install_d3d12_shim()
        wineenv.install_dxmt_helpers(cfg)
        wineenv.install_api_fills()
        wineenv.apply_retina(cfg, g["appid"])
        wineenv.write_shim_env(cfg, g["appid"])
        pp = gameprofiles.apply_power_profile(cfg, g["appid"], battery_now)
        if pp:
            core.info("game graphics: battery profile applied" if pp == "battery" else "game graphics: your own settings are back (on the charger)")
        steamdata.wait_for_steam_logon()
        if steamdata.steam_launch_prompt(g["appid"]):
            core.warn("Steam is still showing a dialog from the last launch of this game; answer it in Steam's window")
            wineenv.wine(cfg, ["start", "steam://open/main"], wait=False)
            time.sleep(2)
        wineenv.wine(cfg, ["start", f"steam://rungameid/{g['appid']}"], game=g["appid"], wait=False)
        watchdog.spawn_watch(g["appid"], g["name"])
        core.ok(f"asked Steam to launch {g['name']} ({renderer})")
        if core.JSON_MODE:   # the app watches steam.launch_prompt_appid in `library --json` instead of waiting here
            core.emit({"ok": True, "appid": g["appid"], "renderer": renderer, "restarted_steam": bool(restart), "started_steam": False})
            return
        time.sleep(8)
        if steamdata.steam_launch_prompt(g["appid"]):
            core.warn("Steam wants an answer before it starts the game: look at its window (a sync or notice dialog)")
            macapp.notify("Layover", "Steam is asking something before it starts the game: look at its window")
    else:
        offline = True if args.offline else None
        pp = gameprofiles.apply_power_profile(cfg, g["appid"], battery_now)
        if pp:
            core.info("game graphics: battery profile applied" if pp == "battery" else "game graphics: your own settings are back (on the charger)")
        log = launch_steam(cfg, game=g["appid"], offline=offline)
        watchdog.spawn_watch(g["appid"], g["name"])
        core.ok(f"starting Steam → {g['name']} ({renderer}); log: {log}")
        core.emit({"ok": True, "appid": g["appid"], "renderer": renderer, "restarted_steam": bool(restart), "started_steam": True})


def raise_steam_dialog(cfg, *titles, wait=90):
    """Steam's Install / Uninstall confirmation often opens behind its main window (2026-12-23: the user pressed
    Remove twice and never saw it). A small helper waits for a window with one of these titles and puts it on
    top; it runs on its own so the command returns at once."""
    exe = wineenv.tool_exe("raisewin")
    if exe:
        wineenv.wine(cfg, [exe, str(wait * 1000)] + list(titles), wait=False)


def cmd_install(args):
    """Start a download through Steam (steam://install; Steam shows its install dialog, which needs a click)."""
    require_setup()
    cfg = core.load_config()
    appid = str(args.appid)
    if not appid.isdigit():
        o = steamdata.find_owned(appid)
        if not o:
            core.die("give the numeric Steam AppID (it's in the store page URL, e.g. store.steampowered.com/app/1245620) or an owned game's name", 3)
        appid = o["appid"]
    url = f"steam://install/{appid}"
    started = False
    if core.steam_running():
        wineenv.wine(cfg, ["start", "steam://open/main"], wait=False)
        wineenv.wine(cfg, ["start", url], wait=False)
    else:
        launch_steam(cfg, extra_args=[url])
        started = True
    raise_steam_dialog(cfg, "Install")
    core.ok(f"asked Steam to install app {appid}")
    core.info("Steam shows its install dialog (location, shortcuts): confirm it in Steam's window")
    core.emit({"ok": True, "appid": appid, "needs_user": True, "started_steam": started, "message": "Confirm the install in Steam's window"})


def library_snapshot(cfg, include_free=False):
    """Everything the library app shows, in one dict (fast: cached app info, no executable scans, no network)."""
    games_all = steamdata.all_games()
    installed = {g["appid"]: g for g in games_all if g["where"] == "windows"}
    assets = steamdata.parse_assetcache()
    dl_dir = os.path.join(core.STEAM_DIR, "steamapps", "downloading")
    try:
        pending_dl = {d for d in os.listdir(dl_dir) if d.isdigit()}
    except OSError:
        pending_dl = set()
    running = core.steam_running()
    running_dirs = steamdata.running_game_installdirs() if running else set()
    running_game = next((a for a, g in installed.items() if g.get("installdir", "").lower() in running_dirs), None)
    games = []
    for o in steamdata.owned_games(include_free=True, cfg=cfg):
        if not o["owned"] and not include_free:
            continue
        appid = o["appid"]
        g = installed.get(appid)
        gc = cfg["games"].get(appid, {})
        flags = g["flags"] if g else 0
        downloading = bool(flags & steamdata.DOWNLOADING_BITS) or (g is None and appid in pending_dl)
        btd = (g or {}).get("bytes_to_download", 0)
        bd = (g or {}).get("bytes_downloaded", 0)
        progress = (bd / btd) if (downloading and btd) else (1.0 if g and g["ready"] else 0.0)
        dx12 = gc.get("dx12")
        renderer, why = steamdata.renderer_for(cfg, appid, dx12)
        install_path = os.path.join(g["library"], "common", g["installdir"]) if g and g.get("installdir") else None
        games.append({
            "appid": appid, "name": o["name"], "type": o["type"], "where": "windows", "owned": o["owned"], "source": o["source"],
            "installed": g is not None, "ready": bool(g and g["ready"]), "needs_update": bool(g and g["needs_update"] and not downloading),
            "state_flags": flags, "state": [n for b, n in steamdata.APP_STATE_BITS.items() if flags & b],
            "downloading": downloading, "paused": bool(flags & 512), "progress": round(min(max(progress, 0.0), 1.0), 4),
            "size": (g or {}).get("size", 0), "bytes_to_download": btd, "bytes_downloaded": bd,
            "bytes_to_stage": (g or {}).get("bytes_to_stage", 0), "bytes_staged": (g or {}).get("bytes_staged", 0),
            "installdir": (g or {}).get("installdir") or o.get("installdir", ""), "install_path": install_path,
            "buildid": (g or {}).get("buildid", ""), "last_updated": (g or {}).get("last_updated", 0),
            "last_played": max(o.get("last_played", 0), (g or {}).get("last_played", 0)), "playtime_min": o.get("playtime_min", 0),
            "running": appid == running_game,
            "renderer": renderer, "renderer_source": why, "dx12": dx12,
            "settings": {k: v for k, v in gc.items() if k in core.GAME_KEYS or k == "env"},
            "effective": {"renderer": renderer, "fps_cap": wineenv.game_fps_cap(cfg, appid), "retina": wineenv.effective_retina(cfg, appid),
                          "metalfx": wineenv.game_metalfx(cfg, appid)},
            "profile": gameprofiles.profile_status(cfg, appid, o.get("launch", [])),
            "covers": steamdata.cover_paths(appid, assets), "cover_urls": steamdata.cover_urls(appid),
            "compat": steamdata.compat_cached(appid),
            "launch": o.get("launch", []), "launch_options": o.get("launch_options", ""),
            "oslist": o.get("oslist", ""), "controller_support": o.get("controller_support", ""),
            "deck_category": o.get("deck_category"), "release_state": o.get("release_state", ""),
            "developer": o.get("developer", ""), "publisher": o.get("publisher", ""), "dlc_owned": o.get("dlc_owned", []),
        })
    for g in games_all:   # native Mac Steam games (none on this Mac today, kept for completeness)
        if g["where"] != "mac":
            continue
        games.append({"appid": g["appid"], "name": g["name"], "type": "game", "where": "mac", "owned": True, "source": ["installed"],
                      "installed": True, "ready": g["ready"], "needs_update": g["needs_update"], "state_flags": g["flags"],
                      "state": [n for b, n in steamdata.APP_STATE_BITS.items() if g["flags"] & b], "downloading": bool(g["flags"] & steamdata.DOWNLOADING_BITS),
                      "paused": False, "progress": 1.0 if g["ready"] else 0.0, "size": g["size"], "bytes_to_download": 0, "bytes_downloaded": 0,
                      "bytes_to_stage": 0, "bytes_staged": 0, "installdir": g["installdir"], "install_path": None, "buildid": "",
                      "last_updated": 0, "last_played": g.get("last_played", 0), "playtime_min": 0, "running": False, "renderer": "native",
                      "renderer_source": "mac", "dx12": None, "settings": {}, "effective": {}, "profile": gameprofiles.profile_status(cfg, g["appid"], []),
                      "covers": {k: None for k in steamdata.COVER_KINDS}, "cover_urls": steamdata.cover_urls(g["appid"]), "compat": steamdata.compat_cached(g["appid"]),
                      "launch": [], "launch_options": "", "oslist": "macos", "controller_support": "", "deck_category": None,
                      "release_state": "", "developer": "", "publisher": "", "dlc_owned": []})
    accounts = []
    for sid, a in steamdata.steam_accounts("windows").items():
        if isinstance(a, dict):
            accounts.append({"steamid": sid, "account_id": steamdata.account_id(sid), "account_name": a.get("AccountName", ""),
                             "persona": a.get("PersonaName", ""), "most_recent": a.get("MostRecent") == "1"})
    st = running_state() if running else {}
    prompt = next((a for a in installed if steamdata.steam_launch_prompt(a)), None) if running else None
    disk_path = core.STEAM_DIR if os.path.isdir(core.STEAM_DIR) else core.HOME
    vfs = os.statvfs(disk_path)
    owned_n = sum(1 for g in games if g["owned"])
    return {
        "schema": 1, "generated": _dt.datetime.now().isoformat(timespec="seconds"),
        "layover": {"version": core.VERSION, "engine": core.ENGINE_ID, "engine_ready": core.engine_ready(), "steam_installed": core.steam_installed(),
                    "root": core.ROOT, "covers_dir": core.COVERS, "repo": core.HERE, "d3d12_shim": bool(cfg.get("d3d12_shim", True)),
                    "renderer_default": cfg.get("renderer", "auto"), "fps_cap_default": cfg.get("fps_cap", 0)},
        "appcache": steamdata.appcache_status(),
        "steam": {"running": running, "native_running": core.native_steam_running(), "connection": steamdata.steam_connection_state() if running else None,
                  "offline": steamdata.wants_offline(), "running_renderer": st.get("renderer"), "running_retina": st.get("retina"),
                  "running_game": running_game, "launch_prompt_appid": prompt, "accounts": accounts},
        "disk": {"path": disk_path, "free": vfs.f_bavail * vfs.f_frsize, "total": vfs.f_blocks * vfs.f_frsize},
        "counts": {"owned": owned_n, "installed": sum(1 for g in games if g["installed"]), "free": len(games) - owned_n,
                   "downloading": sum(1 for g in games if g["downloading"])},
        "games": games,
    }


def cmd_library(args):
    """Owned games (installed or not), with state, art and settings. `--json` is what Layover.app reads."""
    cfg = core.load_config()
    if args.refresh:
        for n in ("appinfo", "packageinfo"):
            steamdata._rm(os.path.join(core.CACHE_DIR, n + ".json"))
        steamdata.web_owned_games(cfg, refresh=True)
    snap = library_snapshot(cfg, include_free=args.include_free)
    if args.fetch_covers:
        need = [g["appid"] for g in snap["games"] if g["where"] == "windows" and not (g["covers"].get("capsule") and g["covers"].get("hero"))]
        if need:
            steamdata.spawn_detached(["covers", "--fetch"] + need[:80])
    if core.JSON_MODE:
        print(json.dumps(snap))
        return
    st = snap["steam"]
    core.head(f"Steam library  ·  Steam {'running' if st['running'] else 'off'}" + (f" · {st['connection']}" if st.get("connection") else "")
         + (" · offline mode" if st["offline"] else "") + f"  ·  {core.human(snap['disk']['free'])} free")
    for title, pick in (("Installed", lambda g: g["installed"]), ("Owned, not installed", lambda g: g["owned"] and not g["installed"]),
                        ("Free titles (not installed)", lambda g: not g["owned"] and not g["installed"])):
        rows = [g for g in snap["games"] if pick(g)]
        if not rows:
            continue
        print(core.paint(f"\n  {title}", core.C.B))
        for g in rows:
            if g["downloading"]:
                state = core.paint(f"downloading {g['progress'] * 100:.0f}%", core.C.Y)
            elif g["installed"]:
                state = core.paint("ready", core.C.G) if g["ready"] else core.paint("needs update/validation", core.C.Y)
            else:
                state = core.paint("not installed", core.C.D)
            comp = g["compat"]["label"] if g["compat"]["verdict"] != "unknown" else ""
            size = core.human(g["size"]) if g["size"] else ""
            print(f"  {g['appid']:>8}  {g['name']:<45} {size:>9}  {state:<28} {g['renderer']:<9} {comp}")
    if not args.include_free and snap["counts"]["free"] == 0:
        core.info("`layover library --include-free` also lists Steam's complimentary titles (TF2, Dota 2, ...)")
    print()


def cmd_remove(args):
    """Uninstall a game through Steam (steam://uninstall; Steam asks for confirmation in its window)."""
    require_setup()
    cfg = core.load_config()
    g = steamdata.find_game(str(args.appid), steamdata.all_games())
    if not g:
        core.die(f"'{args.appid}' is not an installed game (layover library)", 3)
    if g["where"] == "mac":
        core.die(f"{g['name']} is installed in native Mac Steam; remove it there", 3)
    if g.get("installdir") and g["installdir"].lower() in steamdata.running_game_installdirs():
        core.die(f"{g['name']} is running; quit it first", 4)
    if not core.JSON_MODE and not args.yes and core.tty():
        try:
            answer = input(f"  Remove {g['name']} ({core.human(g['size'])}) from this Mac? [y/N] ").strip().lower()
        except EOFError:
            answer = ""
        if answer not in ("y", "yes"):
            core.info("nothing removed")
            return
    url = f"steam://uninstall/{g['appid']}"
    started = False
    if core.steam_running():
        wineenv.wine(cfg, ["start", "steam://open/main"], wait=False)
        wineenv.wine(cfg, ["start", url], wait=False)
    else:
        launch_steam(cfg, extra_args=[url])
        started = True
    raise_steam_dialog(cfg, "Uninstall")
    core.ok(f"asked Steam to remove {g['name']} ({core.human(g['size'])})")
    core.info("Steam asks for confirmation in its window; saves in Steam Cloud are kept")
    core.emit({"ok": True, "appid": g["appid"], "name": g["name"], "size": g["size"], "needs_user": True, "started_steam": started,
          "message": "Confirm the removal in Steam's window"})


def cmd_covers(args):
    """Report or fetch cover art (library capsule, header, hero) for owned games."""
    ids = [str(a) for a in args.appid] or [g["appid"] for g in steamdata.owned_games(include_free=args.include_free)]
    kinds = tuple(k.strip() for k in args.kinds.split(",") if k.strip()) if args.kinds else ("capsule", "header", "hero")
    if args.fetch:
        rep = steamdata.fetch_covers(ids, kinds)
    else:
        assets = steamdata.parse_assetcache()
        rep = {a: {k: ("have" if steamdata.cover_paths(a, assets).get(k) else "missing") for k in kinds} for a in ids}
    if core.JSON_MODE:
        print(json.dumps({"ok": True, "covers": rep, "dir": core.COVERS}))
        return
    for a, r in rep.items():
        core.info(f"{a}: " + ", ".join(f"{k} {v}" for k, v in r.items()))
    core.info(f"downloads land in {core.COVERS}")


def cmd_store(args):
    """Open a game's store page (inside Windows Steam if it runs, else in the browser)."""
    appid = str(args.appid)
    if not appid.isdigit():
        o = steamdata.find_owned(appid)
        if not o:
            core.die("give a Steam AppID or an owned game's name", 3)
        appid = o["appid"]
    if core.steam_running():
        wineenv.wine(core.load_config(), ["start", f"steam://store/{appid}"], wait=False)
    else:
        subprocess.run(["open", f"https://store.steampowered.com/app/{appid}"])
    core.emit({"ok": True, "appid": appid})


def cmd_controller(args):
    core.head("Xbox controller")
    bt = compatcheck.bluetooth_on()
    (core.ok if bt else core.warn)(f"Bluetooth is {'on' if bt else 'off'}")
    pads = compatcheck.xbox_controllers()
    if pads:
        for p in pads:
            core.ok(f"connected: {p['name']} via {p['link']}" + (f" (battery {p['battery']})" if p['battery'] else ""))
    else:
        core.bad("no Xbox controller connected")
        paired = compatcheck.paired_but_disconnected()
        if paired:
            core.info("paired before but asleep: " + ", ".join(paired) + " — press the Xbox button to wake it")
        print()
        print(core.paint("  Connect by cable (most reliable, and charges the pad):", core.C.B))
        print("    USB-C cable from the controller to the Mac. macOS 15 has a native driver;")
        print("    approve the 'allow accessory to connect' prompt the first time.")
        print(core.paint("  Pair over Bluetooth (no cable on the tray table):", core.C.B))
        print("    1. Hold the Xbox button until it lights, then hold the small Pair button")
        print("       on top until the Xbox light flashes fast.")
        print("    2. System Settings → Bluetooth → 'Xbox Wireless Controller' → Connect.")
        print("    3. Next time, just press the Xbox button; it reconnects on its own.")
        print("    Bluetooth works in airplane mode (Wi-Fi off is enough for the airline).")
        if args.open_settings or (core.tty() and not args.test):
            subprocess.run(["open", "x-apple.systempreferences:com.apple.BluetoothSettings"])
    print()
    print("  Inside Windows Steam: Settings → Controller → enable 'Xbox controller support'.")
    print("  Steam Input then maps the pad for every game; wired and Bluetooth both work.")
    if args.test:
        print()
        compatcheck.padtest(args.seconds)
    print()


def cmd_flight(args):
    """Pre-flight: make sure everything works with zero internet."""
    core.head("Pre-flight checklist")
    problems = 0
    cfg = core.load_config()

    if core.engine_ready() and core.steam_installed():
        core.ok("engine + Windows Steam installed")
    else:
        core.bad("not set up (layover setup) — you need Wi-Fi for that")
        problems += 1

    accts = steamdata.steam_accounts("windows")
    if accts:
        core.ok("Windows Steam has a remembered login (offline mode needs this)")
    else:
        core.bad("nobody has logged into Windows Steam yet — log in once while online")
        problems += 1

    games = steamdata.all_games()
    win = [g for g in games if g["where"] == "windows"]
    mac = [g for g in games if g["where"] == "mac"]
    if win or mac:
        for g in win + mac:
            if g["ready"]:
                core.ok(f"{g['name']} ({'Windows' if g['where']=='windows' else 'Mac'}) installed")
            else:
                core.warn(f"{g['name']} needs an update/validation — launch it once while online")
                problems += 1
    else:
        core.bad("no games installed")
        problems += 1
    core.info("tip: launch each game once while online so Steam caches its config and shader data")

    pads = compatcheck.xbox_controllers()
    if pads:
        for p in pads:
            lvl = p["battery"]
            core.ok(f"controller {p['name']} ({p['link']}){', battery ' + str(lvl) if lvl else ''}")
            if lvl and str(lvl).rstrip('%').isdigit() and int(str(lvl).rstrip('%')) < 40:
                core.warn("controller battery is low — charge it or bring a USB-C cable")
    else:
        core.warn("no controller connected now — pair/plug it before boarding (layover controller)")
        if compatcheck.paired_but_disconnected():
            core.info("it is already paired; press the Xbox button to reconnect")

    pct, state = core.battery()
    if pct is not None:
        (core.ok if pct >= 80 else core.warn)(f"MacBook battery {pct}% ({state})")
        wh = core.battery_wh()
        for g in win:
            watts = (gameprofiles.PROFILES.get(str(g["appid"])) or {}).get("battery_watts")
            cap = wineenv.effective_fps_cap(cfg, g["appid"], battery=True)
            if wh and watts and cap in watts:
                core.info(f"{g['name']}: about {wh / watts[cap]:.1f} h on a full charge at the {cap} fps battery cap"
                     f" ({watts[cap]} W measured; this battery holds {wh:.0f} Wh)")
        core.info("a dimmer screen and fewer background apps stretch that; a seat outlet that delivers less than the game"
             " draws still slows the drain")
    fd = core.free_disk()
    (core.ok if fd > 10 << 30 else core.warn)(f"free disk {core.human(fd)}")

    # the machine itself (2026-10-24: 48 days of uptime, 28 GB taken by background apps before the game started)
    up = core.uptime_days()
    if up is not None:
        (core.ok if up < 7 else core.warn)(f"Mac last restarted {up:.0f} day{'s' if up != 1 else ''} ago" + ("" if up < 7 else " — restart it before the flight (fresh memory and GPU driver state)"))
    free_mb, used_mb = watchdog.host_memory()
    (core.ok if free_mb >= 20000 else core.warn)(f"memory available {free_mb / 1024:.1f} GB" + ("" if free_mb >= 20000 else " — the game wants about 12 GB with Steam and Wine; quit the apps below first"))
    apps = watchdog.big_apps()
    if apps:
        core.info("big background apps: " + ", ".join(f"{n} {mb / 1024:.1f} GB" if mb >= 1024 else f"{n} {mb} MB" for mb, n in apps))
    busy = watchdog.busy_apps()
    if busy:
        core.warn("busy in the background: " + ", ".join(f"{n} {c}% CPU" for c, n in busy) + " — quit before playing on battery (each busy core costs play time)")
    if core.low_power_mode():
        core.warn("Low Power Mode is on (System Settings → Battery) — it caps the GPU; turn it off for playing")
    else:
        core.ok("Low Power Mode off")
    for g in win:   # per-game profile checks (Spider-Man 2's pool-fix shaders, ...)
        for level, msg in gameprofiles.profile_warnings(g["appid"]):
            (core.warn if level == "warn" else core.ok)(msg)
    core.info("while a game runs Layover keeps the display awake and logs its health (logs/watch.log; a stall saves logs/stall-*.txt)")

    # Offline mode
    if args.online:
        for where in ("windows", "mac"):
            if steamdata.set_offline_mode(where, False):
                core.ok(f"{where} Steam set back to online mode")
        return
    if core.steam_running() or core.native_steam_running():
        if args.go or args.set_offline:
            core.info("closing Steam to switch it to offline mode")
            if core.steam_running():
                wineenv.wineserver_kill(cfg)
            if core.native_steam_running():
                subprocess.run(["osascript", "-e", 'tell application "Steam" to quit'], capture_output=True)
            for _ in range(30):
                if not core.steam_running() and not core.native_steam_running():
                    break
                time.sleep(1)
        else:
            core.warn("Steam is running. Use its menu Steam → Go Offline, or run: layover flight --set-offline")
    if args.go or args.set_offline:
        if steamdata.set_offline_mode("windows", True):
            core.ok("Windows Steam will start in OFFLINE mode")
        if steamdata.set_offline_mode("mac", True):
            core.ok("Mac Steam will start in OFFLINE mode")
        core.info("to go back online later: layover flight --online  (or Steam menu → Go Online)")
    else:
        core.info("to switch Steam to offline mode now: layover flight --set-offline")

    print()
    if problems:
        core.warn(f"{problems} thing(s) to fix while you still have Wi-Fi")
    else:
        core.ok(core.paint("Cleared for takeoff.", core.C.B))
    if args.go:
        if problems:
            core.warn("launching anyway")
        log = launch_steam(cfg, offline=True)
        core.ok(f"Steam starting offline; log: {log}")
    print()


def cmd_renderer(args):
    cfg = core.load_config()
    if args.game is None:
        for r in core.RENDERER_CHOICES:
            core.info(f"{r:<9} {core.RENDERER_HELP[r]}")
        core.info(f"default renderer: {cfg['renderer']}")
        for appid, g in cfg["games"].items():
            if "renderer" in g:
                core.info(f"  {appid}: {g['renderer']}")
        return
    if args.game == "default":
        cfg["renderer"] = args.renderer
        core.save_config(cfg)
        core.ok(f"default renderer → {args.renderer}")
        return
    g = steamdata.find_game(args.game, steamdata.all_games())
    if not g:
        core.die(f"no installed game matches '{args.game}'")
    cfg["games"].setdefault(g["appid"], {})["renderer"] = args.renderer
    core.save_config(cfg)
    core.ok(f"{g['name']} → {args.renderer}  (applies next time Steam is launched)")


def cmd_game(args):
    """Show or set a per-game override (keys in GAME_KEYS, plus `env` as KEY=VALUE pairs)."""
    cfg = core.load_config()
    g = steamdata.find_any_game(args.game)
    if not g:
        core.die(f"no game matches '{args.game}' (layover library)", 3)
    cur = cfg["games"].get(g["appid"], {})
    if args.key is None:
        shown = {k: v for k, v in cur.items() if k != "dx12"}
        if core.JSON_MODE:
            print(json.dumps({"ok": True, "appid": g["appid"], "name": g["name"], "settings": shown}))
            return
        core.head(g["name"])
        core.info(json.dumps(shown, indent=2) if shown else "no overrides (uses the global settings)")
        core.info("keys: " + ", ".join(core.GAME_KEYS) + ", env; `layover game <game> <key> default` removes one")
        return
    key, val = args.key, args.value
    if key not in core.GAME_KEYS and key != "env":
        core.die(f"unknown per-game setting '{key}'. Keys: " + ", ".join(core.GAME_KEYS) + ", env")
    if val == "default":
        cur.pop(key, None)
    elif key == "env":
        env = cur.setdefault("env", {})
        for pair in val.split():
            k, _, v = pair.partition("=")
            if v == "":
                env.pop(k, None)
            else:
                env[k] = v
        if not env:
            cur.pop("env", None)
    elif key == "renderer":
        if val not in core.RENDERER_CHOICES:
            core.die("renderer must be one of: " + ", ".join(core.RENDERER_CHOICES))
        cur[key] = val
    elif key in ("fps_cap", "battery_fps_cap"):
        try:
            cur[key] = int(val)
        except ValueError:
            core.die(f"{key} needs a whole number (0 = off)")
    elif key == "metalfx":
        try:
            cur[key] = float(val)
        except ValueError:
            core.die("metalfx needs a factor such as 2 or 1.5 (0 = off)")
        if cur[key] <= 1.0:
            cur.pop(key, None)
    elif key == "d3dmetal_identity":
        if val not in wineenv.D3DMETAL_IDENTITIES:
            core.die("d3dmetal_identity must be one of: " + ", ".join(wineenv.D3DMETAL_IDENTITIES))
        cur[key] = val
    else:
        cur[key] = val.lower() in ("1", "true", "on", "yes", "y")
    if cur:
        cfg["games"][g["appid"]] = cur
    else:
        cfg["games"].pop(g["appid"], None)
    core.save_config(cfg)
    core.ok(f"{g['name']}: {key} = {cur.get(key, 'default')}")
    core.emit({"ok": True, "appid": g["appid"], "key": key, "value": cur.get(key), "settings": {k: v for k, v in cur.items() if k != "dx12"}})
    core.info("applies at the next `layover play` of this game (Steam is restarted if it was started with other settings)")
    if key == "metalfx" and key in cur:
        res = "1728x1117" if not wineenv.effective_retina(cfg, g["appid"]) else "3456x2234"
        core.info(f"DXMT games only. Set the game's resolution to {res} (borderless/windowed): it renders at that size")
        core.info(f"and MetalFX scales the output {cur[key]:g}x. Retina off + factor 2 fills the panel at 1/4 of the GPU work.")


def cmd_config(args):
    cfg = core.load_config()
    if args.key is None:
        print(json.dumps({k: v for k, v in cfg.items() if k != "games"}, indent=2))
        return
    if args.key not in core.DEFAULT_CONFIG or args.key == "games":
        core.die(f"unknown setting '{args.key}'. Settings: " + ", ".join(k for k in core.DEFAULT_CONFIG if k != 'games'))
    val = args.value
    if isinstance(core.DEFAULT_CONFIG[args.key], bool):
        val = val.lower() in ("1", "true", "on", "yes", "y")
    elif isinstance(core.DEFAULT_CONFIG[args.key], list):
        val = val.split()
    elif isinstance(core.DEFAULT_CONFIG[args.key], int):
        try:
            val = int(val)
        except ValueError:
            core.die(f"{args.key} needs a whole number (0 = off)")
    elif args.key == "d3dmetal_identity" and val not in wineenv.D3DMETAL_IDENTITIES:
        core.die("d3dmetal_identity must be one of: " + ", ".join(wineenv.D3DMETAL_IDENTITIES))
    cfg[args.key] = val
    core.save_config(cfg)
    core.ok(f"{args.key} = {val}")
    if args.key == "fps_cap":
        core.info("applies when a game is next launched (D3D12 games: the d3d12 shim paces frames; D3D11 games: DXMT, needs a Steam restart)" if val else "frame rate uncapped from the next game launch")
    if args.key == "retina" and core.engine_ready() and os.path.isdir(os.path.join(core.PREFIX, "drive_c")):
        wineenv.apply_retina(cfg)
        if val:
            core.info("games now see the full 3456x2234 panel. In the game's display settings pick that")
            core.info("resolution (fullscreen or a maximized window) and an upscaler (FSR Balanced/Performance)")
            core.info("so it renders around 1728x1117 internally and only the output is native-sharp.")
        else:
            core.info("games see 1728x1117 again; re-pick the resolution in the game's display settings.")


def cmd_shot(args):
    """A screenshot taken inside the running game by the d3d12 shim (works without Screen Recording permission)."""
    d = shot_dir_in_use()
    os.makedirs(d, exist_ok=True)
    before = set(os.listdir(d))
    open(os.path.join(d, "request"), "w").close()
    new = None
    for _ in range(50):
        time.sleep(0.2)
        new = [f for f in os.listdir(d) if f.endswith(".bmp") and f not in before]
        if new:
            break
    if not new:
        try:
            os.remove(os.path.join(d, "request"))
        except OSError:
            pass
        core.die("no frame arrived: is a DirectX 12 game running under Layover (and drawing)?", 3)
    time.sleep(0.5)
    bmp = os.path.join(d, sorted(new)[-1])
    out = args.out or bmp[:-4] + ".jpg"
    r = core.run(["sips", "-s", "format", "jpeg", "-s", "formatOptions", "80", bmp, "--out", out])
    if r.returncode == 0:
        os.remove(bmp)
    else:
        out = bmp
    core.ok(f"saved {out}")
    core.emit({"ok": True, "path": out})


def shot_dir_in_use():
    """The folder the running game's shim watches (a per-game env override may point it elsewhere)."""
    try:
        with open(wineenv.SHIM_ENV_PATH) as f:
            for line in f:
                if line.startswith("LAYOVER_SHOT_DIR=Z:"):
                    return line.strip().split("=Z:", 1)[1].replace("\\", "/")
    except OSError:
        pass
    return core.SHOTS


def cmd_kill(args):
    cfg = core.load_config()
    if core.engine_ready():
        wineenv.wineserver_kill(cfg)
    core.ok("Steam is fully quit (closing its window only hides it to the tray; use this or Steam → Exit)")


def cmd_logs(args):
    if not os.path.isdir(core.LOGS):
        core.info("no logs yet")
        return
    files = sorted((f for f in os.listdir(core.LOGS) if f.endswith(".log")), key=lambda f: os.path.getmtime(os.path.join(core.LOGS, f)))
    if not files:
        core.info("no logs yet")
        return
    p = os.path.join(core.LOGS, files[-1])
    print(f"--- {p}")
    with open(p, errors="replace") as f:
        print(f.read()[-6000:])
    steam_logs = os.path.join(core.STEAM_DIR, "logs")
    if os.path.isdir(steam_logs):
        core.info(f"Steam's own logs: {steam_logs}")


def cmd_winecfg(args):
    require_setup()
    wineenv.wine(core.load_config(), ["winecfg"], wait=False)
    core.ok("opened winecfg (Wine's settings window)")


def cmd_uninstall(args):
    if not os.path.isdir(core.ROOT):
        core.info("nothing installed")
        return
    size = sum(os.path.getsize(os.path.join(r, f)) for r, _, fs in os.walk(core.ROOT) for f in fs if os.path.exists(os.path.join(r, f)))
    core.warn(f"this deletes {core.ROOT} ({core.human(size)}) including Steam and every installed game in it")
    if not args.yes:
        try:
            if input("  type 'delete' to confirm: ").strip() != "delete":
                core.info("cancelled")
                return
        except EOFError:
            return
    if core.engine_ready():
        wineenv.wineserver_kill(core.load_config())
        time.sleep(1)
    shutil.rmtree(core.ROOT, ignore_errors=True)
    core.ok("removed")


# These modules are used by the functions above and import this one themselves, so they come last.
from . import macapp   # noqa: E402
