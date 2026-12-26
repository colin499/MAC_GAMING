"""Per-game profiles (known fixes and settings) and the battery profiles."""

import fnmatch
import hashlib
import json
import os
import re
import shutil
import subprocess

from . import core, wineenv, steamdata, compatcheck

# --------------------------------------------------------------------------- game profiles
# What Layover knows about particular games: settings, INI edits and notes applied the first time a game is
# played (`apply_profile_if_pending` from cmd_play) and on demand (`layover profile <game> --apply|--reset`).
# Keys: an AppID, or "exe:<glob>" matched against the game's launch executables. A profile never overrides a
# setting the user set by hand (`layover game ...`) unless --reset is used. INI paths: "Documents/..." is the
# prefix's Documents folder (C:\users\<you>\Documents), "installdir:..." is relative to the game's folder.
PROFILES = {
    "2651280": {   # Marvel's Spider-Man 2 (DirectX 12 -> D3DMetal + Layover's d3d12 shim; see HANDOFF.md)
        "settings": {"fps_cap": 60},
        "notes": [
            "DLSS instead of FSR: `layover game 2651280 d3dmetal_identity nvidia`, then pick DLSS in the game's Display settings; D3DMetal runs it on Apple's MetalFX upscaler (2026-12-22, not yet compared with FSR for frame rate).",
            "In the game: resolution 1728x1117, FSR Quality, Medium shadows, VSync off (the 60 fps cap comes from Layover). Measured 2026-11-13 in a rainy fight: 47 fps; with 2992x1934 FSR Quality + Ultra shadows that part of the game played at 23-33.",
            "About 14 ms of GPU time per frame does not depend on resolution on this Mac, so a higher output resolution costs frame rate fast: 2624x1640 FSR Performance = 41 fps, 2992x1934 FSR Performance = 34 fps in that fight. XeSS does not render under D3DMetal; no upscaling is the slowest of all.",
            "The first run of every area is slower while D3DMetal compiles shaders; it smooths out on the second visit.",
            "Symbiote scenes need the pool-fix shaders (layover sm2-shaders, once); `layover flight` says whether they are built.",
            "A game update changes the executable: the shim turns its patches off until it is updated for the new build (HANDOFF.md).",
        ],
        "checks": ["sm2_shaders"],
        # whole-Mac watts on battery by frame cap, with the battery graphics profile (measured 2026-11-12)
        "battery_watts": {40: 59, 30: 46},
        # A launch on battery: FSR Performance instead of the user's upscale quality and Medium shadows, so the GPU
        # finishes a frame well inside the battery cap's budget and idles for the rest of it (the power saving).
        # The user's own values come back at the first launch on the charger (apply_power_profile).
        "battery": {"registry": {r"HKCU\Software\Insomniac Games\Marvel's Spider-Man 2\Graphics": {"UpscaleQuality": 1, "ShadowQuality": 2}}},
    },
    "377160": {   # Fallout 4 (DirectX 11 -> DXMT). Retina off + MetalFX 2x: render 1728x1117, output 3456x2234 at a quarter of the GPU work.
        "settings": {"retina": False, "metalfx": 2.0, "fps_cap": 60},
        "ini": [{"file": "Documents/My Games/Fallout4/Fallout4Prefs.ini", "section": "Display",
                 "set": {"iSize W": "1728", "iSize H": "1117", "bFull Screen": "0", "bBorderless": "1", "bMaximizeWindow": "0",
                         "bVolumetricLightingEnable": "0", "iVolumetricLightingQuality": "1",
                         "fShadowDistance": "14000.0000", "fDirShadowDistance": "14000.0000", "iShadowMapResolution": "2048",
                         # 0: the game's own vsync stacked on DXMT's limiter gave HALF the cap (measured 2026-11-13 with the
                         # Metal HUD log: cap 60 -> 33.3 ms frames, cap 40 -> 50 ms; with 0 -> 16.7 ms at cap 60)
                         "iPresentInterval": "0"}}],
        # whole-Mac watts by frame cap at the Diamond City gate, screen at half brightness (measured 2026-12-04;
        # Medium shadows + no reflections + no ambient occlusion saved under 1 W, so there is no battery profile)
        "battery_watts": {60: 62, 40: 38, 30: 35},
        "max_fps": 60,   # vsync is off above, so DXMT's limiter is the only brake: never launch uncapped or above 60
        "launcher": {"exe": "Fallout4Launcher.exe", "note": "Layover clicks PLAY in the launcher window for you",
                     "class": "#32770", "title": "Fallout 4", "click": [697, 50]},
        "notes": [
            "Borderless 1728x1117 with god rays off and High shadows: the launcher's Ultra preset at the full panel played laggy and glitchy.",
            "If it is still laggy: launcher Options -> High preset (keep the resolution), then Medium shadows.",
            "The Creation Engine's physics need 60 fps or less; Layover keeps the cap at 60 or below for this game.",
            "The game's own vsync is off on purpose (it halved the frame rate together with the frame cap).",
        ],
    },
    "5184670": {   # Clive Barker's Hellraiser: Revival Demo (Unreal Engine 5, DirectX 12 -> D3DMetal)
        # Measured 2026-11-14 in the first cutscene at the full panel (3456x2234, Quality preset, upscaler at 77%):
        # 23 fps with the GPU as the limit (the shim's fence waits sat in the 16-64 ms bucket every frame).
        # Retina off: the game sees a 1728x1117 display, a quarter of the pixels.
        "settings": {"retina": False, "fps_cap": 60},
        "ini": [{"file": "LocalAppData/Hellraiser_Demo/Saved/Config/Windows/GameUserSettings.ini",
                 "section": "/Script/Project.InfernoUserSettings",
                 "set": {"ResolutionSizeX": "1728", "ResolutionSizeY": "1117",
                         "LastUserConfirmedResolutionSizeX": "1728", "LastUserConfirmedResolutionSizeY": "1117"}}],
        "notes": [
            "Runs at 1728x1117 (Retina off): at the full 3456x2234 panel the first cutscene played at 23 fps.",
            "Still not smooth: Settings -> Graphics -> upscaler quality one step down, then the Medium preset.",
            "The first pass through each area hitches while D3DMetal compiles shaders; the second pass is smoother.",
        ],
    },
    "1174180": {   # Red Dead Redemption 2 (DirectX 12 -> D3DMetal, through Rockstar's launcher)
        # Retina off: the game sees a 1728x1117 display, so borderless at that size fills the screen with no
        # display-mode switch (GAME_XML writes the window mode and size before every launch).
        "settings": {"retina": False, "fps_cap": 60},
        # Steam Input OFF (2026-12-23): with it on, Steam's overlay hid the pad from the game's device listing
        # (hooks on setupapi/hid, found by comparing the first bytes of the exports inside RDR2.exe) but left
        # xinput9_1_0.dll, the only XInput library this game imports, unhooked. Wine's XInput lists devices in
        # the game's own process, so it found none: every slot empty while a probe outside the game saw each
        # button press. Off = Steam hides nothing and the game reads the pad through Wine's XInput.
        "steam_input": False,
        "notes": [
            "Plays borderless at 1728x1117; Layover sets that before every launch, so a size picked in the game's menu does not stick.",
            "The controller goes straight to the game (Steam Input is off for it), so Steam's own button remapping does not apply here.",
            "Starts through Rockstar's launcher: sign in there once; its windows can open behind others.",
        ],
    },
    "exe:*launcher*.exe": {
        "notes": ["Starts through a launcher window: click PLAY in it (keep the trackpad handy; a controller alone cannot)."],
    },
}


