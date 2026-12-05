"""Zero-dependency EMVCo / DuitNow QR payload builder and ISO/IEC 18004 PNG encoder.

Generates a real, scannable QR Code PNG (Byte mode, ECC Level L, Versions 1–10) with a
standards-shaped Malaysian DuitNow / EMVCo Merchant-Presented QR payload and CRC16-CCITT
checksum so outbound AR reminder emails include both an inline QR preview and a downloadable
``DuitNow-QR-<invoice_ref>.png`` attachment without requiring any extra native packages.
"""

from __future__ import annotations

import re
import struct
import zlib
from typing import Final

# (version, total_codewords, ec_cw_per_block, g1_blocks, g1_data_cw, g2_blocks, g2_data_cw) — ECC Level L
_VERSION_SPEC_L: Final[tuple[tuple[int, int, int, int, int, int, int], ...]] = (
    (1, 26, 7, 1, 19, 0, 0),
    (2, 44, 10, 1, 34, 0, 0),
    (3, 70, 15, 1, 55, 0, 0),
    (4, 100, 20, 1, 80, 0, 0),
    (5, 134, 26, 1, 108, 0, 0),
    (6, 172, 18, 2, 68, 0, 0),
    (7, 196, 20, 2, 78, 0, 0),
    (8, 242, 24, 2, 97, 0, 0),
    (9, 292, 30, 2, 116, 0, 0),
    (10, 346, 18, 2, 68, 2, 69),
)

_ALIGNMENT_CENTERS: Final[dict[int, tuple[int, ...]]] = {
    1: (),
    2: (6, 18),
    3: (6, 22),
    4: (6, 26),
    5: (6, 30),
    6: (6, 34),
    7: (6, 22, 38),
    8: (6, 24, 42),
    9: (6, 26, 46),
    10: (6, 28, 50),
}

_MASK_FNS = (
    lambda r, c: (r + c) % 2 == 0,
    lambda r, c: r % 2 == 0,
    lambda r, c: c % 3 == 0,
    lambda r, c: (r + c) % 3 == 0,
    lambda r, c: (r // 2 + c // 3) % 2 == 0,
    lambda r, c: ((r * c) % 2 + (r * c) % 3) == 0,
    lambda r, c: (((r * c) % 2) + ((r * c) % 3)) % 2 == 0,
    lambda r, c: (((r + c) % 2) + ((r * c) % 3)) % 2 == 0,
)


# --------------------------------------------------------------------------------------
# EMVCo / DuitNow payload builder
# --------------------------------------------------------------------------------------


def _tlv(tag: str, value: str) -> str:
    encoded_len = len(value.encode("ascii", errors="ignore"))
    clean = value.encode("ascii", errors="ignore").decode("ascii")
    return f"{tag}{encoded_len:02d}{clean}"


def _crc16_ccitt(data: bytes) -> str:
    crc = 0xFFFF
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if (crc & 0x8000) else (crc << 1) & 0xFFFF
    return f"{crc:04X}"


def _clean_ascii(text: str, max_len: int) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9 &.,/_-]+", " ", text or "").strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned[:max_len] or "MERCHANT"


def qr_filename(invoice_ref: str | None) -> str:
    """Return a safe PNG filename like ``DuitNow-QR-INV-1042.png``."""
    safe = re.sub(r"[^A-Za-z0-9._-]+", "-", (invoice_ref or "").strip()).strip("-")
    return f"DuitNow-QR-{safe or 'Invoice'}.png"


