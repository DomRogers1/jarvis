"""Tiny self-contained QR Code generator (byte mode) -> SVG. No dependencies.

Used to show a scannable link in Settings > Remote so a phone can open the remote
page without typing a long tokened URL. Supports versions 1-10, EC levels L and M,
which comfortably covers a http://100.x.x.x:8765/?k=<token> URL. Everything runs
offline; the SVG is rendered inline by the desktop UI.

Implementation follows the QR Code spec: byte-mode data encoding, Reed-Solomon ECC
over GF(256) (primitive 0x11D), block interleaving, the eight data masks with the
standard penalty scoring, and BCH format/version information.
"""
from itertools import product

# --- GF(256), primitive polynomial 0x11D ---------------------------------
_EXP = [0] * 512
_LOG = [0] * 256
_x = 1
for _i in range(255):
    _EXP[_i] = _x
    _LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _EXP[_i] = _EXP[_i - 255]


def _gmul(a, b):
    if a == 0 or b == 0:
        return 0
    return _EXP[_LOG[a] + _LOG[b]]


def _poly_mul(a, b):
    r = [0] * (len(a) + len(b) - 1)
    for i, av in enumerate(a):
        for j, bv in enumerate(b):
            r[i + j] ^= _gmul(av, bv)
    return r


def _rs_generator(nsym):
    g = [1]
    for i in range(nsym):
        g = _poly_mul(g, [1, _EXP[i]])
    return g


def _rs_ecc(data, nsym):
    gen = _rs_generator(nsym)
    msg = list(data) + [0] * nsym
    for i in range(len(data)):
        coef = msg[i]
        if coef:
            for j in range(1, len(gen)):
                msg[i + j] ^= _gmul(gen[j], coef)
    return msg[len(data):]


# --- EC characteristics: (version, level) -> (ec_per_block, [(blocks, data), ...])
# Standard QR table, versions 1-10, levels L and M.
_ECC = {
    ("L", 1): (7, [(1, 19)]),   ("M", 1): (10, [(1, 16)]),
    ("L", 2): (10, [(1, 34)]),  ("M", 2): (16, [(1, 28)]),
    ("L", 3): (15, [(1, 55)]),  ("M", 3): (26, [(1, 44)]),
    ("L", 4): (20, [(1, 80)]),  ("M", 4): (18, [(2, 32)]),
    ("L", 5): (26, [(1, 108)]), ("M", 5): (24, [(2, 43)]),
    ("L", 6): (18, [(2, 68)]),  ("M", 6): (16, [(4, 27)]),
    ("L", 7): (20, [(2, 78)]),  ("M", 7): (18, [(4, 31)]),
    ("L", 8): (24, [(2, 97)]),  ("M", 8): (22, [(2, 38), (2, 39)]),
    ("L", 9): (30, [(2, 116)]), ("M", 9): (22, [(3, 36), (2, 37)]),
    ("L", 10): (18, [(2, 68), (2, 69)]), ("M", 10): (26, [(4, 43), (1, 44)]),
}

# Alignment-pattern centre coordinates per version (1-10).
_ALIGN = {
    1: [], 2: [6, 18], 3: [6, 22], 4: [6, 26], 5: [6, 30], 6: [6, 34],
    7: [6, 22, 38], 8: [6, 24, 42], 9: [6, 26, 46], 10: [6, 28, 50],
}

_EC_BITS = {"L": 1, "M": 0, "Q": 3, "H": 2}   # level indicator for format info


def _data_codewords(version, level):
    return sum(b * d for b, d in _ECC[(level, version)][1])


def _count_bits(version):
    return 8 if version <= 9 else 16          # byte-mode char-count indicator


def _encode_data(data: bytes, level: str):
    """Pick the smallest version that fits, return (version, codewords[])."""
    version = None
    for v in range(1, 11):
        cap = _data_codewords(v, level) * 8
        need = 4 + _count_bits(v) + 8 * len(data)
        if need <= cap:
            version = v
            break
    if version is None:
        raise ValueError("data too long for a version-1..10 QR")

    total = _data_codewords(version, level)
    bits = []

    def put(val, n):
        for i in range(n - 1, -1, -1):
            bits.append((val >> i) & 1)

    put(0b0100, 4)                         # byte mode
    put(len(data), _count_bits(version))
    for byte in data:
        put(byte, 8)
    # terminator
    for _ in range(min(4, total * 8 - len(bits))):
        bits.append(0)
    while len(bits) % 8:                    # pad to byte boundary
        bits.append(0)
    codewords = [int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8)]
    pad = [0xEC, 0x11]
    i = 0
    while len(codewords) < total:
        codewords.append(pad[i % 2])
        i += 1

    # split into blocks, compute ECC, interleave
    ec_per, groups = _ECC[(level, version)]
    blocks = []
    pos = 0
    for count, dcount in groups:
        for _ in range(count):
            d = codewords[pos:pos + dcount]
            pos += dcount
            blocks.append((d, _rs_ecc(d, ec_per)))
    out = []
    maxd = max(len(d) for d, _ in blocks)
    for i in range(maxd):
        for d, _ in blocks:
            if i < len(d):
                out.append(d[i])
    for i in range(ec_per):
        for _, e in blocks:
            out.append(e[i])
    return version, out


