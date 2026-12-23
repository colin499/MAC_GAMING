"""Shader fixes: typed views rewritten to raw ones, and Spider-Man 2's pool-fix shaders."""

import json
import os
import shutil
import sys

from . import core, wineenv, steamdata, compatcheck

# --------------------------------------------------------------------------- shader fixes (typed views -> raw)
# D3DMetal backs a typed buffer view with a Metal texture buffer, which ends at 2^28 elements. A game that
# reads a pool bigger than that through 4-byte typed views gets zeros for everything stored above 1 GB.
# Spider-Man 2 (2026-11-12): 95 of its vertex shaders read VERTEX PAINT (the per-vertex material blend of
# ground, roads and buildings) through `MainPaintVBView` (R8G8B8A8_UNORM, 536M elements) at t77,space1, and
# a few read impostor normals through `MainVBNrmTanView` (R10G10B10A2_UNORM) at t95,space1; static geometry
# lives above 1 GB (the T-pose fix keeps the first GB for skinned models), so ground and blocks lost their
# painted blends. The same shaders also bind the whole pool raw at t97,space1 (no limit), so the fix is a
# copy of each shader whose typed loads became raw loads + the format's decode (tools/typed2raw.py), swapped
# in by the d3d12 shim at pipeline creation (shims/d3d12shim/shader_swap.c). Nothing ships: the shim saves
# every shader that uses a watched register to <game>/pending while the game runs, and `layover shaderfix`
# (run automatically before each launch and when the game exits) builds the copies with dxc/dxa/dxv.
# A shader without a copy is used as it is, so a missing build only means the old picture for that material.
SHADERFIX_DIR = os.path.join(core.TOOLS, "shaderfix")
SHADERFIX = {
    "2651280": {   # Marvel's Spider-Man 2
        "watch": [(1, 77), (1, 95)],
        "specs": ["1:77:rgba8:1:97", "1:95:rgb10a2:1:97"],
        # The impostor shaders (mid-distance city blocks: ground and low buildings in one mesh) read their
        # packed vertices from t95 and have no raw view to switch to. For those the view itself becomes raw
        # (shim: LAYOVER_RAW_FORMATS=24) and the shader reads it in place. That is only safe when every shader
        # that reads t95 has a rewritten copy, so the copies are built from the game's executable before the
        # first launch (shaderfix_seed) and the raw view is switched on only after that build was clean.
        "inplace": ["1:95:rgb10a2"],
        "raw_formats": [24],
        "exe": "Spider-Man2.exe",
        "what": "mid-distance city blocks (flat ground, missing streets and buildings), vertex paint and packed normals: read through raw views (typed views stop at 1 GB under D3DMetal)",
    },
}
TYPED2RAW = os.path.join(core.HERE, "tools", "typed2raw.py")


def shaderfix_dirs(appid):
    d = os.path.join(SHADERFIX_DIR, str(appid))
    return os.path.join(d, "swap"), os.path.join(d, "pending")


def shaderfix_counts(appid):
    swap, pending = shaderfix_dirs(appid)
    ls = lambda d, ext: [f for f in os.listdir(d) if f.endswith(ext)] if os.path.isdir(d) else []
    return {"built": len(ls(swap, ".dxil")), "unchanged": len(ls(swap, ".skip")), "pending": len(ls(pending, ".dxbc"))}


def _dxbc_uses(data, watch):
    """Does the container's PSV0 part list a resource at one of the (space, register) pairs?"""
    import struct
    if len(data) < 36 or data[:4] != b"DXBC":
        return False
    n = struct.unpack_from("<I", data, 28)[0]
    if n > 64 or 32 + 4 * n > len(data):
        return False
    for off in struct.unpack_from(f"<{n}I", data, 32):
        if data[off:off + 4] == b"PSV0":
            size = struct.unpack_from("<I", data, off + 4)[0]
            body = data[off + 8:off + 8 + size]
            return any(struct.pack("<III", sp, reg, reg) in body for sp, reg in watch)
    return False


def shaderfix_seed_stamp(appid):
    return os.path.join(shaderfix_dirs(appid)[0], "seed.json")


