# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Builder for synthetic D88 disk images shared between test modules.

   The layout follows the D88 format description in the M88 and Quasi88 emulator
   documentation, as summarized in wii88 document/FORMAT.TXT
   (https://github.com/jpzm/wii88/blob/master/document/FORMAT.TXT): a 0x2B0-byte header
   with the disk name, write protection flag at 0x1A, media type at 0x1B, disk size at
   0x1C, and 164 track offsets from 0x20, followed by tracks of sectors with 16-byte
   headers.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'typing',
)

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from typing import Final

HEADER: Final = 0x2b0


def sector(cylinder: int, head: int, record: int, data: bytes, *, count: int, size_code: int = 1, deleted: bool = False) -> bytes:
    '''Build a sector header followed by its data.'''
    header = bytes((cylinder, head, record, size_code)) + count.to_bytes(2, 'little') + bytes((0, 0x10 if deleted else 0, 0)) \
        + bytes(5) + len(data).to_bytes(2, 'little')
    return header + data


def d88(tracks: Sequence[bytes | None], *, name: bytes = b'TESTDISK', media: int = 0, protect: int = 0, table: int = 164) -> bytes:
    '''Build a D88 disk image from the encoded sectors of each track (None for missing tracks).'''
    header_size = 0x20 + table * 4
    body = bytearray()
    offsets = []
    for track in tracks:
        if track is None:
            offsets.append(0)
            continue
        offsets.append(header_size + len(body))
        body += track
    size = header_size + len(body)
    header = bytearray(header_size)
    header[:len(name)] = name
    header[0x1a] = protect
    header[0x1b] = media
    header[0x1c:0x20] = size.to_bytes(4, 'little')
    for index, offset in enumerate(offsets):
        header[0x20 + index * 4:0x24 + index * 4] = offset.to_bytes(4, 'little')
    return bytes(header) + bytes(body)


def regular(image: bytes, *, sides: int, cylinders: int, sectors: int, size: int,
            record: Callable[[int, int, int], int] | None = None) -> list[bytes | None]:
    '''Split a logical image into D88 tracks of sectors numbered from 1 (or by `record`).'''
    size_code = {0x80: 0, 0x100: 1, 0x200: 2, 0x400: 3}[size]
    tracks: list[bytes | None] = []
    for cylinder in range(cylinders):
        for head in range(sides):
            track = (cylinder * sides + head) * sectors * size
            tracks.append(b''.join(
                sector(cylinder, head, record(cylinder, head, r) if record else r + 1, image[track + r * size:track + (r + 1) * size],
                       count=sectors, size_code=size_code)
                for r in range(sectors)
            ))
    return tracks
