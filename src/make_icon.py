"""Writes a simple purple chat-bubble .ico (no external libraries)."""
import struct
import sys
import zlib


def png(size):
    acc = (139, 92, 246)
    rows = []
    r = size * 0.42
    cx = cy = size / 2
    for y in range(size):
        row = bytearray([0])
        for x in range(size):
            dx, dy = x + 0.5 - cx, y + 0.5 - cy * 0.92
            inside = dx * dx + dy * dy <= r * r
            # little tail at bottom-left
            tx, ty = x + 0.5 - size * 0.28, y + 0.5 - size * 0.84
            tail = (0 <= -tx <= size * 0.12 - ty * 0.0) and 0 <= ty <= size * 0.12 and -tx <= (size * 0.12 - ty)
            dots = any(((x + 0.5 - (cx + k * size * 0.17)) ** 2 + (y + 0.5 - cy * 0.92) ** 2) <= (size * 0.055) ** 2
                       for k in (-1, 0, 1))
            if (inside or tail) and not dots:
                row += bytes(acc) + b"\xff"
            elif inside and dots:
                row += b"\xff\xff\xff\xff"
            else:
                row += b"\x00\x00\x00\x00"
        rows.append(bytes(row))
    raw = b"".join(rows)

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


sizes = [16, 32, 48, 256]
imgs = [png(s) for s in sizes]
out = struct.pack("<HHH", 0, 1, len(sizes))
off = 6 + 16 * len(sizes)
for s, d in zip(sizes, imgs):
    out += struct.pack("<BBBBHHII", s % 256, s % 256, 0, 0, 1, 32, len(d), off)
    off += len(d)
open(sys.argv[1], "wb").write(out + b"".join(imgs))
