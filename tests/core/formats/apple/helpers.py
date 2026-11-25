# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Builders for synthetic Apple II disk images shared between Apple test modules.

   Structures follow these external descriptions:

   - Apple DOS VTOC, catalog, and track/sector lists: Don Worth and Pieter Lechner,
     "Beneath Apple DOS", chapter 4.
   - ProDOS volume and subdirectory headers, file entries, index blocks, and the
     DOS/ProDOS sector correspondence: "ProDOS 8 Technical Reference Manual",
     appendix B, and Don Worth and Pieter Lechner, "Beneath Apple ProDOS", chapter 4.
   - Extended file key blocks: ProDOS 8 Technical Note #25.
   - GS/OS lowercase flags: GS/OS Technical Note #8 (https://prodos8.com/docs/technote/gsos/08).
   - 6-and-2 GCR address and data fields and the DOS 3.3 sector interleave:
     "Beneath Apple DOS", chapter 3.
   - WOZ 1 and WOZ 2 images: https://applesaucefdc.com/woz/reference1/ and
     https://applesaucefdc.com/woz/reference2/.'''

from typing import TYPE_CHECKING
lazy import zlib

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import Final

SECTOR: Final = 0x100
BLOCK: Final = 0x200
TRACK: Final = 0x1000
DISK_525: Final = 35 * TRACK
TRACK_13: Final = 13 * SECTOR
DISK_13: Final = 35 * TRACK_13

# ProDOS-order position of each DOS 3.3 logical sector within a track (and vice versa).
SECTOR_MAP: Final = (0x0, 0xe, 0xd, 0xc, 0xb, 0xa, 0x9, 0x8, 0x7, 0x6, 0x5, 0x4, 0x3, 0x2, 0x1, 0xf)

# Physical sector of each DOS 3.3 logical sector.
PHYSICAL: Final = (0x0, 0xd, 0xb, 0x9, 0x7, 0x5, 0x3, 0x1, 0xe, 0xc, 0xa, 0x8, 0x6, 0x4, 0x2, 0xf)

WRITE_TABLE: Final = bytes.fromhex(
    '96979a9b9d9e9fa6a7abacadaeafb2b3'  # pragma: allowlist secret
    'b4b5b6b7b9babbbcbdbebfcbcdcecfd3'
    'd6d7d9dadbdcdddedfe5e6e7e9eaebec'
    'edeeeff2f3f4f5f6f7f9fafbfcfdfeff'
)


def swap_order(image: bytes) -> bytes:
    '''Convert a 16-sector image between DOS order and ProDOS order.'''
    out = bytearray(len(image))
    for track in range(0, len(image), TRACK):
        for sector in range(16):
            source = track + SECTOR_MAP[sector] * SECTOR
            out[track + sector * SECTOR:track + (sector + 1) * SECTOR] = image[source:source + SECTOR]
    return bytes(out)


def dos_name(name: str) -> bytes:
    return bytes(c | 0x80 for c in name.encode('ascii').ljust(30))


def dos33(files: Sequence[tuple[str, int, Sequence[bytes | None]]] = (), *, tracks: int = 35, volume: int = 254,
          extra_entries: Sequence[bytes] = ()) -> bytearray:
    '''Build a DOS-order DOS 3.3 disk.'''
    return _dos(files, tracks, 16, 3, volume, extra_entries)


def dos13(files: Sequence[tuple[str, int, Sequence[bytes | None]]] = (), *, release: int = 2) -> bytearray:
    '''Build a packed 35-track DOS 3.1 or 3.2 disk.'''
    return _dos(files, 35, 13, release, 254, ())