def shaderfix_raw_ready(appid, game=None):
    """True when the copies were built from the installed executable without a failure: the shim may then
    create the views named in raw_formats as raw views."""
    fix = SHADERFIX.get(str(appid)) or {}
    if not fix.get("raw_formats") or not fix.get("exe"):
        return False
    try:
        with open(shaderfix_seed_stamp(appid)) as f:
            st = json.load(f)
    except (OSError, ValueError):
        return False
    if st.get("failed") or not st.get("inplace"):
        return False
    game = game or steamdata.find_any_game(str(appid))
    root = compatcheck.game_root(game) if game else None
    try:
        e = os.stat(os.path.join(root, fix["exe"])) if root else None
    except OSError:
        e = None
    return bool(e) and st.get("size") == e.st_size and st.get("mtime") == int(e.st_mtime)


def shaderfix_seed(appid, game=None, quiet=True, force=False):
    """Build the copies for every shader inside the game's executable that uses a watched register, once per
    version of the executable. Returns (built, unchanged, failed) or None when there was nothing to do."""
    fix = SHADERFIX.get(str(appid)) or {}
    if not fix.get("exe") or not dxc_tools_present():
        return None
    game = game or steamdata.find_any_game(str(appid))
    root = compatcheck.game_root(game) if game else None
    exe = os.path.join(root, fix["exe"]) if root else None
    if not exe or not os.path.isfile(exe):
        return None
    e = os.stat(exe)
    if not force and shaderfix_raw_ready(appid, game):
        return None
    import mmap, struct, tempfile
    tmp = tempfile.mkdtemp(prefix="shaderseed-")
    n = 0
    try:
        with open(exe, "rb") as f:
            m = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
            pos = 0
            while True:
                pos = m.find(b"DXBC", pos)
                if pos < 0 or pos + 32 > len(m):
                    break
                ver, size = struct.unpack_from("<II", m, pos + 20)
                if ver == 1 and 32 < size < 8_000_000 and pos + size <= len(m):
                    data = m[pos:pos + size]
                    if _dxbc_uses(data, fix["watch"]):
                        with open(os.path.join(tmp, f"{n:05d}.dxbc"), "wb") as o:
                            o.write(data)
                        n += 1
                    pos += size
                else:
                    pos += 4
            m.close()
        b, u, fl = shaderfix_build(appid, quiet=quiet, source=tmp) if n else (0, 0, 0)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    swap = shaderfix_dirs(appid)[0]
    inplace = len([x for x in os.listdir(swap) if x.endswith(".inplace")]) if os.path.isdir(swap) else 0
    os.makedirs(swap, exist_ok=True)
    with open(shaderfix_seed_stamp(appid), "w") as f:
        json.dump({"size": e.st_size, "mtime": int(e.st_mtime), "shaders": n, "failed": fl, "inplace": inplace}, f)
    return (b, u, fl)


