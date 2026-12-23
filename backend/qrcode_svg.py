"""Pure-Python ISO/IEC 18004 QR Code encoder (Byte mode, EC Level M, Versions 1..10)."""
from __future__ import annotations

import base64
import html

# GF(256) with primitive polynomial x^8 + x^4 + x^3 + x^2 + 1 (0x11d)
_EXP = [0] * 512
_LOG = [0] * 256
_v = 1
for _i in range(255):
    _EXP[_i] = _v
    _LOG[_v] = _i
    _v <<= 1
    if _v & 0x100:
        _v ^= 0x11D
for _i in range(255, 512):
    _EXP[_i] = _EXP[_i - 255]

# ISO/IEC 18004 Table 9 for Error Correction Level M, Versions 1..10:
# version: (total_data_cw, ec_per_block, g1_blocks, g1_data_cw, g2_blocks, g2_data_cw)
_VERSION_M: dict[int, tuple[int, int, int, int, int, int]] = {
    1: (16, 10, 1, 16, 0, 0),
    2: (28, 16, 1, 28, 0, 0),
    3: (44, 26, 1, 44, 0, 0),
    4: (64, 18, 2, 32, 0, 0),
    5: (86, 24, 2, 43, 0, 0),
    6: (108, 16, 4, 27, 0, 0),
    7: (124, 18, 4, 31, 0, 0),
    8: (154, 22, 2, 38, 2, 39),
    9: (182, 22, 3, 36, 2, 37),
    10: (216, 26, 4, 43, 1, 44),
}

