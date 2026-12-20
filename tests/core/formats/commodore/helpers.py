# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Synthetic Commodore 8-bit media shared between test modules.

   CRT images follow the CRT chapter of the VICE file formats specification: a
   64-byte header (16-byte signature, big-endian header length, version, and
   hardware type, the EXROM and GAME lines, a subtype, 5 reserved bytes, and a
   32-byte name), followed by CHIP packets with 16-byte big-endian headers.

   Disk images follow the D64, D71, D81, D80, and D82 chapters of the same
   specification: 256-byte sectors in track order, a header sector holding
   the disk name, ID, and DOS type, a directory chain of 32-byte entries, and
   files stored as sector chains. CMD FD images follow the D1M, D2M, and D4M
   handling of VICE, and G64 images the G64 chapter of the specification.'''

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from frit.core.formats.commodore._cbmdos import Geometry


@dataclass(frozen=True, slots=True)
class DiskFile:
    '''A file to store on a synthetic Commodore DOS disk.'''
    name: bytes
    data: bytes
    kind: int = 0x82


def _pad(text: bytes, size: int) -> bytes:
    return text + bytes((0xa0,)) * (size - len(text))


def cbm_disk(
    geometry: Geometry,
    files: Sequence[DiskFile] = (),
    *,
    disk_name: bytes = b'TEST DISK',
    disk_id: bytes = b'01',
    dos_type: bytes | None = None,
    reserved: Sequence[int] = (),
) -> bytearray:
    '''Build the sector data of a Commodore DOS disk holding `files`.

       File data is allocated sector by sector in track order, skipping the
       header and directory tracks and any `reserved` tracks.'''
    image = bytearray(geometry.size)
    header_track, header_sector = geometry.header
    dir_track, dir_sector = geometry.directory
    header = geometry.offset(header_track, header_sector)
    image[header:header + 2] = bytes((dir_track, dir_sector))
    image[header + geometry.name_offset:header + geometry.name_offset + 16] = _pad(disk_name, 16)
    image[header + geometry.id_offset:header + geometry.id_offset + 2] = disk_id
    if dos_type is None:
        dos_type = {'1541': b'2A', '1571': b'2A', '1581': b'3D'}.get(geometry.drive, b'2C')
    image[header + geometry.dos_type_offset:header + geometry.dos_type_offset + 2] = dos_type

    skip = {header_track, dir_track, *reserved}
    free = (
        (track, sector)
        for track, count in enumerate(geometry.tracks, 1)
        if track not in skip
        for sector in range(count)
    )
    entries = []
    for file in files:
        chunks = [file.data[i:i + 254] for i in range(0, len(file.data), 254)] or [b'']
        chain = [next(free) for _ in chunks]
        for index, (chunk, (track, sector)) in enumerate(zip(chunks, chain, strict=True)):
            offset = geometry.offset(track, sector)
            link = chain[index + 1] if index + 1 < len(chain) else (0, len(chunk) + 1)
            image[offset:offset + 2] = bytes(link)
            image[offset + 2:offset + 2 + len(chunk)] = chunk
        entry = bytearray(32)
        entry[2] = file.kind
        entry[3:5] = bytes(chain[0])
        entry[5:21] = _pad(file.name, 16)
        entry[0x1e:0x20] = len(chunks).to_bytes(2, 'little')
        entries.append(bytes(entry))

    sectors = max(1, (len(entries) + 7) // 8)
    for index in range(sectors):
        offset = geometry.offset(dir_track, dir_sector + index)
        for slot, record in enumerate(entries[index * 8:(index + 1) * 8]):
            image[offset + slot * 32:offset + (slot + 1) * 32] = record
        image[offset:offset + 2] = bytes((dir_track, dir_sector + index + 1)) if index + 1 < sectors else b'\x00\xff'
    return image


def chip(data: bytes, *, address: int = 0x8000, bank: int = 0, chip_type: int = 0, length: int | None = None) -> bytes:
    '''Build a CHIP packet holding `data`.'''
    if length is None:
        length = 0x10 + len(data)
    return (
        b'CHIP'
        + length.to_bytes(4, 'big')
        + chip_type.to_bytes(2, 'big')
        + bank.to_bytes(2, 'big')
        + address.to_bytes(2, 'big')
        + len(data).to_bytes(2, 'big')
        + data
    )


def crt(
    signature: bytes,
    chips: Sequence[bytes],
    *,
    hardware_type: int = 0,
    exrom: int = 0,
    game: int = 1,
    name: bytes = b'TEST CART',
    version: int = 0x0100,
    header_length: int = 0x40,
    subtype: int = 0,
) -> bytes:
    '''Build a CRT image with the given 16-byte signature and CHIP packets.'''
    header = (
        signature
        + header_length.to_bytes(4, 'big')
        + version.to_bytes(2, 'big')
        + hardware_type.to_bytes(2, 'big')
        + bytes((exrom, game, subtype))
        + bytes(5)
        + name.ljust(0x20, b'\0')
    )
    return header + b''.join(chips)


def rom_data(size: int, *, signature: bytes = b'', offset: int = 0) -> bytes:
    '''Build `size` bytes of patterned ROM data with `signature` at `offset`.'''
    data = bytearray((i * 7 + 3) & 0xff for i in range(size))
    data[offset:offset + len(signature)] = signature
    return bytes(data)


@dataclass(frozen=True, slots=True, kw_only=True)
class FDPartition:
    '''A partition to store on a synthetic CMD FD disk, located in 512-byte blocks.'''
    kind: int
    name: bytes
    start: int
    blocks: int
    data: bytes = b''


def cmd_fd(sectors: int, partitions: Sequence[FDPartition] = (), *, default: int = 1) -> bytearray:
    '''Build the sector data of a CMD FD disk of `sectors` sectors holding `partitions`.

       The system partition fills the last 40, 80, or 160 sectors as for the
       D1M, D2M, and D4M images of VICE.'''
    image = bytearray(sectors * 0x100)
    system = (sectors - {3240: 40, 6480: 80, 12960: 160}[sectors]) * 0x100
    header = system + 5 * 0x100
    image[header + 0xe2] = default
    image[header + 0xf0:header + 0x100] = b'CMD FD SERIES   '
    table = system + 8 * 0x100
    image[table + 2] = 0xff
    image[table + 5:table + 0x15] = _pad(b'SYSTEM', 16)
    for number, partition in enumerate(partitions, 1):
        entry = table + number * 0x20
        image[entry + 2] = partition.kind
        image[entry + 5:entry + 0x15] = _pad(partition.name, 16)
        image[entry + 0x15:entry + 0x18] = partition.start.to_bytes(3, 'big')
        image[entry + 0x1d:entry + 0x20] = partition.blocks.to_bytes(3, 'big')
        offset = partition.start * 0x200
        image[offset:offset + len(partition.data)] = partition.data
    return image


def g64(
    tracks: Mapping[int, bytes],
    *,
    magic: bytes = b'GCR-1541',
    entries: int = 84,
    maximum: int = 7928,
    speeds: Mapping[int, int] | None = None,
    version: int = 0,
) -> bytes:
    '''Build a G64 image following the G64 chapter of the VICE file formats specification.

       `tracks` maps half-track entry indexes, counting from 0 for track 1, to
       their GCR data, each of which is stored in a block of `maximum` bytes
       after its size. `speeds` maps entry indexes to speed zone values, which
       default to the standard zone of the track.'''
    tables = 0x0c + entries * 8
    offsets = [0] * entries
    data = bytearray()
    for index, track in sorted(tracks.items()):
        offsets[index] = tables + len(data)
        data += len(track).to_bytes(2, 'little') + track.ljust(maximum, b'\xff')
    zones = [3 if i < 34 else 2 if i < 48 else 1 if i < 60 else 0 for i in range(entries)]
    for index, speed in (speeds or {}).items():
        zones[index] = speed
    return (
        magic + bytes((version, entries)) + maximum.to_bytes(2, 'little')
        + b''.join(offset.to_bytes(4, 'little') for offset in offsets)
        + b''.join(zone.to_bytes(4, 'little') for zone in zones)
        + bytes(data)
    )
