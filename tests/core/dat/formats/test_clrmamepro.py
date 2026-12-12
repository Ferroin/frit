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

lazy from shutil import copyfile

import pytest

from frit.core.dat.registry import DATABASE_REGISTRY
lazy from frit.core.dat.formats.clrmamepro import ClrMameProDAT
lazy from frit.core.dat.match import MatchKind
lazy from frit.core.dat.types import DumpStatus, ItemKind
lazy from frit.core.formats.sega.sms import SMSModern
lazy from frit.core.types.format import FormatMatch, InvalidFormat

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Final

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
