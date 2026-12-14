# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Read the GameCube image embedded in a TGC file.'''

from typing import TYPE_CHECKING
lazy from struct import pack, pack_into, unpack, unpack_from

lazy from .gcwii import BlockStream, DiscImageError, _read_exact
lazy from ...util import file_size, stream_lock

if TYPE_CHECKING:
    from ...types.file import ROBinary


def open_tgc(file: ROBinary) -> BlockStream:
    '''Map the disc and relocate the boot and filesystem offsets as Dolphin does.'''
    with stream_lock(file):
        header = unpack('>14I', _read_exact(file, 0, 56, 'TGC header'))
    if header[0] != 0xae0f_38a2:
        raise DiscImageError('Invalid TGC signature')

    base = header[2]
    fst, fst_size, fst_max, dol, dol_size, physical_files = header[4:10]
    total_size = file_size(file)
    size = total_size - base
    if (
        base < 56 or not base + 0x440 <= fst <= total_size - fst_size
        or not base + 0x440 <= dol <= total_size - dol_size or not 12 <= fst_size <= fst_max
        or not base <= physical_files <= total_size
    ):
        raise DiscImageError('Invalid TGC disc extents')

    with stream_lock(file):
        filesystem = bytearray(_read_exact(file, fst, fst_size, 'TGC filesystem table'))
    entry_count = unpack_from('>I', filesystem, 8)[0]
    if filesystem[0] != 1 or not 1 <= entry_count <= fst_size // 12:
        raise DiscImageError('Invalid TGC filesystem table')

    shift = physical_files - header[13] - base
    for entry in range(12, entry_count * 12, 12):
        if filesystem[entry] == 0:
            virtual, length = unpack_from('>II', filesystem, entry + 4)
            offset = (virtual + shift) % (1 << 32)
            if offset > size - length:
                raise DiscImageError('TGC filesystem entry is outside the disc')
            pack_into('>I', filesystem, entry + 4, offset)

    patches = (
        (0x420, pack('>4I', dol - base, fst - base, fst_size, fst_max)),
        (fst - base, bytes(filesystem)),
    )
    block_size = 0x1_0000

    def read_block(index: int) -> bytes:
        start = index * block_size
        end = min(start + block_size, size)
        with stream_lock(file):
            data = bytearray(_read_exact(file, base + start, end - start, 'TGC disc data'))
        for offset, replacement in patches:
            first = max(start, offset)
            last = min(end, offset + len(replacement))
            if first < last:
                data[first - start:last - start] = replacement[first - offset:last - offset]
        return bytes(data)

    return BlockStream(size, block_size, read_block)
