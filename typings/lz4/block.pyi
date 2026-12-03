# SPDX-License-Identifier: GPL-3.0-or-later
class LZ4BlockError(Exception): ...

def compress(
    source: bytes,
    mode: str = ...,
    acceleration: int = ...,
    compression: int = ...,
    store_size: bool = ...,
) -> bytes: ...
def decompress(
    source: bytes,
    uncompressed_size: int = ...,
    return_bytearray: bool = ...,
) -> bytes: ...