def _merge_profile(dst, src):
    for k, v in src.items():
        if k in ("settings", "env"):
            dst.setdefault(k, {}).update(v)
        elif k in ("notes", "ini", "checks"):
            dst.setdefault(k, []).extend(x for x in v if x not in dst.get(k, []))
        else:
            dst[k] = v
    return dst


def profile_for(appid, launch_exes=()):
    """The merged profile for a game (exe-glob entries first, the AppID entry last) or None."""
    merged = {}
    exes = [os.path.basename(str(e)).lower() for e in launch_exes if e]
    for key, prof in PROFILES.items():
        if key.startswith("exe:") and any(fnmatch.fnmatch(e, key[4:].lower()) for e in exes):
            _merge_profile(merged, prof)
    if str(appid) in PROFILES:
        _merge_profile(merged, PROFILES[str(appid)])
    return merged or None


def profile_version(profile):
    return hashlib.sha1(json.dumps(profile, sort_keys=True).encode()).hexdigest()[:12]


def prefix_documents():
    """The Windows user's Documents folder inside the prefix (C:\\users\\<you>\\Documents)."""
    users = os.path.join(core.PREFIX, "drive_c", "users")
    cands = [os.environ.get("USER", ""), os.path.basename(core.HOME)]
    try:
        cands += [d for d in sorted(os.listdir(users)) if d not in ("Public", "")]
    except OSError:
        pass
    for c in cands:
        p = os.path.join(users, c, "Documents")
        if c and os.path.isdir(p):
            return p
    return os.path.join(users, os.environ.get("USER", "user"), "Documents")


