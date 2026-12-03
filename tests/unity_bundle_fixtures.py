# SPDX-License-Identifier: GPL-3.0-or-later
"""Small synthetic Unity files for the decensor pre-scan tests."""

from __future__ import annotations

import lzma
import struct

import lz4.block

NONE, LZMA, LZ4, LZ4HC = 0, 1, 2, 3


def unity_string(text: str) -> bytes:
    """A Unity serialized string: 4-byte little-endian length, text, padding."""
    raw = text.encode("utf-8")
    pad = (4 - len(raw) % 4) % 4
    return struct.pack("<I", len(raw)) + raw + b"\x00" * pad


def serialized_file(payload: bytes, version: int = 22) -> bytes:
    """A minimal SerializedFile with a header whose file size matches."""
    if version >= 22:
        header_size = 48
        size = header_size + len(payload)
        header = struct.pack(">IIII", 0, 0, version, 0) + b"\x00" * 4
        header += struct.pack(">IqqQ", 0, size, header_size, 0)
    else:
        header_size = 48
        size = header_size + len(payload)
        header = struct.pack(">IIII", 0, size, version, header_size) + b"\x00" * 4
        header += b"\x00" * (header_size - len(header))
    return header + payload


def _lzma_raw(data: bytes) -> bytes:
    lc, lp, pb, dict_size = 3, 0, 2, 1 << 16
    encoder = lzma.LZMACompressor(
        lzma.FORMAT_RAW,
        filters=[
            {
                "id": lzma.FILTER_LZMA1,
                "dict_size": dict_size,
                "lc": lc,
                "lp": lp,
                "pb": pb,
            }
        ],
    )
    props = (pb * 5 + lp) * 9 + lc
    return (
        bytes([props])
        + struct.pack("<I", dict_size)
        + encoder.compress(data)
        + encoder.flush()
    )


def compress(kind: int, data: bytes) -> bytes:
    if kind == NONE:
        return data
    if kind == LZMA:
        return _lzma_raw(data)
    if kind == LZ4:
        return lz4.block.compress(data, store_size=False)
    if kind == LZ4HC:
        return lz4.block.compress(data, mode="high_compression", store_size=False)
    raise ValueError(kind)


def unityfs_bundle(
    nodes: list[tuple[str, bytes]],
    kind: int = LZ4,
    info_kind: int = LZ4,
    version: int = 7,
    info_at_end: bool = False,
    block_size: int = 0,
) -> bytes:
    """A UnityFS bundle; each node gets its own blocks (split at block_size)."""
    stream = b""
    node_table = b""
    blocks: list[tuple[int, bytes]] = []
    for path, data in nodes:
        node_table += struct.pack(">qqI", len(stream), len(data), 4)
        node_table += path.encode("utf-8") + b"\x00"
        step = block_size or max(1, len(data))
        for at in range(0, len(data), step):
            piece = data[at : at + step]
            blocks.append((len(piece), compress(kind, piece)))
        stream += data
    info = b"\x00" * 16 + struct.pack(">i", len(blocks))
    for usize, packed in blocks:
        info += struct.pack(">IIH", usize, len(packed), kind)
    info += struct.pack(">i", len(nodes)) + node_table
    packed_info = compress(info_kind, info)
    data = b"".join(packed for _, packed in blocks)
    flags = info_kind | 0x40 | (0x80 if info_at_end else 0)
    head = (
        b"UnityFS\x00" + struct.pack(">I", version) + b"5.x.x\x00" + b"2021.3.5f1\x00"
    )
    fixed = len(head) + 20

    def build(total: int) -> bytes:
        out = head + struct.pack(">qIII", total, len(packed_info), len(info), flags)
        if version >= 7:
            out += b"\x00" * (((fixed + 15) & ~15) - fixed)
        if info_at_end:
            return out + data + packed_info
        return out + packed_info + data

    first = build(0)
    return build(len(first))