def build_duitnow_payload(
    *,
    merchant_name: str = "Kopi & Co Sdn Bhd",
    amount_sen: int = 0,
    invoice_ref: str | None = None,
    account_no: str = "512345678901",
    city: str = "Kuala Lumpur",
) -> str:
    """Construct a realistic EMVCo / DuitNow demo QR string with valid CRC16-CCITT."""
    merchant_info = _tlv("00", "A0000006150001") + _tlv("01", "MBBEMYKL") + _tlv("02", re.sub(r"\D+", "", account_no)[:20] or "512345678901")
    parts = [
        _tlv("00", "01"),  # Payload Format Indicator
        _tlv("01", "12" if amount_sen > 0 else "11"),  # Dynamic vs Static
        _tlv("26", merchant_info),  # DuitNow Merchant Account Info (demo)
        _tlv("52", "5812"),  # MCC: Eating Places / Cafe
        _tlv("53", "458"),  # Currency: MYR (ISO 4217)
    ]
    if amount_sen > 0:
        parts.append(_tlv("54", f"{amount_sen / 100:.2f}"))
    parts.extend(
        [
            _tlv("58", "MY"),
            _tlv("59", _clean_ascii(merchant_name, 25)),
            _tlv("60", _clean_ascii(city, 15)),
        ]
    )
    if invoice_ref:
        ref = _clean_ascii(invoice_ref, 25)
        if ref:
            parts.append(_tlv("62", _tlv("01", ref)))
    body = "".join(parts) + "6304"
    return body + _crc16_ccitt(body.encode("ascii"))


# --------------------------------------------------------------------------------------
# Reed-Solomon over GF(256) with primitive polynomial 0x11D
# --------------------------------------------------------------------------------------


def _gf_mul(a: int, b: int) -> int:
    res = 0
    for _ in range(8):
        if b & 1:
            res ^= a
        hi = a & 0x80
        a = (a << 1) & 0xFF
        if hi:
            a ^= 0x1D
        b >>= 1
    return res


def _rs_generator(degree: int) -> list[int]:
    poly = [1]
    root = 1
    for _ in range(degree):
        nxt = [0] * (len(poly) + 1)
        for i, coeff in enumerate(poly):
            nxt[i] ^= coeff
            nxt[i + 1] ^= _gf_mul(coeff, root)
        poly = nxt
        root = _gf_mul(root, 2)
    return poly


def _rs_remainder(data: list[int], ec_len: int) -> list[int]:
    gen = _rs_generator(ec_len)
    rem = [0] * ec_len
    for byte in data:
        factor = byte ^ rem[0]
        rem = rem[1:] + [0]
        if factor:
            for i in range(ec_len):
                rem[i] ^= _gf_mul(gen[i + 1], factor)
    return rem


# --------------------------------------------------------------------------------------
# QR Code matrix builder (Byte mode, ECC Level L, Versions 1..10)
# --------------------------------------------------------------------------------------


def _choose_version(data_len: int) -> tuple[int, int, int, int, int, int, int]:
    for spec in _VERSION_SPEC_L:
        ver, _total, _ec, g1_b, g1_d, g2_b, g2_d = spec
        data_cw = g1_b * g1_d + g2_b * g2_d
        count_bits = 8 if ver <= 9 else 16
        capacity_bytes = (data_cw * 8 - 4 - count_bits) // 8
        if data_len <= capacity_bytes:
            return spec
    raise ValueError(f"QR payload too long ({data_len} bytes; max 271 bytes).")


def _encode_codewords(payload: bytes) -> tuple[int, list[int]]:
    ver, _total, ec_per_block, g1_b, g1_d, g2_b, g2_d = _choose_version(len(payload))
    data_cw_total = g1_b * g1_d + g2_b * g2_d
    bits: list[int] = []

    def push(val: int, width: int) -> None:
        for shift in range(width - 1, -1, -1):
            bits.append((val >> shift) & 1)

    push(0b0100, 4)  # Byte mode indicator
    push(len(payload), 8 if ver <= 9 else 16)
    for b in payload:
        push(b, 8)
    # Terminator (up to 4 zero bits)
    max_bits = data_cw_total * 8
    push(0, min(4, max_bits - len(bits)))
    # Pad to byte boundary
    while len(bits) % 8 != 0:
        bits.append(0)
    data_bytes = [
        sum(bits[i + k] << (7 - k) for k in range(8))
        for i in range(0, len(bits), 8)
    ]
    # Pad bytes alternating 0xEC, 0x11
    pad_seq = (0xEC, 0x11)
    idx = 0
    while len(data_bytes) < data_cw_total:
        data_bytes.append(pad_seq[idx & 1])
        idx += 1

    # Split into RS blocks
    blocks: list[list[int]] = []
    ec_blocks: list[list[int]] = []
    pos = 0
    for count, length in ((g1_b, g1_d), (g2_b, g2_d)):
        for _ in range(count):
            blk = data_bytes[pos : pos + length]
            pos += length
            blocks.append(blk)
            ec_blocks.append(_rs_remainder(blk, ec_per_block))

    # Interleave data codewords, then EC codewords
    out: list[int] = []
    max_data_len = max(len(b) for b in blocks)
    for i in range(max_data_len):
        for blk in blocks:
            if i < len(blk):
                out.append(blk[i])
    for i in range(ec_per_block):
        for eblk in ec_blocks:
            out.append(eblk[i])
    return ver, out


