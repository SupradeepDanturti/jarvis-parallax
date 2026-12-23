import base64
import xml.etree.ElementTree as ET

import pytest

from backend.qrcode_svg import (
    _ALIGNMENT_CENTERS,
    _EXP,
    _LOG,
    _MASK_FUNCS,
    _VERSION_M,
    _gf_mul,
    _place_function_patterns,
    encode_qr_matrix,
    qr_data_uri,
    qr_svg,
)


def _read_format_copies(matrix):
    size = len(matrix)
    fmt1 = 0
    for c in (0, 1, 2, 3, 4, 5, 7, 8):
        fmt1 = (fmt1 << 1) | int(matrix[8][c])
    for r in (7, 5, 4, 3, 2, 1, 0):
        fmt1 = (fmt1 << 1) | int(matrix[r][8])

    fmt2 = 0
    for idx in range(7):
        fmt2 = (fmt2 << 1) | int(matrix[size - 1 - idx][8])
    for idx in range(8):
        fmt2 = (fmt2 << 1) | int(matrix[8][size - 8 + idx])
    return fmt1, fmt2


def _bch_syndrome(bits: int) -> int:
    rem = bits
    for shift in range(4, -1, -1):
        if rem & (1 << (shift + 10)):
            rem ^= 0x537 << shift
    return rem


def _golay_syndrome(bits: int) -> int:
    rem = bits
    for shift in range(5, -1, -1):
        if rem & (1 << (shift + 12)):
            rem ^= 0x1F25 << shift
    return rem


def _decode_byte_payload_and_check_rs(matrix):
    """Independent decoder to prove ISO/IEC 18004 compliance (mask, interleaving, RS syndromes, payload)."""
    size = len(matrix)
    version = (size - 17) // 4
    fmt1, fmt2 = _read_format_copies(matrix)
    assert fmt1 == fmt2
    unmasked_fmt = fmt1 ^ 0x5412
    assert _bch_syndrome(unmasked_fmt) == 0
    ec_bits = (unmasked_fmt >> 13) & 0b11
    mask_id = (unmasked_fmt >> 10) & 0b111
    assert ec_bits == 0b00  # EC Level M

    _, func = _place_function_patterns(version)
    mask_fn = _MASK_FUNCS[mask_id]

    bits = []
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
                    val = matrix[row][c]
                    if mask_fn(row, c):
                        val = not val
                    bits.append(int(val))
        upward = not upward
        col -= 2

    total_data_cw, ec_per_block, g1_blocks, g1_cw, g2_blocks, g2_cw = _VERSION_M[version]
    total_blocks = g1_blocks + g2_blocks
    total_cw = total_data_cw + total_blocks * ec_per_block

    codewords = []
    for i in range(total_cw):
        byte = 0
        for b in bits[i * 8:(i + 1) * 8]:
            byte = (byte << 1) | b
        codewords.append(byte)

    block_lens = [g1_cw] * g1_blocks + [g2_cw] * g2_blocks
    blocks = [[] for _ in range(total_blocks)]
    idx = 0
    for col_i in range(max(block_lens)):
        for b_i, blen in enumerate(block_lens):
            if col_i < blen:
                blocks[b_i].append(codewords[idx])
                idx += 1

    ec_blocks = [[] for _ in range(total_blocks)]
    for _ in range(ec_per_block):
        for b_i in range(total_blocks):
            ec_blocks[b_i].append(codewords[idx])
            idx += 1

    # Verify RS syndromes at roots alpha^0 .. alpha^(ec_per_block - 1)
    for data_b, ec_b in zip(blocks, ec_blocks):
        full = data_b + ec_b
        for root_pow in range(ec_per_block):
            root = _EXP[root_pow]
            acc = 0
            for coeff in full:
                acc = _gf_mul(acc, root) ^ coeff
            assert acc == 0, f"Non-zero RS syndrome for version {version}, root {root_pow}"

    data_stream = []
    for b in blocks:
        for cw in b:
            for shift in range(7, -1, -1):
                data_stream.append((cw >> shift) & 1)

    def read_int(pos, width):
        val = 0
        for bit in data_stream[pos:pos + width]:
            val = (val << 1) | bit
        return val

    mode = read_int(0, 4)
    assert mode == 0b0100
    cc_bits = 8 if version <= 9 else 16
    length = read_int(4, cc_bits)
    pos = 4 + cc_bits
    out = bytes(read_int(pos + i * 8, 8) for i in range(length))
    return out.decode("utf-8")


