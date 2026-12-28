# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for reading and writing the placeholders of files whose data is not recorded, with and without the native parser.'''

from typing import TYPE_CHECKING
lazy import sys

lazy from unittest.mock import patch

import pytest

from frit.core.dat.formats.clrmamepro import ClrMameProDAT
from frit.core.dat.formats.logiqx import LogiqxDAT
from tests.helpers import requires_native
lazy from frit.core.dat.base import MemoryDatabase
lazy from frit.core.dat.formats.doscenter import DOSCenterDAT
lazy from frit.core.dat.formats.mame_listxml import MAMEListXML
lazy from frit.core.dat.types import DatabaseEntry, DumpStatus, EntryItem, ItemKind
lazy from frit.core.types.format import InvalidFormat

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

    from frit.core.dat.base import FileDatabase

type _Attributes = tuple[tuple[str, str], ...]

LENGTHS: Final = frozendict({'crc': 8, 'md5': 32, 'sha1': 40, 'sha256': 64})
MASKED: Final = tuple((name, 'x' * length) for name, length in LENGTHS.items())
REAL: Final = ('crc', '0123abcd')

#: Attributes of files that are placeholders.
PLACEHOLDERS: Final = (
    (('size', '-'), *MASKED),
    (('size', '0'), *MASKED),
    (*MASKED, ('size', '-')),
    (*MASKED, ('size', '0')),
    (MASKED[0], ('size', '0'), MASKED[2]),
    (('size', '0'), ('crc', 'XXXXXXXX')),
    (('size', '-'), ('crc', '')),
    (('size', '-'),),
)

#: Attributes of files that are not placeholders, and the size and hashes read from them.
RECORDED: Final[tuple[tuple[_Attributes, int | None, dict[str, str]], ...]] = (
    ((('size', '0'),), 0, {}),
    ((('size', '0'), ('crc', '00000000')), 0, {'crc32': '00000000'}),
    ((('size', '0'), REAL, MASKED[2]), 0, {'crc32': REAL[1], 'sha1': MASKED[2][1]}),
    ((('size', '0'), ('crc', 'xxxx')), 0, {'crc32': 'xxxx'}),
    ((('size', '5'), MASKED[0]), 5, {'crc32': MASKED[0][1]}),
    ((MASKED[0],), None, {'crc32': MASKED[0][1]}),
)

#: Attributes of files that are not valid.
INVALID: Final = (
    (('size', '-'), REAL),
    (REAL, *MASKED[1:], ('size', '-')),
    (('size', '-'), ('crc', 'xxxx')),
    (('size', '--'), MASKED[0]),
)


def _load(kind: str, attributes: _Attributes, directory: Path) -> FileDatabase:
    '''Return a database of one of the formats with a single file.'''
    path = directory / 'test.dat'

    if kind in ('logiqx', 'mame'):
        root, entry = ('datafile', 'game') if kind == 'logiqx' else ('mame', 'machine')
        text = ' '.join(f'{name}="{value}"' for name, value in attributes)
        path.write_text(f'<{root}><{entry} name="Game"><rom name="Game.cue" {text}/></{entry}></{root}>', encoding='utf-8')
        return (LogiqxDAT if kind == 'logiqx' else MAMEListXML)(path)

    if kind == 'clrmamepro':
        text = ' '.join(f'{name} "{value}"' for name, value in attributes)
        path.write_text(f'clrmamepro ( name x )\ngame ( name Game rom ( name "Game.cue" {text} ) )\n', encoding='utf-8')
        return ClrMameProDAT(path)

    text = ' '.join(f'{name} {value}' for name, value in attributes)
    path.write_text(f'DOSCenter (\n\tName: x\n)\n\ngame (\n\tname "Game.zip"\n\tfile ( name Game.cue {text} )\n)\n', encoding='utf-8')
    return DOSCenterDAT(path)