def _format_bits(mask: int) -> int:
    data = (0b01 << 3) | mask  # ECC Level L = 01
    rem = data
    for _ in range(10):
        rem = (rem << 1) ^ ((rem >> 9) * 0x537)
    return ((data << 10) | rem) ^ 0x5412


def _version_bits(ver: int) -> int:
    rem = ver
    for _ in range(12):
        rem = (rem << 1) ^ ((rem >> 11) * 0x1F25)
    return (ver << 12) | rem


def _place_function_patterns(ver: int) -> tuple[list[list[bool]], list[list[bool]]]:
    size = ver * 4 + 17
    grid = [[False] * size for _ in range(size)]
    func = [[False] * size for _ in range(size)]

    def set_fn(r: int, c: int, dark: bool) -> None:
        if 0 <= r < size and 0 <= c < size:
            grid[r][c] = dark
            func[r][c] = True

    # Finder patterns + separators
    for fr, fc in ((0, 0), (0, size - 7), (size - 7, 0)):
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = fr + dr, fc + dc
                if 0 <= r < size and 0 <= c < size:
                    in_outer = 0 <= dr <= 6 and 0 <= dc <= 6
                    on_border = dr in (0, 6) or dc in (0, 6)
                    in_center = 2 <= dr <= 4 and 2 <= dc <= 4
                    set_fn(r, c, in_outer and (on_border or in_center))

    # Alignment patterns
    centers = _ALIGNMENT_CENTERS[ver]
    for ar in centers:
        for ac in centers:
            if func[ar][ac]:
                continue  # overlaps a finder pattern
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    set_fn(ar + dr, ac + dc, max(abs(dr), abs(dc)) != 1)

    # Timing patterns
    for i in range(8, size - 8):
        if not func[6][i]:
            set_fn(6, i, i % 2 == 0)
        if not func[i][6]:
            set_fn(i, 6, i % 2 == 0)

    # Dark module
    set_fn(size - 8, 8, True)

    # Reserve format info modules
    for i in range(9):
        if i != 6:
            func[8][i] = True
            func[i][8] = True
    for i in range(size - 8, size):
        func[8][i] = True
    for i in range(size - 7, size):
        func[i][8] = True

    # Version info (v7+)
    if ver >= 7:
        vbits = _version_bits(ver)
        for i in range(18):
            dark = bool((vbits >> i) & 1)
            a = size - 11 + (i % 3)
            b = i // 3
            set_fn(a, b, dark)
            set_fn(b, a, dark)

    return grid, func


def _apply_format_bits(grid: list[list[bool]], mask: int) -> None:
    size = len(grid)
    fbits = _format_bits(mask)
    # Copy 1 around top-left finder
    coords_1 = (
        [(8, c) for c in range(6)]
        + [(8, 7), (8, 8), (7, 8)]
        + [(r, 8) for r in range(5, -1, -1)]
    )
    for idx, (r, c) in enumerate(coords_1):
        grid[r][c] = bool((fbits >> (14 - idx)) & 1)
    # Copy 2 bottom-left + top-right
    for idx in range(7):
        grid[size - 1 - idx][8] = bool((fbits >> (14 - idx)) & 1)
    for idx in range(8):
        grid[8][size - 8 + idx] = bool((fbits >> (7 - idx)) & 1)


