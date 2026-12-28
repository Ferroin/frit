# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.dat.formats.clrmamepro.

   The syntax follows the ClrMamePro DAT parser in RetroArch's
   `libretro-db/c_converter.c`, which splits tokens on whitespace outside of
   double quotes, has no escape syntax, and treats `key ( ... )` as a block,
   and the block layout written by MAME with `-listinfo`: a `clrmamepro`
   header block, `game`, `machine`, and `resource` entry blocks, `rom` and
   `disk` blocks with `name`, `size`, `crc`, `md5`, `sha1`, `merge`, and
   `status` values, and `sample` values.'''

from typing import TYPE_CHECKING
lazy import gzip
lazy import hashlib
lazy import zlib

lazy from io import BytesIO
lazy from shutil import copyfile

import pytest

from frit.core.dat.registry import DATABASE_REGISTRY
lazy from frit.core.dat.formats.clrmamepro import ClrMameProDAT
lazy from frit.core.dat.match import MatchKind
lazy from frit.core.dat.types import DatabaseEntry, DatabaseMetadata, DumpStatus, EntryItem, ItemKind, SupportStatus
lazy from frit.core.dat.write import DATWriteLossError, LossKind
lazy from frit.core.formats.sega.sms import SMSModern
lazy from frit.core.types.format import FormatMatch, InvalidFormat

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Final

    from frit.core.dat.base import ROMDatabase
    from frit.core.dat.write import WriteReport

DAT: Final = '''clrmamepro (
\tname "Test - System"
\tdescription "Test - System (20260101)"
\tversion 20260101
\tauthor "Someone, Someone Else"
\tforcemerging full
)

emulator (
\tname "ignored"
)

game (
\tname "Parent (World)"
\tdescription "Parent (World)"
\tserial "TST-0001"
\tregion "World"
\trom ( name "Parent (World).bin" size 4 crc 0A1B2C3D md5 00112233445566778899AABBCCDDEEFF sha1 0123456789abcdef0123456789abcdef01234567 )
)

game (
\tname "Clone ( Beta )"
\tcloneof "Parent (World)"
\tromof "Parent (World)"
\tcomment "first"
\tcomment "second"
\trom ( name "Clone.bin" merge "Parent (World).bin" size 4 crc 0a1b2c3d status baddump serial "TST-0001B" )
\trom ( name "missing.bin" size 8 status nodump )
\tdisk ( name clone sha1 89abcdef0123456789abcdef0123456789abcdef )
\tsample "boom"
)

machine (
\tname machine
\tcategory Arcade
)