def shaderfix_build(appid, quiet=True, source=None):
    """Build a replacement for every shader in the game's pending folder (or `source`, a folder of dumped
    .dxbc files). Returns (built, unchanged, failed)."""
    fix = SHADERFIX.get(str(appid))
    if not fix:
        return (0, 0, 0)
    swap, pending = shaderfix_dirs(appid)
    src = source or pending
    if not os.path.isdir(src):
        return (0, 0, 0)
    files = sorted(f for f in os.listdir(src) if f.endswith(".dxbc"))
    if not files:
        return (0, 0, 0)
    if not dxc_tools_present():
        if not quiet:
            core.warn(f"{len(files)} shaders wait for a fix, but Microsoft's shader tools are not built (tools/dev/build-dxc.sh, once)")
        return (0, 0, len(files))
    import importlib.util, tempfile
    from concurrent.futures import ThreadPoolExecutor
    spec = importlib.util.spec_from_file_location("typed2raw", TYPED2RAW)
    t2r = importlib.util.module_from_spec(spec); spec.loader.exec_module(t2r)
    specs = []
    for sp in fix["specs"]:
        f = sp.split(":")
        specs.append((int(f[0]), int(f[1]), f[2]) + tuple(int(x) for x in f[3:]))
    inplace = []
    for sp in fix.get("inplace", []):
        f = sp.split(":")
        inplace.append((int(f[0]), int(f[1]), f[2]))
    os.makedirs(swap, exist_ok=True)
    if inplace:   # marks left by builds that had no in-place fallback yet
        for name in os.listdir(swap):
            if name.endswith(".skip"):
                try:
                    with open(os.path.join(swap, name)) as f:
                        stale = f.read().startswith("no raw view")
                    if stale:
                        os.remove(os.path.join(swap, name))
                except OSError:
                    pass
    work = tempfile.mkdtemp(prefix="shaderfix-")
    env = dict(os.environ, DYLD_LIBRARY_PATH=os.path.join(core.DXC_DIR, "lib"))
    tool = lambda t: os.path.join(core.DXC_DIR, "bin", t)

    def one(name):
        path = os.path.join(src, name)
        try:
            with open(path, "rb") as f:
                data = f.read()
        except OSError:
            return "failed"
        h = f"{fnv1_64(data):016x}"
        done = lambda: (os.remove(path) if not source else None)
        if os.path.exists(os.path.join(swap, h + ".dxil")) or os.path.exists(os.path.join(swap, h + ".skip")):
            done()
            return "known"
        if not _dxbc_uses(data, fix["watch"]):
            done()
            return "known"
        ll = os.path.join(work, h + ".ll"); raw = os.path.join(work, h + ".raw"); out = os.path.join(work, h + ".dxil")
        r = core.run([tool("dxc"), "-dumpbin", path, "-Fc", ll], env=env, timeout=120)
        if r.returncode != 0 or not os.path.exists(ll):
            return "failed"
        try:
            with open(ll, encoding="utf-8", errors="surrogateescape") as f:
                text, stats = t2r.rewrite(f.read(), specs)
            why = "does not read through the typed views" if text is None else None
        except t2r.Unsupported as e:
            text, why = None, str(e)
        in_place = False
        if text is None and inplace and why and why.startswith("no raw view"):
            try:   # no raw view in this shader: read the typed register in place (the shim makes that view raw)
                with open(ll, encoding="utf-8", errors="surrogateescape") as f:
                    text, stats = t2r.rewrite(f.read(), inplace)
                in_place = text is not None
                if text is None:
                    why = "does not read through the typed views"
            except t2r.Unsupported as e:
                text, why = None, str(e)
        if text is None:
            with open(os.path.join(swap, h + ".skip"), "w") as f:
                f.write(why + "\n")
            done()
            return "unchanged"
        with open(ll, "w", encoding="utf-8", errors="surrogateescape") as f:
            f.write(t2r.name_values(text))
        for cmd in ([tool("dxa"), "-o", raw, ll], [tool("dxv"), raw, "-o", out]):
            r = core.run(cmd, env=env, timeout=120)
            if r.returncode != 0:
                return "failed"
        with open(out, "rb") as f:
            if f.read(4) != b"DXBC":
                return "failed"
        wineenv.replace_file(out, os.path.join(swap, h + ".dxil"))
        if in_place:
            with open(os.path.join(swap, h + ".inplace"), "w") as f:
                f.write("reads its typed register as a raw view\n")
        done()
        return "built"

    with ThreadPoolExecutor(max_workers=8) as ex:
        res = list(ex.map(one, files))
    shutil.rmtree(work, ignore_errors=True)
    return (res.count("built"), res.count("unchanged"), res.count("failed"))


def cmd_shaderfix(args):
    targets = [steamdata.find_any_game(args.game)["appid"]] if args.game and steamdata.find_any_game(args.game) else list(SHADERFIX)
    if args.game and not targets:
        core.die(f"no game matches '{args.game}'", 3)
    out = {}
    for appid in targets:
        fix = SHADERFIX.get(str(appid))
        if not fix:
            core.info(f"{appid}: no shader fix is known for this game")
            continue
        core.head(f"shader fix for {appid}: {fix['what']}")
        if not args.status:
            seeded = None if args.source else shaderfix_seed(appid, quiet=False, force=True)
            b, u, f = shaderfix_build(appid, quiet=False, source=args.source)
            if seeded:
                b, u, f = b + seeded[0], u + seeded[1], f + seeded[2]
            if b or u or f:
                (core.ok if not f else core.warn)(f"built {b}, needed no change {u}, failed {f}")
        c = shaderfix_counts(appid)
        out[str(appid)] = c
        (core.ok if c["built"] else core.warn)(f"{c['built']} fixed shaders ready, {c['unchanged']} checked and left alone, {c['pending']} waiting")
        if not c["built"] and not c["pending"]:
            core.info("play the game once: the shim saves the shaders that need the fix, and they are built when the game exits")
    core.emit({"ok": True, "games": out})


