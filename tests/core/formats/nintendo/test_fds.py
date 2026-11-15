# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for Famicom Disk System images in FDS, QD, and TNES-encapsulated QD formats.

   Structures follow the NESdev Wiki: "FDS disk format" (blocks 1-4, and CRCs computed as
   CRC-16/KERMIT including the 80 byte that ends the preceding gap), "FDS file format"
   (65500-byte sides and the optional fwNES header), "QD file format" (65536-byte sides
   with a CRC after each block), and "TNES" (mapper 100, an 8 KiB BIOS, then QD sides):
   https://www.nesdev.org/wiki/FDS_disk_format, https://www.nesdev.org/wiki/FDS_file_format,
   https://www.nesdev.org/wiki/QD_file_format, https://www.nesdev.org/wiki/TNES.
   The CRC algorithm was also checked by converting real FDS dumps to QD and comparing
   the results with the CRC-32 values of the corresponding No-Intro QD dumps.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.formats',
    'frit.core.formats.nintendo.fds',
    'frit.core.rom.magnetic',
    'frit.core.types.format',
    'hashlib',
    'io',
    'pytest',
    'typing',
)

from hashlib import md5
from io import BytesIO
from typing import TYPE_CHECKING

import pytest

from frit.core.formats import REGISTRY
from frit.core.formats.nintendo.fds import FDS, FDSQD, FDSQDTNES, FDSFile, FDSImage, FDSSideDirectory, kermit_crc
from frit.core.rom.magnetic import MagneticMedia
from frit.core.types.format import FormatMatch

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path
    from typing import Final

FDS_SIDE: Final = 65500
QD_SIDE: Final = 0x10000


def disk_info(*, name: bytes = b'TST', side: int = 0, disk: int = 0) -> bytes:
    info = bytearray(0x38)
    info[0:0xf] = b'\x01*NINTENDO-HVC*'
    info[0xf] = 0xa4
    info[0x10:0x13] = name
    info[0x13] = 0x20
    info[0x15:0x17] = bytes((side, disk))
    info[0x1f:0x22] = bytes((0x61, 0x07, 0x23))
    info[0x22] = 0x49
    return bytes(info)


def side_blocks(files: Sequence[tuple[bytes, bytes]], *, count: int | None = None, name: bytes = b'TST', side: int = 0) -> list[bytes]:
    blocks = [disk_info(name=name, side=side), bytes((2, len(files) if count is None else count))]
    for number, (name, data) in enumerate(files):
        blocks.append(bytes((3, number, number)) + name.ljust(8) + (0x6000).to_bytes(2, 'little') + len(data).to_bytes(2, 'little') + b'\0')
        blocks.append(b'\x04' + data)
    return blocks


def fds_side(blocks: Sequence[bytes]) -> bytes:
    return b''.join(blocks).ljust(FDS_SIDE, b'\0')


def qd_side(blocks: Sequence[bytes], *, corrupt: bool = False) -> bytes:
    data = b''.join(b + (kermit_crc(b) ^ int(corrupt)).to_bytes(2, 'little') for b in blocks)
    return data.ljust(QD_SIDE, b'\0')


def _write(tmp_path: Path, name: str, data: bytes) -> Path:
    path = tmp_path / name
    path.write_bytes(data)
    return path


def _side(fs: FDSImage | None, index: int = 1) -> FDSSideDirectory:
    assert fs is not None
    side = fs.children[f'side{index:02}']
    assert isinstance(side, FDSSideDirectory)
    return side


def _file(side: FDSSideDirectory, name: str) -> FDSFile:
    node = side.children[name]
    assert isinstance(node, FDSFile)
    return node


def _kermit(data: bytes) -> int:
    '''Reference CRC-16/KERMIT: reflected polynomial 0x1021 (0x8408), initial value and final XOR 0.'''
    crc = 0
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0x8408 if crc & 1 else crc >> 1
    return crc


def test_kermit_crc() -> None:
    '''Block CRCs MUST be CRC-16/KERMIT of the block preceded by the 80 byte that ends the gap.'''
    assert _kermit(b'123456789') == 0x2189
    assert kermit_crc(b'\x02\x05') == _kermit(b'\x80\x02\x05')


@pytest.mark.parametrize('header', (False, True))
def test_fds(header: bool, tmp_path: Path) -> None:
    '''FDS images MUST be detected with or without a fwNES header, and expose the files of each side.'''
    sides = fds_side(side_blocks(((b'KYODAKU-', b'k' * 224), (b'MAIN', b'm' * 10)), name=b'ABC')) \
        + fds_side(side_blocks(((b'DATA', b'd'),), side=1))
    data = (b'FDS\x1a\x02' + bytes(11) if header else b'') + sides
    path = _write(tmp_path, 'game.fds', data)
    assert FDS.file_match(path) == FormatMatch.FULL_MATCH
    assert [c.META.id for c, _ in REGISTRY.detect_format(path)] == ['nintendo-fds']
    rom = FDS(path)
    info = rom.headers['FDS Disk Information Block']
    assert (info.offset, info['Game Name'].value, info['Side'].value, info['Manufacturing Date'].value) == \
        (16 if header else 0, 'ABC', 'A', '61-07-23')
    assert (rom.media, rom.info['sides'], rom.info['files'], rom.info['bad_block_crcs']) == (MagneticMedia.QUICK_DISK, 2, 3, None)
    assert rom['fs0'] is rom['data'] is rom.filesystem
    main = _file(_side(rom.filesystem), 'MAIN')
    assert main.read() == b'm' * 10
    assert (main.entry.address, main.entry.size, main.entry.hidden, main.fs_image) == (0x6000, 10, False, rom.filesystem)
    assert _file(_side(rom.filesystem, 2), 'DATA').read() == b'd'
    assert rom.filesystem is not None and rom.filesystem.fs_image is rom.filesystem
    assert rom.hashes['retroachievements_hash'] == md5(sides).hexdigest()


