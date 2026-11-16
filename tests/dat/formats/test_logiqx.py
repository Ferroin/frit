# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.dat.formats.logiqx.

   The structure follows the Logiqx `datafile.dtd`
   (http://www.logiqx.com/Dats/datafile.dtd): a `datafile` root holding an
   optional `header` with `name`, `description`, `category`, `version`,
   `date`, `author`, `email`, `homepage`, `url`, `comment`, and attribute-only
   `clrmamepro` elements, and `game` or `machine` entries with `name`,
   `cloneof`, `romof`, and `isbios` attributes, `comment`, `description`,
   `year`, `manufacturer`, and attribute-only `release` elements, and `rom`,
   `disk`, and `sample` elements with `name`, `size`, `crc`, `md5`, `sha1`,
   `merge`, `status`, and `date` attributes. The No-Intro extensions (entry
   `id` attributes and file `sha256` and `serial` attributes) follow the
   No-Intro DAT schema (https://datomatic.no-intro.org/stuff/schema_nointro_datfile_v3.xsd),
   and the Redump `category` element of entries follows Redump DAT files.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.formats.sega.sms',
    'frit.core.types.format',
    'frit.dat.formats.logiqx',
    'frit.dat.match',
    'frit.dat.registry',
    'frit.dat.types',
    'gzip',
    'hashlib',
    'io',
    'pytest',
    'shutil',
    'typing',
    'zlib',
)

import gzip
import hashlib
import zlib

from io import BytesIO
from shutil import copyfile
from typing import TYPE_CHECKING

import pytest

from frit.core.formats.sega.sms import SMSModern
from frit.core.types.format import FormatMatch, InvalidFormat
from frit.dat.formats.logiqx import LogiqxDAT, _elements
from frit.dat.match import MatchKind
from frit.dat.registry import DATABASE_REGISTRY
from frit.dat.types import DumpStatus, ItemKind

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Final

PROLOG: Final = '''<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE datafile PUBLIC "-//Logiqx//DTD ROM Management Datafile//EN" "http://www.logiqx.com/Dats/datafile.dtd">
'''

HEADER: Final = '''\t<header>
\t\t<name>Test - System</name>
\t\t<description>Test - System (20260101)</description>
\t\t<category>Standard DatFile</category>
\t\t<version>20260101</version>
\t\t<date>2026-01-01</date>
\t\t<author>Someone &amp; Someone Else</author>
\t\t<email>nobody@example.invalid</email>
\t\t<homepage>Test</homepage>
\t\t<url>https://example.invalid/</url>
\t\t<comment>Comment</comment>
\t\t<clrmamepro forcenodump="ignore" forcemerging="split"/>
\t</header>
'''

ENTRIES: Final = '''\t<game name="Parent (World)" id="0001">
\t\t<description>Parent (World)</description>
\t\t<category>Games</category>
\t\t<year>1990</year>
\t\t<manufacturer>Maker</manufacturer>
\t\t<release name="Parent (World)" region="USA"/>
\t\t<release name="Parent (World)" region="EUR"/>
\t\t<rom name="Parent (World).bin" size="4" crc="0A1B2C3D" md5="00112233445566778899AABBCCDDEEFF" \
sha1="0123456789abcdef0123456789abcdef01234567" sha256="{sha256}" serial="TST-0001" date="1990-01-01"/>
\t</game>
\t<game name="Clone (Beta)" cloneof="Parent (World)" romof="Parent (World)">
\t\t<comment>first</comment>
\t\t<comment>second</comment>
\t\t<description>Clone (Beta)</description>
\t\t<rom name="Clone.bin" merge="Parent (World).bin" size="4" crc="0a1b2c3d" status="baddump"/>
\t\t<rom name="missing.bin" size="8" status="nodump"/>
\t\t<disk name="clone" sha1="89abcdef0123456789abcdef0123456789abcdef" status="verified"/>
\t\t<sample name="boom"/>
\t</game>
\t<machine name="bios" isbios="yes">
\t\t<description>BIOS</description>
\t\t<rom name="bios.rom" size="2" crc="ffffffff"/>
\t</machine>
'''.replace('{sha256}', '00' * 32)


def _dat(header: str = HEADER, entries: str = ENTRIES, prolog: str = PROLOG) -> str:
    return f'{prolog}<datafile>\n{header}{entries}</datafile>\n'


def _write(path: Path, text: str) -> Path:
    path.write_text(text, encoding='utf-8')
    return path


def test_metadata() -> None:
    '''The format MUST be registered with the specified ID and extensions.'''
    assert LogiqxDAT.META.id == 'logiqx-xml'
    assert LogiqxDAT.META.file_extensions == {'.dat', '.xml'}
    assert DATABASE_REGISTRY['logiqx-xml'] is LogiqxDAT
    assert DATABASE_REGISTRY['logiqx'] is LogiqxDAT


def test_header(tmp_path: Path) -> None:
    '''The header MUST be read from the header element.'''
    metadata = LogiqxDAT(_write(tmp_path / 'test.dat', _dat())).metadata

    assert metadata.name == 'Test - System'
    assert metadata.description == 'Test - System (20260101)'
    assert metadata.category == 'Standard DatFile'
    assert metadata.version == '20260101'
    assert metadata.date == '2026-01-01'
    assert metadata.author == 'Someone & Someone Else'
    assert metadata.homepage == 'Test'
    assert metadata.url == 'https://example.invalid/'
    assert metadata.comment == 'Comment'
    assert metadata.extra == {
        'email': 'nobody@example.invalid',
        'clrmamepro': {'forcenodump': 'ignore', 'forcemerging': 'split'},
    }


@pytest.mark.parametrize('text', (
    _dat(header=''),
    _dat(header='', entries=''),
    _dat(entries=ENTRIES + HEADER, header=''),
))
def test_without_header(text: str, tmp_path: Path) -> None:
    '''Files without a header before their entries MUST have no metadata, and be named after the file.'''
    database = LogiqxDAT(_write(tmp_path / 'headerless.dat', text))

    assert database.metadata.name is None
    assert database.name == 'headerless'


def test_entries(tmp_path: Path) -> None:
    '''Entries MUST be read from game and machine elements.'''
    database = LogiqxDAT(_write(tmp_path / 'test.dat', _dat()))
    parent, clone, bios = database

    assert len(database) == 3
    assert parent.name == 'Parent (World)'
    assert parent.description == 'Parent (World)'
    assert parent.category == 'Games'
    assert parent.identifiers == {'id': '0001'}
    assert parent.serials == frozenset({'TST-0001'})
    assert parent.extra == {
        'year': '1990',
        'manufacturer': 'Maker',
        'release': ({'name': 'Parent (World)', 'region': 'USA'}, {'name': 'Parent (World)', 'region': 'EUR'}),
    }
    item = parent.items[0]
    assert (item.name, item.size, item.kind, item.dump_status, item.serial) == ('Parent (World).bin', 4, ItemKind.ROM, DumpStatus.GOOD, 'TST-0001')
    assert item.hashes == {
        'crc32': '0a1b2c3d',
        'md5': '00112233445566778899aabbccddeeff',
        'sha1': '0123456789abcdef0123456789abcdef01234567',
        'sha256': '00' * 32,
    }
    assert item.extra == {'date': '1990-01-01'}

    assert clone.parent == 'Parent (World)'
    assert clone.extra == {'romof': 'Parent (World)', 'comment': ('first', 'second')}
    assert [(i.name, i.kind, i.dump_status) for i in clone.items] == [
        ('Clone.bin', ItemKind.ROM, DumpStatus.BAD),
        ('missing.bin', ItemKind.ROM, DumpStatus.NODUMP),
        ('clone', ItemKind.DISK, DumpStatus.VERIFIED),
        ('boom', ItemKind.SAMPLE, DumpStatus.GOOD),
    ]
    assert clone.items[0].extra == {'merge': 'Parent (World).bin'}
    assert clone.items[2].size is None
    assert clone.identifiers == {}

    assert (bios.name, bios.extra) == ('bios', {'isbios': 'yes', 'type': 'machine'})


def test_element_values(tmp_path: Path) -> None:
    '''Unknown elements with both attributes and text MUST keep both, and repeated known elements MUST be kept as extra data.'''
    database = LogiqxDAT(_write(tmp_path / 'test.dat', _dat(header='', entries='''<game name="x">
<description>First</description><description>Second</description><note kind="a">text</note><category kind="b">c</category>
</game>''')))

    assert database[0].description == 'First'
    assert database[0].category is None
    assert database[0].extra == {'description': 'Second', 'note': {'kind': 'a', 'text': 'text'}, 'category': {'kind': 'b', 'text': 'c'}}


def test_compressed(tmp_path: Path) -> None:
    '''Compressed files MUST be detected and loaded.'''
    path = tmp_path / 'test.dat.gz'
    path.write_bytes(gzip.compress(_dat().encode('utf-8')))

    assert LogiqxDAT.file_match(path) is FormatMatch.FULL_MATCH
    assert len(LogiqxDAT(path)) == 3


@pytest.mark.parametrize('prolog, expected', (
    (PROLOG, FormatMatch.FULL_MATCH),
    ('', FormatMatch.FULL_MATCH),
    ('﻿<?xml version="1.0"?>\n<!-- a comment with <tags> -->\n', FormatMatch.FULL_MATCH),
    ('<?xml version="1.0"?><mame>', FormatMatch.BAD_STRUCTURE),
    ('not xml', FormatMatch.BAD_STRUCTURE),
))
def test_detection(prolog: str, expected: FormatMatch, tmp_path: Path) -> None:
    '''Files MUST be detected by a datafile root element after any XML declaration, document type, and comments.'''
    assert LogiqxDAT.file_match(_write(tmp_path / 'test.dat', f'{prolog}<datafile>\n</datafile>\n')) is expected


def test_detection_extension(tmp_path: Path) -> None:
    '''Files with other extensions MUST still be detected by their content.'''
    assert LogiqxDAT.file_match(_write(tmp_path / 'test.xml', _dat())) is FormatMatch.FULL_MATCH
    assert LogiqxDAT.file_match(_write(tmp_path / 'test.txt', _dat())) is FormatMatch.STRUCTURE_MATCH
    assert DATABASE_REGISTRY.best_format(tmp_path / 'test.txt') is LogiqxDAT


@pytest.mark.parametrize('entries', (
    '<game name="x"><rom name="a" size="big"/></game>',
    '<game name="x">',
    '<game name="x">&undefined;</game>',
))
def test_invalid_entries(entries: str, tmp_path: Path) -> None:
    '''Malformed entries MUST be rejected when the entries are read.'''
    database = LogiqxDAT(_write(tmp_path / 'test.dat', _dat(entries=entries)))

    with pytest.raises(InvalidFormat):
        len(database)


def test_entities_rejected(tmp_path: Path) -> None:
    '''Entity definitions MUST be rejected.'''
    prolog = '<?xml version="1.0"?>\n<!DOCTYPE datafile [<!ENTITY a "aaaa">]>\n'

    with pytest.raises(InvalidFormat):
        LogiqxDAT(_write(tmp_path / 'test.dat', _dat(prolog=prolog)))


def test_root_element() -> None:
    '''Documents with another root element MUST be rejected.'''
    with pytest.raises(InvalidFormat):
        list(_elements(BytesIO(b'<mame><machine name="x"/></mame>')))


def test_match(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''ROMs MUST match the entries of a Logiqx DAT file by their data.'''
    rom_path = tmp_path / 'game.sms'
    copyfile(get_test_data('synthetic.sms'), rom_path)
    data = rom_path.read_bytes()
    sha1 = hashlib.sha1(data, usedforsecurity=False).hexdigest()
    database = LogiqxDAT(_write(tmp_path / 'test.dat', _dat(entries=(
        f'<game name="Game"><rom name="Game.sms" size="{len(data)}" crc="{zlib.crc32(data):08X}" sha1="{sha1}"/></game>'
    ))))

    assert [(match.entry.name, match.kind) for match in database.match(SMSModern(rom_path))] == [('Game', MatchKind.EXACT)]
