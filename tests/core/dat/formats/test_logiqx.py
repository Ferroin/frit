# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.dat.formats.logiqx.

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

from importlib import import_module
from typing import TYPE_CHECKING, Protocol, cast
lazy import gzip
lazy import hashlib
lazy import zlib

lazy from io import BytesIO
lazy from shutil import copyfile

import pytest

from frit.core.dat.registry import DATABASE_REGISTRY
from frit.core.types.format import FormatMatch, InvalidFormat
lazy from frit.core.dat.formats._logiqx import _elements
lazy from frit.core.dat.formats.logiqx import LogiqxDAT
lazy from frit.core.dat.match import MatchKind
lazy from frit.core.dat.types import DatabaseEntry, DatabaseMetadata, DumpStatus, EntryItem, ItemKind, SupportStatus
lazy from frit.core.dat.write import LossKind
lazy from frit.core.formats.sega.sms import SMSModern

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path
    from typing import Final, Self

    from frit.core.dat.base import ROMDatabase
    from frit.core.dat.write import WriteReport
    from frit.core.file.node import CreateFlagValue

class _Node(Protocol):
    tag: str
    text: str | None
    attrib: dict[str, str]

    def __iter__(self: Self) -> Iterator[_Node]: ...

    def __len__(self: Self) -> int: ...

    def __getitem__(self: Self, index: int) -> _Node: ...


def fromstring(data: bytes) -> _Node:
    '''Parse an XML document with defusedxml, which has no type annotations.'''
    return cast('_Node', import_module('defusedxml.ElementTree').fromstring(data))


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

ENTRIES: Final = (
    '''\t<game name="Parent (World)" id="0001">
\t\t<description>Parent (World)</description>
\t\t<category>Games</category>
\t\t<year>1990</year>
\t\t<manufacturer>Maker</manufacturer>
\t\t<release name="Parent (World)" region="USA"/>
\t\t<release name="Parent (World)" region="EUR"/>
'''
    '\t\t<rom name="Parent (World).bin" size="4" crc="0A1B2C3D" md5="00112233445566778899AABBCCDDEEFF" '  # pragma: allowlist secret
    'sha1="0123456789abcdef0123456789abcdef01234567" sha256="{sha256}" serial="TST-0001" date="1990-01-01"/>\n'  # pragma: allowlist secret
    '''\t</game>
\t<game name="Clone (Beta)" cloneof="Parent (World)" romof="Parent (World)">
\t\t<comment>first</comment>
\t\t<comment>second</comment>
\t\t<description>Clone (Beta)</description>
\t\t<rom name="Clone.bin" merge="Parent (World).bin" size="4" crc="0a1b2c3d" status="baddump"/>
\t\t<rom name="missing.bin" size="8" status="nodump"/>
'''
    '\t\t<disk name="clone" sha1="89abcdef0123456789abcdef0123456789abcdef" status="verified"/>\n'  # pragma: allowlist secret
    '''\t\t<sample name="boom"/>
\t</game>
\t<machine name="bios" isbios="yes">
\t\t<description>BIOS</description>
\t\t<rom name="bios.rom" size="2" crc="ffffffff"/>
\t</machine>
'''
).replace('{sha256}', '00' * 32)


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
        'md5': '00112233445566778899aabbccddeeff',  # pragma: allowlist secret
        'sha1': '0123456789abcdef0123456789abcdef01234567',  # pragma: allowlist secret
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


def _written(database: ROMDatabase, **flags: CreateFlagValue) -> tuple[str, WriteReport]:
    target = BytesIO()
    report = LogiqxDAT.write(database, target, flags)
    return target.getvalue().decode('utf-8'), report


def _losses(report: WriteReport) -> set[tuple[LossKind, str | None, str | None, str]]:
    return {(loss.kind, loss.entry, loss.item, loss.field) for loss in report.losses}


def test_write_metadata() -> None:
    '''The format MUST be writable, with a flag selecting the DOCTYPE declaration.'''
    assert LogiqxDAT.META.writable
    assert not LogiqxDAT.META.internal
    assert LogiqxDAT.check_flags({}) == {'doctype': True}


def test_write_round_trip(tmp_path: Path) -> None:
    '''A Logiqx XML DAT file written from one that was read MUST read back the same, without losses.'''
    source = LogiqxDAT(_write(tmp_path / 'source.dat', _dat()))
    text, report = _written(source)
    copy = LogiqxDAT(_write(tmp_path / 'target.dat', text))

    assert report.losses == ()
    assert copy.metadata == source.metadata
    assert tuple(copy) == tuple(source)


