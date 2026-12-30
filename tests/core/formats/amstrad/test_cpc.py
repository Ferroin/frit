# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for Amstrad CPC DSK and extended DSK images and their CP/M filesystems.

   Container layouts follow the CPCEMU disk image description and the extended DSK
   specification by Kevin Thacker (https://www.cpcwiki.eu/index.php/Format:DSK_disk_image_file_format).
   The CP/M directory follows the CP/M 2.2 Alteration Guide (directory entry format), and
   the AMSDOS data, system, and IBM formats the Amstrad CPC 6128 manual (sector numbers
   C1-C9, 41-49, and 01-08, with 0, 2, and 1 reserved tracks), as summarized at
   https://www.cpcwiki.eu/index.php/Disk_structure. The PCW / Spectrum +3 disk
   specification, its sidedness values, and the 173 KiB default format follow John Elliott's
   "Amstrad disc formats" (https://www.seasip.info/Cpm/amsform.html), and 16-bit block
   numbers on disks with more than 256 blocks the CP/M 2.2 Alteration Guide, section 10.'''

from typing import TYPE_CHECKING, Self
lazy import hashlib

lazy from io import BytesIO

import pytest

from frit.core.formats.amstrad.cpc import CPCDSK, CPCExtendedDSK
from frit.core.formats.fallback import GenericDSK, GenericExtendedDSK
lazy from frit.core.formats import REGISTRY
lazy from frit.core.formats.apple.apple2 import AppleIIProDOSOrder
lazy from frit.core.formats.microsoft.msx import MSXDisk
lazy from frit.core.rom.base import ROMFSFile, ROMMedia
lazy from frit.core.rom.fs.cpm import CPMFile, CPMGeometry, CPMImage
lazy from frit.core.rom.magnetic.base import MagneticMedia
lazy from frit.core.rom.magnetic.disk.dsk import read_dsk
lazy from frit.core.types.format import FormatMatch, InvalidFormat
lazy from tests.core.formats.microsoft.helpers import Volume, floppy
lazy from tests.upstream_ids import check_ids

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


def entry(user: int, name: str, ext: str, extent: int, records: int, blocks: Sequence[int], *, flags: tuple[int, int, int] = (0, 0, 0),
          wide: bool = False) -> bytes:
    raw = name.encode('ascii').ljust(8) + bytes(c | (f << 7) for c, f in zip(ext.encode('ascii').ljust(3), flags))
    pointers = b''.join(b.to_bytes(2, 'little') for b in blocks) if wide else bytes(blocks)
    return bytes((user,)) + raw + bytes((extent & 0x1f, 0, extent >> 5, records)) + pointers.ljust(16, b'\0')


def layout(logical: bytes, *, cylinders: int, sides: int, sidedness: int, sectors: int, first: int, size: int = SECTOR) -> list[Track]:
    '''Split a logical image into DSK tracks (cylinder by cylinder, side by side) in the order given by the sidedness.'''
    match sidedness:
        case 0:
            order = [(c, 0) for c in range(cylinders)]
        case 1:
            order = [(c, h) for c in range(cylinders) for h in (0, 1)]
        case _:
            order = [(c, 0) for c in range(cylinders)] + [(c, 1) for c in reversed(range(cylinders))]
    track_size = sectors * size
    by_key = {key: logical[i * track_size:(i + 1) * track_size].ljust(track_size, b'\0') for i, key in enumerate(order)}
    return [
        [(first + r, by_key.get((c, h), bytes(track_size))[r * size:(r + 1) * size]) for r in range(sectors)]
        for c in range(cylinders) for h in range(sides)
    ]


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


def test_extended_track_size_table_bounds(tmp_path: Path) -> None:
    '''The extended table MUST fit in the disk information block.'''
    image = bytearray(dsk([None] * (0x100 - 0x34), sides=2, extended=True))
    assert not read_dsk(BytesIO(image)).track_map
    image[0x30] += 1
    with pytest.raises(ValueError, match='track-size table exceeds the header'):
        read_dsk(BytesIO(image))
    rom = CPCExtendedDSK(_write(tmp_path, bytes(image)))
    assert (rom.dsk, rom.filesystem) == (None, None)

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
    assert rom['fs0'] is rom['data'] is rom.filesystem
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
    path = _write(tmp_path, dsk(tracks, extended=True))
    expected = CPCExtendedDSK if name == 'System' else GenericExtendedDSK
    assert REGISTRY.detect_format(path) == [(expected, FormatMatch.FULL_MATCH)]
    rom = CPCExtendedDSK(path)
    assert rom.info['filesystem'] == f'CP/M ({name} format)'
    assert _read(rom.filesystem, 'F').read() == b'payload'.ljust(128, b'\0')


@pytest.mark.parametrize(('generic', 'specific', 'extended', 'alias'), (
    (GenericDSK, CPCDSK, False, 'dsk'), (GenericExtendedDSK, CPCExtendedDSK, True, 'edsk'),
))
def test_generic_dsk(
    generic: type[GenericDSK | GenericExtendedDSK], specific: type[CPCDSK | CPCExtendedDSK],
    extended: bool, alias: str, tmp_path: Path,
) -> None:
    # This container's length is a valid raw .dsk size for both Apple II and MSX.
    data = dsk([[(record, bytes(SECTOR)) for record in range(1, 10)]] * 35, extended=extended)
    path = _write(tmp_path, data)
    assert AppleIIProDOSOrder.file_match(path) is FormatMatch.BAD_STRUCTURE
    assert MSXDisk.file_match(path) is FormatMatch.BAD_STRUCTURE
    assert specific.file_match(path) is FormatMatch.NO_MATCH
    assert REGISTRY[alias] is generic
    assert REGISTRY.detect_format(path) == [(generic, FormatMatch.FULL_MATCH)]
    assert generic.file_match(_write(tmp_path, data, 'renamed.bin')) is FormatMatch.STRUCTURE_MATCH

    rom = generic(path)
    check_ids(rom, data)
    assert rom.dsk is not None and (rom.dsk.extended, rom.dsk.tracks) == (extended, 35)
    assert rom.media is ROMMedia.UNKNOWN
    assert rom.filesystem is None
    assert rom['data'].read() == data
    assert rom.hashes['sha256'] == hashlib.sha256(data).hexdigest()
    truncated = _write(tmp_path, data[:-1], 'truncated.dsk')
    assert generic.file_match(truncated) is FormatMatch.BAD_STRUCTURE
    with pytest.raises(InvalidFormat, match='not a valid DSK disk image'):
        generic(truncated)


def test_generic_extended_dsk_fat(tmp_path: Path) -> None:
    volume = Volume(total=720, per_cluster=2, per_fat=2, media=0xfd, oem=b'FRITTEST')
    payload = b'FAT contents'
    logical = floppy((('HELLO', 'TXT', payload),), volume)
    tracks = layout(bytes(logical), cylinders=40, sides=2, sidedness=1, sectors=9, first=1)
    path = _write(tmp_path, dsk(tracks, sides=2, extended=True))
    assert REGISTRY.detect_format(path) == [(GenericExtendedDSK, FormatMatch.FULL_MATCH)]
    rom = GenericExtendedDSK(path)
    assert rom.info['filesystem'] == 'FAT12'
    fs = rom.filesystem
    assert fs is not None and fs is rom['data'] is rom['fs0']
    file = fs.children['HELLO.TXT']
    assert isinstance(file, ROMFSFile)
    assert file.read() == payload

    mixed = bytearray(dsk(tracks, sides=2, extended=True))
    mixed[0x100 + 0x18 + 8 + 3] = 1
    mixed_path = _write(tmp_path, bytes(mixed), 'mixed-sector-sizes.dsk')
    assert GenericExtendedDSK.file_match(mixed_path) is FormatMatch.FULL_MATCH
    assert GenericExtendedDSK(mixed_path).filesystem is None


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
        CPMImage(parsed.stream(BytesIO(image), sidedness=0, first=0xc1, sectors=9, sector_size=SECTOR), CPMGeometry(name='', tracks=40, sectors=9))


def test_unsupported_size() -> None:
    '''Disks too small for their directory, or with more blocks than 16-bit block numbers can address, MUST be rejected.'''
    with pytest.raises(ValueError):
        CPMImage(BytesIO(bytes(2 * BLOCK)), CPMGeometry(name='', tracks=1, sectors=4))
    with pytest.raises(ValueError):
        CPMImage(_Huge(), CPMGeometry(name='', tracks=0x8000, sectors=9, block_size=0x80))


class _Huge:
    '''A stream reporting a size large enough for more than 65536 blocks.'''
    __slots__ = ()

    def seek(self: Self, offset: int, whence: int = 0) -> int:
        return 0x80 * 0x10001 if whence == 2 else offset

    def read(self: Self, size: int = -1) -> bytes:
        return bytes(max(size, 0))

    def tell(self: Self) -> int:
        return 0


def _pcw(spec: bytes, entries: Sequence[bytes], data: dict[int, bytes], *, cylinders: int, sides: int, sidedness: int, sectors: int = 9,
         reserved: int = 1, block: int = BLOCK, directory: int = 2) -> bytes:
    logical = bytearray((cylinders * (2 if sidedness else 1)) * sectors * SECTOR)
    base = reserved * sectors * SECTOR
    logical[:len(spec)] = spec
    logical[base:base + directory * block] = b''.join(entries).ljust(directory * block, b'\xe5')
    for number, content in data.items():
        logical[base + number * block:base + number * block + len(content)] = content
    return dsk(layout(bytes(logical), cylinders=cylinders, sides=sides, sidedness=sidedness, sectors=sectors, first=1), sides=sides, extended=True)


def _spec(fmt: int, sidedness: int, tracks: int, *, sectors: int = 9, shift: int = 2, reserved: int = 1, block_shift: int = 3,
          directory: int = 2) -> bytes:
    return bytes((fmt, sidedness, tracks, sectors, shift, reserved, block_shift, directory, 0x2a, 0x52)) + bytes(6)


@pytest.mark.parametrize('sidedness', (1, 2))
def test_pcw_double_sided(sidedness: int, tmp_path: Path) -> None:
    '''Double-sided PCW disks MUST be read in the side order of their specification, with 16-bit block numbers above 256 blocks.'''
    spec = _spec(3, sidedness, 80, block_shift=4, directory=4)
    blocks = list(range(4, 12))
    content = {b: bytes([b & 0xff]) * 0x800 for b in [*blocks, 350]}
    entries = (entry(0, 'BIG', 'DAT', 1, 0x10, [350], wide=True), entry(0, 'BIG', 'DAT', 0, 0x80, blocks, wide=True))
    path = _write(tmp_path, _pcw(spec, entries, content, cylinders=80, sides=2, sidedness=sidedness, block=0x800, directory=4))
    rom = CPCExtendedDSK(path)
    assert isinstance(rom.filesystem, CPMImage)
    assert (rom.filesystem.blocks, rom.filesystem.geometry.block_size, rom.info['filesystem']) == (357, 0x800, 'CP/M (PCW/+3 format)')
    big = _read(rom.filesystem, 'BIG.DAT')
    assert big.size == 0x4000 + 0x10 * 0x80
    assert big.read() == b''.join(bytes([b & 0xff]) * 0x800 for b in [*blocks, 350])[:big.size]


def test_pcw_default_format(tmp_path: Path) -> None:
    '''Disks whose specification is filled with E5 MUST use the 173 KiB single-sided format.'''
    path = _write(tmp_path, _pcw(b'\xe5' * 16, (entry(0, 'F', '', 0, 1, [2]),), {2: b'pcw'}, cylinders=40, sides=1, sidedness=0))
    rom = CPCExtendedDSK(path)
    assert REGISTRY.detect_format(path) == [(GenericExtendedDSK, FormatMatch.FULL_MATCH)]
    assert _read(GenericExtendedDSK(path).filesystem, 'F').read() == b'pcw'.ljust(128, b'\0')
    assert _read(rom.filesystem, 'F').read() == b'pcw'.ljust(128, b'\0')
    assert rom.filesystem is not None and rom.filesystem.geometry.name == 'PCW/+3'


@pytest.mark.parametrize('spec, sides', (
    (_spec(1, 0, 40), 1),
    (_spec(0, 3, 40), 1),
    (_spec(0, 0, 0), 1),
    (_spec(0, 0, 40, sectors=0), 1),
    (_spec(0, 0, 40, shift=4), 1),
    (_spec(0, 0, 40, block_shift=2), 1),
    (_spec(0, 0, 40, block_shift=8), 1),
    (_spec(0, 0, 40, directory=0), 1),
    (_spec(3, 1, 40), 1),
))
def test_pcw_invalid_spec(spec: bytes, sides: int, tmp_path: Path) -> None:
    '''Invalid specifications, and double-sided ones on single-sided images, MUST leave 9-sector disks without a filesystem.'''
    rom = CPCExtendedDSK(_write(tmp_path, _pcw(spec, (), {}, cylinders=40, sides=sides, sidedness=0)))
    assert rom.filesystem is None
    assert 'fs0' not in rom


def test_no_first_sector(tmp_path: Path) -> None:
    '''Disks without sectors on their first track MUST have no filesystem.'''
    path = _write(tmp_path, dsk([None, [(1, bytes(SECTOR))]], extended=True))
    rom = GenericExtendedDSK(path)
    assert REGISTRY.detect_format(path) == [(GenericExtendedDSK, FormatMatch.FULL_MATCH)]
    assert rom.filesystem is None
    assert 'fs0' not in rom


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


@pytest.mark.parametrize('access', (False, True))
def test_sfcb_timestamps(access: bool) -> None:
    '''CP/M Plus Programmer's Guide 2.3.8: SFCBs MUST supply timestamps for each of the preceding three extent-zero entries.'''
    directory = bytearray(b'\xe5' * (2 * BLOCK))
    stamp = (1).to_bytes(2, 'little') + bytes((0x12, 0x34))  # 1978-01-01, 12:34 local time.
    for index in range(3):
        directory[index * 0x20:(index + 1) * 0x20] = entry(0, f'FILE{index}', '', 0, 0, ())
    directory[0x60:0x80] = bytes((0x21,)) + b''.join(stamp + stamp + bytes((0x40, 0)) for _ in range(3)) + b'\0'
    label = bytearray(0x20)
    label[0] = 0x20
    label[0xc] = 0x61 if access else 0x31
    directory[0x80:0xa0] = label
    fs = CPMImage(BytesIO(directory + bytes(2 * BLOCK)), CPMGeometry(name='', tracks=1, sectors=8))
    for file in fs.children.values():
        assert file.metadata['accessed' if access else 'created'] == file.metadata['modified'] == '1978-01-01T12:34:00'
        assert file.metadata['password_mode'] == 0x40