# Settings files in the game's own XML that Layover puts right before every launch: {appid: (path under
# Documents, [(regex, replacement), ...])}. Red Dead Redemption 2 (2026-12-23):
# * it writes kSettingAPI_Vulkan on its first run and then dies ten seconds after its window opens ("Game exited
#   with code 0xc0000005" in Rockstar's launcher.log); with kSettingAPI_DX12 it runs on D3DMetal. The file only
#   exists after the first run, so the very first launch still fails once and the second one works.
# * exclusive fullscreen (windowed 0) switches the display mode; after every switch to another app the game
#   came back as a 1728x1118 window at 0,66 that the shim's window guard does not treat as fullscreen (the user:
#   "I set it earlier but it keeps getting messed up"). Borderless (windowed 2) at the panel's size with retina
#   off needs no mode switch, and the guard keeps a monitor-sized borderless window at the origin.
GAME_XML = {
    "1174180": (("Rockstar Games", "Red Dead Redemption 2", "Settings", "system.xml"), [
        (r"kSettingAPI_Vulkan", "kSettingAPI_DX12"),
        (r'(<windowed value=")\d+(")', r"\g<1>2\2"),
        (r'(<screenWidth value=")\d+(")', r"\g<1>1728\2"),
        (r'(<screenHeight value=")\d+(")', r"\g<1>1117\2"),
        (r'(<screenWidthWindowed value=")\d+(")', r"\g<1>1728\2"),
        (r'(<screenHeightWindowed value=")\d+(")', r"\g<1>1117\2"),
    ]),
}


def prepare_game_xml(appid):
    """Apply GAME_XML to the game's settings file (API, window mode, size). True if the file changed."""
    spec = GAME_XML.get(str(appid))
    if not spec:
        return False
    path = os.path.join(prefix_documents(), *spec[0])
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except (OSError, UnicodeDecodeError):
        return False
    new = text
    for pat, repl in spec[1]:
        new = re.sub(pat, repl, new)
    if new == text:
        return False
    with open(path, "w", encoding="utf-8") as f:
        f.write(new)
    core.ok("game settings file put right (DirectX 12, borderless at the screen's size)")
    return True


def steam_input_setting(appid):
    """Steam's per-game Steam Input switch in localconfig.vdf: "0" off, "2" on, None = Steam's default."""
    for p in steamdata.localconfig_paths():
        with open(p, errors="replace") as f:
            src = f.read()
        m = re.search(r'\n\t"apps"\s*\{(.*?)\n\t\}', src, re.S)
        b = m and re.search(r'\n\t\t"%s"\s*\{(.*?)\n\t\t\}' % re.escape(str(appid)), m.group(1), re.S)
        v = b and re.search(r'"UseSteamControllerConfig"\s+"(\d+)"', b.group(1))
        if v:
            return v.group(1)
    return None


