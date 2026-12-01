# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Arduboy packages are ZIP archives that describe a game and its programs in a file named info.json.

   The file info.json, its list `binaries`, and the keys `title`, `filename`, `device`, `flashdata`, and
   `flashsave`, as read by the Ardens emulator:
   https://github.com/tiberiusbrown/Ardens/blob/master/src/absim_load_file.cpp

   The other keys of the description are those found in published packages. The choice between the Arduboy and
   the Arduboy FX by the presence of flash memory data is not a documented property of the format, so its tests
   are based on the implementation.

   RetroAchievements identifies packages by the MD5 of the lower case name, CRC32, and size of each file in the
   archive whose name ends with .hex or .bin, in sorted order (rc_hash_arduboyfx() and rc_hash_zip_file()):
   https://github.com/RetroAchievements/rcheevos/blob/master/src/rhash/hash_zip.c
'''

import zipfile

from typing import TYPE_CHECKING
lazy import hashlib
lazy import json
lazy import zlib

lazy from io import BytesIO

import pytest

from frit.core.formats.arduboy import ARDUBOY, ARDUBOY_FX, ArduboyFXPackage, ArduboyPackage, ArduboyPackageHeader
from frit.core.types.format import FormatMatch
from tests.upstream_ids import check_ids
lazy from frit.core.registry import FORMAT_REGISTRY

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path
    from typing import Final

_HEADER_NAME: Final = ArduboyPackageHeader.META.name
_HEX: Final = b':00000001FF\n'
_DATA: Final = bytes(range(0x100))
_FILES: Final = {'game.hex': _HEX, 'game-mini.hex': _HEX + b'\n', 'game.bin': _DATA, 'save.bin': b'\xff', 'screenshot.png': b'\x89PNG'}
_BINARY: Final = {'title': 'FRIT Test', 'filename': 'game.hex', 'device': 'Arduboy'}
_INFO: Final = {
    'schemaVersion': '3',
    'title': 'FRIT Test',
    'author': 'FRIT Authors',
    'version': '1.2',
    'date': '2026-11-11',
    'binaries': [_BINARY],
}
_FX_INFO: Final = _INFO | {
    'binaries': [
        {'title': 'FRIT Test', 'filename': 'game.hex', 'device': 'ArduboyFX', 'flashdata': 'game.bin', 'flashsave': 'save.bin'},
        {'title': 'FRIT Test (Mini)', 'filename': 'game-mini.hex', 'device': 'ArduboyMini', 'flashdata': 'game.bin'},
        {'title': 'FRIT Test (Homemade)', 'filename': 'game.hex', 'device': 'ArduboyFX', 'flashdata': 'game.bin'},
    ],
}


def _build_package(
    info: object = _INFO,
    *,
    files: Mapping[str, bytes] = _FILES,
    info_name: str | None = 'info.json',
    raw_info: bytes | None = None,
    compression: int = zipfile.ZIP_DEFLATED,
) -> bytes:
    '''Build a synthetic package holding the given files and description.'''
    buffer = BytesIO()

    with zipfile.ZipFile(buffer, 'w', compression) as archive:
        for name, data in files.items():
            archive.writestr(name, data)

        if info_name is not None:
            archive.writestr(info_name, json.dumps(info).encode('utf-8') if raw_info is None else raw_info)

    return buffer.getvalue()


def _hash(files: Mapping[str, bytes]) -> str:
    '''Compute the RetroAchievements hash of an archive holding `files` as documented by rcheevos.'''
    records = sorted(
        name.lower().replace('\\', '/').encode('utf-8') + b'\0' + zlib.crc32(data).to_bytes(4, 'little') + len(data).to_bytes(8, 'little')
        for name, data in files.items() if name.lower().endswith(('.hex', '.bin'))
    )

    return hashlib.md5(b''.join(records), usedforsecurity=False).hexdigest()


def test_header_fields(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Every data entry MUST be read from the description of the game.'''
    from unittest.mock import Mock

    import frit.core.formats.arduboy.package as implementation

    source = BytesIO(_build_package(_FX_INFO))
    source.seek(3)
    parse = Mock(wraps=implementation._read_package)
    monkeypatch.setattr(implementation, '_read_package', parse)
    header = ArduboyPackageHeader(source)
    assert header.raw == b'PK\x03\x04'
    assert header['Binaries'].value == ['game.hex', 'game-mini.hex', 'game.hex']
    assert header['Schema Version'].value == '3'
    assert header['Title'].value == 'FRIT Test'
    assert header['Author'].value == 'FRIT Authors'
    assert header['Version'].value == '1.2'
    assert header['Date'].value == '2026-11-11'
    assert header['Devices'].value == ['ArduboyFX', 'ArduboyMini']
    assert header['Flash Data'].value is True
    assert header['Missing Files'].value == []
    assert header['Missing Files'].valid is True
    parse.assert_called_once_with(source)
    assert source.tell() == 3