# --- matrix construction -------------------------------------------------
def _new_matrix(version):
    size = version * 4 + 17
    mod = [[0] * size for _ in range(size)]          # 0/1 colour
    res = [[False] * size for _ in range(size)]      # True = function module
    return mod, res, size


def _place_finder(mod, res, size, r, c):
    for dr in range(-1, 8):
        for dc in range(-1, 8):
            rr, cc = r + dr, c + dc
            if 0 <= rr < size and 0 <= cc < size:
                res[rr][cc] = True
                inner = (0 <= dr <= 6 and 0 <= dc <= 6)
                ring = dr in (0, 6) or dc in (0, 6)
                core = (2 <= dr <= 4 and 2 <= dc <= 4)
                mod[rr][cc] = 1 if (inner and (ring or core)) else 0


def _place_alignment(mod, res, size, r, c):
    for dr in range(-2, 3):
        for dc in range(-2, 3):
            rr, cc = r + dr, c + dc
            res[rr][cc] = True
            edge = max(abs(dr), abs(dc))
            mod[rr][cc] = 1 if edge != 1 else 0


def _reserve_format(res, size):
    for i in range(9):
        if i != 6:
            res[8][i] = True
            res[i][8] = True
    for i in range(8):
        res[8][size - 1 - i] = True
        res[size - 1 - i][8] = True
    res[size - 8][8] = True   # dark module location is reserved too