def set_steam_input(appid, on):
    """Force Steam Input on or off for one game (localconfig.vdf, the top-level "apps" block). Only while Steam is
    fully stopped: it rewrites the file on exit. Returns the number of files changed."""
    if core.steam_running() or core.prefix_running():
        core.die("Steam must be closed before its controller setting can be written (layover kill)", 6)
    val, n = ("2" if on else "0"), 0
    for p in steamdata.localconfig_paths():
        with open(p, errors="replace") as f:
            src = f.read()
        line = f'\n\t\t\t"UseSteamControllerConfig"\t\t"{val}"'
        m = re.search(r'\n\t"apps"\s*\{', src)
        if not m:
            end = src.rstrip().rfind("}")
            new = src[:end].rstrip("\n") + f'\n\t"apps"\n\t{{\n\t\t"{appid}"\n\t\t{{{line}\n\t\t}}\n\t}}\n' + src[end:]
        else:
            close = re.search(r'\n\t\}', src[m.end():])
            body = src[m.end():m.end() + close.start()]
            b = re.search(r'(\n\t\t"%s"\s*\{)(.*?)(\n\t\t\})' % re.escape(str(appid)), body, re.S)
            if b and re.search(r'"UseSteamControllerConfig"\s+"\d+"', b.group(2)):
                inner = re.sub(r'("UseSteamControllerConfig"\s+")\d+(")', r"\g<1>" + val + r"\2", b.group(2), count=1)
                body = body[:b.start()] + b.group(1) + inner + b.group(3) + body[b.end():]
            elif b:
                body = body[:b.start()] + b.group(1) + line + b.group(2) + b.group(3) + body[b.end():]
            else:
                body += f'\n\t\t"{appid}"\n\t\t{{{line}\n\t\t}}'
            new = src[:m.end()] + body + src[m.end() + close.start():]
        if new != src:
            with open(p, "w") as f:
                f.write(new)
            n += 1
    return n


def steam_input_wanted(appid):
    """What the game's profile says about Steam Input (True/False), or None when it has no opinion."""
    prof = profile_for(appid) or {}
    return prof.get("steam_input")


def profile_ini_path(spec, game=None):
    if spec.startswith("Documents/"):
        return os.path.join(prefix_documents(), spec[len("Documents/"):])
    if spec.startswith("installdir:"):
        root = compatcheck.game_root(game) if game else None
        return os.path.join(root, spec[len("installdir:"):]) if root else None
    if spec.startswith("LocalAppData/"):   # C:\users\<you>\AppData\Local (Unreal Engine games keep Saved/Config there)
        return os.path.join(os.path.dirname(prefix_documents()), "AppData", "Local", spec[len("LocalAppData/"):])
    return os.path.join(core.PREFIX, "drive_c", spec)


def ini_set(path, section, values):
    """Set keys in [section] of an INI file in place, keeping order, comments and line endings; missing keys are
    appended to the section. A <file>.bak-layover copy is made once. Returns the number of lines changed."""
    with open(path, "rb") as f:
        raw = f.read()
    nl = "\r\n" if b"\r\n" in raw else "\n"
    lines = raw.decode("utf-8", "replace").split(nl)
    want = {k.lower(): (k, str(v)) for k, v in values.items()}
    out, done = [], set()
    in_sec = found = False
    changed = 0

    def flush_missing():
        nonlocal changed
        # insert before trailing blank lines so the section stays tidy
        tail = []
        while out and out[-1].strip() == "":
            tail.insert(0, out.pop())
        for lk, (k, v) in want.items():
            if lk not in done:
                out.append(f"{k}={v}")
                done.add(lk)
                changed += 1
        out.extend(tail)

    for line in lines:
        s = line.strip()
        if s.startswith("[") and s.endswith("]"):
            if in_sec:
                flush_missing()
            in_sec = s[1:-1].strip().lower() == section.lower()
            found = found or in_sec
            out.append(line)
            continue
        if in_sec and "=" in line and not s.startswith((";", "#")):
            k, _, v = line.partition("=")
            lk = k.strip().lower()
            if lk in want and lk not in done:
                nv = want[lk][1]
                if v.strip() != nv:
                    line = f"{k.strip()}={nv}"
                    changed += 1
                done.add(lk)
        out.append(line)
    if in_sec:
        flush_missing()
    if not found:
        if out and out[-1].strip() != "":
            out.append("")
        out.append(f"[{section}]")
        in_sec = True
        flush_missing()
    if changed:
        bak = path + ".bak-layover"
        if not os.path.exists(bak):
            shutil.copy2(path, bak)
        with open(path, "wb") as f:
            f.write(nl.join(out).encode("utf-8"))
    return changed


