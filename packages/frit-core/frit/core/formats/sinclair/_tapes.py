# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Structure and metadata of Sinclair ZX Spectrum tape images.'''

from functools import reduce
from operator import xor
from typing import TYPE_CHECKING

from ...rom.magnetic.tape.tzx import _title
from ...util import iter_chunks, le_int, read_bounded, skip_bounded

if TYPE_CHECKING:
    from collections.abc import Iterator
    from typing import Final

    from ...types.file import ROBinary
    from ...types.info import InfoDict

Z80EM_MAGIC: Final = b'\0' * 48 + b'Raw tape sample\0'


def tap_blocks(source: ROBinary, size: int, variant: str) -> Iterator[bytes]:
    '''Yield standard TAP blocks, restoring the flag to derived parity where needed.'''
    while source.tell() < size:
        length = le_int(read_bounded(source, 2), 0)
        if variant != 'tap':
            length += 1 if variant == 'sta' else 2
        if length < (1 if variant == 'sta' else 2):
            raise ValueError('Invalid Spectrum tape block length')
        block = read_bounded(source, length)
        if variant == 'sta':
            block += bytes((reduce(xor, block, 0),))
        elif variant == 'spc':
            block = block[:-1] + bytes((block[-1] ^ block[0],))
        yield block


def tap(source: ROBinary, size: int, *, variant: str = 'tap') -> InfoDict:
    '''Inspect ROM-loader block boundaries, parity, and program names.'''
    blocks = 0
    bad_parity = 0
    titles = []
    for block in tap_blocks(source, size, variant):
        blocks += 1
        bad_parity += bool(reduce(xor, block, 0))
        if title := _title(block):
            titles.append(title)
    if not blocks:
        raise ValueError('Empty Spectrum tape image')
    return {'blocks': blocks, 'bad_parity_blocks': bad_parity, 'program_names': tuple(titles)}


def spc(source: ROBinary, size: int) -> InfoDict:
    '''Inspect SPC tape blocks with payload-only parity.'''
    return tap(source, size, variant='spc')


def sta(source: ROBinary, size: int) -> InfoDict:
    '''Inspect STA tape blocks with omitted parity.'''
    return tap(source, size, variant='sta')


def ltp(source: ROBinary, size: int) -> InfoDict:
    '''Inspect LTP tape blocks with ordinary Spectrum parity.'''
    return tap(source, size, variant='ltp')


def warajevo(source: ROBinary, size: int) -> InfoDict:
    '''Follow the Warajevo record chain, including its terminal link record.'''
    end = 0xffffffff
    header = read_bounded(source, 12)
    if le_int(header, 8, 4) != end:
        raise ValueError('Invalid Warajevo signature')
    offset = le_int(header, 0, 4)
    if offset == end and size != 12:
        raise ValueError('Unexpected data after empty Warajevo header')
    visited: set[int] = set()
    blocks = 0
    while offset != end:
        if offset in visited or not 12 <= offset <= size - 8:
            raise ValueError('Invalid Warajevo block pointer')
        visited.add(offset)
        source.seek(offset + 4)
        following = le_int(read_bounded(source, 4), 0, 4)
        if following != end:
            length = le_int(read_bounded(source, 2), 0)
            if length < 0xfffe:
                skip_bounded(source, length + 1, size)
            else:
                read_bounded(source, 1)
            blocks += 1
        offset = following
    return {'blocks': blocks}


def pzx(source: ROBinary, size: int) -> InfoDict:
    '''Read the PZX version and title and check declared chunk boundaries.'''
    records = iter_chunks(source, size)
    first = next(records, None)
    if first is None or first[0] != b'PZXT' or first[1] < 2:
        raise ValueError('Missing PZX header chunk')
    version = read_bounded(source, 2)
    if version[0] != 1:
        raise ValueError('Unsupported PZX major version')
    title = ''
    if first[1] > 2:
        title = read_bounded(source, min(first[1] - 2, 4096)).split(b'\0', 1)[0].decode('latin-1')
    blocks = 0
    for tag, length in records:
        blocks += 1
        if tag == b'DATA':
            if length < 8:
                raise ValueError('Truncated PZX data block')
            header = read_bounded(source, 8)
            bits = le_int(header, 0, 4) & 0x7fffffff
            if 8 + 2 * (header[6] + header[7]) + (bits + 7) // 8 > length:
                raise ValueError('Invalid PZX data block length')
        elif (tag == b'PULS' and length % 2) or (tag == b'PAUS' and length < 4) or (tag == b'STOP' and length < 2):
            raise ValueError('Invalid PZX block length')
    return {'version': f'{version[0]}.{version[1]}', 'title': title, 'blocks': blocks}


def z80em(source: ROBinary, size: int) -> InfoDict:
    '''Read the Z80Em raw pulse recording header.'''
    if read_bounded(source, 64) != Z80EM_MAGIC:
        raise ValueError('Missing Z80Em raw tape signature')
    return {'pulse_bytes': size - 64}
