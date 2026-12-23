"""What Steam knows: its text and binary data files, the library, cover art and the compatibility cache."""

import glob
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import time
import urllib.error
import urllib.request

from . import core, wineenv

# --------------------------------------------------------------------------- steam / vdf
def parse_vdf(text):
    """Minimal Valve KeyValues parser (enough for appmanifest/loginusers/libraryfolders)."""
    tokens = re.findall(r'"((?:[^"\\]|\\.)*)"|([{}])', text)
    stack = [{}]
    key = None
    for s, b in tokens:
        if b == "{":
            new = {}
            stack[-1][key] = new
            stack.append(new)
            key = None
        elif b == "}":
            stack.pop()
        else:
            if key is None:
                key = s
            else:
                stack[-1][key] = s
                key = None
    return stack[0]


def steam_libraries(steamapps):
    libs = [steamapps] if os.path.isdir(steamapps) else []
    lf = os.path.join(steamapps, "libraryfolders.vdf")
    if os.path.exists(lf):
        try:
            with open(lf, errors="replace") as f:
                data = parse_vdf(f.read()).get("libraryfolders", {})
            for v in data.values():
                if isinstance(v, dict) and v.get("path"):
                    p = v["path"]
                    if p.startswith("C:\\") or p.startswith("c:\\"):
                        p = os.path.join(core.PREFIX, "drive_c", p[3:].replace("\\", "/"))
                    p = os.path.join(p, "steamapps")
                    if os.path.isdir(p) and os.path.realpath(p) not in map(os.path.realpath, libs):
                        libs.append(p)
        except OSError:
            pass
    return libs


def installed_games(steamapps):
    games = []
    for lib in steam_libraries(steamapps):
        if not os.path.isdir(lib):
            continue
        for fn in sorted(os.listdir(lib)):
            if fn.startswith("appmanifest_") and fn.endswith(".acf"):
                try:
                    with open(os.path.join(lib, fn), errors="replace") as f:
                        st = parse_vdf(f.read()).get("AppState", {})
                except OSError:
                    continue
                flags = int(st.get("StateFlags", "0") or 0)
                games.append({
                    "appid": st.get("appid", fn[12:-4]),
                    "name": st.get("name", "?"),
                    "size": int(st.get("SizeOnDisk", "0") or 0),
                    "ready": flags == 4,
                    "flags": flags,
                    "needs_update": bool(flags & (2 | 256 | 1024)) or flags not in (4,),
                    "library": lib,
                    "installdir": st.get("installdir", ""),
                    "bytes_to_download": _int(st.get("BytesToDownload")), "bytes_downloaded": _int(st.get("BytesDownloaded")),
                    "bytes_to_stage": _int(st.get("BytesToStage")), "bytes_staged": _int(st.get("BytesStaged")),
                    "last_updated": _int(st.get("LastUpdated")), "last_played": _int(st.get("LastPlayed")),
                    "buildid": st.get("buildid", ""), "target_buildid": st.get("TargetBuildID", ""),
                })
    return games


def _int(v, default=0):
    try:
        return int(v or 0)
    except (TypeError, ValueError):
        return default


def all_games():
    out = []
    if core.steam_installed():
        for g in installed_games(os.path.join(core.STEAM_DIR, "steamapps")):
            g["where"] = "windows"
            out.append(g)
    if os.path.isdir(os.path.join(core.NATIVE_STEAM_DIR, "steamapps")):
        for g in installed_games(os.path.join(core.NATIVE_STEAM_DIR, "steamapps")):
            g["where"] = "mac"
            out.append(g)
    return out


def find_game(query, games):
    q = query.strip().lower()
    exact = [g for g in games if g["appid"] == q or g["name"].lower() == q]
    if exact:
        return exact[0]
    subs = [g for g in games if q in g["name"].lower()]
    if len(subs) == 1:
        return subs[0]
    if not subs or core.JSON_MODE:
        return None
    print("  Which one?")
    for i, g in enumerate(subs, 1):
        print(f"    {i}. {g['name']}  ({g['where']}, {g['appid']})")
    try:
        pick = int(input("  > ")) - 1
        return subs[pick]
    except (ValueError, IndexError, EOFError):
        return None