def set_launch_options(appid, text):
    """Write Steam's per-game Launch Options into localconfig.vdf. Only while Steam is fully stopped (it rewrites
    the file on exit); returns the number of files changed."""
    if core.steam_running() or core.prefix_running():
        core.die("Steam must be closed before launch options can be written (layover kill)", 6)
    n = 0
    for p in steamdata.localconfig_paths():
        with open(p, errors="replace") as f:
            src = f.read()
        m = re.search(r'("Software"\s*\{\s*"[Vv]alve"\s*\{\s*"[Ss]team"\s*\{\s*"[Aa]pps"\s*\{)', src)
        if not m:
            continue
        esc = text.replace("\\", "\\\\").replace('"', '\\"')
        block = re.search(r'(\n(\t*)"%s"\s*\{)(.*?)(\n\2\})' % re.escape(str(appid)), src[m.end():], re.S)
        if block:
            start = m.end() + block.start()
            body = block.group(3)
            if re.search(r'"LaunchOptions"\s+"', body):
                body = re.sub(r'("LaunchOptions"\s+")(?:[^"\\]|\\.)*(")', lambda mm: mm.group(1) + esc + mm.group(2), body, count=1)
            else:
                body += f'\n{block.group(2)}\t"LaunchOptions"\t\t"{esc}"'
            new = src[:start] + block.group(1) + body + block.group(4) + src[m.end() + block.end():]
        else:
            indent = "\t" * 5
            new = src[:m.end()] + f'\n{indent}"{appid}"\n{indent}{{\n{indent}\t"LaunchOptions"\t\t"{esc}"\n{indent}}}' + src[m.end():]
        if new != src:
            with open(p, "w") as f:
                f.write(new)
            n += 1
    return n


def apply_profile(cfg, appid, force=False, game=None):
    """Apply a game's profile: settings (where the user has none, or all with force), env, INI edits (when the
    file exists; otherwise remembered as pending), launch options (only with Steam stopped). Returns a report."""
    appid = str(appid)
    info = steamdata.find_owned(appid) or {}
    prof = profile_for(appid, [l.get("exe") for l in info.get("launch", [])])
    rep = {"appid": appid, "available": bool(prof), "settings": [], "kept": [], "ini": [], "pending_ini": False, "launch_options": None}
    if not prof:
        return rep
    g = cfg["games"].setdefault(appid, {})
    for k, v in (prof.get("settings") or {}).items():
        if k in g and g[k] != v and not force and g.get("profile_set", {}).get(k) != g[k]:
            rep["kept"].append(k)          # the user's own, different value stays
            continue
        g[k] = v
        g.setdefault("profile_set", {})[k] = v
        rep["settings"].append(k)
    if prof.get("env"):
        env = g.setdefault("env", {})
        for k, v in prof["env"].items():
            if k not in env or force:
                env[k] = str(v)
    installed = game or next((x for x in steamdata.all_games() if x["appid"] == appid and x["where"] == "windows"), None)
    for spec in prof.get("ini") or []:
        path = profile_ini_path(spec["file"], installed)
        if not path or not os.path.isfile(path):
            rep["pending_ini"] = True          # the game writes it on its first run; retried at the next play
            rep["ini"].append({"file": spec["file"], "status": "not there yet"})
            continue
        try:
            n = ini_set(path, spec["section"], spec["set"])
            rep["ini"].append({"file": spec["file"], "status": f"{n} line{'s' if n != 1 else ''} changed" if n else "already as recommended"})
        except OSError as e:
            rep["ini"].append({"file": spec["file"], "status": f"failed: {e}"})
    if prof.get("launch_options") and (force or not info.get("launch_options")):
        if core.steam_running() or core.prefix_running():
            rep["launch_options"] = "skipped (Steam running)"
        else:
            rep["launch_options"] = f"{set_launch_options(appid, prof['launch_options'])} file(s) written"
    g["profile_applied"] = profile_version(prof)
    g["profile_pending_ini"] = rep["pending_ini"]
    if not g["profile_pending_ini"]:
        g.pop("profile_pending_ini", None)
    core.save_config(cfg)
    return rep