@pytest.mark.parametrize('info, schema, title, date', (
    (_INFO | {'schemaVersion': 4, 'version': 1.5}, '4', 'FRIT Test', '2026-11-11'),
    ({'binaries': [_BINARY]}, None, None, None),
    (_INFO | {'title': ['a'], 'date': None, 'schemaVersion': {}}, None, None, None),
))
def test_optional_values(info: dict[str, object], schema: str | None, title: str | None, date: str | None) -> None:
    '''Values MUST be None if they are missing or not text or numbers, and numbers MUST be converted to text.'''
    header = ArduboyPackageHeader(BytesIO(_build_package(info)))
    assert header['Schema Version'].value == schema
    assert header['Title'].value == title
    assert header['Date'].value == date
    assert header['Version'].value == ('1.5' if info.get('version') == 1.5 else info.get('version'))


@pytest.mark.parametrize('ext, expected', (('.arduboy', FormatMatch.FULL_MATCH), ('.pkg', FormatMatch.STRUCTURE_MATCH)))
@pytest.mark.parametrize('compression', (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED))
def test_detection(ext: str, expected: FormatMatch, compression: int, tmp_path: Path) -> None:
    '''Packages without flash memory data MUST be detected as being for the Arduboy.'''
    path = tmp_path / f'game{ext}'
    path.write_bytes(_build_package(compression=compression))
    assert ArduboyPackage.file_match(path) == expected
    assert ArduboyFXPackage.file_match(path) == FormatMatch.BAD_STRUCTURE
    assert ARDUBOY.file_match(path) == expected
    assert tuple(map(lambda x: x[0], FORMAT_REGISTRY.detect_format(path))) == (ArduboyPackage,)
    rom = ArduboyPackage(path)
    assert rom.headers[_HEADER_NAME]['Title'].value == 'FRIT Test'
    assert rom.headers[_HEADER_NAME]['Flash Data'].value is False
    assert rom.hashes['retroachievements_hash'] == _hash(_FILES)
    assert rom.hashes['libretro_crc'] == f'{str(rom.hashes["crc32"]).upper()}|crc'


@pytest.mark.parametrize('binary', (
    {'filename': 'game.hex', 'flashdata': 'game.bin'},
    {'filename': 'game.hex', 'flashsave': 'save.bin'},
    {'filename': 'game.hex', 'flashdata': 'game.bin', 'flashsave': 'save.bin', 'device': 'ArduboyFX'},
))
def test_fx_detection(binary: dict[str, str], tmp_path: Path) -> None:
    '''Packages with a binary that names flash memory data MUST be detected as being for the Arduboy FX.'''
    path = tmp_path / 'game.arduboy'
    path.write_bytes(_build_package(_INFO | {'binaries': [_BINARY, binary]}))
    assert ArduboyFXPackage.file_match(path) == FormatMatch.FULL_MATCH
    assert ArduboyPackage.file_match(path) == FormatMatch.BAD_STRUCTURE
    assert ARDUBOY_FX.file_match(path) == FormatMatch.FULL_MATCH
    assert tuple(map(lambda x: x[0], FORMAT_REGISTRY.detect_format(path))) == (ArduboyFXPackage,)
    rom = ArduboyFXPackage(path)
    assert rom.headers[_HEADER_NAME]['Flash Data'].value is True
    assert rom.hashes['retroachievements_hash'] == _hash(_FILES)
    check_ids(rom, path.read_bytes())