def loginusers_path(where):
    base = core.STEAM_DIR if where == "windows" else core.NATIVE_STEAM_DIR
    return os.path.join(base, "config", "loginusers.vdf")


def steam_accounts(where):
    p = loginusers_path(where)
    if not os.path.exists(p):
        return {}
    with open(p, errors="replace") as f:
        return parse_vdf(f.read()).get("users", {})


def steam_connection_state():
    """Last state in Steam's connection_log.txt ("Logged On", "Disconnected", "Connecting", ...); None if unknown."""
    try:
        with open(os.path.join(core.STEAM_DIR, "logs", "connection_log.txt"), "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 65536))
            tail = f.read().decode(errors="replace")
    except OSError:
        return None
    states = re.findall(r"^\[[^\]]+\] \[([A-Za-z ]+?),", tail, re.M)
    return states[-1] if states else None


def wants_offline(where="windows"):
    p = loginusers_path(where)
    try:
        with open(p, errors="replace") as f:
            return re.search(r'"WantsOfflineMode"\s+"1"', f.read()) is not None
    except OSError:
        return False


def wait_for_steam_logon(timeout=45):
    """After the Mac sleeps, Steam takes a while to reconnect. Launching a game before it is logged on makes
    Steam's controller-config / cloud sync fail and it then waits on a dialog ("Launching...") that nobody
    sees behind the game. Wait a little for "Logged On" (skipped in offline mode)."""
    if wants_offline() or steam_connection_state() in (None, "Logged On"):
        return True
    core.info("Steam is not connected yet (" + str(steam_connection_state()) + "); waiting for it to log on")
    for _ in range(timeout // 2):
        time.sleep(2)
        if steam_connection_state() == "Logged On":
            return True
    core.warn("Steam still is not logged on; launching anyway (if Steam shows a 'Launching...' dialog, answer it)")
    return False


def steam_launch_prompt(appid):
    """True if Steam's console log shows a launch of this app stuck waiting for the user (a dialog)."""
    try:
        with open(os.path.join(core.STEAM_DIR, "logs", "console_log.txt"), "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 65536))
            tail = f.read().decode(errors="replace")
    except OSError:
        return False
    last = [l for l in tail.splitlines() if f"GameAction [AppID {appid}," in l]
    return bool(last) and "waiting for user response" in last[-1]


def set_offline_mode(where, offline):
    """Flip Steam's remembered 'WantsOfflineMode' so it boots straight into offline mode."""
    p = loginusers_path(where)
    if not os.path.exists(p):
        return False
    with open(p, errors="replace") as f:
        text = f.read()
    if '"WantsOfflineMode"' not in text:
        return False
    val = "1" if offline else "0"
    text = re.sub(r'("WantsOfflineMode"\s+")\d(")', rf'\g<1>{val}\2', text)
    text = re.sub(r'("SkipOfflineModeWarning"\s+")\d(")', rf'\g<1>{val}\2', text)
    with open(p, "w") as f:
        f.write(text)
    return True



# --------------------------------------------------------------------------- steam appcache (binary KeyValues)
# Steam keeps what it knows about apps and licenses in binary KeyValues files under appcache/, and that is
# what its own library view is built from. No network, no API key:
#   appinfo.vdf                   one record per app the client has seen (owned, installed, store pages): name,
#                                 type, oslist, launch entries, installdir, Steam Deck rating. v27/v28/v29 headers.
#   packageinfo.vdf               one record per license package the account holds. Package 0 is Steam's
#                                 complimentary set (TF2, Dota 2, demos, tools); every other package is a purchase.
#   librarycache/assetcache.vdf   appid -> the cover/hero/header/logo files cached for the library UI (newer Steam
#                                 puts them in sha-named subfolders of librarycache/<appid>/).
BINKV_END = (0x08, 0x0B)
ASSET_SLOTS = {"0f": "capsule", "1f": "hero", "2f": "logo", "3f": "header", "4f": "icon", "5f": "hero_blur"}
COVER_KINDS = ("capsule", "header", "hero", "logo", "icon", "hero_blur")
COVER_FILES = {"capsule": ("library_600x900.jpg", "library_600x900_2x.jpg", "library_capsule.jpg"),
               "header": ("header.jpg", "library_header.jpg"), "hero": ("library_hero.jpg",),
               "logo": ("logo.png", "logo.jpg"), "icon": (), "hero_blur": ("library_hero_blur.jpg",)}
COVER_CDN = ("https://cdn.cloudflare.steamstatic.com/steam/apps/{appid}/{file}",
             "https://shared.cloudflare.steamstatic.com/store_item_assets/steam/apps/{appid}/{file}")
COVER_CDN_FILE = {"capsule": "library_600x900.jpg", "header": "header.jpg", "hero": "library_hero.jpg", "logo": "logo.png"}
NON_GAME_TYPES = ("tool", "dlc", "config", "music", "video", "series", "depot", "hardware", "beta", "advertising", "guide", "mod", "plugin")
STEAMID64_BASE = 76561197960265728
UA = f"{core.APP_NAME}/{core.VERSION} (macOS)"
# Valve's EAppState bits (appmanifest StateFlags)
APP_STATE_BITS = {1: "uninstalled", 2: "update_required", 4: "fully_installed", 8: "encrypted", 16: "locked",
                  32: "files_missing", 64: "app_running", 128: "files_corrupt", 256: "update_running", 512: "update_paused",
                  1024: "update_started", 2048: "uninstalling", 4096: "backup_running", 65536: "reconfiguring",
                  131072: "validating", 262144: "adding_files", 524288: "preallocating", 1048576: "downloading",
                  2097152: "staging", 4194304: "committing", 8388608: "update_stopping"}
DOWNLOADING_BITS = 256 | 1024 | 131072 | 262144 | 524288 | 1048576 | 2097152 | 4194304


def binkv_read(data, pos, strings=None):
    """Parse one binary KeyValues dict starting at pos. Returns (dict, position after the end marker).
    Keys are NUL-terminated strings, or (appinfo v29) u32 indices into a string table."""
    out = {}
    n = len(data)
    while pos < n:
        t = data[pos]
        pos += 1
        if t in BINKV_END:
            return out, pos
        if strings is not None:
            idx, = struct.unpack_from("<I", data, pos)
            pos += 4
            key = strings[idx] if idx < len(strings) else str(idx)
        else:
            e = data.index(b"\0", pos)
            key = data[pos:e].decode("utf-8", "replace")
            pos = e + 1
        if t == 0x00:
            val, pos = binkv_read(data, pos, strings)
        elif t == 0x01:
            e = data.index(b"\0", pos)
            val = data[pos:e].decode("utf-8", "replace")
            pos = e + 1
        elif t == 0x02:
            val, = struct.unpack_from("<i", data, pos); pos += 4
        elif t == 0x03:
            val, = struct.unpack_from("<f", data, pos); pos += 4
        elif t in (0x04, 0x06):
            val, = struct.unpack_from("<I", data, pos); pos += 4
        elif t == 0x05:
            e = pos
            while data[e:e + 2] != b"\0\0":
                e += 2
            val = data[pos:e].decode("utf-16-le", "replace")
            pos = e + 2
        elif t == 0x07:
            val, = struct.unpack_from("<Q", data, pos); pos += 8
        elif t == 0x0A:
            val, = struct.unpack_from("<q", data, pos); pos += 8
        else:
            raise ValueError(f"binary KeyValues: unknown node type {t:#x} at offset {pos - 1}")
        out[key] = val
    raise ValueError("binary KeyValues: unterminated dict")


def parse_appinfo(path=core.APPINFO_VDF):
    """{appid: appinfo dict} from Steam's appinfo.vdf (versions 0x27, 0x28, 0x29). ValueError on an unknown format.
    Record: appid u32 (0 ends the file), size u32, 40-byte header (+20-byte hash from v28), binary KeyValues."""
    with open(path, "rb") as f:
        data = f.read()
    if len(data) < 16:
        raise ValueError("appinfo.vdf: too short")
    magic, _universe = struct.unpack_from("<II", data, 0)
    ver = magic & 0xFF
    if magic >> 8 != 0x075644 or ver not in (0x27, 0x28, 0x29):
        raise ValueError(f"appinfo.vdf: unsupported format {magic:#x}")
    strings = None
    pos = 8
    if ver >= 0x29:
        st_off, = struct.unpack_from("<q", data, 8)
        pos = 16
        count, = struct.unpack_from("<I", data, st_off)
        strings = []
        p = st_off + 4
        for _ in range(count):
            e = data.index(b"\0", p)
            strings.append(data[p:e].decode("utf-8", "replace"))
            p = e + 1
    header = 40 + (20 if ver >= 0x28 else 0)
    apps = {}
    while pos + 8 <= len(data):
        appid, size = struct.unpack_from("<II", data, pos)
        if appid == 0:
            break
        start = pos + 8
        try:
            kv, _ = binkv_read(data, start + header, strings)
            apps[str(appid)] = kv.get("appinfo", kv)
        except (ValueError, IndexError, struct.error):
            pass   # one odd record must not hide the rest
        pos = start + size
    if not apps:
        raise ValueError("appinfo.vdf: no readable records")
    return apps


def parse_packageinfo(path=core.PACKAGEINFO_VDF):
    """{package id: {appids, depotids, billingtype, licensetype, status}} from packageinfo.vdf (the licenses)."""
    with open(path, "rb") as f:
        data = f.read()
    magic, _universe = struct.unpack_from("<II", data, 0)
    if magic not in (0x06565527, 0x06565528):
        raise ValueError(f"packageinfo.vdf: unsupported format {magic:#x}")
    pos = 8
    pkgs = {}
    while pos + 4 <= len(data):
        pkgid, = struct.unpack_from("<I", data, pos)
        if pkgid == 0xFFFFFFFF:
            break
        pos += 4 + 20 + 4 + (8 if magic == 0x06565528 else 0)   # sha1, change number, (token)
        kv, pos = binkv_read(data, pos)
        body = kv.get(str(pkgid))
        if body is None:
            body = next(iter(kv.values()), {}) if kv else {}
        if not isinstance(body, dict):
            body = {}
        ints = lambda d: sorted({int(v) for v in (d or {}).values() if str(v).isdigit()})
        pkgs[str(pkgid)] = {"appids": ints(body.get("appids")), "depotids": ints(body.get("depotids")),
                            "billingtype": body.get("billingtype"), "licensetype": body.get("licensetype"), "status": body.get("status")}
    return pkgs


def parse_assetcache(path=core.ASSETCACHE_VDF):
    """{appid: {capsule|hero|logo|header|icon|hero_blur: path relative to librarycache/<appid>/}}; {} if absent."""
    try:
        with open(path, "rb") as f:
            data = f.read()
        kv, _ = binkv_read(data, 0)
    except (OSError, ValueError, IndexError, struct.error):
        return {}
    root = kv.get("", kv)
    apps = root.get("0", {}) if isinstance(root, dict) else {}
    out = {}
    for appid, slots in apps.items():
        if isinstance(slots, dict):
            out[str(appid)] = {ASSET_SLOTS[k]: v for k, v in slots.items() if k in ASSET_SLOTS and isinstance(v, str)}
    return out


def _kv(d, *path, default=None):
    """Nested lookup with case-insensitive keys (Steam writes 'Steam'/'steam', 'ReleaseState'/'releasestate')."""
    for k in path:
        if not isinstance(d, dict):
            return default
        if k in d:
            d = d[k]
        else:
            low = {str(x).lower(): x for x in d}
            if str(k).lower() not in low:
                return default
            d = d[low[str(k).lower()]]
    return d


def appinfo_summary(info):
    """The part of one appinfo record Layover shows and decides on."""
    common = info.get("common") or {}
    config = info.get("config") or {}
    ext = info.get("extended") or {}
    launch = []
    entries = config.get("launch") or {}
    for k in sorted(entries, key=lambda x: int(x) if str(x).isdigit() else 0):
        e = entries[k]
        if not isinstance(e, dict):
            continue
        osl = str(_kv(e, "config", "oslist", default="") or "")
        if osl and "windows" not in osl:
            continue
        betas = str(_kv(e, "config", "betakey", default="") or "")   # which branches show the entry; "default" = everyone
        if betas and "default" not in [b.strip() for b in betas.split(",")]:
            continue
        desc = e.get("description") or _kv(e, "description_loc", "english", default="") or ""
        launch.append({"exe": str(e.get("executable", "")).replace("\\", "/"), "args": str(e.get("arguments", "")),
                       "description": str(desc), "type": str(e.get("type", "")),
                       "needs_dlc": str(_kv(e, "config", "ownsdlc", default="") or "")})
    assoc = common.get("associations") or {}
    names = lambda kind: [str(a.get("name")) for a in assoc.values() if isinstance(a, dict) and a.get("type") == kind and a.get("name")]
    deck = _kv(common, "steam_deck_compatibility", "category")
    try:
        deck = int(deck) if deck is not None and str(deck).strip() != "" else None
    except (TypeError, ValueError):
        deck = None
    return {
        "name": str(common.get("name", "")),
        "type": str(common.get("type", "")).lower(),
        "oslist": str(common.get("oslist", "")),
        "osarch": str(common.get("osarch", "")),
        "release_state": str(_kv(common, "ReleaseState", default="") or ""),
        "controller_support": str(common.get("controller_support", "")),
        "deck_category": deck,
        "developer": str(ext.get("developer") or (names("developer") or [""])[0]),
        "publisher": str(ext.get("publisher") or (names("publisher") or [""])[0]),
        "installdir": str(config.get("installdir", "")),
        "launch": launch,
        "dlc": [x.strip() for x in str(ext.get("listofdlc", "")).split(",") if x.strip().isdigit()],
        "parent": str(common.get("parent")) if common.get("parent") else None,
        "library_assets": bool(common.get("library_assets_full") or common.get("library_assets")),
    }


def _file_key(path):
    try:
        st = os.stat(path)
        return [st.st_mtime_ns, st.st_size]
    except OSError:
        return None


def _json_cache(name, source, version, build):
    """build(source) once per (mtime, size) of the source file, remembered in cache/<name>.json.
    Returns (data, error); error is set when the file could not be parsed (Steam changed the format)."""
    key = _file_key(source)
    if key is None:
        return None, f"{os.path.basename(source)} missing"
    cpath = os.path.join(core.CACHE_DIR, name + ".json")
    try:
        with open(cpath) as f:
            c = json.load(f)
        if c.get("key") == key and c.get("version") == version:
            return c.get("data"), c.get("error")
    except (OSError, ValueError):
        pass
    data, err = None, None
    try:
        data = build(source)
    except (ValueError, IndexError, struct.error, OSError) as e:
        err = f"{os.path.basename(source)}: {e}"
    try:
        os.makedirs(core.CACHE_DIR, exist_ok=True)
        with open(cpath + ".tmp", "w") as f:
            json.dump({"key": key, "version": version, "data": data, "error": err}, f)
        os.replace(cpath + ".tmp", cpath)
    except OSError:
        pass
    return data, err


def cached_appinfo():
    return _json_cache("appinfo", core.APPINFO_VDF, 1, lambda p: {a: appinfo_summary(i) for a, i in parse_appinfo(p).items()})


def cached_packageinfo():
    return _json_cache("packageinfo", core.PACKAGEINFO_VDF, 1, parse_packageinfo)


def account_id(steamid64):
    try:
        return int(steamid64) - STEAMID64_BASE
    except (TypeError, ValueError):
        return None


def localconfig_paths():
    return sorted(glob.glob(os.path.join(core.USERDATA, "*", "config", "localconfig.vdf")))


def localconfig_apps():
    """{appid: {last_played, playtime_min, launch_options}} from every account's localconfig.vdf (apps the
    account has touched: played, configured, launch options set)."""
    out = {}
    for p in localconfig_paths():
        try:
            with open(p, errors="replace") as f:
                root = parse_vdf(f.read())
        except OSError:
            continue
        apps = _kv(root, "UserLocalConfigStore", "Software", "Valve", "Steam", "apps", default={}) or {}
        for appid, a in apps.items():
            if not isinstance(a, dict) or not str(appid).isdigit():
                continue
            cur = out.setdefault(str(appid), {"last_played": 0, "playtime_min": 0, "launch_options": ""})
            for src, dst in (("LastPlayed", "last_played"), ("Playtime", "playtime_min")):
                try:
                    cur[dst] = max(cur[dst], int(a.get(src, 0) or 0))
                except (TypeError, ValueError):
                    pass
            if a.get("LaunchOptions"):
                cur["launch_options"] = str(a["LaunchOptions"])
    return out


def web_owned_games(cfg, refresh=False):
    """Optional exact list via the Steam Web API (config steam_api_key; the profile's Game Details must be
    public). Cached 24 h in cache/owned_web.json; only fetched by `layover library --refresh`. None if unset."""
    key = (cfg.get("steam_api_key") or "").strip()
    if not key:
        return None
    cpath = os.path.join(core.CACHE_DIR, "owned_web.json")
    try:
        with open(cpath) as f:
            c = json.load(f)
        if not refresh and time.time() - c.get("time", 0) < 86400:
            return c.get("games")
    except (OSError, ValueError):
        c = None
    if not refresh:
        return c.get("games") if c else None
    sid = next((s for s in steam_accounts("windows") if str(s).isdigit()), None)
    if not sid:
        return None
    url = (f"https://api.steampowered.com/IPlayerService/GetOwnedGames/v1/?key={key}&steamid={sid}"
           "&include_appinfo=1&include_played_free_games=1&format=json")
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=8) as r:
            games = json.load(r).get("response", {}).get("games", [])
    except (OSError, ValueError):
        return c.get("games") if c else None
    res = {str(g["appid"]): {"name": g.get("name", ""), "playtime_min": g.get("playtime_forever", 0),
                             "last_played": g.get("rtime_last_played", 0)} for g in games if "appid" in g}
    try:
        os.makedirs(core.CACHE_DIR, exist_ok=True)
        with open(cpath, "w") as f:
            json.dump({"time": time.time(), "games": res}, f)
    except OSError:
        pass
    return res


def appcache_status():
    """Parser errors for the UI ("Steam changed its app info format")."""
    _, a = cached_appinfo()
    _, p = cached_packageinfo()
    return {"appinfo_error": a, "packageinfo_error": p}


def owned_games(include_free=True, cfg=None):
    """Every game this account can install, from Steam's local caches: purchases (packageinfo), Steam's
    complimentary titles (package 0; owned=False, returned only with include_free), played apps (localconfig),
    installed apps (appmanifests). Each entry carries appid, name, type, owned, source[], dlc_owned[] and the
    appinfo summary fields (oslist, launch, deck_category, developer, ...)."""
    apps, _ = cached_appinfo()
    apps = apps or {}
    pkgs, _ = cached_packageinfo()
    pkgs = pkgs or {}
    played = localconfig_apps()
    installed = {g["appid"]: g for g in all_games() if g["where"] == "windows"}
    web = web_owned_games(cfg or core.load_config()) or {}
    licensed, free = set(), set()
    for pid, pk in pkgs.items():
        (free if str(pid) == "0" else licensed).update(str(a) for a in (pk or {}).get("appids", []))
    try:
        assets = {d for d in os.listdir(core.LIBRARYCACHE) if d.isdigit()}
    except OSError:
        assets = set()
    ids = licensed | set(installed) | set(web) | {a for a, p in played.items() if p["last_played"] or p["playtime_min"]}
    if include_free:
        ids |= free
    out = {}
    dlc_parents = {}
    for appid in ids:
        s = apps.get(appid) or {}
        typ = s.get("type") or ("game" if appid in installed else ("game" if appid in web else "unknown"))
        if typ == "dlc":
            parent = s.get("parent")
            if parent and appid in licensed:
                dlc_parents.setdefault(parent, []).append(appid)
            continue
        if typ in NON_GAME_TYPES:
            continue
        source = []
        if appid in licensed:
            source.append("license")
        if appid in free:
            source.append("free")
        if appid in web:
            source.append("web")
        if appid in played and (played[appid]["last_played"] or played[appid]["playtime_min"]):
            source.append("played")
        if appid in installed:
            source.append("installed")
        if appid in assets:
            source.append("assets")
        if typ in ("demo", "unknown") and not ({"installed", "played", "license", "web"} & set(source)):
            continue   # Steam's complimentary demos and ids it never described: not worth a tile
        owned = bool({"license", "installed", "played", "web"} & set(source))
        name = s.get("name") or installed.get(appid, {}).get("name") or web.get(appid, {}).get("name") or f"App {appid}"
        g = dict(s)
        g.update({"appid": appid, "name": name, "type": typ, "owned": owned, "source": source, "dlc_owned": [],
                  "last_played": max(played.get(appid, {}).get("last_played", 0), web.get(appid, {}).get("last_played", 0) or 0),
                  "playtime_min": max(played.get(appid, {}).get("playtime_min", 0), web.get(appid, {}).get("playtime_min", 0) or 0),
                  "launch_options": played.get(appid, {}).get("launch_options", "")})
        g.setdefault("launch", [])
        out[appid] = g
    for parent, dlcs in dlc_parents.items():
        if parent in out:
            out[parent]["dlc_owned"] = sorted(dlcs)
    return sorted(out.values(), key=lambda g: g["name"].lower())


def find_owned(query, include_free=True):
    """An owned (or free) game by appid, exact name, or unique name fragment; None otherwise."""
    q = str(query).strip().lower()
    games = owned_games(include_free=include_free)
    for g in games:
        if g["appid"] == q or g["name"].lower() == q:
            return g
    subs = [g for g in games if q in g["name"].lower()]
    return subs[0] if len(subs) == 1 else None


def find_any_game(query):
    """Installed game (find_game) or, failing that, an owned-but-not-installed one shaped like an installed entry."""
    g = find_game(query, all_games())
    if g:
        g.setdefault("installed", True)
        return g
    o = find_owned(query)
    if o:
        return {"appid": o["appid"], "name": o["name"], "where": "windows", "ready": False, "installed": False,
                "owned": o["owned"], "size": 0, "flags": 0, "needs_update": False, "library": None, "installdir": o.get("installdir", "")}
    return None


def renderer_for(cfg, appid, dx12=None):
    """resolve_renderer() without the executable scan, for listings. Returns (renderer, why)."""
    g = cfg["games"].get(str(appid), {})
    if g.get("renderer"):
        return g["renderer"], "game"
    if (cfg.get("renderer") or "auto") != "auto":
        return cfg["renderer"], "default"
    if dx12 is None:
        return "dxmt", "unknown"
    return ("d3dmetal" if dx12 else "dxmt"), "auto"


def running_game_installdirs():
    """steamapps/common/<installdir> folder names of games running in our prefix (lowercase)."""
    dirs = set()
    for line in core.sh(["ps", "-axo", "command"]).splitlines():
        if wineenv.is_game_process(line):
            m = re.search(r"steamapps[/\\]common[/\\]([^/\\]+)[/\\]", line, re.I)
            if m:
                dirs.add(m.group(1).lower())
    return dirs


# --------------------------------------------------------------------------- cover art
def cover_paths(appid, assets=None):
    """Local image per kind (capsule 600x900, header, hero, logo, icon, hero_blur) or None: our covers/ folder
    (CDN downloads, full size), then Steam's librarycache (asset cache slots, then well-known names in the
    appid folder and its sha subfolders). The 32x32 icon is never used as a capsule."""
    assets = assets if assets is not None else parse_assetcache()
    appid = str(appid)
    out = {k: None for k in COVER_KINDS}
    own = os.path.join(core.COVERS, appid)
    for kind in COVER_KINDS:
        for ext in ("jpg", "png"):
            p = os.path.join(own, f"{kind}.{ext}")
            if os.path.isfile(p):
                out[kind] = p
                break
    base = os.path.join(core.LIBRARYCACHE, appid)
    for kind, rel in (assets.get(appid) or {}).items():
        if kind in out and not out[kind]:
            p = os.path.join(base, rel.replace("\\", "/"))
            if os.path.isfile(p):
                out[kind] = p
    if os.path.isdir(base) and not all(out[k] for k in ("capsule", "header", "hero")):
        try:
            dirs = [base] + [os.path.join(base, d) for d in sorted(os.listdir(base)) if os.path.isdir(os.path.join(base, d))]
        except OSError:
            dirs = [base]
        for kind, names in COVER_FILES.items():
            if out[kind]:
                continue
            for d in dirs:
                hit = next((os.path.join(d, n) for n in names if os.path.isfile(os.path.join(d, n))), None)
                if hit:
                    out[kind] = hit
                    break
    return out


def cover_urls(appid):
    return {k: COVER_CDN[0].format(appid=appid, file=f) for k, f in COVER_CDN_FILE.items()}


def _rm(path):
    try:
        os.remove(path)
    except OSError:
        pass


def fetch_url(url, dest, timeout=6):
    """Download url to dest atomically. True on success, False on an HTTP error (404: there is no such
    file), None on a network error (offline: try again later)."""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=timeout) as r, open(dest + ".part", "wb") as f:
            shutil.copyfileobj(r, f)
        os.replace(dest + ".part", dest)
        return True
    except urllib.error.HTTPError:
        _rm(dest + ".part")
        return False
    except (OSError, ValueError):
        _rm(dest + ".part")
        return None


def fetch_covers(appids, kinds=("capsule", "header", "hero"), budget_s=25.0, assets=None):
    """Fill covers/<appid>/<kind>.jpg from Steam's CDN for whatever the local caches lack. A 404 is remembered
    in covers/<appid>/missing.json for 7 days. Returns {appid: {kind: have|ok|missing|error|skipped}}."""
    assets = assets if assets is not None else parse_assetcache()
    t0 = time.time()
    report = {}
    for appid in appids:
        appid = str(appid)
        have = cover_paths(appid, assets)
        own = os.path.join(core.COVERS, appid)
        mpath = os.path.join(own, "missing.json")
        try:
            with open(mpath) as f:
                missing = json.load(f)
        except (OSError, ValueError):
            missing = {}
        rep = report.setdefault(appid, {})
        for kind in kinds:
            if have.get(kind):
                rep[kind] = "have"
                continue
            if time.time() - missing.get(kind, 0) < 7 * 86400:
                rep[kind] = "missing"
                continue
            if time.time() - t0 > budget_s:
                rep[kind] = "skipped"
                continue
            fname = COVER_CDN_FILE.get(kind)
            if not fname:
                rep[kind] = "missing"
                continue
            dest = os.path.join(own, kind + os.path.splitext(fname)[1])
            os.makedirs(own, exist_ok=True)
            res = None
            for tmpl in COVER_CDN:
                res = fetch_url(tmpl.format(appid=appid, file=fname), dest)
                if res:
                    break
            if res:
                rep[kind] = "ok"
            elif res is False:
                missing[kind] = time.time()
                rep[kind] = "missing"
            else:
                rep[kind] = "error"
        if missing:
            try:
                with open(mpath, "w") as f:
                    json.dump(missing, f)
            except OSError:
                pass
    return report


def spawn_detached(argv):
    """Run `layover <argv...>` as a detached background process (output to logs/background.log)."""
    try:
        os.makedirs(core.LOGS, exist_ok=True)
        log = open(os.path.join(core.LOGS, "background.log"), "ab")
        subprocess.Popen([sys.executable, core.SCRIPT] + list(argv), stdout=log, stderr=subprocess.STDOUT,
                         stdin=subprocess.DEVNULL, start_new_session=True)
        return True
    except OSError:
        return False


# --------------------------------------------------------------------------- compatibility (cache readers; the scan lives in cmd_compat)
COMPAT_DIR = os.path.join(core.CACHE_DIR, "compat")
COMPAT_LABELS = {"should_work": "Should work", "varies": "Varies", "likely_issues": "Likely issues", "wont_run": "Won't run", "unknown": "Unknown"}


def compat_cache_path(appid):
    return os.path.join(COMPAT_DIR, f"{appid}.json")


def compat_cached(appid):
    """The last computed verdict for the library listing (no scanning here): {verdict, label, reasons, unverified, checked}."""
    try:
        with open(compat_cache_path(appid)) as f:
            c = json.load(f)
        v = c.get("verdict")
        if isinstance(v, dict) and v.get("verdict"):
            return v
    except (OSError, ValueError):
        pass
    return {"verdict": "unknown", "label": COMPAT_LABELS["unknown"], "reasons": [], "unverified": True, "checked": None}