# ISO/IEC 18004 Annex E alignment pattern center coordinates for Versions 1..10
_ALIGNMENT_CENTERS: dict[int, tuple[int, ...]] = {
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

# EC Level M format indicator bits (ISO/IEC 18004 Table 12: L=01, M=00, Q=11, H=10)
_EC_M_FORMAT_BITS = 0b00

_MASK_FUNCS = (
    lambda r, c: (r + c) % 2 == 0,
    lambda r, c: r % 2 == 0,
    lambda r, c: c % 3 == 0,
    lambda r, c: (r + c) % 3 == 0,
    lambda r, c: ((r // 2) + (c // 3)) % 2 == 0,
    lambda r, c: ((r * c) % 2) + ((r * c) % 3) == 0,
    lambda r, c: (((r * c) % 2) + ((r * c) % 3)) % 2 == 0,
    lambda r, c: (((r + c) % 2) + ((r * c) % 3)) % 2 == 0,
)

_FINDER_PATTERN_A = (True, False, True, True, True, False, True, False, False, False, False)
_FINDER_PATTERN_B = (False, False, False, False, True, False, True, True, True, False, True)


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _EXP[_LOG[a] + _LOG[b]]


def _rs_generator(degree: int) -> list[int]:
    poly = [1]
    for i in range(degree):
        root = _EXP[i]
        nxt = [0] * (len(poly) + 1)
        for j, coeff in enumerate(poly):
            nxt[j] ^= coeff
            nxt[j + 1] ^= _gf_mul(coeff, root)
        poly = nxt
    return poly[1:]  # leading x^degree coefficient is 1


def _rs_remainder(data: list[int], ec_count: int) -> list[int]:
    gen = _rs_generator(ec_count)
    rem = [0] * ec_count
    for byte in data:
        factor = byte ^ rem[0]
        rem = rem[1:] + [0]
        if factor:
            for i in range(ec_count):
                rem[i] ^= _gf_mul(gen[i], factor)
    return rem


def _bch_format_bits(mask: int) -> int:
    data = (_EC_M_FORMAT_BITS << 3) | mask
    rem = data << 10
    for shift in range(4, -1, -1):
        if rem & (1 << (shift + 10)):
            rem ^= 0x537 << shift
    return ((data << 10) | rem) ^ 0x5412


def _golay_version_bits(version: int) -> int:
    rem = version << 12
    for shift in range(5, -1, -1):
        if rem & (1 << (shift + 12)):
            rem ^= 0x1F25 << shift
    return (version << 12) | rem


def _choose_version(byte_len: int) -> int:
    for version in range(1, 11):
        total_data_cw = _VERSION_M[version][0]
        cc_bits = 8 if version <= 9 else 16
        capacity_bytes = (total_data_cw * 8 - 4 - cc_bits) // 8
        if byte_len <= capacity_bytes:
            return version
    raise ValueError(f"Payload length {byte_len} exceeds QR Version 10-M capacity (213 bytes).")


def _build_codewords(payload: bytes, version: int) -> list[int]:
    total_data_cw, ec_per_block, g1_blocks, g1_cw, g2_blocks, g2_cw = _VERSION_M[version]
    cc_bits = 8 if version <= 9 else 16

    bits: list[int] = []

    def append_bits(value: int, width: int) -> None:
        for shift in range(width - 1, -1, -1):
            bits.append((value >> shift) & 1)

    append_bits(0b0100, 4)  # Byte mode
    append_bits(len(payload), cc_bits)
    for byte in payload:
        append_bits(byte, 8)

    capacity_bits = total_data_cw * 8
    terminator = min(4, capacity_bits - len(bits))
    append_bits(0, terminator)
    while len(bits) % 8 != 0:
        bits.append(0)

    data_cw: list[int] = []
    for i in range(0, len(bits), 8):
        byte = 0
        for b in bits[i:i + 8]:
            byte = (byte << 1) | b
        data_cw.append(byte)

    pad_cycle = (0xEC, 0x11)
    pad_idx = 0
    while len(data_cw) < total_data_cw:
        data_cw.append(pad_cycle[pad_idx])
        pad_idx ^= 1

    blocks: list[list[int]] = []
    ec_blocks: list[list[int]] = []
    offset = 0
    for _ in range(g1_blocks):
        block = data_cw[offset:offset + g1_cw]
        offset += g1_cw
        blocks.append(block)
        ec_blocks.append(_rs_remainder(block, ec_per_block))
    for _ in range(g2_blocks):
        block = data_cw[offset:offset + g2_cw]
        offset += g2_cw
        blocks.append(block)
        ec_blocks.append(_rs_remainder(block, ec_per_block))

    interleaved: list[int] = []
    max_data_len = max(len(b) for b in blocks)
    for col in range(max_data_len):
        for block in blocks:
            if col < len(block):
                interleaved.append(block[col])
    for col in range(ec_per_block):
        for ec in ec_blocks:
            interleaved.append(ec[col])
    return interleaved


def _place_function_patterns(version: int) -> tuple[list[list[bool]], list[list[bool]]]:
    size = 17 + 4 * version
    matrix = [[False] * size for _ in range(size)]
    func = [[False] * size for _ in range(size)]

    def set_func(r: int, c: int, dark: bool) -> None:
        if 0 <= r < size and 0 <= c < size:
            matrix[r][c] = dark
            func[r][c] = True

    # Finder patterns + 1-module white separators
    for top, left in ((0, 0), (0, size - 7), (size - 7, 0)):
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = top + dr, left + dc
                if 0 <= r < size and 0 <= c < size:
                    if 0 <= dr <= 6 and 0 <= dc <= 6:
                        dist = max(abs(dr - 3), abs(dc - 3))
                        dark = dist != 2
                    else:
                        dark = False
                    set_func(r, c, dark)

    # Timing patterns (row 6 and col 6 between separators)
    for i in range(8, size - 8):
        dark = (i % 2 == 0)
        set_func(6, i, dark)
        set_func(i, 6, dark)

    # Alignment patterns for version >= 2
    centers = _ALIGNMENT_CENTERS[version]
    for cr in centers:
        for cc in centers:
            if (cr <= 8 and cc <= 8) or (cr <= 8 and cc >= size - 9) or (cr >= size - 9 and cc <= 8):
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    dist = max(abs(dr), abs(dc))
                    set_func(cr + dr, cc + dc, dist != 1)

    # Reserve format info areas (filled after mask selection)
    for i in range(9):
        if i != 6:
            func[8][i] = True
            func[i][8] = True
    for i in range(8):
        func[8][size - 1 - i] = True
    for i in range(7):
        func[size - 1 - i][8] = True

    # Fixed dark module
    set_func(size - 8, 8, True)

    # Version information for versions 7..10
    if version >= 7:
        vbits = _golay_version_bits(version)
        for i in range(18):
            bit = bool((vbits >> i) & 1)
            a = i // 3
            b = size - 11 + (i % 3)
            set_func(b, a, bit)
            set_func(a, b, bit)

    return matrix, func


def _place_data_bits(matrix: list[list[bool]], func: list[list[bool]], codewords: list[int]) -> None:
    size = len(matrix)
    bit_stream = [(cw >> shift) & 1 for cw in codewords for shift in range(7, -1, -1)]
    bit_idx = 0
    bit_total = len(bit_stream)

    upward = True
    col = size - 1
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if upward else range(size)
        for row in rows:
            for dc in (0, -1):
                c = col + dc
                if not func[row][c]:
                    if bit_idx < bit_total:
                        matrix[row][c] = bool(bit_stream[bit_idx])
                        bit_idx += 1
                    else:
                        matrix[row][c] = False
        upward = not upward
        col -= 2


def _write_format_info(matrix: list[list[bool]], mask: int) -> None:
    size = len(matrix)
    fmt = _bch_format_bits(mask)

    # Bit 14 (MSB) -> bit 0 (LSB)
    tl_row_cols = (0, 1, 2, 3, 4, 5, 7, 8)
    for idx, c in enumerate(tl_row_cols):
        matrix[8][c] = bool((fmt >> (14 - idx)) & 1)

    tl_col_rows = (7, 5, 4, 3, 2, 1, 0)
    for idx, r in enumerate(tl_col_rows):
        matrix[r][8] = bool((fmt >> (6 - idx)) & 1)

    # Bottom-left vertical (bits 14..8 bottom to top)
    for idx in range(7):
        matrix[size - 1 - idx][8] = bool((fmt >> (14 - idx)) & 1)

    # Top-right horizontal (bits 7..0 left to right)
    for idx in range(8):
        matrix[8][size - 8 + idx] = bool((fmt >> (7 - idx)) & 1)


def _penalty_score(matrix: list[list[bool]]) -> int:
    size = len(matrix)
    score = 0

    # Rule 1 & Rule 3 across rows
    for r in range(size):
        row = matrix[r]
        run_color = row[0]
        run_len = 1
        for c in range(1, size):
            if row[c] == run_color:
                run_len += 1
            else:
                if run_len >= 5:
                    score += 3 + (run_len - 5)
                run_color = row[c]
                run_len = 1
        if run_len >= 5:
            score += 3 + (run_len - 5)

        for c in range(size - 10):
            window = tuple(row[c:c + 11])
            if window == _FINDER_PATTERN_A or window == _FINDER_PATTERN_B:
                score += 40

    # Rule 1 & Rule 3 across columns
    for c in range(size):
        col = [matrix[r][c] for r in range(size)]
        run_color = col[0]
        run_len = 1
        for r in range(1, size):
            if col[r] == run_color:
                run_len += 1
            else:
                if run_len >= 5:
                    score += 3 + (run_len - 5)
                run_color = col[r]
                run_len = 1
        if run_len >= 5:
            score += 3 + (run_len - 5)

        for r in range(size - 10):
            window = tuple(col[r:r + 11])
            if window == _FINDER_PATTERN_A or window == _FINDER_PATTERN_B:
                score += 40

    # Rule 2: 2x2 blocks of identical modules
    for r in range(size - 1):
        row0 = matrix[r]
        row1 = matrix[r + 1]
        for c in range(size - 1):
            v = row0[c]
            if row0[c + 1] == v and row1[c] == v and row1[c + 1] == v:
                score += 3

    # Rule 4: dark module balance
    total = size * size
    dark = sum(1 for row in matrix for cell in row if cell)
    k = abs(dark * 20 - total * 10) // total
    score += k * 10
    return score


def encode_qr_matrix(data: str) -> list[list[bool]]:
    """Encode a UTF-8 string into an ISO/IEC 18004 QR Code matrix (EC Level M, v1..v10)."""
    if not isinstance(data, str):
        raise TypeError("QR data must be a string.")
    payload = data.encode("utf-8")
    version = _choose_version(len(payload))
    codewords = _build_codewords(payload, version)
    base, func = _place_function_patterns(version)
    _place_data_bits(base, func, codewords)

    size = len(base)
    best_matrix: list[list[bool]] | None = None
    best_penalty = 1 << 30

    for mask_id, mask_fn in enumerate(_MASK_FUNCS):
        candidate = [
            [
                (not base[r][c]) if (not func[r][c] and mask_fn(r, c)) else base[r][c]
                for c in range(size)
            ]
            for r in range(size)
        ]
        _write_format_info(candidate, mask_id)
        penalty = _penalty_score(candidate)
        if penalty < best_penalty:
            best_penalty = penalty
            best_matrix = candidate

    assert best_matrix is not None
    return best_matrix


def qr_svg(data: str, quiet_zone: int = 4, module_size: int = 6) -> str:
    """Render a crisp, CSP-safe SVG QR code with white background and single dark <path>."""
    if quiet_zone < 0 or module_size <= 0:
        raise ValueError("quiet_zone must be >= 0 and module_size must be > 0.")
    matrix = encode_qr_matrix(data)
    size = len(matrix)
    dim = size + 2 * quiet_zone
    px = dim * module_size

    segments: list[str] = []
    for r, row in enumerate(matrix):
        c = 0
        while c < size:
            if row[c]:
                start = c
                while c < size and row[c]:
                    c += 1
                run = c - start
                segments.append(f"M{start + quiet_zone} {r + quiet_zone}h{run}v1h-{run}z")
            else:
                c += 1

    path_d = "".join(segments)
    label = html.escape(f"QR code for {data[:80]}", quote=True)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {dim} {dim}" '
        f'width="{px}" height="{px}" role="img" aria-label="{label}" '
        f'shape-rendering="crispEdges">'
        f'<rect width="100%" height="100%" fill="#ffffff"/>'
        f'<path fill="#000000" d="{path_d}"/>'
        f"</svg>"
    )


def qr_data_uri(data: str, quiet_zone: int = 4, module_size: int = 6) -> str:
    """Return a base64 data URI (data:image/svg+xml;base64,...) for the QR code."""
    svg = qr_svg(data, quiet_zone=quiet_zone, module_size=module_size)
    encoded = base64.b64encode(svg.encode("utf-8")).decode("ascii")
    return f"data:image/svg+xml;base64,{encoded}"