@pytest.mark.parametrize('doctype', (True, False))
def test_write_prolog(doctype: bool, memory_database: Callable[..., ROMDatabase]) -> None:
    '''Files MUST be written as UTF-8 XML 1.0 with a datafile root, and the Logiqx DOCTYPE unless it is turned off.'''
    text, report = _written(memory_database(()), doctype=doctype)
    lines = text.splitlines()

    assert lines[0] == '<?xml version="1.0" encoding="UTF-8"?>'
    assert (lines[1] == PROLOG.splitlines()[1]) is doctype
    assert lines[-2:] == ['<datafile>', '</datafile>']
    assert (report.entries, report.losses) == (0, ())


def test_write_structure(memory_database: Callable[..., ROMDatabase]) -> None:
    '''Data MUST be written as the elements and attributes that the Logiqx DTD and its SabreTools extensions define.

       Following the DTD, header fields are child elements of `header`, and
       the ClrMamePro options are attributes of its `clrmamepro` element.
       Entries have `name`, `cloneof`, `romof`, `isbios`, and the No-Intro
       `id` as attributes, and `comment`, `description`, `year`,
       `manufacturer`, `release`, and the Redump `category` as child
       elements, followed by their `rom`, `disk`, and `sample` elements,
       whose data, including the No-Intro `sha256` and `serial`, are
       attributes. SabreTools writes `runnable` as an attribute and other
       entry data such as `publisher` and `driver` as child elements, after
       the files for `driver`.'''
    metadata = DatabaseMetadata(
        name='Test - System', description='Test', version='1', date='2026-01-01', author='A & B', homepage='Home',
        url='https://example.invalid/', comment='Comment', category='Standard DatFile',
        extra=frozendict({'email': 'nobody@example.invalid', 'forcemerging': 'split', 'forcenodump': 'ignore'}),
    )
    entry = DatabaseEntry(
        name='Game <1>', description='Game "1"', parent='Parent', category='Games',
        identifiers=frozendict({'id': '0001'}),
        extra=frozendict({
            'romof': 'Parent', 'year': '1990', 'manufacturer': 'Maker', 'publisher': 'Pub', 'comment': ('one', 'two'),
            'release': (frozendict({'name': 'Game', 'region': 'USA'}), frozendict({'name': 'Game', 'region': 'EUR'})),
            'driver': frozendict({'status': 'good', 'emulation': 'good'}), 'note': 'Unknown', 'runnable': False,
        }),
        items=(
            EntryItem(
                name='game.bin', size=4, serial='TST-0001', dump_status=DumpStatus.BAD,
                hashes=frozendict({'crc32': '0a1b2c3d', 'md5': '00' * 16, 'sha1': '11' * 20, 'sha256': '22' * 32}),
                extra=frozendict({'merge': 'parent.bin', 'date': '1990-01-01'}),
            ),
            EntryItem(name='disk', kind=ItemKind.DISK, hashes=frozendict({'sha1': '33' * 20}), dump_status=DumpStatus.NODUMP),
            EntryItem(name='boom', kind=ItemKind.SAMPLE),
        ),
    )
    text, report = _written(memory_database((entry,), metadata=metadata))
    header, game = fromstring(text.encode('utf-8'))

    assert report.losses == ()
    assert [(child.tag, child.text, child.attrib) for child in header] == [
        ('name', 'Test - System', {}),
        ('description', 'Test', {}),
        ('category', 'Standard DatFile', {}),
        ('version', '1', {}),
        ('date', '2026-01-01', {}),
        ('author', 'A & B', {}),
        ('email', 'nobody@example.invalid', {}),
        ('homepage', 'Home', {}),
        ('url', 'https://example.invalid/', {}),
        ('comment', 'Comment', {}),
        ('clrmamepro', None, {'forcemerging': 'split', 'forcenodump': 'ignore'}),
    ]
    assert (game.tag, game.attrib) == (
        'game', {'name': 'Game <1>', 'cloneof': 'Parent', 'id': '0001', 'romof': 'Parent', 'runnable': 'no'},
    )
    assert [(child.tag, child.text, child.attrib) for child in game] == [
        ('comment', 'one', {}),
        ('comment', 'two', {}),
        ('description', 'Game "1"', {}),
        ('category', 'Games', {}),
        ('year', '1990', {}),
        ('manufacturer', 'Maker', {}),
        ('publisher', 'Pub', {}),
        ('release', None, {'name': 'Game', 'region': 'USA'}),
        ('release', None, {'name': 'Game', 'region': 'EUR'}),
        ('note', 'Unknown', {}),
        ('rom', None, {
            'name': 'game.bin', 'size': '4', 'crc': '0a1b2c3d', 'md5': '00' * 16, 'sha1': '11' * 20, 'sha256': '22' * 32,
            'status': 'baddump', 'serial': 'TST-0001', 'merge': 'parent.bin', 'date': '1990-01-01',
        }),
        ('disk', None, {'name': 'disk', 'sha1': '33' * 20, 'status': 'nodump'}),
        ('sample', None, {'name': 'boom'}),
        ('driver', None, {'status': 'good', 'emulation': 'good'}),
    ]


