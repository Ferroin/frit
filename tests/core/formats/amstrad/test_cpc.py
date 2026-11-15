# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for Amstrad CPC DSK and extended DSK images and their CP/M filesystems.

   Container layouts follow the CPCEMU disk image description and the extended DSK
   specification by Kevin Thacker (https://www.cpcwiki.eu/index.php/Format:DSK_disk_image_file_format).
   The CP/M directory follows the CP/M 2.2 Alteration Guide (directory entry format), and
   the AMSDOS data, system, and IBM formats the Amstrad CPC 6128 manual (sector numbers
   C1-C9, 41-49, and 01-08, with 0, 2, and 1 reserved tracks), as summarized at
   https://www.cpcwiki.eu/index.php/Disk_structure.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.formats',
    'frit.core.formats.amstrad._cpm',
    'frit.core.formats.amstrad._dsk',
    'frit.core.formats.amstrad.cpc',
    'frit.core.rom.magnetic',
    'frit.core.types.format',
    'io',
    'pytest',
    'typing',
)

from io import BytesIO
from typing import TYPE_CHECKING

import pytest

from frit.core.formats import REGISTRY
from frit.core.formats.amstrad._cpm import CPMFile, CPMImage
from frit.core.formats.amstrad._dsk import read_dsk
from frit.core.formats.amstrad.cpc import CPCDSK, CPCExtendedDSK
from frit.core.rom.magnetic import MagneticMedia
from frit.core.types.format import FormatMatch

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path
    from typing import Final

SECTOR: Final = 0x200
BLOCK: Final = 0x400

type Track = Sequence[tuple[int, bytes]]


def track_block(track: int, side: int, sectors: Track, *, size_code: int = 2, extended: bool) -> bytes:
    info = bytearray(0x100)
    info[:12] = b'Track-Info\r\n'
    info[0x10:0x12] = bytes((track, side))
    info[0x14:0x18] = bytes((size_code, len(sectors), 0x4e, 0xe5))
    data = b''
    for index, (record, content) in enumerate(sectors):
        entry = bytes((track, side, record, size_code, 0, 0)) + (len(content).to_bytes(2, 'little') if extended else b'\0\0')
        info[0x18 + index * 8:0x20 + index * 8] = entry
        data += content
    return bytes(info) + data