resource (
\tname bios
\trom ( name bios.rom size 2 crc ffffffff status verified )
)
'''


def _write(path: Path, text: str = DAT, encoding: str = 'utf-8') -> Path:
    path.write_bytes(text.encode(encoding))
    return path


def test_metadata() -> None:
    '''The format MUST be registered with the specified ID and extensions.'''
    assert ClrMameProDAT.META.id == 'clrmamepro-txt'
    assert ClrMameProDAT.META.file_extensions == {'.dat', '.txt'}
    assert DATABASE_REGISTRY['clrmamepro-txt'] is ClrMameProDAT
    assert DATABASE_REGISTRY['clrmamepro'] is ClrMameProDAT


def test_header(tmp_path: Path) -> None:
    '''The header MUST be read from the clrmamepro block.'''
    database = ClrMameProDAT(_write(tmp_path / 'test.dat'))

    assert database.name == 'Test - System'
    assert database.metadata.description == 'Test - System (20260101)'
    assert database.metadata.version == '20260101'
    assert database.metadata.author == 'Someone, Someone Else'
    assert database.metadata.extra == {'forcemerging': 'full'}


def test_entries(tmp_path: Path) -> None:
    '''Entries MUST be read from game, machine, and resource blocks, ignoring other blocks.'''
    database = ClrMameProDAT(_write(tmp_path / 'test.dat'))
    parent, clone, machine, bios = database

    assert len(database) == 4
    assert parent.name == 'Parent (World)'
    assert parent.serials == frozenset({'TST-0001'})
    assert parent.extra == {'region': 'World'}
    assert parent.items[0].name == 'Parent (World).bin'
    assert parent.items[0].size == 4
    assert parent.items[0].hashes == {
        'crc32': '0a1b2c3d',
        'md5': '00112233445566778899aabbccddeeff',  # pragma: allowlist secret
        'sha1': '0123456789abcdef0123456789abcdef01234567',  # pragma: allowlist secret
    }
    assert parent.items[0].dump_status is DumpStatus.GOOD

    assert clone.name == 'Clone ( Beta )'
    assert clone.parent == 'Parent (World)'
    assert clone.extra == {'romof': 'Parent (World)', 'comment': ('first', 'second')}
    assert [(item.name, item.kind, item.dump_status) for item in clone.items] == [
        ('Clone.bin', ItemKind.ROM, DumpStatus.BAD),
        ('missing.bin', ItemKind.ROM, DumpStatus.NODUMP),
        ('clone', ItemKind.DISK, DumpStatus.GOOD),
        ('boom', ItemKind.SAMPLE, DumpStatus.GOOD),
    ]
    assert clone.items[0].serial == 'TST-0001B'
    assert clone.items[0].extra == {'merge': 'Parent (World).bin'}
    assert clone.items[1].hashes == {}
    assert clone.items[2].hashes == {'sha1': '89abcdef0123456789abcdef0123456789abcdef'}  # pragma: allowlist secret

    assert (machine.name, machine.category, machine.extra) == ('machine', 'Arcade', {'type': 'machine'})
    assert (bios.extra, bios.items[0].dump_status) == ({'type': 'resource'}, DumpStatus.VERIFIED)


def test_nested_blocks(tmp_path: Path) -> None:
    '''Blocks nested in the header and in entries, other than rom and disk blocks, MUST be kept as extra data.

       ClrMamePro DAT files written by MAME with `-listinfo` hold `chip`,
       `video`, `sound`, `input`, and `dipswitch` blocks in their entries,
       and `release` blocks are written by ClrMamePro for its release
       information. Blocks MAY appear more than once, and MAY themselves
       repeat keys or hold further blocks.'''
    text = '''clrmamepro (
\tname test
\temulator ( name emu version 1 )
)

game (
\tname x
\trelease ( name x region EUR language En language De )
\trelease ( name y region USA )
\tvideo ( screen raster orientation vertical )
\tdipswitch ( name Lives entry 3 entry 5 default ( value 3 ) )
\trom ( name x.bin size 1 crc 00000000 )
)
'''
    database = ClrMameProDAT(_write(tmp_path / 'test.dat', text))
    entry, = database

    assert database.metadata.extra == {'emulator': {'name': 'emu', 'version': '1'}}
    assert entry.extra == {
        'release': (
            {'name': 'x', 'region': 'EUR', 'language': ('En', 'De')},
            {'name': 'y', 'region': 'USA'},
        ),
        'video': {'screen': 'raster', 'orientation': 'vertical'},
        'dipswitch': {'name': 'Lives', 'entry': ('3', '5'), 'default': {'value': '3'}},
    }
    assert [item.name for item in entry.items] == ['x.bin']


def test_without_header(tmp_path: Path) -> None:
    '''Files without a header MUST be accepted, and named after the file.'''
    database = ClrMameProDAT(_write(tmp_path / 'headerless.dat', DAT[DAT.index('game ('):]))

    assert database.name == 'headerless'
    assert database.metadata.extra == {}
    assert len(database) == 4


def test_long_header(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Headers longer than the initial read, including one ending partway through a character, MUST be read completely.'''
    text = DAT.replace('Someone Else', 'Sömeone Else')
    path = _write(tmp_path / 'test.dat', text)
    monkeypatch.setattr(ClrMameProDAT, 'HEADER_READ_SIZE', text.encode('utf-8').index('ö'.encode('utf-8')) + 1)

    assert ClrMameProDAT(path).metadata.author == 'Someone, Sömeone Else'