def _build_patterns(mod, res, size, version):
    _place_finder(mod, res, size, 0, 0)
    _place_finder(mod, res, size, 0, size - 7)
    _place_finder(mod, res, size, size - 7, 0)
    # timing patterns
    for i in range(size):
        if not res[6][i]:
            res[6][i] = True
            mod[6][i] = 1 if i % 2 == 0 else 0
        if not res[i][6]:
            res[i][6] = True
            mod[i][6] = 1 if i % 2 == 0 else 0
    # alignment patterns (skip those overlapping finders)
    coords = _ALIGN[version]
    for r, c in product(coords, coords):
        if res[r][c]:          # centre already a function module -> overlaps finder
            continue
        _place_alignment(mod, res, size, r, c)
    # dark module
    mod[size - 8][8] = 1
    res[size - 8][8] = True
    _reserve_format(res, size)
    if version >= 7:
        for i in range(18):
            res[i // 3][size - 11 + i % 3] = True
            res[size - 11 + i % 3][i // 3] = True


def _data_positions(size):
    """Zigzag order of non-reserved module coordinates (filled during placement)."""
    order = []
    col = size - 1
    upward = True
    while col > 0:
        if col == 6:        # skip the vertical timing column
            col -= 1
        rows = range(size - 1, -1, -1) if upward else range(size)
        for r in rows:
            for c in (col, col - 1):
                order.append((r, c))
        upward = not upward
        col -= 2
    return order


_MASKS = [
    lambda r, c: (r + c) % 2 == 0,
    lambda r, c: r % 2 == 0,
    lambda r, c: c % 3 == 0,
    lambda r, c: (r + c) % 3 == 0,
    lambda r, c: (r // 2 + c // 3) % 2 == 0,
    lambda r, c: (r * c) % 2 + (r * c) % 3 == 0,
    lambda r, c: ((r * c) % 2 + (r * c) % 3) % 2 == 0,
    lambda r, c: ((r + c) % 2 + (r * c) % 3) % 2 == 0,
]


def _bch(data, poly, deg):
    v = data << deg
    for i in range(len(bin(v)) - 2 - 1, deg - 1, -1):
        if (v >> i) & 1:
            v ^= poly << (i - deg)
    return v


def _format_bits(level, mask):
    data = (_EC_BITS[level] << 3) | mask
    rem = _bch(data, 0x537, 10)
    return ((data << 10) | rem) ^ 0x5412


def _version_bits(version):
    rem = _bch(version, 0x1F25, 12)
    return (version << 12) | rem


def _apply_format(mod, size, level, mask):
    bits = _format_bits(level, mask)
    # 15 bits, LSB first placement per spec
    seq = [(bits >> i) & 1 for i in range(15)]
    # copy 1 (around top-left finder)
    coords1 = [(8, 0), (8, 1), (8, 2), (8, 3), (8, 4), (8, 5), (8, 7), (8, 8),
               (7, 8), (5, 8), (4, 8), (3, 8), (2, 8), (1, 8), (0, 8)]
    for bit, (r, c) in zip(seq, coords1):
        mod[r][c] = bit
    # copy 2 (split along the other two finders)
    coords2 = [(size - 1, 8), (size - 2, 8), (size - 3, 8), (size - 4, 8),
               (size - 5, 8), (size - 6, 8), (size - 7, 8),
               (8, size - 8), (8, size - 7), (8, size - 6), (8, size - 5),
               (8, size - 4), (8, size - 3), (8, size - 2), (8, size - 1)]
    for bit, (r, c) in zip(seq, coords2):
        mod[r][c] = bit


def _apply_version(mod, size, version):
    if version < 7:
        return
    bits = _version_bits(version)
    for i in range(18):
        b = (bits >> i) & 1
        mod[i // 3][size - 11 + i % 3] = b
        mod[size - 11 + i % 3][i // 3] = b


def _penalty(mod, size):
    score = 0
    # rule 1: runs of 5+ same colour in rows and columns
    for line in list(mod) + [list(col) for col in zip(*mod)]:
        run = 1
        for i in range(1, size):
            if line[i] == line[i - 1]:
                run += 1
            else:
                if run >= 5:
                    score += 3 + (run - 5)
                run = 1
        if run >= 5:
            score += 3 + (run - 5)
    # rule 2: 2x2 blocks of same colour
    for r in range(size - 1):
        for c in range(size - 1):
            v = mod[r][c]
            if v == mod[r][c + 1] == mod[r + 1][c] == mod[r + 1][c + 1]:
                score += 3
    # rule 3: finder-like 1:1:3:1:1 patterns in rows and columns
    pat1 = [1, 0, 1, 1, 1, 0, 1, 0, 0, 0, 0]
    pat2 = [0, 0, 0, 0, 1, 0, 1, 1, 1, 0, 1]
    for line in list(mod) + [list(col) for col in zip(*mod)]:
        for i in range(size - 11 + 1):
            seg = line[i:i + 11]
            if seg == pat1 or seg == pat2:
                score += 40
    # rule 4: proportion of dark modules away from 50%
    dark = sum(sum(row) for row in mod)
    pct = dark * 100 / (size * size)
    score += int(abs(pct - 50) // 5) * 10
    return score


def generate(text, level="M"):
    """Return (matrix, size, version). matrix[r][c] is 0/1."""
    data = text.encode("utf-8")
    version, codewords = _encode_data(data, level)
    mod, res, size = _new_matrix(version)
    _build_patterns(mod, res, size, version)

    order = [(r, c) for (r, c) in _data_positions(size) if not res[r][c]]
    bits = []
    for cw in codewords:
        for i in range(7, -1, -1):
            bits.append((cw >> i) & 1)

    base_mod = [row[:] for row in mod]
    for idx, (r, c) in enumerate(order):
        base_mod[r][c] = bits[idx] if idx < len(bits) else 0

    best = None
    for mask in range(8):
        cand = [row[:] for row in base_mod]
        fn = _MASKS[mask]
        for (r, c) in order:
            if fn(r, c):
                cand[r][c] ^= 1
        _apply_format(cand, size, level, mask)
        _apply_version(cand, size, version)
        p = _penalty(cand, size)
        if best is None or p < best[0]:
            best = (p, cand, mask)
    return best[1], size, version


def make_svg(text, level="M", border=4, module=10):
    """Return an SVG string (string length scales with the module count)."""
    mod, size, _ = generate(text, level)
    dim = size + border * 2
    rects = []
    for r in range(size):
        for c in range(size):
            if mod[r][c]:
                rects.append(f"M{c + border} {r + border}h1v1h-1z")
    path = "".join(rects)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {dim} {dim}" '
        f'width="{dim * module}" height="{dim * module}" shape-rendering="crispEdges">'
        f'<rect width="{dim}" height="{dim}" fill="#ffffff"/>'
        f'<path d="{path}" fill="#000000"/></svg>'
    )