def test_write_entry_types(memory_database: Callable[..., ROMDatabase]) -> None:
    '''Machines MUST be written as machine elements, and ClrMamePro resources as games with isbios set, as SabreTools does.

       Other types, such as the board type of an ares manifest, MUST be
       written as the `type` attribute that SabreTools writes.'''
    item = (EntryItem(name='a', size=1),)
    entries = (
        DatabaseEntry(name='m', items=item, extra=frozendict({'type': 'machine'})),
        DatabaseEntry(name='r', items=item, extra=frozendict({'type': 'resource'})),
        DatabaseEntry(name='s', items=item, extra=frozendict({'type': 'software'})),
    )
    text, report = _written(memory_database(entries))

    assert [(child.tag, child.attrib) for child in fromstring(text.encode('utf-8'))] == [
        ('machine', {'name': 'm'}), ('game', {'name': 'r', 'isbios': 'yes'}), ('game', {'name': 's', 'type': 'software'}),
    ]
    assert _losses(report) == {(LossKind.CHANGED_VALUE, 'r', None, 'extra.type')}


def test_write_game_type(tmp_path: Path) -> None:
    '''A `type` attribute of `game` MUST be kept as an attribute, as entries read from game elements have no type.'''
    source = LogiqxDAT(_write(tmp_path / 'source.dat', _dat(header='', entries='<game name="g" type="game"><rom name="a" size="1"/></game>\n')))
    assert next(iter(source)).extra == {'type': 'game'}
    output = tmp_path / 'out.dat'

    with output.open('wb') as target:
        report = LogiqxDAT.write(source, target, strict=True)

    assert report.losses == ()
    assert tuple(LogiqxDAT(output)) == tuple(source)


