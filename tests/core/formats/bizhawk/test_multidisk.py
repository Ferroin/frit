# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests based on the bundle writer and loader in TASEmulators/BizHawk.'''

from typing import TYPE_CHECKING
lazy from zipfile import ZipFile
lazy from zlib import crc32

import pytest

lazy from frit.core.file import open_file
lazy from frit.core.formats.bizhawk import BizHawkMultiDiskBundle
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.types.format import FormatMatch, InvalidFormat

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

_BUNDLE: Final = '''<BizHawk-XMLGame System="PSX" Name="Game">
  <LoadAssets>
    <Asset FileName="./Café &amp; Co (Disc 1).cue" />
    <!-- Archive-member reference. -->
    <Asset FileName="|Game (Disc 2).chd" />
    <Asset FileName="|Game (Disc 2).chd" />
  </LoadAssets>
</BizHawk-XMLGame>'''
_ENTRIES: Final = ('./Café & Co (Disc 1).cue', '|Game (Disc 2).chd', '|Game (Disc 2).chd')


@pytest.mark.parametrize('encoding', ('utf-8-sig', 'utf-16'))
def test_multidisk_rom(tmp_path: Path, encoding: str) -> None:
    path = tmp_path / 'game.XML'
    data = _BUNDLE.encode(encoding)
    path.write_bytes(data)

    assert FORMAT_REGISTRY.detect_format(path) == [(BizHawkMultiDiskBundle, FormatMatch.HEURISTIC_MATCH)]
    rom = FORMAT_REGISTRY['bizhawk-multidisk'](path)
    assert isinstance(rom, BizHawkMultiDiskBundle)
    assert rom.entries == _ENTRIES
    assert rom.info['entries'] == _ENTRIES
    assert rom['data'].read() == data
    assert rom.hashes['crc32'] == f'{crc32(data):08x}'
    assert rom.hashes['libretro_crc'] == '00000000|crc'
    assert rom.hashes['retroachievements_hash'] == 'Not Supported'


@pytest.mark.parametrize('xml', (
    '',
    '<game Name="Game" System="PSX" />',
    _BUNDLE.replace('Name="Game"', 'xmlns="urn:other" Name="Game"'),
    _BUNDLE.replace(' Name="Game"', ''),
    _BUNDLE.removesuffix('</BizHawk-XMLGame>'),
    _BUNDLE.replace('LoadAssets', 'Other'),
    _BUNDLE.replace('Asset FileName', 'Other FileName'),
    _BUNDLE.replace('FileName=', 'Other='),
    '<BizHawk-XMLGame System="PSX" Name="Game"><LoadAssets><Asset FileName=" " /></LoadAssets></BizHawk-XMLGame>',
    '<?xml version="1.0" encoding="unknown"?>' + _BUNDLE,
    '<!DOCTYPE BizHawk-XMLGame>' + _BUNDLE,
))
def test_invalid_multidisk_bundle(tmp_path: Path, xml: str) -> None:
    path = tmp_path / 'game.xml'
    path.write_text(xml, encoding='utf-8')

    assert BizHawkMultiDiskBundle.file_match(path) == FormatMatch.BAD_STRUCTURE
    assert FORMAT_REGISTRY.detect_format(path) == []
    with pytest.raises(InvalidFormat):
        BizHawkMultiDiskBundle(path)


def test_multidisk_detection_requires_extension(tmp_path: Path) -> None:
    path = tmp_path / 'game.txt'
    path.write_text(_BUNDLE, encoding='utf-8')
    assert BizHawkMultiDiskBundle.file_match(path) == FormatMatch.NO_MATCH

    bundle = path.with_suffix('.xml')
    path.rename(bundle)
    assert BizHawkMultiDiskBundle.file_match(bundle, ignore_extensions=True) == FormatMatch.NO_MATCH

    directory = tmp_path / 'directory.xml'
    directory.mkdir()
    assert BizHawkMultiDiskBundle.file_match(directory) == FormatMatch.NO_MATCH


def test_multidisk_bundle_inside_zip(tmp_path: Path) -> None:
    archive_path = tmp_path / 'bundles.zip'
    with ZipFile(archive_path, 'w') as archive:
        archive.writestr('game.xml', _BUNDLE)

    assert BizHawkMultiDiskBundle.file_match(archive_path) == FormatMatch.UNDETECTABLE
    assert FORMAT_REGISTRY.detect_format(archive_path) == [(BizHawkMultiDiskBundle, FormatMatch.HEURISTIC_MATCH)]
    assert BizHawkMultiDiskBundle(archive_path).entries == _ENTRIES

    with open_file(archive_path / 'game.xml') as info:
        info.unpatched_file.seek(4)
        assert BizHawkMultiDiskBundle.file_match(info) == FormatMatch.HEURISTIC_MATCH
        assert info.unpatched_file.tell() == 4