def test_latin1(tmp_path: Path) -> None:
    '''Files that are not valid UTF-8 MUST be read as Latin-1.'''
    database = ClrMameProDAT(_write(tmp_path / 'test.dat', DAT.replace('Someone Else', 'Sömeone Else'), 'latin-1'))

    assert database.metadata.author == 'Someone, Sömeone Else'


def test_detection(tmp_path: Path) -> None:
    '''Files MUST be detected by their first block.'''
    compressed = tmp_path / 'test.dat.gz'
    compressed.write_bytes(gzip.compress(DAT.encode('utf-8')))

    assert ClrMameProDAT.file_match(_write(tmp_path / 'test.dat')) is FormatMatch.FULL_MATCH
    assert ClrMameProDAT.file_match(_write(tmp_path / 'game.txt', 'game ( name x )')) is FormatMatch.FULL_MATCH
    assert ClrMameProDAT.file_match(_write(tmp_path / 'test.list', DAT)) is FormatMatch.STRUCTURE_MATCH
    assert ClrMameProDAT.file_match(compressed) is FormatMatch.FULL_MATCH
    assert DATABASE_REGISTRY.best_format(tmp_path / 'test.dat') is ClrMameProDAT

    for text in ('<?xml version="1.0"?>', 'emulator ( name x )', '"game" ( name x )', 'game name', '', 'game'):
        assert ClrMameProDAT.file_match(_write(tmp_path / 'other.dat', text)) is FormatMatch.BAD_STRUCTURE, text


@pytest.mark.parametrize('text', (
    'game ( name x ) )',
    'game ( name x',
    'game ( name )',
    'game ( ( name x )',
    'game ( name x rom ( size big ) )',
    'game ( name',
))
def test_invalid_entries(text: str, tmp_path: Path) -> None:
    '''Malformed files MUST be rejected when their entries are read.'''
    database = ClrMameProDAT(_write(tmp_path / 'test.dat', 'clrmamepro ( name x )\n' + text))

    with pytest.raises(InvalidFormat):
        len(database)


def test_invalid_header(tmp_path: Path) -> None:
    '''Malformed headers MUST be rejected when the file is loaded.'''
    with pytest.raises(InvalidFormat):
        ClrMameProDAT(_write(tmp_path / 'test.dat', 'clrmamepro ( name x'))