# --------------------------------------------------------------------------- Spider-Man 2 pool-fix shaders
# D3DMetal on M1-M4 backs typed buffer views with Metal texture buffers (max 2^28 elements). Spider-Man 2
# views its 2 GB mesh pool through typed R32 views of 536M elements, so typed reads above 1 GB return 0
# (T-pose) and typed WRITES there are lost: the symbiote's spline meshes (Harry's / Venom's tendrils) are
# written into the pool by two compute shaders every frame and come out as garbage triangles, which also
# costs the GPU seconds per frame (the 60 -> 2 fps collapses in Harry's scenes, 2026-10-24/26/31).
# The shim (shims/d3d12shim/pool_fix.c) creates those views raw and swaps the four shaders that use them
# for copies whose typed loads/stores are raw ones. The copies are built here from the game's own exe, the
# way macprotips/SpiderMan2Fix (public domain) does it: extract the DXBC container by hash, `dxc -dumpbin`
# to LLVM IR text, rewrite the typed access (tools/sm2shaderfix, their C rewriter), `dxa` back to DXIL,
# `dxv` to validate and sign. Result hashes are the ones they verified in the game with the same DXC commit.
SM2_POOL_SHADERS = [  # (hash of the game's shader, register space, register, is UAV, verified result hash, name)
    (0x3d50acdb571dce22, 0, 1, False, 0x589ed5a9fddc545f, "CS_ModelSkinning"),
    (0x14902794dd7134e4, 0, 0, False, 0xee434fbf42f24d08, "vertex morph"),
    (0x9538ca33c087a84c, 0, 1, True, 0xce7b280115b2aa10, "CS_AnimSplineMeshGenIndices (symbiote)"),
    (0x125a4957ab64d24d, 0, 1, True, 0xb84c589e5ae4b5c5, "CS_AnimSplineMeshGenIndicesFinalize (symbiote)"),
]
SM2_SHADERFIX_SRC = os.path.join(core.HERE, "tools", "sm2shaderfix")
SM2_SHADERFIX_BIN = os.path.join(core.TOOLS, "sm2shaderfix")


def fnv1_64(data):
    h = 0xcbf29ce484222325
    for b in data:
        h = ((h * 0x100000001b3) & 0xffffffffffffffff) ^ b
    return h


def sm2_exe_path():
    for lib in steamdata.steam_libraries(os.path.join(core.STEAM_DIR, "steamapps")):
        p = os.path.join(lib, "common", "Marvel's Spider-Man 2", "Spider-Man2.exe")
        if os.path.isfile(p):
            return p
    return None


def sm2_shader_file(h):
    return os.path.join(core.SM2_SHADER_DIR, f"sm2-pool-{h:016x}.dxil")


def sm2_shaders_missing():
    return [name for h, _, _, _, _, name in SM2_POOL_SHADERS if not os.path.isfile(sm2_shader_file(h))]


def dxc_tools_present():
    return all(os.access(os.path.join(core.DXC_DIR, "bin", t), os.X_OK) for t in ("dxc", "dxa", "dxv"))


def sm2_shaderfix_binary():
    """Compile tools/sm2shaderfix (plain C, POSIX regex) with the system clang when missing or stale."""
    srcs = [os.path.join(SM2_SHADERFIX_SRC, f) for f in ("main.c", "shaderfix.c")]
    if not all(os.path.isfile(s) for s in srcs):
        return None
    try:
        stale = not os.path.exists(SM2_SHADERFIX_BIN) or os.path.getmtime(SM2_SHADERFIX_BIN) < max(os.path.getmtime(s) for s in srcs + [os.path.join(SM2_SHADERFIX_SRC, "shaderfix.h")])
    except OSError:
        stale = True
    if stale:
        os.makedirs(core.TOOLS, exist_ok=True)
        r = core.run(["clang", "-O2", "-Wall", "-o", SM2_SHADERFIX_BIN] + srcs)
        if r.returncode != 0:
            core.bad("could not compile tools/sm2shaderfix: " + r.stderr.strip()[-400:])
            return None
    return SM2_SHADERFIX_BIN if os.access(SM2_SHADERFIX_BIN, os.X_OK) else None