def test_write_losses(memory_database: Callable[..., ROMDatabase]) -> None:
    '''Data that Logiqx XML DAT files cannot hold where it was read from MUST be reported.'''
    entry = DatabaseEntry(
        name='e\x01', serials=frozenset({'S-1', 'S-2'}), support=SupportStatus.SUPPORTED,
        identifiers=frozendict({'id': '1', 'game_id': '42'}),
        extra=frozendict({
            'name': 'other', 'serial': 'S-0', 'bad name': 'x', 'set': frozenset({1}),
            'release': frozendict({'name': 'r', 'language': ('En', 'De'), 'bad name': 'y', 'text': 'body'}),
            'flag': frozendict({'value': 'v'}), 'plain': frozendict({'text': 'only'}),
        }),
        items=(
            EntryItem(
                name='a', size=1, serial='S-1', support=SupportStatus.SUPPORTED,
                hashes=frozendict({'crc32': '00000000', 'retroachievements_hash': 'ff' * 16}),
                extra=frozendict({'crc': 'dup', 'parts': ('1', '2'), 'retroachievements_hash': 'again'}),
            ),
            EntryItem(
                name='s', kind=ItemKind.SAMPLE, size=1, hashes=frozendict({'crc32': '00000000'}), serial='x',
                dump_status=DumpStatus.BAD, extra=frozendict({'k': 'v'}),
            ),
        ),
    )
    metadata = DatabaseMetadata(extra=frozendict({'clrmamepro': 'odd', 'header': 'h'}))
    text, report = _written(memory_database((entry,), metadata=metadata))
    header, game = fromstring(text.encode('utf-8'))
    by_tag = {child.tag: child for child in game}

    assert [(child.tag, child.text) for child in header] == [('clrmamepro', 'odd'), ('header', 'h')]
    assert game.attrib == {'name': 'e\ufffd', 'id': '1', 'game_id': '42'}
    assert [child.text for child in game if child.tag == 'serial'] == ['S-0', 'S-2']
    assert by_tag['name'].text == 'other'
    assert by_tag['set'].text == 'frozenset({1})'
    assert (by_tag['release'].attrib, (by_tag['release'].text or '').strip()) == ({'name': 'r'}, 'body')
    assert [child.text for child in by_tag['release']] == ['En', 'De']
    assert (by_tag['flag'].attrib, by_tag['plain'].text) == ({'value': 'v'}, 'only')
    assert by_tag['rom'].attrib == {'name': 'a', 'size': '1', 'crc': '00000000', 'serial': 'S-1', 'retroachievements_hash': 'ff' * 16}
    assert by_tag['sample'].attrib == {'name': 's'}
    assert _losses(report) == {
        (LossKind.CHANGED_VALUE, 'e\x01', None, 'entry.name'),
        (LossKind.MOVED_FIELD, 'e\x01', None, 'identifiers.game_id'),
        (LossKind.MOVED_FIELD, 'e\x01', None, 'extra.name'),
        (LossKind.MOVED_FIELD, 'e\x01', None, 'serials'),
        (LossKind.DROPPED_FIELD, 'e\x01', None, 'support'),
        (LossKind.DROPPED_FIELD, 'e\x01', None, 'extra.bad name'),
        (LossKind.CHANGED_VALUE, 'e\x01', None, 'extra.set'),
        (LossKind.MOVED_FIELD, 'e\x01', None, 'extra.release'),
        (LossKind.DROPPED_FIELD, 'e\x01', None, 'extra.release.bad name'),
        (LossKind.MOVED_FIELD, 'e\x01', 'a', 'hashes.retroachievements_hash'),
        (LossKind.DROPPED_FIELD, 'e\x01', 'a', 'extra.crc'),
        (LossKind.DROPPED_FIELD, 'e\x01', 'a', 'item.parts'),
        (LossKind.DROPPED_FIELD, 'e\x01', 'a', 'item.retroachievements_hash'),
        (LossKind.DROPPED_FIELD, 'e\x01', 'a', 'support'),
        (LossKind.DROPPED_FIELD, 'e\x01', 's', 'size'),
        (LossKind.DROPPED_FIELD, 'e\x01', 's', 'hashes'),
        (LossKind.DROPPED_FIELD, 'e\x01', 's', 'dump_status'),
        (LossKind.DROPPED_FIELD, 'e\x01', 's', 'serial'),
        (LossKind.DROPPED_FIELD, 'e\x01', 's', 'extra'),
    }


def test_write_header_clrmamepro(memory_database: Callable[..., ROMDatabase]) -> None:
    '''ClrMamePro options MUST be merged into an existing clrmamepro element, and a header MUST be left out when it is empty.'''
    metadata = DatabaseMetadata(extra=frozendict({'clrmamepro': frozendict({'header': 'h.xml'}), 'forcepacking': 'zip'}))
    root = fromstring(_written(memory_database((), metadata=metadata))[0].encode('utf-8'))

    assert [(child.tag, child.attrib) for child in root[0]] == [('clrmamepro', {'header': 'h.xml', 'forcepacking': 'zip'})]
    assert len(fromstring(_written(memory_database(()))[0].encode('utf-8'))) == 0


def test_write_escaping(memory_database: Callable[..., ROMDatabase]) -> None:
    '''Markup characters and whitespace MUST be escaped so that XML parsers read back the same values.

       XML 1.0 normalizes tabs, line feeds, and carriage returns in
       attribute values to spaces, and line endings in text to line feeds,
       unless they are written as character references.'''
    entry = DatabaseEntry(
        name='a\t"b"\n<c> & d', description='line\r\nnext & <more>', items=(EntryItem(name="it's", size=1),),
    )
    text, report = _written(memory_database((entry,)))
    game, = fromstring(text.encode('utf-8'))

    assert report.losses == ()
    assert game.attrib['name'] == 'a\t"b"\n<c> & d'
    assert game[0].text == 'line\r\nnext & <more>'
    assert game[1].attrib['name'] == "it's"
