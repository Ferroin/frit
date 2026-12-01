# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the ports of the serial number detection of RetroArch's database scanner.

   Expectations follow detect_system(), intfstream_get_serial(), detect_ps2_game(), detect_psp_game(), and
   detect_wii_game() in RetroArch (tasks/task_database_cue.c), and the handling of ISO files in
   task_database_iterate_start() in RetroArch (tasks/task_database.c).

   https://github.com/libretro/RetroArch/blob/master/tasks/task_database_cue.c
   https://github.com/libretro/RetroArch/blob/master/tasks/task_database.c
'''

from typing import TYPE_CHECKING
lazy import zlib

import pytest

from frit.core.formats._helpers import retroarch
from frit.core.formats._helpers.retroarch import LibRetroBareImage, detect_system, ps2_serial, psp_serial, serial, wii_serial
lazy from frit.core.formats.nintendo import gamecube
lazy from frit.core.formats.sega import dreamcast, mcd, saturn
lazy from frit.core.formats.sony import ps1
lazy from frit.core.formats.sony.ps1 import PlayStationRaw
lazy from tests.core.formats.sony.conftest import Disc, build_track, exe

if TYPE_CHECKING:
    from pathlib import Path


def _at(offset: int, data: bytes, size: int = 0x10000) -> bytes:
    return bytes(offset) + data + bytes(max(0, size - offset - len(data)))


@pytest.mark.parametrize('system, magic, offset', retroarch.MAGIC_NUMBERS)
def test_detect_system(system: str, magic: bytes, offset: int) -> None:
    data = _at(offset, magic)
    # An earlier entry of the table wins, so the zero bytes around each magic number must match no other entry.
    assert detect_system(data) == system


def test_detect_system_none() -> None:
    assert detect_system(bytes(0x10000)) is None
    assert detect_system(b'') is None
    # Only the first 10 bytes of the CD-i magic number are compared, so the byte after them may be anything.
    assert detect_system(b'\0' + b'\xff' * 11) == 'Philips - CD-i'


@pytest.mark.parametrize('text, expected', (
    (b'SLUS_200.01;1', 'SLUS-20001'),
    (b'SLPS_02.261;1', 'SLPS-02261'),
    (b'SCES_12345;1', 'SCES-12345'),
    (b'SLUS_20\x1201;1', 'SLUS-20\x1201'),
    (b'SLUS_200\x12\x12;', 'SLUS-20033'),
    (b'SLUS_ 2 0 0', 'SLUS-20'),
    (b'ROSE_1\0', 'ROSE-1'),
))
def test_ps2_serial(text: bytes, expected: str) -> None:
    assert ps2_serial(b'BOOT2 = cdrom0:\\' + text) == expected


def test_ps2_serial_limits() -> None:
    assert ps2_serial(b'no serial number') is None
    # detect_ps2_game() tries no position in the last 12 bytes of the 600000 it reads, the last of which is a NUL byte.
    assert ps2_serial(_at(600_000 - 13, b'SLUS_20001', 600_000)) == 'SLUS-20001'
    assert ps2_serial(_at(600_000 - 12, b'SLUS_20001', 600_000)) is None
    assert ps2_serial(_at(600_000, b'SLUS_20001', 600_000)) is None


@pytest.mark.parametrize('data, expected', (
    (b'xxULUS-10041|0001', 'ULUS-10041'),
    (b'NPJZ-0001\0', 'NPJZ-0001'),
    (b'ULUS-1004', None),
    (b'ULUS-10041', 'ULUS-10041'),
    (b'ULUS_10041', None),
))
def test_psp_serial(data: bytes, expected: str | None) -> None:
    assert psp_serial(data) == expected


def test_psp_serial_limit() -> None:
    assert psp_serial(_at(300_000 - 10, b'ULUS-10041', 300_010)) == 'ULUS-10041'
    assert psp_serial(_at(300_000 - 9, b'ULUS-10041', 300_010)) is None


@pytest.mark.parametrize('data, expected', (
    (b'RMGE01', 'RMGE01'),
    (b'RMG\0\0\0', 'RMG'),
    (b'\0MGE01', None),
    (b' MGE01', None),
    (b'WBFS' + bytes(0x1fc) + b'RMGP01', 'RMGP01'),
    (b'RVZ\x01' + bytes(0x54) + b'RMGJ01', 'RMGJ01'),
    (b'WIA\x01' + bytes(0x54) + b'RMGK01', 'RMGK01'),
))
def test_wii_serial(data: bytes, expected: str | None) -> None:
    assert wii_serial(data) == expected


def test_serial_sony() -> None:
    ps2 = _at(0x9320, b'PLAYSTATION', 0x10000) + b'SLUS_200.01;1'
    assert serial(ps2, 'Game (Disc 2).iso') == 'SLUS-20001-1'
    assert serial(_at(0x8008, b'PLAYSTATION'), 'Game.iso') is None
    psp = _at(0x8008, b'PSP GAME') + b'ULUS-10041|'
    assert serial(psp, 'Game (Disc 1).iso') == 'ULUS-10041-0'
    boot = b'BOOT = cdrom:\\SLUS_007.12;1'
    ps1_data = _at(0x100, boot, 0x24f8) + b'Sony Computer Entertainment Inc.'
    assert serial(ps1_data, 'Game.iso') == ps1.libretro_serial(ps1_data) == 'SLUS-00712'
    assert serial(_at(0x24f8, b'Sony Computer '), 'Game.iso') is None


def test_serial_nintendo() -> None:
    wii = b'RMGE01' + bytes(0x12) + b'\x5d\x1c\x9e\xa3'
    assert serial(wii, 'Game (Disc B).iso') == 'RMGE01-1'
    assert serial(b'\0' + wii[1:], 'Game.iso') is None
    gc = b'GALE01' + bytes(0x16) + b'\xc2\x33\x9f\x3d'
    assert serial(gc, 'Game.iso') == gamecube.libretro_serial('GALE', 'Game.iso')
    assert serial(gc, 'Game.iso') is not None


@pytest.mark.parametrize('name, magic', (('dreamcast', b'SEGA SEGAKATANA'), ('mcd', b'SEGADISCSYSTEM'), ('saturn', b'SEGA SEGASATURN')))
def test_serial_sega(name: str, magic: bytes, monkeypatch: pytest.MonkeyPatch) -> None:
    module = {'dreamcast': dreamcast, 'mcd': mcd, 'saturn': saturn}[name]
    calls: list[tuple[bytes, str]] = []

    def libretro_serial(data: bytes, name: str) -> str:
        calls.append((data, name))
        return 'T-1'

    monkeypatch.setattr(module, 'libretro_serial', libretro_serial)
    data = _at(0x10, magic)
    assert serial(data, 'Game.iso') == 'T-1'
    assert calls == [(data, 'Game.iso')]


def test_serial_without_one() -> None:
    assert serial(b'\0' + b'\xff' * 10 + b'\0', 'Game (Disc 2).iso') is None
    assert serial(bytes(0x10000), 'Game (Disc 2).iso') is None


def test_bare_image_requires_optical_rom() -> None:
    with pytest.raises(TypeError, match='optical-media'):
        LibRetroBareImage().update(object())  # type: ignore[arg-type]


def test_bare_image_value(tmp_path: Path) -> None:
    '''The ID of a bare image depends only on its extension and stored data.'''
    files = {'SYSTEM.CNF': b'BOOT = cdrom:\\SLUS_007.12;1\n', 'SLUS_007.12': exe(b'example program')}
    data = build_track(Disc(files=files, mode=2))
    for name, expected in (('Game (Disc 2).ISO', 'SLUS-00712-1|serial'), ('Game.bin', f'{zlib.crc32(data):08X}|crc')):
        path = tmp_path / name
        path.write_bytes(data)
        rom = PlayStationRaw(path)
        rom['raw'].seek(7)
        assert rom.hashes['libretro_crc'] == expected
        assert rom['raw'].tell() == 7