def cmd_sm2_shaders(args):
    core.head("Spider-Man 2 pool-fix shaders (typed pool access -> raw; T-pose + symbiote)")
    exe = sm2_exe_path()
    present = [name for h, _, _, _, _, name in SM2_POOL_SHADERS if os.path.isfile(sm2_shader_file(h))]
    for h, _, _, _, _, name in SM2_POOL_SHADERS:
        (core.ok if os.path.isfile(sm2_shader_file(h)) else core.warn)(f"{name}: {'built' if os.path.isfile(sm2_shader_file(h)) else 'missing'} ({os.path.basename(sm2_shader_file(h))})")
    if args.status:
        core.info(f"folder: {core.SM2_SHADER_DIR}; the shim turns the fix on only when all {len(SM2_POOL_SHADERS)} files are present (log line 'pool fix: ON')")
        return
    if len(present) == len(SM2_POOL_SHADERS) and not args.force:
        core.ok("all shaders are built; use --force to rebuild them")
        return
    if not exe:
        core.die("Spider-Man 2 is not installed in the Windows Steam prefix (its Spider-Man2.exe is the source of the shaders)")
    if not dxc_tools_present():
        core.bad(f"Microsoft's shader tools (dxc, dxa, dxv) are not in {core.DXC_DIR}/bin")
        core.info("build them once (30-60 min, installs cmake + ninja with brew):  tools/dev/build-dxc.sh")
        core.info("then run this command again")
        sys.exit(2)
    tool = sm2_shaderfix_binary()
    if not tool:
        core.die("the rewrite tool is unavailable (see above)")
    import tempfile
    work = tempfile.mkdtemp(prefix="sm2-shaders-")
    os.makedirs(core.SM2_SHADER_DIR, exist_ok=True)
    built = 0
    env = dict(os.environ, DYLD_LIBRARY_PATH=os.path.join(core.DXC_DIR, "lib"))
    for h, space, reg, uav, want, name in SM2_POOL_SHADERS:
        if os.path.isfile(sm2_shader_file(h)) and not args.force:
            built += 1
            continue
        tag = f"{h:016x}"
        orig = os.path.join(work, tag + ".dxil"); ll = os.path.join(work, tag + ".ll"); edited = os.path.join(work, tag + "-raw.ll")
        asm = os.path.join(work, tag + "-raw.dxil"); signed = os.path.join(work, tag + "-signed.dxil")
        steps = [([tool, "extract", exe, tag, orig], "extract from the exe"),
                 ([os.path.join(core.DXC_DIR, "bin", "dxc"), "-dumpbin", orig, "-Fc", ll], "dxc -dumpbin"),
                 ([tool, "rewrite", ll, edited, str(space), str(reg), "uav" if uav else "srv"], "typed -> raw rewrite"),
                 ([os.path.join(core.DXC_DIR, "bin", "dxa"), "-o", asm, edited], "dxa"),
                 ([os.path.join(core.DXC_DIR, "bin", "dxv"), asm, "-o", signed], "dxv")]
        failed = None
        for cmd, what in steps:
            r = core.run(cmd, env=env, timeout=300)
            if r.returncode != 0:
                failed = f"{what}: {(r.stderr or r.stdout).strip()[-500:]}"
                break
        if failed:
            core.bad(f"{name}: {failed}")
            continue
        with open(signed, "rb") as f:
            data = f.read()
        got = fnv1_64(data)
        if data[:4] != b"DXBC":
            core.bad(f"{name}: dxv did not produce a DXBC container")
            continue
        if got != want:
            core.warn(f"{name}: result hash {got:016x} differs from the verified {want:016x} (a different DXC build?); installing it anyway, dxv validated it")
        wineenv.replace_file(signed, sm2_shader_file(h))
        core.ok(f"{name}: built ({len(data)} bytes, hash {got:016x})")
        built += 1
    shutil.rmtree(work, ignore_errors=True)
    if built == len(SM2_POOL_SHADERS):
        core.ok(f"all {built} shaders in {core.SM2_SHADER_DIR}; the pool fix is on at the next launch (shim log: 'pool fix: ON')")
    else:
        core.bad(f"{built} of {len(SM2_POOL_SHADERS)} shaders built; the shim keeps the pool fix OFF until all are present")
        sys.exit(1)