def dsk(tracks: Sequence[Track | None], *, sides: int = 1, extended: bool = False) -> bytes:
    '''Build a DSK image, track by track and side by side; None marks unformatted tracks (extended DSK only).'''
    header = bytearray(0x100)
    header[:0x22] = b'EXTENDED CPC DSK File\r\nDisk-Info\r\n' if extended else b'MV - CPCEMU Disk-File\r\nDisk-Info\r\n'
    header[0x22:0x30] = b'frit tests'.ljust(14, b'\0')
    header[0x30:0x32] = bytes((len(tracks) // sides, sides))
    blocks = []
    for index, sectors in enumerate(tracks):
        blocks.append(b'' if sectors is None else track_block(*divmod(index, sides), sectors, extended=extended))
    if extended:
        for index, block in enumerate(blocks):
            padded = -(-len(block) // 0x100)
            header[0x34 + index] = padded
            blocks[index] = block.ljust(padded * 0x100, b'\0')
    else:
        size = max(len(b) for b in blocks)
        header[0x32:0x34] = size.to_bytes(2, 'little')
        blocks = [b.ljust(size, b'\0') for b in blocks]
    return bytes(header) + b''.join(blocks)


def entry(user: int, name: str, ext: str, extent: int, records: int, blocks: Sequence[int], *, flags: tuple[int, int, int] = (0, 0, 0)) -> bytes:
    raw = name.encode('ascii').ljust(8) + bytes(c | (f << 7) for c, f in zip(ext.encode('ascii').ljust(3), flags))
    return bytes((user,)) + raw + bytes((extent & 0x1f, 0, extent >> 5, records)) + bytes(blocks).ljust(16, b'\0')


def cpm_disk(entries: Sequence[bytes], data: dict[int, bytes], *, first: int = 0xc1, reserved: int = 0, sectors: int = 9,
             tracks: int = 40) -> list[Track]:
    '''Build the tracks of a CP/M disk with the directory entries and block contents given.'''
    image = bytearray((tracks - reserved) * sectors * SECTOR)
    image[:2 * BLOCK] = b''.join(entries).ljust(2 * BLOCK, b'\xe5')
    for block, content in data.items():
        image[block * BLOCK:block * BLOCK + len(content)] = content
    disk = bytes(reserved * sectors * SECTOR) + bytes(image)
    return [
        [(first + s, disk[(t * sectors + s) * SECTOR:(t * sectors + s + 1) * SECTOR]) for s in range(sectors)]
        for t in range(tracks)
    ]


def _write(tmp_path: Path, data: bytes, name: str = 'disk.dsk') -> Path:
    path = tmp_path / name
    path.write_bytes(data)
    return path


def _read(fs: object, name: str) -> CPMFile:
    assert isinstance(fs, CPMImage)
    node = fs.children[name]
    assert isinstance(node, CPMFile)
    return node


@pytest.mark.parametrize('cls, extended', ((CPCDSK, False), (CPCExtendedDSK, True)))
def test_data_format(cls: type[CPCDSK], extended: bool, tmp_path: Path) -> None:
    '''Data format disks MUST expose their files, joining extents in order and truncating to the record count.'''
    entries = (
        entry(0, 'GAME', 'BAS', 1, 2, [20]),
        entry(0, 'GAME', 'BAS', 0, 0x80, list(range(2, 18))),
        entry(3, 'SECRET', '', 0, 1, [19], flags=(1, 1, 1)),
        b'\xe5' + bytes(31),
        b'\x20' + b'LABEL'.ljust(31),
    )
    data = {b: bytes([b]) * BLOCK for b in range(2, 21)}
    path = _write(tmp_path, dsk(cpm_disk(entries, data), extended=extended))
    assert cls.file_match(path) == FormatMatch.FULL_MATCH
    assert [c.META.id for c, _ in REGISTRY.detect_format(path)] == [cls.META.id]
    rom = cls(path)
    assert rom.media == MagneticMedia.FLOPPY_3
    assert rom['data'] is rom.filesystem
    assert rom.info['filesystem'] == 'CP/M (Data format)'
    assert rom.info['files'] == ('GAME.BAS', '3:SECRET')
    game = _read(rom.filesystem, 'GAME.BAS')
    assert game.size == 16 * BLOCK + 256
    assert game.read() == b''.join(bytes([b]) * BLOCK for b in range(2, 18)) + bytes([20]) * 256
    assert len(game._extents) == 2
    secret = _read(rom.filesystem, '3:SECRET')
    assert (secret.user, secret.read_only, secret.system, secret.archived, secret.size) == (3, True, True, True, 128)
    assert (game.read_only, game.system, game.archived) == (False, False, False)
    assert isinstance(rom.filesystem, CPMImage)
    assert (rom.filesystem.fs_image, rom.filesystem.blocks, game.fs_image) == (rom.filesystem, 180, rom.filesystem)
    assert rom.dsk is not None and (rom.dsk.creator, rom.dsk.extended) == ('frit tests', extended)
    header = rom.headers[next(iter(rom.headers))]
    assert (header['Tracks'].value, header['Sides'].value, header['Creator'].value) == (40, 1, 'frit tests')


@pytest.mark.parametrize('first, reserved, sectors, name', ((0x41, 2, 9, 'System'), (0x01, 1, 8, 'IBM')))
def test_other_formats(first: int, reserved: int, sectors: int, name: str, tmp_path: Path) -> None:
    '''System and IBM format disks MUST skip their reserved tracks.'''
    tracks = cpm_disk((entry(0, 'F', '', 0, 1, [2]),), {2: b'payload'}, first=first, reserved=reserved, sectors=sectors)
    rom = CPCExtendedDSK(_write(tmp_path, dsk(tracks, extended=True)))
    assert rom.info['filesystem'] == f'CP/M ({name} format)'
    assert _read(rom.filesystem, 'F').read() == b'payload'.ljust(128, b'\0')


def test_unknown_format_and_sides(tmp_path: Path) -> None:
    '''Disks with unknown sector numbers MUST have no filesystem, and double-sided disks MUST be read from side 0.'''
    rom = CPCExtendedDSK(_write(tmp_path, dsk([[(0x91, bytes(SECTOR))]], extended=True)))
    assert (rom.filesystem, rom.info['filesystem'], rom.info['files']) == (None, None, ())
    tracks = cpm_disk((entry(0, 'F', '', 0, 1, [2]),), {2: b'side0'})
    both: list[Track | None] = []
    for track in tracks:
        both += [track, [(0xc1, b'side1'.ljust(SECTOR, b'\0'))]]
    rom = CPCExtendedDSK(_write(tmp_path, dsk(both, sides=2, extended=True)))
    assert _read(rom.filesystem, 'F').read().startswith(b'side0')


def test_unformatted_and_missing_sectors(tmp_path: Path) -> None:
    '''Unformatted tracks and missing sectors MUST read as zeros.'''
    formatted = cpm_disk((entry(0, 'F', '', 0, 8, [2]),), {2: b'x' * BLOCK})
    tracks: list[Track | None] = [[(r, s) for r, s in formatted[0] if r != 0xc5], None, *formatted[2:]]
    rom = CPCExtendedDSK(_write(tmp_path, dsk(tracks, extended=True)))
    assert rom.dsk is not None and (1, 0) not in rom.dsk.track_map
    assert _read(rom.filesystem, 'F').read() == bytes(SECTOR) + b'x' * SECTOR


def test_block_outside_disk() -> None:
    '''Directory entries naming blocks outside the disk MUST be rejected.'''
    tracks = cpm_disk((entry(0, 'F', '', 0, 1, [250]),), {})
    image = dsk(tracks)
    parsed = read_dsk(BytesIO(image))
    with pytest.raises(ValueError):
        CPMImage(parsed.stream(BytesIO(image), side=0, first=0xc1, sectors=9, sector_size=SECTOR), reserved=0, sectors=9, tracks=40)


def test_unsupported_size() -> None:
    '''Disks too small for a directory, or with too many blocks for one-byte block numbers, MUST be rejected.'''
    with pytest.raises(ValueError):
        CPMImage(BytesIO(bytes(BLOCK)), reserved=0, sectors=9, tracks=1)
    with pytest.raises(ValueError):
        CPMImage(BytesIO(bytes(0x50000)), reserved=0, sectors=18, tracks=80)


@pytest.mark.parametrize('mutate', ('magic', 'geometry', 'track', 'sectors', 'outside', 'sector', 'short'))
def test_invalid_containers(mutate: str, tmp_path: Path) -> None:
    '''Invalid container structures MUST be rejected by the parser, leaving the ROM without a filesystem.'''
    image = bytearray(dsk([[(0xc1, bytes(SECTOR))], [(0xc1, bytes(SECTOR))]]))
    match mutate:
        case 'magic':
            image[0:2] = b'XX'
        case 'geometry':
            image[0x31] = 3
        case 'track':
            image[0x100:0x104] = b'XXXX'
        case 'sectors':
            image[0x115] = 40
        case 'outside':
            image[0x32:0x34] = (0x1000).to_bytes(2, 'little')
        case 'sector':
            image[0x114] = 5
        case 'short':
            image = image[:0x80]
    with pytest.raises(ValueError):
        read_dsk(BytesIO(bytes(image)))
    if mutate not in ('magic', 'short'):
        rom = CPCDSK(_write(tmp_path, bytes(image)))
        assert (rom.dsk, rom.filesystem) == (None, None)
