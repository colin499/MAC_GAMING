"""The command line: the argument parser and main()."""

import argparse
import json
import sys

from . import core, compatcheck, gameprofiles, shaderfix, watchdog, commands, macapp, startcheck

# --------------------------------------------------------------------------- main
def main(argv=None):
    p = argparse.ArgumentParser(prog="layover", description=core.__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--version", action="version", version=f"{core.APP_NAME} {core.VERSION}")
    sub = p.add_subparsers(dest="cmd")

    s = sub.add_parser("setup", help="install engine, renderers, Windows Steam (needs internet)")
    s.add_argument("--reinstall", action="store_true", help="redo every step")
    s.add_argument("--d3dmetal", action="store_true", help=argparse.SUPPRESS)  # kept for old scripts; D3DMetal is always installed now
    s.add_argument("--no-launch", action="store_true", help="don't offer to launch Steam at the end")
    s.set_defaults(fn=commands.cmd_setup)

    s = sub.add_parser("steam", help="launch Windows Steam")
    s.add_argument("--offline", action="store_true", help="start in offline mode")
    s.add_argument("--online", action="store_true", help="start in online mode")
    s.add_argument("extra", nargs="*", help="extra steam.exe arguments")
    s.set_defaults(fn=commands.cmd_steam)

    sub.add_parser("games", help="list installed games (Windows prefix + native Mac Steam)").set_defaults(fn=commands.cmd_games)
    sub.add_parser("update-steam", help="let the Steam client update itself (normal launches skip this)").set_defaults(fn=commands.cmd_update_steam)

    s = sub.add_parser("play", help="launch a game by name or AppID")
    s.add_argument("game")
    s.add_argument("--offline", action="store_true", help="start Steam offline if it isn't running")
    s.add_argument("--install", action="store_true", help="if the game is owned but not installed, start the download instead")
    s.add_argument("--json", action="store_true", help=argparse.SUPPRESS)
    s.set_defaults(fn=commands.cmd_play)

    s = sub.add_parser("install", help="start downloading a game by Steam AppID (or an owned game's name)")
    s.add_argument("appid")
    s.add_argument("--json", action="store_true", help=argparse.SUPPRESS)
    s.set_defaults(fn=commands.cmd_install)

    s = sub.add_parser("library", help="all owned games: installed or not, state, size, renderer, compatibility")
    s.add_argument("--json", action="store_true", help="machine-readable (what Layover.app reads)")
    s.add_argument("--include-free", action="store_true", help="also Steam's complimentary titles (TF2, Dota 2, ...)")
    s.add_argument("--refresh", action="store_true", help="re-read Steam's caches (and the Web API list if steam_api_key is set)")
    s.add_argument("--fetch-covers", action="store_true", help="fetch missing cover art in the background")
    s.set_defaults(fn=commands.cmd_library)

    s = sub.add_parser("remove", help="uninstall a game through Steam (Steam asks for confirmation)")
    s.add_argument("appid", help="AppID or name of an installed game")
    s.add_argument("--yes", action="store_true", help="don't ask here (Steam still asks)")
    s.add_argument("--json", action="store_true", help=argparse.SUPPRESS)
    s.set_defaults(fn=commands.cmd_remove)

    s = sub.add_parser("covers", help="report or fetch cover art for owned games")
    s.add_argument("appid", nargs="*")
    s.add_argument("--fetch", action="store_true", help="download what is missing from Steam's CDN")
    s.add_argument("--kinds", help="comma list: capsule,header,hero,logo (default capsule,header,hero)")
    s.add_argument("--include-free", action="store_true")
    s.add_argument("--json", action="store_true", help=argparse.SUPPRESS)
    s.set_defaults(fn=commands.cmd_covers)

    s = sub.add_parser("compat", help="will it run? DirectX version, anti-cheat, Steam Deck rating, ProtonDB (cached a week)")
    s.add_argument("appid", nargs="*", help="game name(s)/AppID(s)")
    s.add_argument("--all", action="store_true", help="every owned game")
    s.add_argument("--include-free", action="store_true")
    s.add_argument("--refresh", action="store_true", help="re-scan the files and ask the store/ProtonDB again")
    s.add_argument("--offline", action="store_true", help="local facts only")
    s.add_argument("--json", action="store_true", help=argparse.SUPPRESS)
    s.set_defaults(fn=compatcheck.cmd_compat)

    s = sub.add_parser("profile", help="Layover's recommended settings for a game (applied at the first play)")
    s.add_argument("game", help="game name/AppID")
    s.add_argument("--apply", action="store_true", help="apply now (keeps values you set yourself)")
    s.add_argument("--reset", action="store_true", help="apply, replacing your own values with the recommended ones")
    s.add_argument("--json", action="store_true", help=argparse.SUPPRESS)
    s.set_defaults(fn=gameprofiles.cmd_profile)

    s = sub.add_parser("store", help="open a game's Steam store page")
    s.add_argument("appid")
    s.add_argument("--json", action="store_true", help=argparse.SUPPRESS)
    s.set_defaults(fn=commands.cmd_store)

    s = sub.add_parser("controller", help="detect / pair / test the Xbox controller")
    s.add_argument("--test", action="store_true", help="live input test using Apple's GameController framework")
    s.add_argument("--seconds", type=int, default=15)
    s.add_argument("--open-settings", action="store_true", help="open Bluetooth settings")
    s.set_defaults(fn=commands.cmd_controller)

    s = sub.add_parser("flight", help="pre-flight checklist, offline mode, launch")
    s.add_argument("--set-offline", action="store_true", help="switch both Steams to offline mode (restarts Steam if open)")
    s.add_argument("--go", action="store_true", help="set offline and launch Steam")
    s.add_argument("--online", action="store_true", help="switch Steam back to online mode")
    s.set_defaults(fn=commands.cmd_flight)

    s = sub.add_parser("renderer", help="show or set the graphics backend (default or per game)")
    s.add_argument("game", nargs="?", help="game name/AppID, or 'default'")
    s.add_argument("renderer", nargs="?", choices=core.RENDERER_CHOICES)
    s.set_defaults(fn=lambda a: commands.cmd_renderer(a) if (a.game is None or a.renderer) else core.die("usage: layover renderer <game|default> <dxmt|wined3d|d3dmetal>"))

    s = sub.add_parser("game", help="show or change one game's overrides (renderer, fps_cap, retina, metalfx, metal_hud, msync, steam_overlay, advertise_avx, d3dmetal_identity, native_vcrun, env)")
    s.add_argument("game", help="game name/AppID (installed or just owned)")
    s.add_argument("key", nargs="?")
    s.add_argument("value", nargs="?", help="'default' removes the override; env takes KEY=VALUE pairs (KEY= removes)")
    s.add_argument("--json", action="store_true", help=argparse.SUPPRESS)
    s.set_defaults(fn=lambda a: commands.cmd_game(a) if (a.key is None or a.value is not None) else core.die("usage: layover game <game> [<key> <value>]"))

    s = sub.add_parser("config", help="show or change a setting (msync, metal_hud, advertise_avx, retina, steam_overlay, fps_cap, steam_args, d3dmetal_identity)")
    s.add_argument("key", nargs="?")
    s.add_argument("value", nargs="?", help="for steam_args, quote the whole list, e.g. \"-cef-disable-gpu -noverifyfiles\"")
    s.set_defaults(fn=lambda a: commands.cmd_config(a) if (a.key is None or a.value is not None) else core.die("usage: layover config <key> <value>"))

    s = sub.add_parser("shaderfix", help="build the fixed copies of a game's shaders that the shim swaps in (Spider-Man 2: ground/building paint above 1 GB); automatic at launch and exit")
    s.add_argument("game", nargs="?")
    s.add_argument("--status", action="store_true", help="only show how many are built / waiting")
    s.add_argument("--source", help="build from a folder of dumped .dxbc files instead of the pending folder")
    s.set_defaults(fn=shaderfix.cmd_shaderfix)
    s = sub.add_parser("shot", help="save a frame of the running DirectX 12 game (taken inside the game; no macOS permission needed)")
    s.add_argument("out", nargs="?", help="output .jpg (default: logs/shots/shot-<time>.jpg)")
    s.set_defaults(fn=commands.cmd_shot)
    s = sub.add_parser("watch", help=argparse.SUPPRESS)   # started by `play`: display awake, health log, stall capture
    s.add_argument("game")
    s.add_argument("--name")
    s.add_argument("--wait", type=int, default=240, help="seconds to wait for the game process")
    s.add_argument("--stall-fps", type=float, default=8.0)
    s.set_defaults(fn=watchdog.cmd_watch)
    sub.add_parser("doctor", help="health check").set_defaults(fn=commands.cmd_doctor)
    s = sub.add_parser("check", help="start a game, watch its first minute for message windows and errors, then close it")
    s.add_argument("game")
    s.add_argument("--timeout", type=int, default=180, help="seconds to wait for the game to come up (default 180)")
    s.add_argument("--hold", type=int, default=15, help="seconds to keep watching once it looks started (default 15)")
    s.add_argument("--keep", action="store_true", help="leave the game running afterwards")
    s.add_argument("--offline", action="store_true", help="start Steam in offline mode if it is not running")
    s.set_defaults(fn=startcheck.cmd_check)
    s = sub.add_parser("sm2-shaders", help="build Spider-Man 2's pool-fix shaders (symbiote glitch + T-pose at the root; needs tools/dev/build-dxc.sh once)")
    s.add_argument("--status", action="store_true", help="only show which shaders are built")
    s.add_argument("--force", action="store_true", help="rebuild even if present")
    s.set_defaults(fn=shaderfix.cmd_sm2_shaders)
    sub.add_parser("kill", help="stop Steam and the Windows prefix").set_defaults(fn=commands.cmd_kill)
    sub.add_parser("quit", help="same as kill: fully quit Steam (closing its window only hides it)").set_defaults(fn=commands.cmd_kill)
    sub.add_parser("logs", help="show the latest launch log").set_defaults(fn=commands.cmd_logs)
    sub.add_parser("winecfg", help="open Wine's settings window for the prefix").set_defaults(fn=commands.cmd_winecfg)
    s = sub.add_parser("uninstall", help="remove Layover and everything it installed")
    s.add_argument("--yes", action="store_true")
    s.set_defaults(fn=commands.cmd_uninstall)
    s = sub.add_parser("app", help="build ~/Applications/Layover.app: the library window (double-click, no Terminal)")
    s.add_argument("--snapshot", help="render the window to a PNG without showing it (for checking the UI headless)")
    s.set_defaults(fn=macapp.cmd_app)
    sub.add_parser("app-launch", help=argparse.SUPPRESS).set_defaults(fn=macapp.cmd_app_launch)
    sub.add_parser("menu", help="interactive menu").set_defaults(fn=macapp.cmd_menu)
    sub.add_parser("help", help="show help").set_defaults(fn=lambda a: p.print_help())

    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) >= 3 and argv[0] == "config" and argv[2].startswith("-"):
        argv.insert(2, "--")   # let values like "-cef-disable-gpu" through argparse
    args = p.parse_args(argv)
    core.JSON_MODE = bool(getattr(args, "json", False))
    if not args.cmd:
        macapp.cmd_menu(args) if core.tty() else p.print_help()
        return
    try:
        args.fn(args)
    except KeyboardInterrupt:
        print()
        sys.exit(130)
    except Exception as e:   # an unexpected failure still yields one JSON document for the app
        if not core.JSON_MODE:
            raise
        print(json.dumps({"ok": False, "error": f"{type(e).__name__}: {e}", "code": 1}))
        sys.exit(1)