@pytest.mark.parametrize(
    "payload,expected_version",
    [
        ("hello", 1),
        ("http://192.168.1.42:18760", 2),
        ("https://192.168.1.42:18761", 2),
        ("A" * 42, 3),
        ("B" * 62, 4),
        ("C" * 84, 5),
        ("D" * 106, 6),
        ("E" * 122, 7),
        ("F" * 152, 8),
        ("G" * 180, 9),
        ("H" * 213, 10),
    ],
)
def test_encode_and_independently_decode_versions_1_to_10(payload, expected_version):
    matrix = encode_qr_matrix(payload)
    expected_size = 17 + 4 * expected_version
    assert len(matrix) == expected_size
    assert all(len(row) == expected_size for row in matrix)
    assert matrix[expected_size - 8][8] is True  # Dark module
    assert _decode_byte_payload_and_check_rs(matrix) == payload


def test_finder_timing_alignment_and_version_info():
    # Version 7 has alignment patterns and Golay(18,6) version info
    matrix = encode_qr_matrix("X" * 120)
    size = len(matrix)
    assert size == 45

    # Finder centers dark (3,3), (3, size-4), (size-4, 3)
    for r, c in ((3, 3), (3, size - 4), (size - 4, 3)):
        assert matrix[r][c] is True
        for dr in (-3, 3):
            for dc in range(-3, 4):
                assert matrix[r + dr][c + dc] is True
        for dc in (-3, 3):
            for dr in range(-3, 4):
                assert matrix[r + dr][c + dc] is True

    # White separators around top-left finder
    for i in range(8):
        assert matrix[7][i] is False
        assert matrix[i][7] is False

    # Timing patterns
    for i in range(8, size - 8):
        assert matrix[6][i] is (i % 2 == 0)
        assert matrix[i][6] is (i % 2 == 0)

    # Alignment pattern center at (22, 22) and (38, 38)
    for cr, cc in ((22, 22), (38, 38)):
        assert matrix[cr][cc] is True
        for dr in (-2, 2):
            for dc in range(-2, 3):
                assert matrix[cr + dr][cc + dc] is True

    # Golay(18,6) version info in bottom-left and top-right blocks
    v_bl = 0
    v_tr = 0
    for i in range(18):
        a = i // 3
        b = size - 11 + (i % 3)
        if matrix[b][a]:
            v_bl |= 1 << i
        if matrix[a][b]:
            v_tr |= 1 << i
    assert v_bl == v_tr
    assert (v_bl >> 12) == 7
    assert _golay_syndrome(v_bl) == 0


def test_payload_too_large_raises():
    with pytest.raises(ValueError):
        encode_qr_matrix("Z" * 214)


def test_qr_svg_and_data_uri_are_csp_safe():
    url = "https://192.168.1.42:18761"
    svg = qr_svg(url, quiet_zone=4, module_size=6)
    assert "<style" not in svg.lower()
    assert "<script" not in svg.lower()
    assert "onclick" not in svg.lower()

    root = ET.fromstring(svg)
    assert root.tag == "{http://www.w3.org/2000/svg}svg"
    assert root.attrib["role"] == "img"
    assert url in root.attrib["aria-label"]
    assert root.attrib["viewBox"] == "0 0 33 33"  # v2 (25) + 2*4 quiet zone
    children = list(root)
    assert len(children) == 2
    assert children[0].tag.endswith("rect")
    assert children[1].tag.endswith("path")
    assert children[1].attrib["d"].startswith("M")

    uri = qr_data_uri(url, quiet_zone=4, module_size=6)
    assert uri.startswith("data:image/svg+xml;base64,")
    decoded = base64.b64decode(uri.split(",", 1)[1]).decode("utf-8")
    assert decoded == svg