@pytest.mark.parametrize('device', ('ArduboyFX', 'ArduboyMini'))
def test_device_without_flash_data(device: str, tmp_path: Path) -> None:
    '''A program built for a device with a flash memory chip MUST NOT make a package one for the Arduboy FX without flash memory data.'''
    path = tmp_path / 'game.arduboy'
    path.write_bytes(_build_package(_INFO | {'binaries': [{'filename': 'game.hex', 'device': device, 'flashdata': None}]}))
    assert ArduboyPackage.file_match(path) == FormatMatch.FULL_MATCH
    assert ArduboyPackage(path).headers[_HEADER_NAME]['Devices'].value == [device]


@pytest.mark.parametrize('data', (
    _build_package(info_name=None),  # no description
    _build_package(info_name='INFO.JSON'),
    _build_package(info_name='game/info.json'),
    _build_package(raw_info=b'{"binaries": ['),  # not valid JSON
    _build_package(raw_info=b'\xff\xfe'),
    _build_package(raw_info=b'[' * 100_000),
    _build_package(raw_info=b' ' * 0x10_0001 + b'{"binaries": [{"filename": "game.hex"}]}'),  # description that is too large
    _build_package(['binaries']),  # not an object
    _build_package({'title': 'FRIT Test'}),  # no list of binaries
    _build_package({'binaries': {'filename': 'game.hex'}}),
    _build_package({'binaries': []}),  # no programs
    _build_package({'binaries': ['game.hex']}),
    _build_package({'binaries': [{'title': 'FRIT Test'}]}),
    _build_package({'binaries': [{'filename': 1}]}),
    b'PK\x03\x04' + bytes(0x100),  # not an archive
    _build_package()[:0x80],
))
@pytest.mark.parametrize('fmt', (ArduboyPackage, ArduboyFXPackage))
def test_bad_package(data: bytes, fmt: type[ArduboyPackage | ArduboyFXPackage], tmp_path: Path) -> None:
    '''Archives without a description that lists a program MUST NOT match.'''
    path = tmp_path / 'game.arduboy'
    path.write_bytes(data)
    assert fmt.file_match(path) == FormatMatch.BAD_STRUCTURE


@pytest.mark.parametrize('data', (b'PK\x05\x06' + bytes(18), b'Rar!\x1a\x07\x00' + bytes(0x100), bytes(0x100)))
def test_bad_signature(data: bytes, tmp_path: Path) -> None:
    '''Files that do not start with a file of a ZIP archive MUST NOT match.'''
    path = tmp_path / 'game.arduboy'
    path.write_bytes(data)
    assert ArduboyPackage.file_match(path) == FormatMatch.BAD_STRUCTURE


@pytest.mark.parametrize('binaries, missing', (
    ([{'filename': 'other.hex'}], ['other.hex']),
    ([{'filename': 'game.hex'}, {'filename': 'other.hex'}, {'filename': 'other.hex'}], ['other.hex']),
    ([{'filename': 'GAME.HEX'}], ['GAME.HEX']),
))
def test_missing_files(binaries: list[dict[str, str]], missing: list[str], tmp_path: Path) -> None:
    '''A package that does not hold a program that it lists MUST only be a partial match.'''
    path = tmp_path / 'game.arduboy'
    path.write_bytes(_build_package({'binaries': binaries}))
    assert ArduboyPackage.file_match(path) == FormatMatch.PARTIAL_STRUCTURE_MATCH
    data = ArduboyPackage(path).headers[_HEADER_NAME]['Missing Files']
    assert data.value == missing
    assert data.valid is False


