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

from typing import TYPE_CHECKING
lazy from hashlib import md5
lazy from io import BytesIO

import pytest

from frit.core.formats.nintendo.fds import FDS, FDSFWNES, FDSQD, FDSQDTNES
lazy from frit.core.dat.base import MemoryDatabase
lazy from frit.core.dat.collection import DatabaseCollection
lazy from frit.core.dat.match import MatchKind, MatchSubject
lazy from frit.core.dat.types import DatabaseEntry, EntryItem
lazy from frit.core.formats import REGISTRY
lazy from frit.core.formats.nintendo.fds import FDSFile, FDSImage, FDSSideDirectory, kermit_crc
lazy from frit.core.rom.base import ViewDerivation
lazy from frit.core.rom.fs.access import stat_entry
lazy from frit.core.rom.magnetic.base import MagneticMedia
lazy from frit.core.types.format import FormatMatch
lazy from tests.helpers import canonical_files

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


def qd_side(blocks: Sequence[bytes], *, corrupt: bool = False, tail: bytes = b'') -> bytes:
    data = b''.join(b + (_kermit(b'\x80' + b) ^ int(corrupt)).to_bytes(2, 'little') for b in blocks)
    return (data + tail).ljust(QD_SIDE, b'\0')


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
    cls = FDSFWNES if header else FDS
    assert cls.file_match(path) == FormatMatch.FULL_MATCH
    assert [c.META.id for c, _ in REGISTRY.detect_format(path)] == [cls.META.id]
    rom = cls(path)
    if header:
        assert rom.headers['fwNES Header']['Side Count'].value == 2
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
    assert canonical_files(rom) == ({'.fds': sides} if header else None)
    assert [view.derivations for view in rom.match_views if ViewDerivation.HEADER_REMOVED in view.derivations] == (
        [{ViewDerivation.HEADER_REMOVED}] if header else []
    )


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


@pytest.mark.parametrize(('code', 'name'), ((0, 'PRG'), (1, 'CHR'), (2, 'VRAM'), (255, None)))
def test_file_type_stat(tmp_path: Path, code: int, name: str | None) -> None:
    '''Stat MUST report the raw file type and the name of any recognized type.'''
    blocks = side_blocks(((b'FILE', b'data'),))
    blocks[2] = blocks[2][:-1] + bytes((code,))
    rom = FDS(_write(tmp_path, 'game.fds', fds_side(blocks)))
    details = stat_entry('FILE', _file(_side(rom.filesystem), 'FILE'))
    assert details['file_type'] == code
    assert details['file_type_name'] == name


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
    # The TNES wrapper contains a modified BIOS and must be kept in safe mode.
    assert canonical_files(rom) is None
    sides = next(view for view in rom.match_views if ViewDerivation.HEADER_REMOVED in view.derivations)
    assert sides.header_required
    assert sides.data.read() == qd_side(side_blocks(((b'MAIN', b'abc'),)))


def test_fwnes_matches_dat_without_header(tmp_path: Path) -> None:
    '''A disk with a fwNES header MUST match a DAT that lists its sides, also if a patch is applied, and MUST NOT count as an exact match.'''
    side = fds_side(side_blocks(((b'MAIN', b'abc'),)))
    path = _write(tmp_path, 'game.fds', b'FDS\x1a\x01' + bytes(11) + side)

    def match(rom: FDSFWNES, data: bytes) -> list[MatchKind]:
        item = EntryItem(name='game.fds', size=len(data), hashes=frozendict(md5=md5(data).hexdigest()))
        database = MemoryDatabase((DatabaseEntry(name='game', items=(item,)),))
        return [match.kind for match in DatabaseCollection((database,)).match_subject(MatchSubject(rom), minimum=MatchKind.DERIVED)]

    assert match(FDSFWNES(path), side) == [MatchKind.DERIVED]
    patch = _write(tmp_path, 'fix.ips', b'PATCH' + (len(side) + 15).to_bytes(3, 'big') + b'\0\1x' + b'EOF')
    patched = FDSFWNES(path, patches=(patch,))
    assert match(patched, side[:-1] + b'x') == [MatchKind.DERIVED]
    view = patched.match_views[-1]
    assert view.derivations == {ViewDerivation.HEADER_REMOVED, ViewDerivation.PATCHED}
    assert view.data is patched['disk_sides']
    assert not view.header_required