def _penalty(grid: list[list[bool]]) -> int:
    size = len(grid)
    score = 0
    # Rule 1: 5+ same-colored consecutive modules
    for row in grid:
        run = 1
        for c in range(1, size):
            if row[c] == row[c - 1]:
                run += 1
            else:
                if run >= 5:
                    score += 3 + (run - 5)
                run = 1
        if run >= 5:
            score += 3 + (run - 5)
    for c in range(size):
        run = 1
        for r in range(1, size):
            if grid[r][c] == grid[r - 1][c]:
                run += 1
            else:
                if run >= 5:
                    score += 3 + (run - 5)
                run = 1
        if run >= 5:
            score += 3 + (run - 5)
    # Rule 2: 2x2 blocks
    for r in range(size - 1):
        for c in range(size - 1):
            v = grid[r][c]
            if v == grid[r][c + 1] == grid[r + 1][c] == grid[r + 1][c + 1]:
                score += 3
    # Rule 4: dark/light balance
    dark = sum(cell for row in grid for cell in row)
    pct = dark * 100 / (size * size)
    score += int(abs(pct - 50) // 5) * 10
    return score


def encode_qr_matrix(text: str) -> list[list[bool]]:
    """Encode ``text`` as an ISO/IEC 18004 QR Code matrix (``True`` = dark module)."""
    payload = text.encode("utf-8")
    ver, codewords = _encode_codewords(payload)
    base_grid, func = _place_function_patterns(ver)
    size = len(base_grid)

    # Place data bits in upward/downward 2-column zigzag
    data_bits = [(cw >> shift) & 1 for cw in codewords for shift in range(7, -1, -1)]
    bit_i = 0
    upward = True
    col = size - 1
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if upward else range(size)
        for r in rows:
            for dc in (0, -1):
                c = col + dc
                if not func[r][c]:
                    if bit_i < len(data_bits):
                        base_grid[r][c] = bool(data_bits[bit_i])
                        bit_i += 1
                    else:
                        base_grid[r][c] = False
        upward = not upward
        col -= 2

    # Choose lowest-penalty mask
    best_grid: list[list[bool]] | None = None
    best_score = 10**9
    for mask_id, fn in enumerate(_MASK_FNS):
        cand = [
            [
                (not base_grid[r][c]) if (not func[r][c] and fn(r, c)) else base_grid[r][c]
                for c in range(size)
            ]
            for r in range(size)
        ]
        _apply_format_bits(cand, mask_id)
        sc = _penalty(cand)
        if sc < best_score:
            best_score = sc
            best_grid = cand
    assert best_grid is not None
    return best_grid


# --------------------------------------------------------------------------------------
# Pure-Python PNG writer (RGB 8-bit, let jer Ink on Paper)
# --------------------------------------------------------------------------------------


def _png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)


def render_qr_png(matrix: list[list[bool]], *, scale: int = 6, border: int = 4) -> bytes:
    """Render a boolean QR matrix to a valid, compact RGB PNG."""
    n = len(matrix)
    dim = (n + 2 * border) * scale
    dark_px = bytes((14, 16, 32))  # let jer Ink (#0E1020) — high contrast for every QR scanner
    light_px = bytes((255, 255, 255))

    white_row = b"\x00" + light_px * dim
    raw_rows: list[bytes] = []
    for _ in range(border * scale):
        raw_rows.append(white_row)
    pad_side = light_px * (border * scale)
    for row in matrix:
        line = bytearray(b"\x00")
        line.extend(pad_side)
        for cell in row:
            line.extend((dark_px if cell else light_px) * scale)
        line.extend(pad_side)
        row_bytes = bytes(line)
        for _ in range(scale):
            raw_rows.append(row_bytes)
    for _ in range(border * scale):
        raw_rows.append(white_row)

    ihdr = struct.pack(">IIBBBBB", dim, dim, 8, 2, 0, 0, 0)  # 8-bit RGB
    idat = zlib.compress(b"".join(raw_rows), level=9)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", idat)
        + _png_chunk(b"IEND", b"")
    )


def generate_duitnow_qr_png(
    *,
    merchant_name: str = "Kopi & Co Sdn Bhd",
    amount_sen: int = 0,
    invoice_ref: str | None = None,
    scale: int = 6,
    border: int = 4,
) -> bytes:
    """Generate a deterministic, scannable DuitNow demo QR PNG for an AR reminder email."""
    payload = build_duitnow_payload(
        merchant_name=merchant_name,
        amount_sen=amount_sen,
        invoice_ref=invoice_ref,
    )
    return render_qr_png(encode_qr_matrix(payload), scale=scale, border=border)
