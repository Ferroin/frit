# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Builders for synthetic Sega Mega CD, Saturn, and Dreamcast disc images.

   The Mega CD boot sector follows the Sega `Mega-CD Disc Format Specifications` (version 2.00, February 1992): the system
   ID layout of figure A-2 and appendix 2, and the disc ID layout of figure A-3 and appendix 3, in sector 0 of a
   Mode 1 track 1 (sections 3-1 and 3-2). The filesystem follows ECMA-119 (ISO 9660), starting at sector 16 as in
   figure 3-1. The Saturn system ID follows table 4.2 of the Sega Saturn `DISC format standard specifications`
   (`Boot system` chapter), at the start of a Mode 1 track 1 (`DISC physical format` chapter). Raw sectors follow
   ECMA-130 section 14 for the sync pattern and Mode 1 header. EDC and ECC bytes are left zeroed, since nothing
   under test reads them.

   build_track() with its default arguments, written by the `write_disc` fixture with one audio track of
   `AUDIO_SECTORS` sectors of the byte 0x5a, is the source of tests/data/mcd-synthetic.chd, and the same with
   `saturn_boot_sector()` as the boot sector is the source of tests/data/saturn-synthetic.chd (see tests/data/mcd.md
   and tests/data/saturn.md).

   The Dreamcast system ID follows the description of IP0000.BIN in Marcus Comstedt's Dreamcast programming notes
   (https://mc.pp.se/dc/ip0000.bin.html), including the checksum in the device information, at the start of both
   track 1 and track 3, which is the first track of the high-density area at logical block address 45000. The
   filesystems of both areas follow ECMA-119, with the locations of extents counted from the start of the disc.
   GDI sheets follow the syntax read by parse_gdi() in MAME (src/lib/util/cdrom.cpp), and CUE sheets for GD-ROMs
   the `REM SINGLE-DENSITY AREA` and `REM HIGH-DENSITY AREA` remarks used by Redump and chdman.

   dreamcast_tracks() with its default arguments, written by the `write_gdi` fixture, is the source of
   tests/data/dreamcast-synthetic.chd (see tests/data/dreamcast.md).
'''

from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Protocol, Self

import pytest

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

BLOCK: Final = 0x800
RAW_SECTOR: Final = 2352
SYNC: Final = b'\x00' + b'\xff' * 10 + b'\x00'
AUDIO_SECTORS: Final = 4
FILE_DATA: Final = b'MEGA CD FILE\n' * 10
HIGH_DENSITY_LBA: Final = 45000
WARNING_DATA: Final = b'THIS DISC IS FOR USE ONLY ON A DREAMCAST\n'
BOOT_DATA: Final = bytes(range(256)) * 12


@dataclass(slots=True, kw_only=True, frozen=True)
class BootSector:
    '''The fields of a boot sector, with the values described in appendices 2 and 3.'''
    identifier: bytes = b'SEGADISCSYSTEM  '
    volume_name: bytes = b'SYNTHETIC'
    volume_version: int = 0x0100
    system_name: bytes = b'SYNTHSYS'
    system_version: int = 0x0100
    hardware: bytes = b'SEGA MEGA DRIVE'
    copyright: bytes = b'(C)SEGA 1992.FEB'
    domestic_title: bytes = b'SYNTHETIC DISC'
    overseas_title: bytes = b'SYNTHETIC DISC'
    product_code: bytes = b'GM T-12345 -00'
    io_support: bytes = b'J'
    regions: bytes = b'JUE'


def _field(value: bytes, size: int) -> bytes:
    '''Pad a text field with spaces, as appendix 3 requires for open addresses.'''
    return value.ljust(size, b' ')


def boot_sector(fields: BootSector = BootSector()) -> bytes:
    '''Build sector 0 of track 1: the system ID, the disc ID, and an initial program area filled with 0x4e.'''
    data = bytearray(BLOCK)
    data[0:0x10] = _field(fields.identifier, 0x10)
    data[0x10:0x1b] = _field(fields.volume_name, 0xb)
    data[0x1c:0x1e] = fields.volume_version.to_bytes(2, 'big')
    data[0x1e:0x20] = (1).to_bytes(2, 'big')
    data[0x20:0x2b] = _field(fields.system_name, 0xb)
    data[0x2c:0x2e] = fields.system_version.to_bytes(2, 'big')
    # Initial program at $200 with the usual size of $600, and system program at sector 2 with the usual size of $7800.
    for offset, value in ((0x30, 0x200), (0x34, 0x600), (0x38, 0), (0x3c, 0), (0x40, 0x1000), (0x44, 0x7800), (0x48, 0), (0x4c, 0)):
        data[offset:offset + 4] = value.to_bytes(4, 'big')
    data[0x50:0x100] = b' ' * 0xb0
    data[0x100:0x110] = _field(fields.hardware, 0x10)
    data[0x110:0x120] = _field(fields.copyright, 0x10)
    data[0x120:0x150] = _field(fields.domestic_title, 0x30)
    data[0x150:0x180] = _field(fields.overseas_title, 0x30)
    data[0x180:0x190] = _field(fields.product_code, 0x10)
    data[0x190:0x1a0] = _field(fields.io_support, 0x10)
    data[0x1a0:0x1f0] = b' ' * 0x50
    data[0x1f0:0x200] = _field(fields.regions, 0x10)
    data[0x200:BLOCK] = b'\x4e' * (BLOCK - 0x200)
    return bytes(data)


@dataclass(slots=True, kw_only=True, frozen=True)
class SaturnSystemID:
    '''The fields of a Saturn system ID, with the values described for table 4.2.'''
    hardware_identifier: bytes = b'SEGA SEGASATURN '
    maker_id: bytes = b'SEGA TP T-999'
    product_number: bytes = b'T-99901G'
    version: bytes = b'V1.000'
    release_date: bytes = b'19940912'
    device_information: bytes = b'CD-1/1'
    area_symbols: bytes = b'JTUE'
    peripherals: bytes = b'JM'
    game_name: bytes = b'TITLE1/TITLE2'


def saturn_boot_sector(fields: SaturnSystemID = SaturnSystemID()) -> bytes:
    '''Build sector 0 of track 1: the system ID, followed by security code filler of 0x5e.'''
    data = bytearray(b'\x5e' * BLOCK)
    data[0:0x10] = _field(fields.hardware_identifier, 0x10)
    data[0x10:0x20] = _field(fields.maker_id, 0x10)
    data[0x20:0x2a] = _field(fields.product_number, 0xa)
    data[0x2a:0x30] = _field(fields.version, 0x6)
    data[0x30:0x38] = _field(fields.release_date, 0x8)
    data[0x38:0x40] = _field(fields.device_information, 0x8)
    data[0x40:0x50] = _field(fields.area_symbols, 0x10)
    data[0x50:0x60] = _field(fields.peripherals, 0x10)
    data[0x60:0xd0] = _field(fields.game_name, 0x70)
    data[0xd0:0x100] = bytes(0x30)
    # IP size of $1000, default stacks, and a first read of $8000 bytes to $6010000.
    for offset, value in ((0xe0, 0x1000), (0xf0, 0x0601_0000), (0xf4, 0x8000)):
        data[offset:offset + 4] = value.to_bytes(4, 'big')
    return bytes(data)


def _both(value: int, width: int = 4) -> bytes:
    '''ECMA-119 7.2.3 and 7.3.3: both-byte-order integers.'''
    return value.to_bytes(width, 'little') + value.to_bytes(width, 'big')


def _record(name: bytes, sector: int, size: int, *, directory: bool = False) -> bytes:
    '''ECMA-119 9.1: a directory record, padded to an even length.'''
    data = bytearray(0x21)
    data[2:0xa] = _both(sector)
    data[0xa:0x12] = _both(size)
    data[0x19] = 2 if directory else 0
    data[0x1c:0x20] = _both(1, 2)
    data[0x20] = len(name)
    data += name

    if len(data) % 2:
        data += b'\0'

    data[0] = len(data)
    return bytes(data)


def user_data(fields: BootSector = BootSector(), *, filesystem: bool = True, sector0: bytes | None = None) -> list[bytes]:
    '''The 2048-byte user data of each sector of track 1.

       Sector 0 is the Mega CD boot sector for `fields`, or `sector0` when given.
       Sectors 1 to 15 hold system program data. With `filesystem`, sector 16 holds an ISO 9660 primary volume
       descriptor, sector 17 the set terminator, sector 18 the root directory, and sector 19 the file `FILE.TXT`.'''
    sectors = [boot_sector(fields) if sector0 is None else sector0] + [bytes((index,)) * BLOCK for index in range(1, 16)]

    if not filesystem:
        return sectors + [bytes(BLOCK) for _ in range(4)]

    pvd = bytearray(BLOCK)
    pvd[0:7] = b'\x01CD001\x01'
    pvd[8:0x28] = b'MEGA_CD'.ljust(32)
    pvd[0x28:0x48] = b'SYNTHETIC'.ljust(32)
    pvd[0x50:0x58] = _both(20)
    pvd[0x78:0x7c] = _both(1, 2)
    pvd[0x7c:0x80] = _both(1, 2)
    pvd[0x80:0x84] = _both(BLOCK, 2)
    pvd[0x9c:0xbe] = _record(b'\0', 18, BLOCK, directory=True)
    terminator = b'\xffCD001\x01'.ljust(BLOCK, b'\0')
    root = _record(b'\0', 18, BLOCK, directory=True) + _record(b'\1', 18, BLOCK, directory=True)
    root += _record(b'FILE.TXT;1', 19, len(FILE_DATA))

    return sectors + [bytes(pvd), terminator, root.ljust(BLOCK, b'\0'), FILE_DATA.ljust(BLOCK, b'\0')]


def raw_sector(lba: int, data: bytes) -> bytes:
    '''A raw Mode 1 sector holding the given user data.'''
    address = lba + 150
    minute, second, frame = address // 4500, address // 75 % 60, address % 75
    header = bytes(int(str(value), 16) for value in (minute, second, frame)) + b'\x01'
    return SYNC + header + data + bytes(288)


def build_track(
    fields: BootSector = BootSector(),
    *,
    filesystem: bool = True,
    raw: bool = True,
    sector0: bytes | None = None,
) -> bytes:
    '''Build the image of track 1, with raw 2352-byte sectors, or with 2048-byte sectors if not `raw`.

       Sector 0 is as described for user_data().'''
    sectors = user_data(fields, filesystem=filesystem, sector0=sector0)

    if not raw:
        return b''.join(sectors)

    return b''.join(raw_sector(lba, data) for lba, data in enumerate(sectors))


@dataclass(slots=True, kw_only=True, frozen=True)
class DreamcastSystemID:
    '''The fields of a Dreamcast system ID, with the values described for IP0000.BIN.

       `discs` is the part of the device information following the checksum.'''
    hardware_identifier: bytes = b'SEGA SEGAKATANA '
    maker_id: bytes = b'SEGA ENTERPRISES'
    discs: bytes = b'GD-ROM1/1'
    area_symbols: bytes = b'JUE'
    peripherals: bytes = b'E000F10'
    product_number: bytes = b'T12345N'
    version: bytes = b'V1.000'
    release_date: bytes = b'19990909'
    boot_file: bytes = b'1ST_READ.BIN'
    producer: bytes = b'SYNTHETIC'
    title: bytes = b'SYNTHETIC DISC'


def dreamcast_checksum(data: bytes) -> int:
    '''The checksum of the product number and version, as described for the device information of IP0000.BIN.'''
    value = 0xffff

    for byte in data:
        value ^= byte << 8

        for _ in range(8):
            value = (value << 1) ^ 4129 if value & 0x8000 else value << 1

    return value & 0xffff


def dreamcast_boot_sector(fields: DreamcastSystemID = DreamcastSystemID()) -> bytes:
    '''Build sector 0 of tracks 1 and 3: the system ID, followed by bootstrap filler of 0x5e.'''
    data = bytearray(b'\x5e' * BLOCK)
    product = _field(fields.product_number, 0xa) + _field(fields.version, 0x6)
    data[0:0x10] = _field(fields.hardware_identifier, 0x10)
    data[0x10:0x20] = _field(fields.maker_id, 0x10)
    data[0x20:0x30] = _field(f'{dreamcast_checksum(product):04X} '.encode() + fields.discs, 0x10)
    data[0x30:0x38] = _field(fields.area_symbols, 0x8)
    data[0x38:0x40] = _field(fields.peripherals, 0x8)
    data[0x40:0x50] = product
    data[0x50:0x60] = _field(fields.release_date, 0x10)
    data[0x60:0x70] = _field(fields.boot_file, 0x10)
    data[0x70:0x80] = _field(fields.producer, 0x10)
    data[0x80:0x100] = _field(fields.title, 0x80)
    return bytes(data)


def directory_records(files: Sequence[tuple[bytes, int, int]], directories: Sequence[tuple[bytes, int, int]] = ()) -> bytes:
    '''Directory records for the name, sector of the disc, and size of each of the given files and directories.'''
    records = [_record(name, sector, size) for name, sector, size in files]
    return b''.join(records + [_record(name, sector, size, directory=True) for name, sector, size in directories])


def volume_sectors(
    root: int,
    files: Sequence[tuple[bytes, int, int]],
    directories: Sequence[tuple[bytes, int, int]] = (),
    *,
    root_size: int = BLOCK,
) -> list[bytes]:
    '''Sectors 16 to 18 of a session whose root directory is at sector `root` of the disc.

       These are an ISO 9660 primary volume descriptor, the set terminator, and the first sector of the root
       directory, which has a recorded size of `root_size` and holds the records described for
       directory_records().'''
    pvd = bytearray(BLOCK)
    pvd[0:7] = b'\x01CD001\x01'
    pvd[8:0x28] = b'SEGA SEGAKATANA'.ljust(32)
    pvd[0x28:0x48] = b'SYNTHETIC'.ljust(32)
    pvd[0x50:0x58] = _both(root + 1)
    pvd[0x78:0x7c] = _both(1, 2)
    pvd[0x7c:0x80] = _both(1, 2)
    pvd[0x80:0x84] = _both(BLOCK, 2)
    pvd[0x9c:0xbe] = _record(b'\0', root, root_size, directory=True)
    directory = directory_records((), ((b'\0', root, root_size), (b'\1', root, root_size))) + directory_records(files, directories)

    return [bytes(pvd), b'\xffCD001\x01'.ljust(BLOCK, b'\0'), directory.ljust(BLOCK, b'\0')]


@dataclass(slots=True, kw_only=True, frozen=True)
class GDTrack:
    '''A track of a GD-ROM: its CUE mode, the logical block address of its data, its data, and the number of pregap sectors before it.'''
    mode: str
    lba: int
    data: bytes
    pregap: int = 0


def _data_track(lba: int, sectors: Sequence[bytes], *, raw: bool, pregap: int = 0) -> GDTrack:
    '''Build a Mode 1 data track from the user data of its sectors.'''
    if raw:
        return GDTrack(mode='MODE1/2352', lba=lba, data=b''.join(raw_sector(lba + index, data) for index, data in enumerate(sectors)), pregap=pregap)

    return GDTrack(mode='MODE1/2048', lba=lba, data=b''.join(sectors), pregap=pregap)


def _sectors(data: bytes) -> list[bytes]:
    '''Split file data into sectors, padding the last one.'''
    return [data[offset:offset + BLOCK].ljust(BLOCK, b'\0') for offset in range(0, max(len(data), 1), BLOCK)]


def dreamcast_tracks(
    fields: DreamcastSystemID = DreamcastSystemID(),
    *,
    filesystem: bool = True,
    raw: bool = True,
    split: bool = True,
    pregap: int = 0,
    boot_name: bytes = b'1ST_READ.BIN;1',
    boot_data: bytes = BOOT_DATA,
    boot_size: int | None = None,
) -> tuple[GDTrack, ...]:
    '''Build the tracks of a GD-ROM.

       Track 1 holds the system ID for `fields`, 15 sectors of bootstrap data, and a filesystem holding the file
       `WARNING.TXT`. Track 2 is an audio track of `AUDIO_SECTORS` sectors of the byte 0x5a. Track 3, at the start
       of the high-density area, holds the same system ID and bootstrap data, and with `filesystem`, a filesystem
       holding a file named `boot_name` with a recorded size of `boot_size`, which defaults to the size of
       `boot_data`. With `split`, track 3 is 20 sectors long, track 4 is an audio track like track 2, and track 5
       is a data track holding `boot_data`. Otherwise, `boot_data` follows the root directory in track 3, which is
       the last track. Tracks 4 and 5 are each preceded by `pregap` sectors that belong to no track. Data tracks
       have raw 2352-byte sectors, or 2048-byte sectors if not `raw`.'''
    system = [dreamcast_boot_sector(fields)] + [bytes((index,)) * BLOCK for index in range(1, 16)]
    audio = b'\x5a' * RAW_SECTOR * AUDIO_SECTORS
    first = system + volume_sectors(18, ((b'WARNING.TXT;1', 19, len(WARNING_DATA)),)) + _sectors(WARNING_DATA)
    tracks = [_data_track(0, first, raw=raw), GDTrack(mode='AUDIO', lba=len(first), data=audio)]
    audio_lba = HIGH_DENSITY_LBA + 20 + pregap
    boot_lba = audio_lba + AUDIO_SECTORS + pregap if split else HIGH_DENSITY_LBA + 19
    size = len(boot_data) if boot_size is None else boot_size
    volume = volume_sectors(HIGH_DENSITY_LBA + 18, ((boot_name, boot_lba, size),)) if filesystem else [bytes(BLOCK)] * 3

    if not split:
        return (*tracks, _data_track(HIGH_DENSITY_LBA, system + volume + _sectors(boot_data), raw=raw))

    return (
        *tracks,
        _data_track(HIGH_DENSITY_LBA, system + volume + [bytes(BLOCK)], raw=raw),
        GDTrack(mode='AUDIO', lba=audio_lba, data=audio, pregap=pregap),
        _data_track(boot_lba, _sectors(boot_data), raw=raw, pregap=pregap),
    )


class DiscWriter(Protocol):
    __slots__ = ()

    def __call__(
        self: Self,
        tracks: Sequence[tuple[str, bytes]],
        /, *,
        name: str = 'disc',
        separate: bool = False,
    ) -> Path: ...


@pytest.fixture
def write_disc(tmp_path: Path) -> DiscWriter:
    '''Write a BIN/CUE image from (track type, data) pairs and return the path of the CUE sheet.

       With `separate`, each track is stored in its own BIN file, otherwise all tracks are stored in one BIN file.'''
    def write(tracks: Sequence[tuple[str, bytes]], /, *, name: str = 'disc', separate: bool = False) -> Path:
        lines = []
        offset = 0

        if not separate:
            lines.append(f'FILE "{name}.bin" BINARY')
            (tmp_path / f'{name}.bin').write_bytes(b''.join(data for _, data in tracks))

        for number, (mode, data) in enumerate(tracks, 1):
            if separate:
                file_name = f'{name} (Track {number}).bin'
                (tmp_path / file_name).write_bytes(data)
                lines.append(f'FILE "{file_name}" BINARY')
                offset = 0

            frames = offset // (BLOCK if mode == 'MODE1/2048' else RAW_SECTOR)
            lines += [f'  TRACK {number:02} {mode}', f'    INDEX 01 {frames // 4500:02}:{frames // 75 % 60:02}:{frames % 75:02}']
            offset += len(data)

        cue = tmp_path / f'{name}.cue'
        cue.write_text('\n'.join(lines) + '\n')
        return cue

    return write


class GDWriter(Protocol):
    __slots__ = ()

    def __call__(self: Self, tracks: Sequence[GDTrack], /, *, name: str = 'disc') -> Path: ...


def _msf(frames: int) -> str:
    return f'{frames // 4500:02}:{frames // 75 % 60:02}:{frames % 75:02}'


@pytest.fixture
def write_gdi(tmp_path: Path) -> GDWriter:
    '''Write a GDI image from the tracks of a GD-ROM and return the path of the GDI sheet.

       Each track is stored in its own file, named after the sheet and the track number, with the extension `.raw`
       for audio tracks and `.bin` for data tracks.'''
    def write(tracks: Sequence[GDTrack], /, *, name: str = 'disc') -> Path:
        lines = [str(len(tracks))]

        for number, track in enumerate(tracks, 1):
            audio = track.mode == 'AUDIO'
            file_name = f'{name}{number:02}.{"raw" if audio else "bin"}'
            (tmp_path / file_name).write_bytes(track.data)
            lines.append(f'{number} {track.lba} {0 if audio else 4} {BLOCK if track.mode == "MODE1/2048" else RAW_SECTOR} "{file_name}" 0')

        gdi = tmp_path / f'{name}.gdi'
        gdi.write_text('\n'.join(lines) + '\n')
        return gdi

    return write


@pytest.fixture
def write_gd_cue(tmp_path: Path) -> GDWriter:
    '''Write a BIN/CUE image from the tracks of a GD-ROM, as Redump describes them, and return the path of the CUE sheet.

       Each track is stored in its own file, which starts with the pregap of the track, filled with zero bytes.
       The areas are marked with remarks, and tracks are assumed to follow each other within each area.'''
    def write(tracks: Sequence[GDTrack], /, *, name: str = 'disc') -> Path:
        lines = ['REM SINGLE-DENSITY AREA']

        for number, track in enumerate(tracks, 1):
            if track.lba - track.pregap == HIGH_DENSITY_LBA:
                lines.append('REM HIGH-DENSITY AREA')

            file_name = f'{name} (Track {number}).bin'
            sector_size = BLOCK if track.mode == 'MODE1/2048' else RAW_SECTOR
            (tmp_path / file_name).write_bytes(bytes(track.pregap * sector_size) + track.data)
            lines += [f'FILE "{file_name}" BINARY', f'  TRACK {number:02} {track.mode}']

            if track.pregap:
                lines.append('    INDEX 00 00:00:00')

            lines.append(f'    INDEX 01 {_msf(track.pregap)}')

        cue = tmp_path / f'{name}.cue'
        cue.write_text('\n'.join(lines) + '\n')
        return cue

    return write


_TOC_MODES: Final = frozendict({'MODE1/2352': 'MODE1_RAW', 'MODE1/2048': 'MODE1', 'AUDIO': 'AUDIO'})


@pytest.fixture
def write_gd_toc(tmp_path: Path) -> GDWriter:
    '''Write a cdrdao TOC file from the tracks of a GD-ROM and return its path.

       Each track is stored in its own file without its pregap, which is given as a `PREGAP` statement. Audio tracks
       hold little-endian PCM, so they are given the `SWAP` modifier. The high-density area is marked with the
       `// HIGH-DENSITY AREA` comment that cdrdao writes for GD-ROMs.'''
    def write(tracks: Sequence[GDTrack], /, *, name: str = 'disc') -> Path:
        lines = ['CD_ROM']

        for number, track in enumerate(tracks, 1):
            if track.lba - track.pregap == HIGH_DENSITY_LBA:
                lines.append('// HIGH-DENSITY AREA')

            file_name = f'{name}-toc{number:02}.bin'
            (tmp_path / file_name).write_bytes(track.data)
            lines.append(f'TRACK {_TOC_MODES[track.mode]}')
            if track.pregap:
                lines.append(f'PREGAP {_msf(track.pregap)}')
            if track.mode == 'AUDIO':
                lines.append(f'AUDIOFILE "{file_name}" SWAP 0')
            else:
                lines.append(f'DATAFILE "{file_name}"')

        toc = tmp_path / f'{name}.toc'
        toc.write_text('\n'.join(lines) + '\n')
        return toc

    return write