def test_match(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''ROMs MUST match the entries of a ClrMamePro DAT file by their data.'''
    rom_path = tmp_path / 'game.sms'
    copyfile(get_test_data('synthetic.sms'), rom_path)
    data = rom_path.read_bytes()
    sha1 = hashlib.sha1(data, usedforsecurity=False).hexdigest()
    database = ClrMameProDAT(_write(
        tmp_path / 'test.dat',
        f'clrmamepro ( name x )\ngame ( name "Game" rom ( name "Game.sms" size {len(data)} crc {zlib.crc32(data):08X} sha1 {sha1} ) )\n',
    ))

    assert [(match.entry.name, match.kind) for match in database.match(SMSModern(rom_path))] == [('Game', MatchKind.EXACT)]


def _written(database: ROMDatabase, *, strict: bool = False) -> tuple[str, WriteReport]:
    target = BytesIO()
    report = ClrMameProDAT.write(database, target, strict=strict)
    return target.getvalue().decode('utf-8'), report


def _losses(report: WriteReport) -> set[tuple[LossKind, str | None, str | None, str]]:
    return {(loss.kind, loss.entry, loss.item, loss.field) for loss in report.losses}


def test_write_metadata() -> None:
    '''The format MUST be writable, without flags.'''
    assert ClrMameProDAT.META.writable
    assert not ClrMameProDAT.META.internal
    assert ClrMameProDAT.check_flags({}) == {}


def test_write_round_trip(tmp_path: Path) -> None:
    '''A ClrMamePro DAT file written from one that was read MUST read back the same, apart from entries without files.'''
    source = ClrMameProDAT(_write(tmp_path / 'source.dat'))
    text, report = _written(source)
    copy = ClrMameProDAT(_write(tmp_path / 'target.dat', text))

    assert _losses(report) == {(LossKind.OMITTED_ENTRY, 'machine', None, 'items')}
    assert copy.metadata == source.metadata
    assert tuple(copy) == tuple(entry for entry in source if entry.name != 'machine')


def test_write_game_type(tmp_path: Path) -> None:
    '''A `type` value of `game` MUST be kept as a value, as entries read from game blocks have no type.'''
    source = ClrMameProDAT(_write(tmp_path / 'source.dat', 'game ( name g type game rom ( name a size 1 ) )\n'))
    assert next(iter(source)).extra == {'type': 'game'}
    output = tmp_path / 'out.dat'

    with output.open('wb') as target:
        report = ClrMameProDAT.write(source, target, strict=True)

    assert report.losses == ()
    assert tuple(ClrMameProDAT(output)) == tuple(source)


def test_write_layout(memory_database: Callable[..., ROMDatabase]) -> None:
    '''Files MUST be written as the blocks that MAME writes with `-listinfo`, with values in the order SabreTools writes them.

       The header is a `clrmamepro` block, and each entry a `game`,
       `machine`, or `resource` block, holding `name`, `description`,
       `year`, `manufacturer`, `category`, `cloneof`, and `romof` values,
       then `rom` and `disk` blocks with `name`, `size`, `crc`, `md5`,
       `sha1`, `status`, and `serial` values on a single line, and `sample`
       values. SabreTools quotes every value, and frit leaves sizes and
       hashes unquoted, as MAME does.'''
    metadata = DatabaseMetadata(
        name='Test - System', description='Test', version='1', author='A, B', homepage='Home', comment='Comment',
        extra=frozendict({'forcemerging': 'split', 'emulator': frozendict({'name': 'emu'})}),
    )
    entries = (
        DatabaseEntry(
            name='Game (World)', description='Game', parent='Parent', category='Games', serials=frozenset({'S-1'}),
            extra=frozendict({'romof': 'Parent', 'year': 1990, 'manufacturer': 'Maker', 'runnable': False, 'video': frozendict({
                'screen': 'raster', 'orientation': 'vertical',
            })}),
            items=(
                EntryItem(
                    name='game.bin', size=4, dump_status=DumpStatus.BAD, serial='S-1',
                    hashes=frozendict({'crc32': '0a1b2c3d', 'md5': '00' * 16, 'sha1': '11' * 20, 'sha256': '22' * 32}),
                    extra=frozendict({'merge': 'parent.bin'}),
                ),
                EntryItem(name='disk', kind=ItemKind.DISK, hashes=frozendict({'sha1': '33' * 20})),
                EntryItem(name='boom', kind=ItemKind.SAMPLE),
            ),
        ),
        DatabaseEntry(name='bios', items=(EntryItem(name='bios.rom', size=2),), extra=frozendict({'type': 'resource'})),
        DatabaseEntry(name='m', items=(EntryItem(name='m.rom', size=2),), extra=frozendict({'type': 'machine'})),
    )
    text, report = _written(memory_database(entries, metadata=metadata))

    assert report.losses == ()
    assert text == (
        'clrmamepro (\n'
        '\tname "Test - System"\n'
        '\tdescription "Test"\n'
        '\tversion "1"\n'
        '\tauthor "A, B"\n'
        '\thomepage "Home"\n'
        '\tcomment "Comment"\n'
        '\tforcemerging "split"\n'
        '\temulator ( name "emu" )\n'
        ')\n'
        '\n'
        'game (\n'
        '\tname "Game (World)"\n'
        '\tdescription "Game"\n'
        '\tyear "1990"\n'
        '\tmanufacturer "Maker"\n'
        '\tcategory "Games"\n'
        '\tcloneof "Parent"\n'
        '\tromof "Parent"\n'
        '\tserial "S-1"\n'
        '\trunnable "no"\n'
        f'\trom ( name "game.bin" size 4 crc 0a1b2c3d md5 {"00" * 16} sha1 {"11" * 20} sha256 {"22" * 32} status baddump '
        'serial "S-1" merge "parent.bin" )\n'
        f'\tdisk ( name "disk" sha1 {"33" * 20} )\n'
        '\tsample "boom"\n'
        '\tvideo ( screen "raster" orientation "vertical" )\n'
        ')\n'
        '\n'
        'resource (\n'
        '\tname "bios"\n'
        '\trom ( name "bios.rom" size 2 )\n'
        ')\n'
        '\n'
        'machine (\n'
        '\tname "m"\n'
        '\trom ( name "m.rom" size 2 )\n'
        ')\n'
        '\n'
    )


def test_write_quotes(memory_database: Callable[..., ROMDatabase]) -> None:
    '''Double quotes in values MUST be replaced with two single quotes, as SabreTools does, and reported.

       ClrMamePro DAT files have no escape syntax, so a double quote cannot
       be written inside a quoted value.'''
    entry = DatabaseEntry(name='The "Game"', items=(EntryItem(name='a"b', size=1),))
    text, report = _written(memory_database((entry,)))

    assert "name \"The ''Game''\"" in text
    assert "name \"a''b\"" in text
    assert _losses(report) == {(LossKind.CHANGED_VALUE, 'The "Game"', None, 'name'), (LossKind.CHANGED_VALUE, 'The "Game"', 'a"b', 'name')}

    with pytest.raises(DATWriteLossError):
        _written(memory_database((entry,)), strict=True)


def test_write_surrogates(memory_database: Callable[..., ROMDatabase], tmp_path: Path) -> None:
    '''Characters that UTF-8 cannot encode MUST be replaced with U+FFFD and reported, instead of making the write fail.

       Python uses lone surrogates for the bytes of file names that are not valid UTF-8.'''
    name = 'Game\udcff'
    entry = DatabaseEntry(name=name, items=(EntryItem(name=f'{name}.bin', size=1),), extra=frozendict({'key\udcff': 'value'}))
    text, report = _written(memory_database((entry,)))
    database = ClrMameProDAT(_write(tmp_path / 'db.dat', text))

    assert [(entry.name, [item.name for item in entry.items]) for entry in database] == [('Game\ufffd', ['Game\ufffd.bin'])]
    assert _losses(report) == {
        (LossKind.CHANGED_VALUE, name, None, 'name'),
        (LossKind.CHANGED_VALUE, name, f'{name}.bin', 'name'),
        (LossKind.DROPPED_FIELD, name, None, 'extra.key\udcff'),
    }


def test_write_header_clrmamepro(memory_database: Callable[..., ROMDatabase], tmp_path: Path) -> None:
    '''The attributes of the clrmamepro element of Logiqx XML DAT files MUST be written as values of the header.'''
    metadata = DatabaseMetadata(name='n', extra=frozendict({
        'clrmamepro': frozendict({'forcenodump': 'ignore', 'forcemerging': 'split', 'name': 'other', 'parts': ('1',)}),
    }))
    text, report = _written(memory_database((), metadata=metadata))

    assert text == 'clrmamepro (\n\tname "n"\n\tforcemerging "split"\n\tforcenodump "ignore"\n)\n\n'
    assert _losses(report) == {
        (LossKind.DROPPED_FIELD, None, None, 'metadata.clrmamepro.name'),
        (LossKind.DROPPED_FIELD, None, None, 'metadata.clrmamepro.parts'),
    }
    assert ClrMameProDAT(_write(tmp_path / 'test.dat', text)).metadata.extra == {'forcemerging': 'split', 'forcenodump': 'ignore'}
    assert _written(memory_database((), metadata=DatabaseMetadata(extra=frozendict({'clrmamepro': 'odd'}))))[0] == (
        'clrmamepro (\n\tclrmamepro "odd"\n)\n\n'
    )
    assert _written(memory_database(()))[0] == ''


def test_write_losses(memory_database: Callable[..., ROMDatabase], tmp_path: Path) -> None:
    '''Data that ClrMamePro DAT files cannot hold where it was read from MUST be reported.'''
    entry = DatabaseEntry(
        name='e', serials=frozenset({'S-2', 'S-1'}), support=SupportStatus.SUPPORTED,
        identifiers=frozendict({'id': '1'}),
        extra=frozendict({
            'type': 'software', 'description': 'moved', 'bad key': 'x', 'set': frozenset({1}), 'empty': frozendict(),
            'none': None, 'blob': b'\x01\xfe',
        }),
        items=(
            EntryItem(
                name='a', size=1, support=SupportStatus.SUPPORTED,
                hashes=frozendict({'crc32': '00000000', 'retroachievements_hash': 'ff' * 16}),
                extra=frozendict({'crc': 'dup', 'parts': ('1', '2')}),
            ),
            EntryItem(
                name='s', kind=ItemKind.SAMPLE, size=1, hashes=frozendict({'crc32': '00000000'}), serial='x',
                dump_status=DumpStatus.BAD, extra=frozendict({'k': 'v'}),
            ),
        ),
    )
    text, report = _written(memory_database((entry,)))
    copy, = ClrMameProDAT(_write(tmp_path / 'test.dat', text))

    assert (copy.name, copy.description, copy.serials, copy.extra) == ('e', 'moved', frozenset({'S-1'}), {
        'serial': 'S-2', 'id': '1', 'type': 'software', 'set': 'frozenset({1})', 'empty': frozendict(), 'blob': '01fe',
    })
    assert copy.items[0].hashes == {'crc32': '00000000'}
    assert copy.items[0].extra == {'retroachievements_hash': 'ff' * 16, 'parts': ('1', '2')}
    assert (copy.items[1].name, copy.items[1].kind) == ('s', ItemKind.SAMPLE)
    assert _losses(report) == {
        (LossKind.MOVED_FIELD, 'e', None, 'extra.description'),
        (LossKind.CHANGED_VALUE, 'e', None, 'extra.blob'),
        (LossKind.MOVED_FIELD, 'e', None, 'serials'),
        (LossKind.DROPPED_FIELD, 'e', None, 'support'),
        (LossKind.MOVED_FIELD, 'e', None, 'identifiers.id'),
        (LossKind.DROPPED_FIELD, 'e', None, 'extra.bad key'),
        (LossKind.CHANGED_VALUE, 'e', None, 'extra.set'),
        (LossKind.DROPPED_FIELD, 'e', 'a', 'support'),
        (LossKind.MOVED_FIELD, 'e', 'a', 'hashes.retroachievements_hash'),
        (LossKind.DROPPED_FIELD, 'e', 'a', 'extra.crc'),
        (LossKind.DROPPED_FIELD, 'e', 's', 'size'),
        (LossKind.DROPPED_FIELD, 'e', 's', 'hashes'),
        (LossKind.DROPPED_FIELD, 'e', 's', 'dump_status'),
        (LossKind.DROPPED_FIELD, 'e', 's', 'serial'),
        (LossKind.DROPPED_FIELD, 'e', 's', 'extra'),
    }


def test_write_moved_serial(memory_database: Callable[..., ROMDatabase]) -> None:
    '''A serial value kept as extra data MUST be reported as moved when the entry has no serial numbers of its own.'''
    entry = DatabaseEntry(name='e', items=(EntryItem(name='a', size=1),), extra=frozendict({'serial': 'S-0'}))
    text, report = _written(memory_database((entry,)))

    assert '\tserial "S-0"\n' in text
    assert _losses(report) == {(LossKind.MOVED_FIELD, 'e', None, 'extra.serial')}
