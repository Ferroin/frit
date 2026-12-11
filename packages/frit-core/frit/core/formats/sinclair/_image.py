# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Bounded reads for Sinclair ZX Spectrum media.'''

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator

    from ...types.file import ROBinary


def read(source: ROBinary, count: int) -> bytes:
    '''Read precisely count bytes or reject a truncated record.'''
    data = source.read(count)
    if len(data) != count:
        raise ValueError('Truncated ZX Spectrum image')
    return data


def skip(source: ROBinary, count: int, end: int) -> None:
    '''Skip a payload after checking that its entire extent is present.'''
    if source.tell() + count > end:
        raise ValueError('ZX Spectrum record extends past the end of its image')
    source.seek(count, 1)


def le(data: bytes, offset: int, width: int = 2) -> int:
    '''Read a little-endian integer from an already validated record.'''
    return int.from_bytes(data[offset:offset + width], 'little')


def chunks(source: ROBinary, end: int, *, aligned: bool = False) -> Iterator[tuple[bytes, int]]:
    '''Yield tagged, 32-bit-length chunks and seek to the next record after each yield.'''
    while source.tell() < end:
        header = read(source, 8)
        size = le(header, 4, 4)
        following = source.tell() + size + (size % 2 if aligned else 0)
        if following > end:
            raise ValueError('ZX Spectrum chunk extends past the end of its image')
        yield header[:4], size
        source.seek(following)