def test_missing_flash_data(tmp_path: Path) -> None:
    '''A package that does not hold flash memory data that it lists MUST only be a partial match.'''
    path = tmp_path / 'game.arduboy'
    path.write_bytes(_build_package({'binaries': [{'filename': 'game.hex', 'flashdata': 'other.bin', 'flashsave': 'other-save.bin'}]}))
    assert ArduboyFXPackage.file_match(path) == FormatMatch.PARTIAL_STRUCTURE_MATCH
    assert ArduboyFXPackage(path).headers[_HEADER_NAME]['Missing Files'].value == ['other.bin', 'other-save.bin']


@pytest.mark.parametrize('files', (
    {'game.hex': _HEX},
    {'GAME.HEX': _HEX, 'Data\\Game.BIN': _DATA},  # names are made lower case, and backslashes replaced
    {'b.hex': _HEX, 'a.bin': _DATA, 'c.bin': b''},  # records are sorted
    {'a.hex': _HEX, 'a.hex.bin': _DATA, 'a': _HEX},
    {'.hex': _HEX, '.bin': _DATA, 'x.hex': _HEX},  # names that are nothing but an extension are skipped
    {'game.hex': _HEX, 'notes.json': b'{}', 'screenshot.png': b'\x89PNG', 'readme.txt': b'text'},  # other files are skipped
    {'game.hex': _HEX, 'dir.bin/': b''},  # directories are skipped
    {'screenshot.png': b'\x89PNG'},  # no files to hash
    {'café.hex': _HEX},
))
def test_retroachievements_hash(files: dict[str, bytes], tmp_path: Path) -> None:
    '''The hash MUST cover the name, CRC32, and size of every program and data file, and nothing else.'''
    path = tmp_path / 'game.arduboy'
    path.write_bytes(_build_package(files=files))
    expected = {k: v for k, v in files.items() if not k.endswith('/') and k not in ('.hex', '.bin')}
    assert ArduboyPackage(path).hashes['retroachievements_hash'] == _hash(expected)


def test_retroachievements_hash_directory_attribute(tmp_path: Path) -> None:
    '''Members with the directory attribute MUST NOT be hashed, whatever their name is.'''
    buffer = BytesIO()

    with zipfile.ZipFile(buffer, 'w') as archive:
        member = zipfile.ZipInfo('dir.hex')
        member.external_attr = 0x10
        archive.writestr(member, b'')
        archive.writestr('game.hex', _HEX)
        archive.writestr('info.json', json.dumps(_INFO))

    path = tmp_path / 'game.arduboy'
    path.write_bytes(buffer.getvalue())
    assert ArduboyPackage(path).hashes['retroachievements_hash'] == _hash({'game.hex': _HEX})


def test_retroachievements_hash_unreadable(tmp_path: Path) -> None:
    '''The hash MUST be empty for a package that has become unreadable.'''
    path = tmp_path / 'game.arduboy'
    path.write_bytes(_build_package())
    rom = ArduboyPackage(path)
    path.write_bytes(b'PK\x03\x04' + bytes(0x100))
    assert rom.hashes['retroachievements_hash'] == ''


@pytest.mark.parametrize('fmt', (ArduboyPackage, ArduboyFXPackage))
@pytest.mark.parametrize('size, expected', ((4, False), (5, True), (0x400_0000, True), (0x400_0001, False)))
def test_size_limits(fmt: type[ArduboyPackage | ArduboyFXPackage], size: int, expected: bool) -> None:
    '''Packages MUST hold more than their signature, and MUST be no more than 64 MiB in size.'''
    assert (size in fmt.META.file_size) is expected
