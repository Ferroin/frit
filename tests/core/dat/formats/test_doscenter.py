# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''DOSCenter fixtures follow the SabreTools DOSCenter reader and writer.

   https://github.com/SabreTools/SabreTools.Serialization/blob/main/SabreTools.Serialization.Writers/DosCenter.cs'''

from typing import TYPE_CHECKING

import pytest

lazy from frit.core.dat.formats.clrmamepro import ClrMameProDAT
lazy from frit.core.dat.formats.doscenter import DOSCenterDAT
lazy from frit.core.dat.registry import DATABASE_REGISTRY
lazy from frit.core.types.format import FormatMatch, InvalidFormat

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

SHA1: Final = 'A' * 40
DAT: Final = f'''DOSCenter (
    Name: DOS Archive
    Description: A game collection (test)
    Version: 2.0
    Date: 2024-08-12
    Author: Test Author
    Homepage: https://example.org
    Comment: Test data
)

game (
    name Sample Game (1994).zip
    file ( name Data (en)/GAME.DAT size 42 date 19940102 030405 crc ABBACAFE sha1 {SHA1} )
    file ( name README.TXT size 6 crc DEADBEEF )
)
'''


def test_unquoted_dat(tmp_path: Path) -> None:
    '''DOSCenter's unquoted names and timestamps MUST survive parsing.'''
    path = tmp_path / 'sample.dat'
    path.write_text('# Database\n' + DAT.replace('\n', '\r\n'), encoding='utf-8-sig', newline='')
    assert DOSCenterDAT.file_match(path) is FormatMatch.FULL_MATCH
    assert ClrMameProDAT.file_match(path) is FormatMatch.BAD_STRUCTURE
    assert DATABASE_REGISTRY.best_format(path) is DOSCenterDAT

    database = DOSCenterDAT(path)
    assert database.metadata.name == 'DOS Archive'
    assert database.metadata.description == 'A game collection (test)'
    assert database.metadata.version == '2.0'
    assert database.metadata.date == '2024-08-12'
    assert database.metadata.author == 'Test Author'
    assert database.metadata.homepage == 'https://example.org'
    assert database.metadata.comment == 'Test data'
    entry, = database
    assert entry.name == 'Sample Game (1994).zip'
    data, readme = entry.items
    assert (data.name, data.size, data.hashes, data.extra) == (
        'Data (en)/GAME.DAT',
        42,
        {'crc32': 'abbacafe', 'sha1': SHA1.lower()},
        {'date': '19940102 030405'},
    )
    assert (readme.name, readme.size, readme.hashes) == ('README.TXT', 6, {'crc32': 'deadbeef'})


def test_quoted_dat(tmp_path: Path) -> None:
    '''Quoted ClrMamePro-style fields MUST be accepted within DOSCenter blocks.'''
    path = tmp_path / 'sample.txt'
    path.write_text(
        'doscenter ( name "Café" )\n'
        'game ( name "Sample Game" description "A description" year 1994 '
        'rom ( name "Game Data.bin" size 41 crc ABCDEF12 date "19940102 030405" ) )\n',
        encoding='latin-1',
    )
    database = DOSCenterDAT(path)
    assert database.name == 'Café'
    entry, = database
    assert entry.description == 'A description'
    assert entry.extra['year'] == '1994'
    item, = entry.items
    assert item.name == 'Game Data.bin'
    assert item.extra['date'] == '19940102 030405'


def test_long_header(tmp_path: Path) -> None:
    '''Metadata MUST be read when the header exceeds the first read.'''
    path = tmp_path / 'sample.dat'
    comment = 'x' * DOSCenterDAT.HEADER_READ_SIZE
    path.write_text(f'DOSCenter (\nComment: {comment}\n)\n', encoding='utf-8')
    assert DOSCenterDAT(path).metadata.comment == comment


def test_invalid_entry(tmp_path: Path) -> None:
    '''An invalid file size MUST be rejected when the entries are read.'''
    path = tmp_path / 'sample.dat'
    path.write_text('DOSCenter ()\ngame ( name "Game" file ( name "README" size bad ) )', encoding='utf-8')
    with pytest.raises(InvalidFormat, match='Invalid size'):
        len(DOSCenterDAT(path))