def _dos(files: Sequence[tuple[str, int, Sequence[bytes | None]]], tracks: int, sectors_per_track: int, release: int,
         volume: int, extra_entries: Sequence[bytes]) -> bytearray:
    '''Build a DOS-order disk.

       Each file is a name, a type/flag byte, and its data sectors, where None is an
       unallocated sector. Catalog entries in `extra_entries` follow the files.'''
    track_size = sectors_per_track * SECTOR
    last_sector = sectors_per_track - 1
    image = bytearray(tracks * track_size)
    vtoc = 0x11 * track_size
    image[vtoc + 1:vtoc + 4] = bytes((0x11, last_sector, release))
    image[vtoc + 6] = volume
    image[vtoc + 0x27] = 0x7a
    image[vtoc + 0x34:vtoc + 0x38] = bytes((tracks, sectors_per_track)) + SECTOR.to_bytes(2, 'little')
    free = [(t, s) for t in range(0x12, tracks) for s in range(last_sector, -1, -1)]
    entries = []
    for name, flags, sectors in files:
        ts_list = free.pop(0)
        offset = ts_list[0] * track_size + ts_list[1] * SECTOR
        for index, data in enumerate(sectors):
            pair = (0, 0)
            if data is not None:
                pair = free.pop(0)
                start = pair[0] * track_size + pair[1] * SECTOR
                image[start:start + len(data)] = data
            image[offset + 0xc + index * 2:offset + 0xe + index * 2] = bytes(pair)
        entries.append(bytes((ts_list[0], ts_list[1], flags)) + dos_name(name) + (len(sectors) + 1).to_bytes(2, 'little'))
    entries.extend(extra_entries)
    # As written by INIT, the catalog occupies the last sector down to sector 1 of track 17, each linked to the next.
    for sector in range(last_sector, 1, -1):
        image[0x11 * track_size + sector * SECTOR + 1:0x11 * track_size + sector * SECTOR + 3] = bytes((0x11, sector - 1))
    for index, entry in enumerate(entries):
        start = 0x11 * track_size + (last_sector - index // 7) * SECTOR + 0xb + index % 7 * 0x23
        image[start:start + len(entry)] = entry
    return image


def prodos_entry(storage: int, name: str, *, file_type: int = 6, key: int = 0, blocks: int = 1, eof: int = 0,
                 aux: int = 0, access: int = 0xe3, case: int = 0, header: int = 2) -> bytes:
    '''Build a 39-byte ProDOS file entry.'''
    entry = bytearray(0x27)
    entry[0] = storage << 4 | len(name)
    entry[1:1 + len(name)] = name.encode('ascii')
    entry[0x10] = file_type
    entry[0x11:0x13] = key.to_bytes(2, 'little')
    entry[0x13:0x15] = blocks.to_bytes(2, 'little')
    entry[0x15:0x18] = eof.to_bytes(3, 'little')
    entry[0x1c:0x1e] = case.to_bytes(2, 'little')
    entry[0x1e] = access
    entry[0x1f:0x21] = aux.to_bytes(2, 'little')
    entry[0x25:0x27] = header.to_bytes(2, 'little')
    return bytes(entry)


def prodos_header(storage: int, name: str, *, blocks: int = 280, case: int = 0, count: int = 0) -> bytes:
    '''Build a ProDOS volume (storage type 0xF) or subdirectory (0xE) header.'''
    header = bytearray(0x27)
    header[0] = storage << 4 | len(name)
    header[1:1 + len(name)] = name.encode('ascii')
    if storage == 0xf:
        header[0x16:0x18] = case.to_bytes(2, 'little')
        header[0x25:0x27] = blocks.to_bytes(2, 'little')
    else:
        header[0x10] = 0x75
    header[0x1f] = 0x27
    header[0x20] = 0x0d
    header[0x21:0x23] = count.to_bytes(2, 'little')
    return bytes(header)


def write_directory(image: bytearray, blocks: Sequence[int], header: bytes, entries: Sequence[bytes]) -> None:
    '''Write a directory into the given chain of blocks, header first.'''
    records = [header, *entries]
    for index, block in enumerate(blocks):
        offset = block * BLOCK
        previous = blocks[index - 1] if index else 0
        following = blocks[index + 1] if index + 1 < len(blocks) else 0
        image[offset:offset + 4] = previous.to_bytes(2, 'little') + following.to_bytes(2, 'little')
        for slot, record in enumerate(records[index * 13:(index + 1) * 13]):
            image[offset + 4 + slot * 0x27:offset + 4 + (slot + 1) * 0x27] = record


def index_block(pointers: Sequence[int]) -> bytes:
    '''Build a ProDOS index block, with low bytes in the first half and high bytes in the second.'''
    data = bytearray(BLOCK)
    for i, pointer in enumerate(pointers):
        data[i] = pointer & 0xff
        data[0x100 + i] = pointer >> 8
    return bytes(data)


def prodos(entries: Sequence[bytes] = (), *, name: str = 'TEST', blocks: int = 280, case: int = 0) -> bytearray:
    '''Build a ProDOS-order ProDOS volume with a single-block volume directory holding `entries`.'''
    image = bytearray(blocks * BLOCK)
    write_directory(image, (2,), prodos_header(0xf, name, blocks=blocks, case=case, count=len(entries)), entries)
    return image


def put_block(image: bytearray, block: int, data: bytes) -> None:
    image[block * BLOCK:block * BLOCK + len(data)] = data


def encode_sector(data: bytes) -> bytes:
    '''Encode 256 bytes as the 343 nibbles of a 6-and-2 data field.'''
    auxiliary = [0] * 0x56
    for index, byte in enumerate(data):
        auxiliary[index % 0x56] |= (((byte & 1) << 1) | ((byte >> 1) & 1)) << (index // 0x56 * 2)
    values = auxiliary + [byte >> 2 for byte in data]
    out = bytearray()
    previous = 0
    for value in values:
        out.append(WRITE_TABLE[value ^ previous])
        previous = value
    out.append(WRITE_TABLE[previous])
    return bytes(out)


def four_and_four(value: int) -> bytes:
    return bytes(((value >> 1) | 0xaa, value | 0xaa))


def address_field(volume: int, track: int, sector: int, checksum: int | None = None) -> bytes:
    checksum = volume ^ track ^ sector if checksum is None else checksum
    return b'\xd5\xaa\x96' + b''.join(map(four_and_four, (volume, track, sector, checksum))) + b'\xde\xaa\xeb'


def encode_track(image: bytes, track: int, *, volume: int = 254, skip: frozenset[int] = frozenset(), size: int = 0x1a00) -> bytes:
    '''Encode one track of a DOS-order image as a stream of nibbles, in physical sector order.

       Logical sectors in `skip` are left out.'''
    by_physical = {PHYSICAL[logical]: logical for logical in range(16)}
    out = bytearray(b'\xff' * 0x30)
    for physical in range(16):
        logical = by_physical[physical]
        if logical in skip:
            continue
        data = image[track * TRACK + logical * SECTOR:track * TRACK + (logical + 1) * SECTOR]
        out += address_field(volume, track, physical) + b'\xff' * 6 + b'\xd5\xaa\xad' + encode_sector(data) + b'\xde\xaa\xeb' + b'\xff' * 0x10
    return bytes(out.ljust(size, b'\xff'))[:size]


def nib(image: bytes) -> bytes:
    '''Encode a DOS-order image as a NIB image.'''
    return b''.join(encode_track(image, t) for t in range(len(image) // TRACK))


def to_bits(nibbles: bytes) -> tuple[bytes, int]:
    '''Convert nibbles to a bit stream, writing FF sync bytes as 10-bit self-sync patterns.'''
    bits = ''.join('1111111100' if n == 0xff else format(n, '08b') for n in nibbles)
    count = len(bits)
    size = (count + 7) // 8
    return (int(bits, 2) << (size * 8 - count)).to_bytes(size, 'big') if count else b'', count


def chunk(name: bytes, data: bytes) -> bytes:
    return name + len(data).to_bytes(4, 'little') + data


def woz_info(version: int = 2, disk_type: int = 1, creator: str = 'frit tests', boot: int = 1) -> bytes:
    info = bytearray(60)
    info[0:5] = bytes((version, disk_type, 1, 0, 1))
    info[5:0x25] = creator.encode('utf-8').ljust(32)
    if version >= 2:
        info[0x25:0x28] = bytes((1, boot, 32))
        info[0x28:0x2c] = (0x14).to_bytes(2, 'little') + (64).to_bytes(2, 'little')
    return bytes(info)


def woz(image: bytes | None, *, version: int = 2, disk_type: int = 1, meta: str | None = None, crc: bool = True,
        tracks: int = 35) -> bytes:
    '''Build a WOZ 1 or WOZ 2 image holding the encoded tracks of a DOS-order image.'''
    tmap = bytearray(b'\xff' * 160)
    streams = []
    for track in range(tracks if image is not None else 0):
        # WOZ 1 tracks hold at most 6646 bytes of bit stream.
        streams.append(to_bits(encode_track(image or b'', track, size=0x1890 if version == 1 else 0x1a00)))
        tmap[track * 4] = track
    if version == 1:
        trks = b''.join(
            data.ljust(0x19f6, b'\0') + len(data).to_bytes(2, 'little') + count.to_bytes(2, 'little') + bytes(6)
            for data, count in streams
        )
        body = chunk(b'INFO', woz_info(1, disk_type)) + chunk(b'TMAP', bytes(tmap)) + chunk(b'TRKS', trks)
    else:
        prefix = chunk(b'INFO', woz_info(2, disk_type)) + chunk(b'TMAP', bytes(tmap))
        table = bytearray(160 * 8)
        data = bytearray()
        block = 3
        for index, (bits, count) in enumerate(streams):
            blocks = (len(bits) + BLOCK - 1) // BLOCK
            table[index * 8:index * 8 + 8] = block.to_bytes(2, 'little') + blocks.to_bytes(2, 'little') + count.to_bytes(4, 'little')
            data += bits.ljust(blocks * BLOCK, b'\0')
            block += blocks
        body = prefix + chunk(b'TRKS', bytes(table) + bytes(data))
    if meta is not None:
        body += chunk(b'META', meta.encode('utf-8'))
    value = zlib.crc32(body) if crc else 0
    return b'WOZ' + str(version).encode('ascii') + b'\xff\n\r\n' + value.to_bytes(4, 'little') + body