@pytest.fixture(params=(
    pytest.param('logiqx', id='logiqx'),
    pytest.param('native', id='logiqx-native', marks=requires_native('dat')),
    pytest.param('clrmamepro', id='clrmamepro'),
))
def kind(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> str:
    '''The format to read, with and without the native parser for Logiqx XML.'''
    if request.param == 'native':
        return 'logiqx'

    monkeypatch.setitem(sys.modules, 'frit.native.dat', None)
    return str(request.param)


@pytest.mark.parametrize('attributes', PLACEHOLDERS)
def test_placeholder(attributes: _Attributes, kind: str, tmp_path: Path) -> None:
    '''Placeholders MUST be read as good files without a size and hashes, whatever the order of their attributes.'''
    assert _load(kind, attributes, tmp_path)[0].items == (EntryItem(name='Game.cue'),)


@pytest.mark.parametrize(('attributes', 'size', 'hashes'), RECORDED)
def test_recorded(attributes: _Attributes, size: int | None, hashes: dict[str, str], kind: str, tmp_path: Path) -> None:
    '''Empty files, and files with any other value that is not a placeholder, MUST keep all of their values.'''
    assert _load(kind, attributes, tmp_path)[0].items == (EntryItem(name='Game.cue', size=size, hashes=frozendict(hashes)),)


@pytest.mark.parametrize('attributes', INVALID)
def test_invalid(attributes: _Attributes, kind: str, tmp_path: Path) -> None:
    '''A size of `-` next to a hash that is not a placeholder, and other sizes that are not numbers, MUST be rejected.'''
    with pytest.raises(InvalidFormat, match='Invalid size'):
        len(_load(kind, attributes, tmp_path))


def test_status(kind: str, tmp_path: Path) -> None:
    '''The other values of a placeholder MUST be kept.'''
    item = _load(kind, (*PLACEHOLDERS[0], ('status', 'nodump'), ('serial', 'S')), tmp_path)[0].items[0]
    assert item == EntryItem(name='Game.cue', dump_status=DumpStatus.NODUMP, serial='S')


@requires_native('dat')
@pytest.mark.parametrize('attributes', PLACEHOLDERS)
def test_native_without_fallback(attributes: _Attributes, tmp_path: Path) -> None:
    '''The native parser MUST read placeholders itself, as the slower parser would otherwise read the whole file again.'''
    database = _load('logiqx', attributes, tmp_path)
    with patch('frit.core.dat.formats._logiqx._elements', side_effect=AssertionError('Fell back to Python')):
        assert database[0].items == (EntryItem(name='Game.cue'),)


@pytest.mark.parametrize('native', (pytest.param(True, marks=requires_native('dat')), False))
@pytest.mark.parametrize('kind', ('mame', 'doscenter'))
def test_other_formats(kind: str, native: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Formats that share the parsers but do not use placeholders MUST NOT recognize them.'''
    if not native:
        monkeypatch.setitem(sys.modules, 'frit.native.dat', None)

    item = _load(kind, (('size', '0'), MASKED[0]), tmp_path)[0].items[0]
    assert (item.size, item.hashes) == (0, {'crc32': MASKED[0][1]})
    with pytest.raises(InvalidFormat, match='Invalid size'):
        len(_load(kind, (('size', '-'), MASKED[0]), tmp_path))


#: The files of an entry, of which only the sheets are written as placeholders.
WRITTEN: Final = (
    ('game.cue', None), ('game.GDI', None), ('game.bin', None), ('track.cue', 5), ('nodump.cue', None),
)


@pytest.mark.parametrize(('fmt', 'hashes', 'expected'), (
    (LogiqxDAT, ('crc32', 'sha1'), 'name="game.cue" size="-" crc="{0}" sha1="{2}"/>'),
    (LogiqxDAT, (), 'name="game.cue" size="-"/>'),
    (ClrMameProDAT, ('crc32', 'md5', 'sha1', 'sha256'), 'name "game.cue" size - crc {0} md5 {1} sha1 {2} sha256 {3} )'),
    (ClrMameProDAT, ('md5',), 'name "game.cue" size - md5 {1} )'),
))
def test_write_placeholder(fmt: type[LogiqxDAT | ClrMameProDAT], hashes: tuple[str, ...], expected: str, tmp_path: Path) -> None:
    '''Sheets without data MUST be written with a placeholder for each hash of the DAT, and MUST be read back without data.'''
    lengths = {'crc32': 8, 'md5': 32, 'sha1': 40, 'sha256': 64}
    entries = (
        DatabaseEntry(name='Game', items=tuple(
            EntryItem(name=name, size=size, dump_status=DumpStatus.NODUMP if name == 'nodump.cue' else DumpStatus.GOOD) for name, size in WRITTEN
        )),
        # The hashes are those of any entry, and not only of the one with the sheet.
        DatabaseEntry(name='Other', items=(
            EntryItem(name='other.bin', size=1, hashes=frozendict({name: 'a' * lengths[name] for name in hashes})),
            EntryItem(name='sample.cue', kind=ItemKind.SAMPLE),
        )),
    )
    path = tmp_path / 'test.dat'
    with path.open('w+b') as file:
        report = fmt.write(MemoryDatabase(entries), file)

    assert not report.losses
    text = path.read_text(encoding='utf-8')
    assert expected.format(*('x' * length for length in lengths.values())) in text
    # Only the two sheets without data that are not marked as missing have a size of `-`.
    assert (text.count('size="-"') + text.count('size - '), text.count('size - )')) == (2, 0)
    assert fmt(path)[0].items == entries[0].items
