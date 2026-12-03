"""Aurora's .asset files (game art: cover, background, icon, banner, screenshots), written like Aurora Asset Editor.

Format, from the editor's source (github.com/XboxUnity/AuroraAssetEditor, crates/aurora-asset, Unlicense), all
big-endian: magic "RXEA", version 1, total data size, flags (bit n = entry n has a picture), screenshot count; then
25 entries of offset, size, 0 and a 52-byte Xbox 360 texture header; data starts at byte 2048, entries back to back.
Entries: 0 icon (64x64), 1 banner (420x95), 2 cover (900x600, the whole box: back, spine, front on the right),
3 unused, 4 background (1280x720), 5-24 screenshots. Aurora wants exactly these sizes for cover, icon and banner.

One file per kind on the console: /Game/Data/GameData/<TitleId>_<DatabaseId>/<prefix><TitleId>.asset, prefix GC
(cover), BK (background), GL (icon + banner), SS (screenshots); the ids come from Aurora's content.db (ContentItems
Id, TitleId), as 8 upper-case hex digits. A file of 2048 bytes is an empty one (no art).

Pictures are written uncompressed (linear A8R8G8B8, the editor's "Use Compression" off), so no DXT encoder is
needed: bigger files (a cover is 2.3 MB), same picture. Python 3 standard library only.
"""
import struct

MAGIC = 0x52584541
VERSION = 1
ENTRIES = 25
ENTRY_TABLE = 20
ENTRY_LEN = 12 + 52
DATA_START = 2048
HEADER_LEN = 52

ICON, BANNER, COVER, BACKGROUND = 0, 1, 2, 4
# kind -> (entry, file prefix, (width, height))
KINDS = {
    "cover": (COVER, "GC", (900, 600)),
    "background": (BACKGROUND, "BK", (1280, 720)),
    "icon": (ICON, "GL", (64, 64)),
    "banner": (BANNER, "GL", (420, 95)),
}
PREFIX_ENTRIES = {"GC": (COVER,), "BK": (BACKGROUND,), "GL": (ICON, BANNER), "SS": tuple(range(5, ENTRIES))}


def _align(n, a):
    return -(-n // a) * a


def _row_pitch(width):
    """Bytes per row of a linear ARGB surface: 32-texel and 256-byte aligned (SurfaceLayout::new)."""
    return _align(_align(width, 32) * 4, 256)


def texture_header(width, height):
    """The 52-byte header AuroraAsset.dll writes for an uncompressed (A8R8G8B8, linear) texture."""
    if not (1 <= width <= 8192 and 1 <= height <= 8192):
        raise ValueError("picture size out of range")
    w = [0] * 13
    w[0] = 3                                  # common: texture
    w[1] = 1                                  # reference count
    w[5] = w[6] = 0xFFFF0000                  # base / mip flush
    w[7] = ((_row_pitch(width) // 128) << 22) | 2   # not tiled, pitch in 128-byte units, constant type texture
    w[8] = (2 << 6) | 0x06                    # endian 8in32, format 8_8_8_8
    w[9] = ((height - 1) << 13) | (width - 1)
    w[10] = (2 << 1) | (1 << 4) | (0 << 7) | (3 << 10)  # swizzle B, G, R, A
    w[12] = (1 << 11) | (1 << 9)              # packed mips, 2D
    return struct.pack(">13I", *w)


def encode(width, height, rgba):
    """(header, data) for straight RGBA bytes (row by row, as canvas getImageData gives them)."""
    if len(rgba) != width * height * 4:
        raise ValueError("expected %d bytes of RGBA, got %d" % (width * height * 4, len(rgba)))
    pitch = _row_pitch(width)
    rows = _align(height, 32)
    out = bytearray(pitch * rows)
    src = memoryview(rgba)
    for y in range(height):
        row = bytearray(src[y * width * 4:(y + 1) * width * 4])
        argb = bytearray(len(row))
        argb[0::4] = row[3::4]
        argb[1::4] = row[0::4]
        argb[2::4] = row[1::4]
        argb[3::4] = row[2::4]
        out[y * pitch:y * pitch + len(argb)] = argb
    return texture_header(width, height), bytes(out)


def parse(data):
    """[(header, picture bytes or None)] * 25 from an .asset file; raises ValueError if it isn't one."""
    if len(data) < DATA_START:
        raise ValueError("too short for an asset file")
    magic, version = struct.unpack(">II", data[:8])
    if magic != MAGIC or version != VERSION:
        raise ValueError("not an Aurora asset file")
    out, cursor = [], DATA_START
    for i in range(ENTRIES):
        e = ENTRY_TABLE + i * ENTRY_LEN
        size = struct.unpack(">I", data[e + 4:e + 8])[0]
        header = bytes(data[e + 12:e + 12 + HEADER_LEN])
        if not size:
            out.append((header, None))
            continue
        if cursor + size > len(data):
            raise ValueError("entry %d runs past the end of the file" % i)
        out.append((header, bytes(data[cursor:cursor + size])))
        cursor += size
    return out


def build(entries):
    """An .asset file from [(header, picture bytes or None)] * 25 (pictures packed in entry order)."""
    table, blobs, offset, flags = bytearray(), [], 0, 0
    for i, (header, blob) in enumerate(entries):
        if blob:
            table += struct.pack(">III", offset, len(blob), 0) + header
            blobs.append(blob)
            offset += len(blob)
            flags |= 1 << i
        else:
            table += struct.pack(">III", 0, 0, 0) + bytes(HEADER_LEN)
    shots = sum(1 for _, b in entries[5:] if b)
    head = struct.pack(">IIIII", MAGIC, VERSION, offset, flags, shots) + table
    return head + bytes(DATA_START - len(head)) + b"".join(blobs)


def empty():
    return build([(bytes(HEADER_LEN), None)] * ENTRIES)


def with_picture(existing, kind, width, height, rgba):
    """The asset file for `kind` with this picture, keeping the file's other pictures (GL holds icon + banner).
    `existing` is the current file's bytes or None; an unreadable one is replaced."""
    entry, _, size = KINDS[kind]
    if (width, height) != size:
        raise ValueError("a %s must be %dx%d" % (kind, size[0], size[1]))
    try:
        entries = parse(existing) if existing else None
    except ValueError:
        entries = None
    entries = entries or [(bytes(HEADER_LEN), None)] * ENTRIES
    entries = list(entries)
    entries[entry] = encode(width, height, rgba)
    return build(entries)


def present(data):
    """Entry numbers that hold a picture (from the flags word), or () for an unreadable file."""
    if len(data) < 16 or struct.unpack(">I", data[:4])[0] != MAGIC:
        return ()
    flags = struct.unpack(">I", data[12:16])[0]
    return tuple(i for i in range(ENTRIES) if flags >> i & 1)
