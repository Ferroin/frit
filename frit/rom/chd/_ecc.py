# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''CD-ROM sector sync and P/Q parity regeneration (ECMA-130 Annex A).

   The CHD CD codecs strip the sync pattern and P/Q parity from sectors whose
   parity verified when compressed. Mode 1 parity covers the sector header, but
   Mode 2 Form 1 parity is computed as though the 4-byte header were zero, so
   that it remains valid when the header is rewritten (System Description CD-ROM
   XA). The header of a Mode 2 sector is therefore zeroed while its parity is
   regenerated, and then restored, as MAME does.
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'typing',
)

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from typing import Final

SYNC: Final = b'\x00' + b'\xff' * 10 + b'\x00'


_FORWARD: Final = bytes(((i << 1) ^ (0x11d if i & 0x80 else 0)) & 0xff for i in range(0x100))


def _backward() -> bytes:
    table = bytearray(0x100)
    for i in range(0x100):
        table[i ^ _FORWARD[i]] = i
    return bytes(table)


_BACKWARD: Final = _backward()


def _block(data: memoryview, major_count: int, minor_count: int, major_mult: int, minor_inc: int) -> bytes:
    size = major_count * minor_count
    result = bytearray(major_count * 2)
    for major in range(major_count):
        index = (major >> 1) * major_mult + (major & 1)
        a = b = 0
        for _ in range(minor_count):
            value = data[index]
            index += minor_inc
            if index >= size:
                index -= size
            a ^= value
            b ^= value
            a = _FORWARD[a]
        a = _BACKWARD[_FORWARD[a] ^ b]
        result[major] = a
        result[major + major_count] = a ^ b
    return bytes(result)


def regenerate(sector: bytearray) -> None:
    '''Restore the sync pattern and P/Q parity of a 2352-byte sector in place.

       The sector mode is read from the header byte at offset 0xf.'''
    sector[0:0xc] = SYNC
    header = bytes(sector[0xc:0x10])

    if header[3] == 2:
        sector[0xc:0x10] = bytes(4)

    sector[0x81c:0x8c8] = _block(memoryview(sector)[0xc:0x81c], 86, 24, 2, 86)
    sector[0x8c8:0x930] = _block(memoryview(sector)[0xc:0x8c8], 52, 43, 86, 88)
    sector[0xc:0x10] = header
