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
   handling of VICE, G64 images the G64 chapter of the specification, and NIB
   images the NIB reader and writer of nibtools, and P64, T64, and TAP images
   the P64, T64, and TAP chapters of the specification. Commodore ROM tape
   pulses follow the tape decoder of VICE.

   GCR tracks follow the 1541 track layout: each nibble is written as a 5-bit
   GCR code, and each sector is written as a sync mark of 40 1 bits, a header
   block holding $08, the checksum, the sector, the track, the second and
   first disk ID bytes, and two $0F bytes, a gap of 9 $55 bytes, another sync
   mark, a data block holding $07, the 256 bytes of the sector, their
   exclusive or, and two $00 bytes, and a gap of 8 $55 bytes.'''

import struct

from dataclasses import dataclass
from typing import TYPE_CHECKING
from zlib import compress, crc32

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


_GCR_CODES = (0x0a, 0x0b, 0x12, 0x13, 0x0e, 0x0f, 0x16, 0x17, 0x09, 0x19, 0x1a, 0x1b, 0x0d, 0x1d, 0x1e, 0x15)


def gcr_encode(data: bytes) -> bytes:
    '''GCR-encode `data`, whose length MUST be a multiple of 4.'''
    bits = ''.join(f'{_GCR_CODES[byte >> 4]:05b}{_GCR_CODES[byte & 0x0f]:05b}' for byte in data)
    return int(bits, 2).to_bytes(len(bits) // 8, 'big')


def _xor(data: bytes) -> int:
    result = 0
    for byte in data:
        result ^= byte
    return result


def gcr_sector(
    track: int,
    sector: int,
    data: bytes,
    *,
    disk_id: bytes = b'01',
    header_checksum: int | None = None,
    data_checksum: int | None = None,
    header_track: int | None = None,
) -> bytes:
    '''Build the sync marks, blocks, and gaps of one GCR sector, optionally with bad checksums or a wrong track.'''
    header_track = track if header_track is None else header_track
    fields = bytes((sector, header_track, disk_id[1], disk_id[0]))
    header = bytes((0x08, _xor(fields) if header_checksum is None else header_checksum)) + fields + b'\x0f\x0f'
    block = b'\x07' + data + bytes((_xor(data) if data_checksum is None else data_checksum, 0, 0))
    return b'\xff' * 5 + gcr_encode(header) + b'\x55' * 9 + b'\xff' * 5 + gcr_encode(block) + b'\x55' * 8


def gcr_tracks(geometry: Geometry, image: bytes, *, first: int = 1) -> dict[int, bytes]:
    '''GCR-encode the tracks of a disk from its sector data, keyed by track number counting from `first`.'''
    return {
        track: b''.join(
            gcr_sector(track, sector, image[geometry.offset(track, sector):geometry.offset(track, sector) + 0x100])
            for sector in range(count)
        )
        for track, count in enumerate(geometry.tracks, first)
    }


def rotate_bits(data: bytes, shift: int) -> bytes:
    '''Rotate `data` left by `shift` bits, as if a circular track had been captured starting at another bit.'''
    size = len(data) * 8
    value = int.from_bytes(data, 'big')
    shift %= size
    return (((value << shift) | (value >> (size - shift))) & ((1 << size) - 1)).to_bytes(len(data), 'big')


def nib(tracks: Sequence[tuple[int, int, bytes]], *, version: int = 3, half_tracks: bool = False) -> bytes:
    '''Build a NIB image of 8192-byte captures from (half-track, density, GCR data of one revolution) triples.

       Each capture repeats the revolution, starting 1000 bytes into it.'''
    header = bytearray(0x100)
    header[0:13] = b'MNIB-1541-RAW'
    header[13:16] = bytes((version, 0, int(half_tracks)))
    captures = bytearray()
    for index, (half_track, density, data) in enumerate(tracks):
        header[0x10 + index * 2:0x12 + index * 2] = bytes((half_track, density))
        revolution = data[1000:] + data[:1000]
        captures += (revolution * (0x2000 // len(revolution) + 2))[:0x2000]
    return bytes(header + captures)


def p64_chunk(signature: bytes, data: bytes = b'', *, checksum: int | None = None) -> bytes:
    '''Build a P64 chunk, with the CRC-32 of its data unless another checksum is given.'''
    value = (crc32(data) if data else 0) if checksum is None else checksum
    return signature + struct.pack('<II', len(data), value) + data


def p64_track(side: int, half_track: int, pulses: int, data: bytes) -> bytes:
    '''Build the `HTP` chunk of a half-track holding `pulses` flux pulses as the range-coded `data`.'''
    return p64_chunk(b'HTP' + bytes(((side << 7) | half_track,)), struct.pack('<II', pulses, len(data)) + data)


def p64(chunks: Sequence[bytes], *, version: int = 0, flags: int = 0, size: int | None = None,
        checksum: int | None = None, done: bool = True) -> bytes:
    '''Build a P64 image from chunks, ending them with a `DONE` chunk unless `done` is false.'''
    stream = b''.join(chunks) + (p64_chunk(b'DONE') if done else b'')
    return b'P64-1541' + struct.pack(
        '<IIII', version, flags, len(stream) if size is None else size, crc32(stream) if checksum is None else checksum,
    ) + stream


@dataclass(frozen=True, slots=True)
class TapeFile:
    '''A file stored in a T64 image.'''
    name: bytes
    data: bytes
    start: int = 0x0801
    file_type: int = 0x82
    entry_type: int = 1
    end: int | None = None
    offset: int | None = None


def t64(files: Sequence[TapeFile | None], *, entries: int | None = None, used: int | None = None,
        signature: bytes = b'C64S tape image file', version: int = 0x0100, description: bytes = b'TEST TAPE') -> bytes:
    '''Build a T64 image whose directory lists `files` in order, with free entries for None.

       File contents follow the directory in order, unless an entry gives
       another offset. End addresses follow from the size of each file unless
       given.'''
    count = len(files) if entries is None else entries
    position = 0x40 + 0x20 * count
    directory = bytearray()
    contents = bytearray()
    for item in files:
        if item is None:
            directory += bytes(0x20)
            continue
        offset = position + len(contents) if item.offset is None else item.offset
        end = item.start + len(item.data) if item.end is None else item.end
        directory += struct.pack('<BBHHHII', item.entry_type, item.file_type, item.start, end & 0xffff, 0, offset, 0)
        directory += item.name.ljust(16, b' ')
        contents += item.data
    header = signature.ljust(32, b'\0') + struct.pack(
        '<HHHH', version, count, sum(item is not None for item in files) if used is None else used, 0,
    ) + description.ljust(24, b' ')
    return header + bytes(directory) + bytes(0x20 * count - len(directory)) + bytes(contents)


def tap(data: bytes, *, version: int = 1, platform: int = 0, video: int = 0, signature: bytes = b'C64-TAPE-RAW',
        size: int | None = None) -> bytes:
    '''Build a TAP image holding pulse data, with the size of the data in the header unless another size is given.'''
    return signature + bytes((version, platform, video, 0)) + struct.pack('<I', len(data) if size is None else size) + data


def rom_tape_pulses(data: bytes, *, short: int = 384, medium: int = 528, long: int = 688, pilot: int = 100,
                    countdown: bytes | None = None, parity: int = 0) -> list[int]:
    '''Build the pulse lengths in cycles of a block recorded by the Commodore ROM tape routines.

       The block is preceded by a pilot and a synchronization countdown, from
       $89 down to $81 unless another countdown is given, and followed by an
       end of data marker. `parity` is XORed into the parity bit of each byte.'''
    pulses = [short] * pilot
    for byte in (bytes(range(0x89, 0x80, -1)) if countdown is None else countdown) + data:
        pulses += [long, medium]
        bits = [(byte >> index) & 1 for index in range(8)]
        bits.append(1 ^ (sum(bits) & 1) ^ parity)
        for bit in bits:
            pulses += [medium, short] if bit else [short, medium]
    return pulses + [long, short] + [short] * 10


def csw(pulses: Sequence[int], *, clock_rate: int = 985248, sample_rate: int = 44100, version: int = 1,
        compressed: bool = False, lead: Sequence[int] = ()) -> bytes:
    '''Build a CSW image holding the half-waves of pulses whose lengths are in cycles at `clock_rate`.

       `lead` gives half-waves in samples to put before those of the pulses.'''
    half_waves = list(lead)
    for pulse in pulses:
        samples = round(pulse * sample_rate / clock_rate)
        half_waves += [samples // 2, samples - samples // 2]
    rle = b''.join(bytes((value,)) if 0 < value < 0x100 else b'\0' + struct.pack('<I', value) for value in half_waves)
    magic = b'Compressed Square Wave\x1a'
    if version == 1:
        return magic + b'\x01\x01' + struct.pack('<HBBxxx', sample_rate, 1, 0) + rle
    return magic + b'\x02\x00' + struct.pack('<IIBBB', sample_rate, len(half_waves), 2 if compressed else 1, 0, 0) + bytes(
        16,
    ) + (compress(rle) if compressed else rle)