def profile_status(cfg, appid, launch):
    """For the library listing: is there a profile, is it applied, its notes."""
    prof = profile_for(appid, [l.get("exe") if isinstance(l, dict) else l for l in (launch or [])])
    if not prof:
        return {"available": False, "applied": None, "version": None, "pending_ini": False, "notes": []}
    g = cfg["games"].get(str(appid), {})
    ver = profile_version(prof)
    return {"available": True, "applied": g.get("profile_applied") == ver, "version": ver,
            "pending_ini": bool(g.get("profile_pending_ini")), "notes": prof.get("notes", []),
            "settings": prof.get("settings", {}), "launcher": prof.get("launcher")}


def apply_profile_if_pending(cfg, appid):
    """Called by `play`: first launch (or a changed profile, or an INI the game had not written yet) applies it."""
    st = profile_status(cfg, appid, (steamdata.find_owned(str(appid)) or {}).get("launch", []))
    if not st["available"] or (st["applied"] and not st["pending_ini"]):
        return False
    rep = apply_profile(cfg, appid)
    bits = []
    if rep["settings"]:
        bits.append("settings " + ", ".join(rep["settings"]))
    for i in rep["ini"]:
        bits.append(f"{os.path.basename(i['file'])}: {i['status']}")
    if bits:
        core.info(f"applied Layover's profile for this game ({'; '.join(bits)})")
    return True


def profile_warnings(appid):
    """(level, message) pairs from a profile's checks (used by `layover flight` and the listing)."""
    out = []
    prof = profile_for(appid)
    for check in (prof or {}).get("checks", []):
        if check == "sm2_shaders" and shaderfix.sm2_exe_path():
            missing = shaderfix.sm2_shaders_missing()
            if missing:
                out.append(("warn", f"Spider-Man 2 pool-fix shaders not built ({len(missing)} missing): the symbiote scenes glitch and drop to 2 fps"
                            + (" — run tools/dev/build-dxc.sh (once, 30-60 min), then layover sm2-shaders" if not shaderfix.dxc_tools_present() else " — run layover sm2-shaders")))
            else:
                out.append(("ok", "Spider-Man 2 pool-fix shaders built (symbiote + T-pose fix at the root)"))
    return out