@pytest.mark.parametrize('source_cls,target_cls', (
    (FDS, FDSFWNES), (FDS, FDSQD),
    (FDSFWNES, FDS), (FDSFWNES, FDSQD),
    (FDSQD, FDS), (FDSQD, FDSFWNES),
    (FDSQDTNES, FDSQD), (FDSQDTNES, FDS), (FDSQDTNES, FDSFWNES),
))
def test_conversion(source_cls: type[FDS | FDSFWNES | FDSQD | FDSQDTNES], target_cls: type[FDS | FDSFWNES | FDSQD], tmp_path: Path) -> None:
    '''Convert two distinct sides, including a hidden file and nonzero bytes following the blocks.'''
    sides = (side_blocks(((b'MAIN', b'abc'), (b'HIDDEN', b'xyz')), count=1), side_blocks((), side=1))
    raw = b''.join(fds_side([*blocks, b'leftover']) for blocks in sides)
    qd = b''.join(qd_side(blocks, tail=b'leftover') for blocks in sides)
    headered = b'FDS\x1a\x02' + bytes(11) + raw
    tnes = b'TNES\x64' + bytes(11) + b'B' * 0x2000 + qd
    images = {FDS: raw, FDSFWNES: headered, FDSQD: qd, FDSQDTNES: tnes}
    source = source_cls(_write(tmp_path, 'input', images[source_cls]))
    stream = source['patched']
    stream.seek(7)
    target = tmp_path / 'output'
    target_cls.convert(source, target)
    assert stream.tell() == 7
    assert target.read_bytes() == images[target_cls]
    with pytest.raises(FileExistsError):
        target_cls.convert(source, target)
    assert target.read_bytes() == images[target_cls]


def test_conversion_failures(tmp_path: Path) -> None:
    '''Fail without creating output when a later side is invalid or would lose data.'''
    target = tmp_path / 'output'
    valid = qd_side(side_blocks(()))
    for second, message in ((bytes(QD_SIDE), 'invalid disk blocks'), (valid[:-1] + b'X', 'does not fit')):
        rom = FDSQD(_write(tmp_path, 'input.qd', valid + second))
        with pytest.raises(ValueError, match=message):
            FDS.convert(rom, target)
        assert not target.exists()


def test_partial_side_conversion(tmp_path: Path) -> None:
    '''A partial final side must not disappear when a header is added.'''
    path = _write(tmp_path, 'partial.fds', fds_side(side_blocks(())) + b'X')
    assert FDS.file_match(path) < FormatMatch.FULL_MATCH
    target = tmp_path / 'headered.fds'
    with pytest.raises(ValueError, match='whole disk sides'):
        FDSFWNES.convert(FDS(path), target)
    assert not target.exists()


def test_fwnes_side_count_limit(tmp_path: Path) -> None:
    '''A side count too large for the fwNES header must fail before the output is created.'''
    path = _write(tmp_path, 'large.fds', fds_side(side_blocks(())))
    with path.open('r+b') as disk:
        disk.truncate(256 * FDS_SIDE)
    target = tmp_path / 'headered.fds'
    with pytest.raises(ValueError, match='255 sides'):
        FDSFWNES.convert(FDS(path), target)
    assert not target.exists()


def test_overfull_qd_blocks(tmp_path: Path) -> None:
    '''A block that exceeds the FDS side capacity must be rejected even if its final bytes are zero.'''
    rom = FDSQD(_write(tmp_path, 'large.qd', qd_side(side_blocks(((b'LARGE', bytes(FDS_SIDE - 74)),)))))
    target = tmp_path / 'small.fds'
    with pytest.raises(ValueError, match='does not fit'):
        FDS.convert(rom, target)
    assert not target.exists()


def test_bad_fwnes_magic(tmp_path: Path) -> None:
    '''A disk information block at offset 16 alone must not identify a fwNES image.'''
    path = _write(tmp_path, 'input.fds', bytes(16) + fds_side(side_blocks(())))
    assert FDSFWNES.file_match(path) < FormatMatch.FULL_MATCH


def test_too_small() -> None:
    '''Images without a whole side MUST be rejected.'''
    with pytest.raises(ValueError):
        FDSImage(BytesIO(bytes(100)), start=0, side_size=FDS_SIDE, crc=False)
