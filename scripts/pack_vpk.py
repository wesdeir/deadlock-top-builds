"""Packs a folder of compiled files into a single-file Source 2 VPK (version 2).

    python pack_vpk.py <folder> <out_dir.vpk>
    python pack_vpk.py --list <file.vpk>
"""
import hashlib
import struct
import sys
import zlib
from pathlib import Path

SIGNATURE = 0x55AA1234
IN_THIS_FILE = 0x7FFF
OURS = "panorama/scripts/topbuilds.vjs_c"


def pack(files: dict) -> bytes:
    """files: {"dir/name.ext": bytes} -> VPK bytes."""
    tree_by = {}
    for path, data in files.items():
        folder, _, filename = path.rpartition("/")
        name, _, ext = filename.rpartition(".")
        if not name or not ext:
            raise ValueError(f"file needs a name and an extension: {path}")
        tree_by.setdefault(ext, {}).setdefault(folder or " ", []).append((name, data))
    tree, body = bytearray(), bytearray()
    z = lambda s: s.encode("utf-8") + b"\0"
    for ext in sorted(tree_by):
        tree += z(ext)
        for folder in sorted(tree_by[ext]):
            tree += z(folder)
            for name, data in sorted(tree_by[ext][folder]):
                tree += z(name)
                tree += struct.pack("<IHHIIH", zlib.crc32(data), 0, IN_THIS_FILE, len(body), len(data), 0xFFFF)
                body += data
            tree += b"\0"
        tree += b"\0"
    tree += b"\0"
    head = struct.pack("<IIIIIII", SIGNATURE, 2, len(tree), len(body), 0, 48, 0)
    out = head + tree + body
    checks = hashlib.md5(tree).digest() + hashlib.md5(b"").digest()
    checks += hashlib.md5(out + checks).digest()
    return bytes(out + checks)


def unpack(blob: bytes) -> dict:
    """VPK bytes -> {path: bytes} for entries stored in this file."""
    sig, version, tree_size = struct.unpack_from("<III", blob, 0)
    if sig != SIGNATURE or version not in (1, 2):
        raise ValueError("not a VPK file")
    header = 28 if version == 2 else 12
    pos = header

    def text():
        nonlocal pos
        end = blob.index(b"\0", pos)
        s = blob[pos:end].decode("utf-8", "replace")
        pos = end + 1
        return s

    out = {}
    while ext := text():
        while folder := text():
            while name := text():
                _, preload, archive, offset, length, _ = struct.unpack_from("<IHHIIH", blob, pos)
                pos += 18
                data = blob[pos:pos + preload]
                pos += preload
                if archive == IN_THIS_FILE:
                    start = header + tree_size + offset
                    data += blob[start:start + length]
                out[("" if folder == " " else folder + "/") + f"{name}.{ext}"] = data
    return out


def main(argv):
    if len(argv) == 2 and argv[0] == "--list":
        for p, d in unpack(Path(argv[1]).read_bytes()).items():
            print(f"{len(d):>9}  {p}")
        return
    if len(argv) != 2:
        sys.exit(__doc__)
    folder, out = Path(argv[0]), Path(argv[1])
    files = {p.relative_to(folder).as_posix().lower(): p.read_bytes() for p in folder.rglob("*_c") if p.is_file()}
    if not files:
        sys.exit(f"no compiled files in {folder}")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(pack(files))
    print(f"packed {len(files)} files into {out}")


if __name__ == "__main__":
    main(sys.argv[1:])