def cmd_profile(args):
    """Show or apply Layover's recommended settings for a game."""
    cfg = core.load_config()
    g = steamdata.find_any_game(args.game)
    if not g:
        core.die(f"no game matches '{args.game}' (layover library)", 3)
    appid = g["appid"]
    info_ = steamdata.find_owned(appid) or {}
    prof = profile_for(appid, [l.get("exe") for l in info_.get("launch", [])])
    if args.apply or args.reset:
        rep = apply_profile(cfg, appid, force=args.reset, game=g if g.get("installed", True) and g.get("library") else None)
        if core.JSON_MODE:
            print(json.dumps({"ok": True, "report": rep, "status": profile_status(cfg, appid, info_.get("launch", []))}))
            return
        if not rep["available"]:
            core.info(f"no profile for {g['name']}; nothing to apply")
            return
        core.ok(f"{g['name']}: profile {'reset' if args.reset else 'applied'}")
        if rep["settings"]:
            core.info("settings set: " + ", ".join(rep["settings"]))
        if rep["kept"]:
            core.info("your own values kept: " + ", ".join(rep["kept"]) + " (--reset replaces them)")
        for i in rep["ini"]:
            core.info(f"{i['file']}: {i['status']}")
        if rep["launch_options"]:
            core.info(f"launch options: {rep['launch_options']}")
        return
    st = profile_status(cfg, appid, info_.get("launch", []))
    if core.JSON_MODE:
        print(json.dumps({"ok": True, "appid": appid, "name": g["name"], "profile": prof, "status": st}))
        return
    core.head(g["name"])
    if not prof:
        core.info("no bundled profile; the defaults apply (renderer by DirectX version, global fps cap/retina)")
        return
    core.info(("applied" if st["applied"] else "not applied yet (happens at the next play)") + (", INI edit pending" if st["pending_ini"] else ""))
    if prof.get("settings"):
        core.info("settings: " + ", ".join(f"{k}={v}" for k, v in prof["settings"].items()))
    for spec in prof.get("ini", []):
        core.info(f"{spec['file']} [{spec['section']}]: " + ", ".join(f"{k}={v}" for k, v in spec["set"].items()))
    if prof.get("launcher"):
        core.info(f"launcher: {prof['launcher'].get('exe', '')} — {prof['launcher'].get('note', '')}")
    for n in prof.get("notes", []):
        core.info("note: " + n)
    for level, msg in profile_warnings(appid):
        (core.warn if level == "warn" else core.ok)(msg)


# --------------------------------------------------------------------------- battery profiles
# A game's own graphics settings for a launch on battery, kept in the Windows registry of the prefix
# (PROFILES[appid]["battery"]["registry"] = {key: {value name: dword}}). The user's values are saved in
# config.json (games.<appid>.power_saved) before the battery values go in and are put back by the first
# launch on the charger. battery_saver off = never touched.
def reg_query_dwords(cfg, key):
    try:
        r = subprocess.run([core.WINE, "reg", "query", key], env=wineenv.wine_env(cfg), capture_output=True, text=True, errors="replace", timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return {}
    vals = {}
    for line in (r.stdout or "").splitlines():
        m = re.match(r"^\s+(.+?)\s+REG_DWORD\s+0x([0-9a-fA-F]+)\s*$", line)
        if m:
            vals[m.group(1)] = int(m.group(2), 16)
    return vals


def apply_power_profile(cfg, appid, battery=None):
    prof = (PROFILES.get(str(appid)) or {}).get("battery")
    if not prof or not prof.get("registry"):
        return None
    g = cfg["games"].setdefault(str(appid), {})
    saved = g.get("power_saved")
    if battery is None:
        battery = wineenv.on_battery()
    want = battery and wineenv.battery_saver_on(cfg, appid)
    if want:
        new_saved = json.loads(json.dumps(saved or {}))
        applied = False
        for key, values in prof["registry"].items():
            cur = reg_query_dwords(cfg, key)
            if not cur:
                continue   # the game has not written its settings yet (first run): nothing to adjust
            for name, val in values.items():
                if name not in cur:
                    continue
                keep = new_saved.setdefault(key, {})
                if name not in keep:
                    keep[name] = cur[name]
                if cur[name] != val:
                    wineenv.reg_add(cfg, key, name, val, "REG_DWORD")
                applied = True
        if new_saved and new_saved != saved:
            g["power_saved"] = new_saved
            core.save_config(cfg)
        return "battery" if applied else None
    if saved:
        for key, values in saved.items():
            for name, val in values.items():
                wineenv.reg_add(cfg, key, name, val, "REG_DWORD")
        g.pop("power_saved", None)
        core.save_config(cfg)
        return "restored"
    return None


# These modules are used by the functions above and import this one themselves, so they come last.
from . import shaderfix   # noqa: E402
