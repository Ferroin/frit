# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Master boot record and extended partition table parsing.'''

from typing import TYPE_CHECKING, Final

lazy from ....util import preserve_stream_position

if TYPE_CHECKING:
    from ....types.file import ROBinary

_SECTOR: Final = 512
_EXTENDED_TYPES: Final = frozenset({0x05, 0x0f})
_MAX_PARTITIONS: Final = 0x80


def partitions(source: ROBinary) -> tuple[tuple[int, int, int], ...] | None:
    '''Read the partitions of an MBR, as tuples of type, start offset, and size in bytes.

       Logical partitions in extended partitions are included, and extended partitions
       themselves are not. Returns None if the first sector holds no valid MBR.
       The source stream position is preserved.'''
    with preserve_stream_position(source):
        size = source.seek(0, 2)
        source.seek(0)
        mbr = source.read(_SECTOR)
        if len(mbr) < _SECTOR or mbr[0x1fe:] != b'\x55\xaa':
            return None
        found: list[tuple[int, int, int]] = []

        def entries(sector: bytes) -> list[tuple[int, int, int]]:
            table = []
            for offset in range(0x1be, 0x1fe, 0x10):
                entry = sector[offset:offset + 0x10]
                if entry[0] not in (0, 0x80):
                    raise ValueError('Invalid MBR partition status')
                if entry[4]:
                    table.append((entry[4], int.from_bytes(entry[8:0xc], 'little'), int.from_bytes(entry[0xc:0x10], 'little')))
            return table

        try:
            primary = entries(mbr)
        except ValueError:
            return None
        if not primary:
            return None
        for kind, start, count in primary:
            if kind not in _EXTENDED_TYPES:
                found.append((kind, start * _SECTOR, count * _SECTOR))
                continue
            ebr, seen = start, set()
            while ebr and ebr not in seen and len(found) < _MAX_PARTITIONS and (ebr + 1) * _SECTOR <= size:
                seen.add(ebr)
                source.seek(ebr * _SECTOR)
                sector = source.read(_SECTOR)
                if sector[0x1fe:] != b'\x55\xaa':
                    break
                try:
                    table = entries(sector)
                except ValueError:
                    break
                following = 0
                for entry_kind, entry_start, entry_count in table[:2]:
                    if entry_kind in _EXTENDED_TYPES:
                        following = start + entry_start
                    else:
                        found.append((entry_kind, (ebr + entry_start) * _SECTOR, entry_count * _SECTOR))
                ebr = following
        return tuple(found)
