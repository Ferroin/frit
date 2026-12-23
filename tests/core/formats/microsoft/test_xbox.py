# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.formats.microsoft.xbox.

   Disc structure expectations follow the Xbox Development Wiki (https://xboxdevwiki.net/XDVDFS and
   https://xboxdevwiki.net/Xbe), Caustik's .XBE File Format document (http://www.caustik.com/cxbx/download/xbe.htm),
   and extract-xiso (https://github.com/XboxDev/extract-xiso), whose XGD1_LSEEK_OFFSET gives the offset of the game
   partition in whole-disc images. libretro ID expectations follow task_database_xbox_get_serial(), detect_xbox_game(),
   and xbox_title_serial() in RetroArch (tasks/task_database_cue.c) and its XDVDFS reader
   (libretro-common/formats/xdvdfs/xdvdfs.c), and the handling of `.cci` files as 3DS images, identified by the CRC32 of
   the file, in tasks/task_database.c. rcheevos has no Xbox hash. CCI expectations follow Team Resurgent's XboxToolkit.

   No legally redistributable Xbox disc image is available, so all images are synthetic. Whole-disc images are written
   as sparse files, as their game partition starts 0x18300000 bytes into the image.
'''

from functools import cache
from typing import TYPE_CHECKING, cast
lazy import struct
lazy import zlib

lazy from zipfile import ZipFile

import pytest

from tests.xbox_images import GAME_PARTITION, build_cci, build_xbe, build_xiso
lazy import frit.core.formats.microsoft.xbox as xbox

lazy from frit.core.file import open_file
lazy from frit.core.formats.microsoft import MICROSOFT_XBOX, XboxCCI, XboxDisc, XboxISO, XboxXISO
lazy from frit.core.formats.microsoft.xbox import LibRetroXboxSerial, XboxRegion, parse_certificate, title_serial
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom.base import ROMFSImage
lazy from frit.core.rom.fs.xdvdfs import XDVDFSImage
lazy from frit.core.rom.optical.base import OpticalMedia
lazy from frit.core.types.format import FormatMatch, InvalidFormat

if TYPE_CHECKING:
    from pathlib import Path

    from frit.core.rom.base import ROM

@cache
def _xiso() -> bytes:
    return build_xiso()


def _write(path: Path, data: bytes) -> Path:
    path.write_bytes(data)
    return path


@pytest.fixture(scope='module')
def whole_disc(tmp_path_factory: pytest.TempPathFactory) -> Path:
    '''A sparse whole-disc image, with an empty video partition before the game partition.'''
    path = tmp_path_factory.mktemp('xbox') / 'Test Game (USA).iso'
    with path.open('wb') as output:
        output.seek(GAME_PARTITION)
        output.write(_xiso())
    return path


def test_xiso(tmp_path: Path) -> None:
    data = _xiso()
    path = _write(tmp_path / 'Test Game (USA).iso', data)

    assert XboxXISO.file_match(path) is FormatMatch.FULL_MATCH
    assert XboxISO.file_match(path) is FormatMatch.BAD_STRUCTURE
    assert XboxCCI.file_match(path, ignore_extensions=True) is FormatMatch.BAD_STRUCTURE
    assert MICROSOFT_XBOX.file_match(path) is FormatMatch.FULL_MATCH
    assert [fmt for fmt, _ in FORMAT_REGISTRY.detect_format(path)] == [XboxXISO]

    rom = XboxXISO(path)
    assert sorted(rom) == ['data', 'fs0', 'raw', 'track01']
    assert rom['data'].read() == rom['raw'].read() == rom['track01'].read() == data
    assert isinstance(rom['fs0'], XDVDFSImage)
    assert rom['fs0'] is rom.filesystem
    assert rom['fs0'].read() == data
    assert rom.partition_offset == 0
    assert rom.hashes['crc32'] is None
    assert 'crc32' not in rom.hashes.info
    assert 'track01' in rom.hashes.components
    assert rom.media is OpticalMedia.XGD
    assert rom.serial == 'MS-004'
    assert rom.title_id == 0x4d53_0004
    assert rom.title_name == 'Test Game'
    assert rom.regions == (XboxRegion.NORTH_AMERICA,)
    assert rom.disc_regions == {'whole_disc': (rom['track01'],)}
    assert rom.certificate == {
        'size': 0x1d0,
        'timestamp': 0x3c00_0000,
        'title_id': 0x4d53_0004,
        'title_name': 'Test Game',
        'alternate_title_ids': (),
        'allowed_media': 0x8000_0002,
        'game_region': 1,
        'game_ratings': 0xffff_ffff,
        'disk_number': 0,
        'version': 0x102,
    }
    info = rom.info
    assert info['title_id'] == '4D530004'
    assert info['title_name'] == 'Test Game'
    assert info['regions'] == (XboxRegion.NORTH_AMERICA,)
    assert info['partition_offset'] == 0
    assert info['tracks'] == 1
    assert info['serial'] == 'MS-004'
    assert rom.hashes.components['track01']['crc32'] == f'{zlib.crc32(data):08x}'
    assert rom.hashes['retroachievements_hash'] == 'Not Supported'
    assert rom.hashes['libretro_crc'] == 'MS-004|serial'


def test_xiso_extensions(tmp_path: Path) -> None:
    assert XboxXISO.file_match(_write(tmp_path / 'game.xiso', _xiso())) is FormatMatch.FULL_MATCH
    assert XboxXISO.file_match(_write(tmp_path / 'game.img', _xiso())) is FormatMatch.STRUCTURE_MATCH


def test_whole_disc(whole_disc: Path, tmp_path: Path) -> None:
    assert XboxISO.file_match(whole_disc) is FormatMatch.FULL_MATCH
    assert XboxXISO.file_match(whole_disc) is FormatMatch.BAD_STRUCTURE
    assert [fmt for fmt, _ in FORMAT_REGISTRY.detect_format(whole_disc)] == [XboxISO]

    rom = XboxISO(whole_disc)
    assert rom.partition_offset == GAME_PARTITION
    assert rom.serial == 'MS-004'
    assert rom.media is OpticalMedia.XGD
    assert rom['data'].size == GAME_PARTITION + len(_xiso())
    filesystem = rom['fs0']
    assert isinstance(filesystem, ROMFSImage)
    assert filesystem.read() == _xiso()
    assert rom.hashes['libretro_crc'] == 'MS-004|serial'

    # A whole disc converts to the game partition alone, and to a CCI image of the whole disc.
    xiso = tmp_path / 'game.iso'
    XboxXISO.convert(rom, xiso)
    assert xiso.read_bytes() == _xiso()

    cci = tmp_path / 'game.cci'
    XboxCCI.convert(rom, cci)
    converted = XboxCCI(cci)
    assert converted.partition_offset == GAME_PARTITION
    assert converted.hashes['sha1'] == rom.hashes['sha1']

    # The CCI image converts back to the whole disc, and to the game partition.
    back = tmp_path / 'back.iso'
    XboxISO.convert(converted, back)
    assert back.stat().st_size == whole_disc.stat().st_size
    assert XboxISO(back).hashes['sha1'] == rom.hashes['sha1']

    partition = tmp_path / 'partition.iso'
    XboxXISO.convert(converted, partition)
    assert partition.read_bytes() == _xiso()


def test_cci(tmp_path: Path) -> None:
    path = _write(tmp_path / 'Test Game (USA).cci', build_cci(_xiso()))
    assert XboxCCI(path).renamable_files == {path: '.cci'}

    assert XboxCCI.file_match(path) is FormatMatch.FULL_MATCH
    assert MICROSOFT_XBOX.file_match(path) is FormatMatch.FULL_MATCH
    assert XboxXISO.file_match(path, ignore_extensions=True) is FormatMatch.BAD_STRUCTURE

    rom = XboxCCI(path)
    assert sorted(rom) == ['data', 'fs0', 'raw', 'track01']
    assert rom['data'].read() == _xiso()
    assert rom['raw'].read() == path.read_bytes()
    assert rom.partition_offset == 0
    assert rom.serial == 'MS-004'
    assert rom.hashes['crc32'] is None
    assert rom.hashes.components['track01']['crc32'] == f'{zlib.crc32(_xiso()):08x}'
    assert rom.hashes['libretro_crc'] == f'{zlib.crc32(path.read_bytes()):08X}|crc'

    # An image of the game partition cannot be converted to a whole disc.
    with pytest.raises(InvalidFormat, match='only the game partition'):
        XboxISO.convert(rom, tmp_path / 'whole.iso')
    assert not (tmp_path / 'whole.iso').exists()

    xiso = tmp_path / 'out.iso'
    XboxXISO.convert(rom, xiso)
    assert xiso.read_bytes() == _xiso()


def test_xiso_to_cci(tmp_path: Path) -> None:
    rom = XboxXISO(_write(tmp_path / 'game.iso', _xiso()))
    target = tmp_path / 'game.cci'
    XboxCCI.convert(rom, target)

    assert target.read_bytes() == build_cci(_xiso())
    assert XboxISO.convert(rom, tmp_path / 'whole.iso') is NotImplemented


def test_cci_write_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rom = XboxXISO(_write(tmp_path / 'game.iso', _xiso()))

    def fail(*args: object) -> None:
        raise ValueError('CCI image too large for its index')

    monkeypatch.setattr(xbox, 'write_cci', fail)

    with pytest.raises(InvalidFormat, match='too large for its index'):
        XboxCCI.convert(rom, tmp_path / 'game.cci')
    assert not (tmp_path / 'game.cci').exists()


def test_split_cci(tmp_path: Path) -> None:
    '''Split images MUST be read from their first part, joining the following parts found next to it.'''
    data = _xiso()
    middle = len(data) // 2 // 0x800 * 0x800
    first = _write(tmp_path / 'Game.1.cci', build_cci(data[:middle]))
    second = _write(tmp_path / 'Game.2.cci', build_cci(data[middle:]))

    assert XboxCCI.file_match(first) is FormatMatch.FULL_MATCH
    assert XboxCCI.file_match(second) is FormatMatch.BAD_STRUCTURE

    rom = XboxCCI(first)
    assert sorted(rom) == ['data', 'file01', 'fs0', 'raw', 'track01']
    assert rom['file01'].name == 'Game.2.cci'
    assert rom['file01'].read() == second.read_bytes()
    assert rom.primary_path == first
    assert rom.secondary_paths == (second,)
    assert rom.renamable_files == {first: '.1.cci', second: '.2.cci'}
    assert rom['data'].read() == data
    assert rom.hashes['libretro_crc'] == f'{zlib.crc32(first.read_bytes()):08X}|crc'

    with pytest.raises(InvalidFormat, match='first part'):
        XboxCCI(second)

    # Without its second part, the first part alone is truncated, which MUST be noticed despite the cached match.
    second.unlink()
    assert XboxCCI.file_match(first) is FormatMatch.BAD_STRUCTURE
    _write(second, build_cci(data[middle:]))
    assert XboxCCI.file_match(first) is FormatMatch.FULL_MATCH


def test_cci_in_archive(tmp_path: Path) -> None:
    archive = tmp_path / 'game.zip'

    with ZipFile(archive, 'w') as output:
        output.writestr('Game.1.cci', build_cci(_xiso()[:0x1_0800]))
        output.writestr('Game.2.cci', build_cci(_xiso()[0x1_0800:]))

    with open_file(archive / 'Game.1.cci') as opened:
        assert XboxCCI.file_match(opened) is FormatMatch.FULL_MATCH

    rom = XboxCCI(archive / 'Game.1.cci')
    assert rom['data'].read() == _xiso()


def test_xiso_in_archive(tmp_path: Path) -> None:
    archive = tmp_path / 'game.zip'

    with ZipFile(archive, 'w') as output:
        output.writestr('game.iso', _xiso())

    assert FORMAT_REGISTRY.match(XboxXISO, archive) is FormatMatch.FULL_MATCH


@pytest.mark.parametrize(('data', 'message'), [
    (bytes(0x800), 'No XDVDFS volume descriptor found'),
    (build_xiso(b'MZ' + bytes(0x200)), 'default.xbe is not an XBE executable'),
    (build_xiso(b'XB'), 'default.xbe ends early'),
    (build_xiso(build_xbe(size=0x110)), 'default.xbe ends early'),
    (build_xiso(build_xbe(size=0x1c0)), 'default.xbe ends early'),
    (build_xiso(build_xbe(certificate_address=0x100)), 'certificate outside default.xbe'),
    (build_xiso(build_xbe(), extra={b'default.xbe': {}}), 'default.xbe not found'),
    (build_xiso(build_xbe())[:-0x800], 'not a whole number|outside image'),
    (b'', 'Image is empty'),
])
def test_bad_structure(tmp_path: Path, data: bytes, message: str) -> None:
    path = _write(tmp_path / 'bad.iso', data)

    assert XboxXISO.file_match(path) is FormatMatch.BAD_STRUCTURE

    with pytest.raises(InvalidFormat, match=f'not an Xbox game disc image: .*({message})'):
        XboxXISO(path)


def test_unaligned_image(tmp_path: Path) -> None:
    path = _write(tmp_path / 'odd.iso', _xiso() + b'\0')

    with pytest.raises(InvalidFormat, match='whole number of 2048-byte sectors'):
        XboxXISO(path)


def test_name_case_and_regions(tmp_path: Path) -> None:
    xbe = build_xbe(title_id=0x4541_0017, title_name='FIFA', region=0x8000_0006, alternates=(0x4541_0018,), disk_number=1)
    # Renaming the file keeps its place in the tree, which is sorted without regard to ASCII case.
    data = build_xiso(xbe).replace(b'default.xbe', b'Default.Xbe')
    rom = XboxXISO(_write(tmp_path / 'game.iso', data))

    assert rom.serial == 'EA-023'
    assert rom.title_name == 'FIFA'
    assert rom.regions == (XboxRegion.JAPAN, XboxRegion.REST_OF_WORLD, XboxRegion.MANUFACTURING)
    assert rom.certificate['alternate_title_ids'] == (0x4541_0018,)
    assert rom.certificate['disk_number'] == 1


def test_default_xex_prevents_libretro_serial(tmp_path: Path) -> None:
    '''RetroArch reads default.xex in preference to default.xbe, which original Xbox discs do not identify by.'''
    rom = XboxXISO(_write(tmp_path / 'game.iso', build_xiso(extra={b'default.xex': b'XEX2'})))

    assert rom.serial == 'MS-004'
    assert rom.hashes['libretro_crc'] == 'Not Supported'


def test_invalid_title_id(tmp_path: Path) -> None:
    rom = XboxXISO(_write(tmp_path / 'game.iso', build_xiso(build_xbe(title_id=0x6d73_0004))))

    assert rom.serial is None
    assert rom.info['title_id'] == '6D730004'
    assert rom.hashes['libretro_crc'] == 'Not Supported'


@pytest.mark.parametrize(('title_id', 'expected'), [
    (0x4d53_0004, 'MS-004'),
    (0x4541_0017, 'EA-023'),
    (0x3030_ffff, '00-65535'),
    (0x5a39_0000, 'Z9-000'),
    (0x6d53_0004, None),
    (0x4d00_0004, None),
    (0x4d5b_0004, None),
    (0, None),
])
def test_title_serial(title_id: int, expected: str | None) -> None:
    assert title_serial(title_id) == expected


def test_parse_certificate() -> None:
    with pytest.raises(ValueError, match='Truncated XBE certificate'):
        parse_certificate(bytes(0xaf))

    certificate = struct.pack('<III80s64sIIIII', 0x1d0, 0, 1, 'Ä\0junk'.encode('utf-16-le'), bytes(64), 0, 0, 0, 0, 0)
    assert parse_certificate(certificate)['title_name'] == 'Ä'


def test_hash_type_check() -> None:
    with pytest.raises(TypeError):
        LibRetroXboxSerial().update(cast('ROM', object()))


def test_registry_ids() -> None:
    for cls, suffix in ((XboxISO, 'iso'), (XboxXISO, 'xiso'), (XboxCCI, 'cci')):
        assert FORMAT_REGISTRY[f'microsoft-xbox-{suffix}'] is cls
        assert FORMAT_REGISTRY[f'xbox-{suffix}'] is cls

    for alias in ('microsoft-xbox', 'xbox'):
        assert FORMAT_REGISTRY[alias] is MICROSOFT_XBOX


def test_match_opened_file(tmp_path: Path) -> None:
    path = _write(tmp_path / 'game.iso', _xiso())

    with open_file(path) as opened:
        assert XboxXISO.file_match(opened) is FormatMatch.FULL_MATCH
        assert XboxISO.file_match(opened) is FormatMatch.BAD_STRUCTURE


def test_base_load_not_implemented(tmp_path: Path) -> None:
    path = _write(tmp_path / 'game.iso', _xiso())

    with open_file(path) as opened, pytest.raises(NotImplementedError):
        XboxDisc._load(opened)


def test_match_ambiguous_archive(tmp_path: Path) -> None:
    archive = tmp_path / 'ambiguous.zip'

    with ZipFile(archive, 'w') as output:
        output.writestr('a.iso', _xiso())
        output.writestr('b.iso', _xiso())

    assert XboxXISO.file_match(archive) is FormatMatch.UNDETECTABLE
