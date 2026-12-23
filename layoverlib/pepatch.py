"""Add missing function names to a Wine DLL: each new name becomes another export of a function the DLL already has."""

import os
import struct


def _layout(d):
    pe = struct.unpack_from("<I", d, 0x3C)[0]
    nsec = struct.unpack_from("<H", d, pe + 6)[0]
    opt = pe + 24
    if struct.unpack_from("<H", d, opt)[0] != 0x20B:
        raise ValueError("not a 64-bit PE file")
    secs_at = opt + struct.unpack_from("<H", d, pe + 20)[0]
    secs = []
    for i in range(nsec):
        o = secs_at + 40 * i
        vsize, rva, rsize, roff = struct.unpack_from("<IIII", d, o + 8)
        secs.append((rva, vsize, roff, rsize))
    return pe, opt, nsec, secs_at, secs


def _off(secs, rva):
    for va, vsize, roff, rsize in secs:
        if va <= rva < va + max(vsize, rsize):
            return roff + rva - va
    raise ValueError("address %#x is in no section" % rva)


def _cstr(d, secs, rva):
    o = _off(secs, rva)
    return bytes(d[o:d.index(b"\0", o)])


def export_names(path):
    """The names a DLL exports (a set of str)."""
    with open(path, "rb") as f:
        d = f.read()
    pe, opt, nsec, secs_at, secs = _layout(d)
    rva = struct.unpack_from("<I", d, opt + 112)[0]
    if not rva:
        return set()
    o = _off(secs, rva)
    nnames, names_rva = struct.unpack_from("<I", d, o + 24)[0], struct.unpack_from("<I", d, o + 32)[0]
    return {_cstr(d, secs, struct.unpack_from("<I", d, _off(secs, names_rva) + 4 * i)[0]).decode("latin1") for i in range(nnames)}


def add_export_aliases(path, aliases):
    """Give the 64-bit DLL at `path` the exports in `aliases` ({new name: existing export it should run}).
    The export table is rebuilt in a new section at the end of the file (the old one has no room to grow);
    code and data stay where they are. Names that exist already are left alone. Returns the names added.
    The first change keeps the untouched file next to it as <name>.orig."""
    with open(path, "rb") as f:
        d = bytearray(f.read())
    pe, opt, nsec, secs_at, secs = _layout(d)
    dir_rva, dir_size = struct.unpack_from("<II", d, opt + 112)
    o = _off(secs, dir_rva)
    (_, _, _, _, name_rva, base, nfuncs, nnames, funcs_rva, names_rva, ords_rva) = struct.unpack_from("<IIHHIIIIIII", d, o)
    funcs = list(struct.unpack_from("<%dI" % nfuncs, d, _off(secs, funcs_rva)))
    name_rvas = struct.unpack_from("<%dI" % nnames, d, _off(secs, names_rva))
    ords = struct.unpack_from("<%dH" % nnames, d, _off(secs, ords_rva))
    by_name = {_cstr(d, secs, r): (r, i) for r, i in zip(name_rvas, ords)}
    todo = {n.encode(): t.encode() for n, t in aliases.items() if n.encode() not in by_name}
    if not todo:
        return []
    for new, target in todo.items():
        if target not in by_name:
            raise ValueError("%s has no export %s to point %s at" % (os.path.basename(path), target.decode(), new.decode()))
    file_align, sect_align = struct.unpack_from("<I", d, opt + 36)[0], struct.unpack_from("<I", d, opt + 32)[0]
    if secs_at + 40 * (nsec + 1) > min(s[2] for s in secs if s[2]):
        raise ValueError("no room for another section header")
    up = lambda v, a: (v + a - 1) // a * a
    new_rva = up(max(va + max(vs, rs) for va, vs, _, rs in secs), sect_align)
    new_off = up(len(d), file_align)

    # layout of the new section: directory, function table, name pointers, ordinals, then strings
    n_f, n_n = nfuncs + len(todo), nnames + len(todo)
    funcs_at = 40
    names_at = funcs_at + 4 * n_f
    ords_at = names_at + 4 * n_n
    strings_at = ords_at + 2 * n_n
    strings = bytearray()

    def add_string(b):
        at = new_rva + strings_at + len(strings)
        strings.extend(b + b"\0")
        return at

    # a function entry that points into the old directory is a forwarder ("NTDLL.RtlAllocateHeap"): the loader
    # recognises one by its address lying inside the export directory, so those strings move along
    for i, f in enumerate(funcs):
        if dir_rva <= f < dir_rva + dir_size:
            funcs[i] = add_string(_cstr(d, secs, f))
    entries = [(n, r, i) for n, (r, i) in by_name.items()]
    for new, target in todo.items():
        funcs.append(funcs[by_name[target][1]])
        entries.append((new, add_string(new), len(funcs) - 1))
    entries.sort(key=lambda e: e[0])   # the loader does a binary search over the names
    blob = bytearray(struct.pack("<IIHHIIIIIII", 0, 0, 0, 0, name_rva, base, n_f, n_n,
                                 new_rva + funcs_at, new_rva + names_at, new_rva + ords_at))
    blob += struct.pack("<%dI" % n_f, *funcs)
    blob += struct.pack("<%dI" % n_n, *[e[1] for e in entries])
    blob += struct.pack("<%dH" % n_n, *[e[2] for e in entries])
    blob += strings
    vsize = len(blob)
    blob += bytes(up(vsize, file_align) - vsize)

    d += bytes(new_off - len(d)) + blob
    hdr = secs_at + 40 * nsec
    d[hdr:hdr + 40] = struct.pack("<8sIIIIIIHHI", b".lyexp", vsize, new_rva, len(blob), new_off, 0, 0, 0, 0, 0x40000040)
    struct.pack_into("<H", d, pe + 6, nsec + 1)
    struct.pack_into("<I", d, opt + 56, up(new_rva + vsize, sect_align))   # SizeOfImage
    struct.pack_into("<II", d, opt + 112, new_rva, vsize)                   # the export directory entry
    if not os.path.exists(path + ".orig"):
        with open(path + ".orig", "wb") as f, open(path, "rb") as src:
            f.write(src.read())
    with open(path + ".new", "wb") as f:
        f.write(d)
    os.replace(path + ".new", path)
    return [n.decode() for n in todo]