def test_side_b_info(tmp_path: Path) -> None:
    '''The side number MUST be reported as a letter.'''
    rom = FDS(_write(tmp_path, 'b.fds', fds_side(side_blocks((), side=1))))
    assert rom.headers['FDS Disk Information Block']['Side'].value == 'B'


def test_names_and_hidden_files(tmp_path: Path) -> None:
    '''Empty and repeated names MUST be made unique, and files beyond the file amount MUST be exposed as hidden.'''
    side = side_blocks(((b'SAME', b'1'), (b'SAME', b'2'), (b'', b'3'), (b'HIDDEN', b'4')), count=3)
    rom = FDS(_write(tmp_path, 'game.fds', fds_side(side)))
    directory = _side(rom.filesystem)
    assert list(directory.children) == ['SAME', 'SAME~1', '~2', 'HIDDEN']
    assert _file(directory, 'HIDDEN').entry.hidden


def test_hidden_header_without_data(tmp_path: Path) -> None:
    '''A trailing hidden file header without its data block MUST be ignored.'''
    side = side_blocks(((b'A', b'a'),))
    side.append(bytes((3, 1, 1)) + b'GHOST'.ljust(8) + bytes(5))
    rom = FDS(_write(tmp_path, 'game.fds', fds_side(side)))
    assert list(_side(rom.filesystem).children) == ['A']


@pytest.mark.parametrize('blocks', (
    lambda: side_blocks(((b'A', b'a'),), count=2),
    lambda: [*side_blocks(((b'A', b'a'),))[:3], b'\x05'],
    lambda: [disk_info(), b'\x05\x00'],
    lambda: [disk_info()[:5] + b'X' + disk_info()[6:]],
))
def test_invalid_sides(blocks: object, tmp_path: Path) -> None:
    '''Sides with missing files, missing or wrong blocks, or a damaged verification string MUST leave the image without a filesystem.'''
    assert callable(blocks)
    data = fds_side(side_blocks(())) + fds_side(blocks())
    rom = FDS(_write(tmp_path, 'game.fds', data))
    assert (rom.filesystem, rom.info['sides'], rom.info['files']) == (None, 0, 0)


def test_qd(tmp_path: Path) -> None:
    '''QD images MUST be detected, and their block CRCs checked.'''
    data = qd_side(side_blocks(((b'MAIN', b'abc'),))) + qd_side(side_blocks(((b'X', b'y'),)), corrupt=True)
    path = _write(tmp_path, 'game.qd', data)
    assert FDSQD.file_match(path) == FormatMatch.FULL_MATCH
    assert [c.META.id for c, _ in REGISTRY.detect_format(path)] == ['nintendo-fds-qd']
    rom = FDSQD(path)
    assert (rom.info['sides'], rom.info['bad_block_crcs']) == (2, 4)
    assert _file(_side(rom.filesystem), 'MAIN').read() == b'abc'


def test_tnes_qd(tmp_path: Path) -> None:
    '''TNES images with mapper 100 MUST be detected as encapsulated QD images.'''
    header = b'TNES\x64' + bytes(5) + b'\x02\x00' + bytes(4)
    path = _write(tmp_path, 'game.qd', header + bytes(0x2000) + qd_side(side_blocks(((b'MAIN', b'abc'),))))
    assert FDSQDTNES.file_match(path) == FormatMatch.FULL_MATCH
    assert [c.META.id for c, _ in REGISTRY.detect_format(path)] == ['nintendo-fds-qd-tnes']
    rom = FDSQDTNES(path)
    assert rom.headers['TNES FDS Header']['FDS Info'].value == 2
    assert _file(_side(rom.filesystem), 'MAIN').read() == b'abc'
    assert rom.info['bad_block_crcs'] == 0
    cartridge = _write(tmp_path, 'cart.qd', b'TNES\x01' + bytes(11) + bytes(0x2000) + qd_side(side_blocks(())))
    assert FDSQDTNES.file_match(cartridge) == FormatMatch.BAD_STRUCTURE


def test_too_small() -> None:
    '''Images without a whole side MUST be rejected.'''
    with pytest.raises(ValueError):
        FDSImage(BytesIO(bytes(100)), start=0, side_size=FDS_SIDE, crc=False)
