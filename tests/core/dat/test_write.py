# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.dat.write.'''

import io
import os
import re

from enum import Enum
from typing import TYPE_CHECKING
lazy import shutil

import pytest

from frit.core.dat.base import FileDatabase
from frit.core.dat.filter import EntryFilter
from frit.core.dat.types import DatabaseEntry, DatabaseMetadata, EntryItem, SupportStatus
from frit.core.dat.write import WritableDatabase
from frit.core.file.node import CreateFlag
lazy from frit.core import util
lazy from frit.core.dat.formats.clrmamepro import ClrMameProDAT
lazy from frit.core.dat.formats.logiqx import LogiqxDAT
lazy from frit.core.dat.registry import DATABASE_REGISTRY
lazy from frit.core.dat.write import (
    DATConversionError,
    DATWriteLossError,
    LossKind,
    LossRecorder,
    WriteLoss,
    check_source_format,
    convert_collection,
    convert_database,
    fallback_text,
    filter_entries,
    output_extension,
    output_file,
    output_name,
    portable_component,
    scalar_text,
    writable_entry,
    writable_format,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Sequence
    from pathlib import Path
    from typing import Final, Self

    from frit.core.dat.base import ROMDatabase
    from frit.core.file.node import CreateFlagValue
    from frit.core.types.file import ROBinary, WRBinary
    from frit.core.types.info import InfoProp


class _Writable(
    FileDatabase, WritableDatabase,
    name='frit writable test database',
    id='frit-writable-test-db',
    file_extensions=frozenset({'.writable', '.wr'}),
    write_flags=frozendict({
        'upper': CreateFlag(type=bool, default=False, doc='Write names in uppercase.'),
        'mode': CreateFlag(type=str, default='plain', doc='Writing mode.', choices=('plain', 'fancy')),
    }),
):
    '''A writable format defined only for these tests, writing one line per entry and recording support as lost.'''
    __slots__ = ()

    @classmethod
    def _probe(cls: type[_Writable], head: bytes) -> bool:
        return False

    def _load_metadata(self: Self, file: ROBinary) -> DatabaseMetadata:
        raise NotImplementedError

    def _load_entries(self: Self, file: ROBinary) -> tuple[DatabaseEntry, ...]:
        raise NotImplementedError

    @classmethod
    def _write(
        cls: type[_Writable],
        metadata: DatabaseMetadata,
        entries: Sequence[DatabaseEntry],
        target: WRBinary,
        flags: frozendict[str, CreateFlagValue],
        recorder: LossRecorder,
        /,
    ) -> None:
        target.write(f'{metadata.name}|{flags["mode"]}\n'.encode())

        for entry in entries:
            target.write(f'{entry.name.upper() if flags["upper"] else entry.name}\n'.encode())

            if entry.support is not None:
                recorder.record(LossKind.DROPPED_FIELD, 'support', 'Not supported', entry=entry.name)


def _rom(name: str, size: int | None = None, hashes: frozendict[str, str] = frozendict()) -> DatabaseEntry:
    return DatabaseEntry(name=name, items=(EntryItem(name=f'{name}.bin', size=size, hashes=hashes),))


_GOOD: Final = _rom('good', size=4)
_HASHED: Final = _rom('hashed', hashes=frozendict({'crc32': '00000000'}))
_EMULATOR: Final = _rom('emulator', hashes=frozendict({'bizhawk_hash': 'abcd'}))
_SUPPORTED: Final = DatabaseEntry(name='supported', items=_GOOD.items, support=SupportStatus.SUPPORTED)


def test_metadata() -> None:
    '''Writable formats MUST be marked as writable, with their flags, and other formats MUST NOT.'''
    info = _Writable.META.info

    assert (info['writable'], info['internal']) == (True, False)
    assert info['write_flags'] == {
        'upper': {'type': 'bool', 'default': False, 'description': 'Write names in uppercase.'},
        'mode': {'type': 'str', 'default': 'plain', 'description': 'Writing mode.', 'choices': ('plain', 'fancy')},
    }

    for fmt in ('frit-dat-cache-v1', 'frit-ra-json'):
        assert DATABASE_REGISTRY[fmt].META.internal

    assert not DATABASE_REGISTRY['openmsx-xml'].META.internal
    assert not DATABASE_REGISTRY['openmsx-xml'].META.writable


def test_flags_require_writable() -> None:
    '''Formats that cannot be written MUST NOT declare write flags.'''
    with pytest.raises(TypeError):
        class _Bad(
            FileDatabase,
            name='bad', id='frit-bad-test-db', file_extensions=frozenset({'.bad'}),
            write_flags=frozendict({'x': CreateFlag(type=bool, default=False, doc='x')}),
        ):
            __slots__ = ()


@pytest.mark.parametrize('flags', (
    {'other': True},
    {'upper': 1},
    {'mode': 'odd'},
))
def test_check_flags_invalid(flags: dict[str, CreateFlagValue]) -> None:
    '''Unknown flags, values of the wrong type, and values outside the declared choices MUST be rejected.'''
    with pytest.raises(ValueError):
        _Writable.check_flags(flags)


def test_check_flags() -> None:
    '''Flags MUST be returned with defaults filled in.'''
    assert _Writable.check_flags({'upper': True}) == {'upper': True, 'mode': 'plain'}


def test_writable_entry() -> None:
    '''Entries MUST be writable exactly when some file has a size or a hash of its data.'''
    assert writable_entry(_GOOD)
    assert writable_entry(_HASHED)
    assert not writable_entry(_EMULATOR)
    assert not writable_entry(DatabaseEntry(name='empty'))


def test_write(memory_database: Callable[..., ROMDatabase]) -> None:
    '''Writing MUST leave out entries that cannot be written, and report them and the losses of the format.'''
    target = io.BytesIO()
    database = memory_database((_GOOD, _EMULATOR, _SUPPORTED, _HASHED), metadata=DatabaseMetadata(name='Test'))
    report = _Writable.write(database, target, {'upper': True})

    assert target.getvalue() == b'Test|plain\nGOOD\nSUPPORTED\nHASHED\n'
    assert (report.format, report.name, report.entries, report.path) == ('frit-writable-test-db', 'Test', 3, None)
    assert report.losses == (
        WriteLoss(kind=LossKind.OMITTED_ENTRY, field='items', detail='No file has a size or a hash of its data', entry='emulator'),
        WriteLoss(kind=LossKind.DROPPED_FIELD, field='support', detail='Not supported', entry='supported'),
    )
    assert report.info == {
        'format': 'frit-writable-test-db', 'name': 'Test', 'path': None, 'entries': 3, 'filtered': 0,
        'losses': tuple(loss.info for loss in report.losses),
    }
    assert report.losses[1].info == {
        'kind': LossKind.DROPPED_FIELD, 'field': 'support', 'detail': 'Not supported', 'entry': 'supported', 'item': None,
    }
    assert str(report.losses[1]) == "entry 'supported': support: Not supported"
    assert str(WriteLoss(kind=LossKind.CHANGED_VALUE, field='name', detail='x', entry='e', item='i')) == "entry 'e': file 'i': name: x"
    assert str(WriteLoss(kind=LossKind.DROPPED_FIELD, field='comment', detail='y')) == 'comment: y'


def test_write_writable_entry_hook(memory_database: Callable[..., ROMDatabase], monkeypatch: pytest.MonkeyPatch) -> None:
    '''Formats MUST be able to change which entries are written by overriding _writable_entry(), which defaults to writable_entry().'''
    database = memory_database((_GOOD, _EMULATOR), metadata=DatabaseMetadata(name='Test'))
    blake3 = _rom('blake3', hashes=frozendict({'blake3': '00' * 32}))

    assert _Writable._writable_entry(_GOOD)
    assert not _Writable._writable_entry(_EMULATOR)
    assert not LogiqxDAT._writable_entry(blake3)

    monkeypatch.setattr(_Writable, '_writable_entry', classmethod(lambda cls, entry: True))
    target = io.BytesIO()
    report = _Writable.write(database, target)

    assert target.getvalue() == b'Test|plain\ngood\nemulator\n'
    assert report.losses == ()


def test_write_strict(memory_database: Callable[..., ROMDatabase]) -> None:
    '''Strict writes MUST raise DATWriteLossError when data is lost, and succeed otherwise.'''
    lossy = memory_database([_rom(f'e{i}') for i in range(7)], name='Lossy')

    with pytest.raises(DATWriteLossError, match=r'Writing Lossy as frit-writable-test-db would lose data: .*\(and 2 more\)') as error:
        _Writable.write(lossy, io.BytesIO(), strict=True)

    assert len(error.value.report.losses) == 7

    with pytest.raises(DATWriteLossError) as error:
        _Writable.write(memory_database((_EMULATOR,)), io.BytesIO(), strict=True)

    assert 'more' not in str(error.value)
    assert _Writable.write(memory_database((_GOOD,)), io.BytesIO(), strict=True).losses == ()


def _clone(name: str, parent: str | None, extra: dict[str, InfoProp] | None = None, **item: InfoProp) -> DatabaseEntry:
    items = (EntryItem(name=f'{name}.bin', size=1, extra=frozendict(item)),)
    return DatabaseEntry(name=name, parent=parent, items=items, extra=frozendict(extra or {}))


_NO_BETA: Final = EntryFilter(exclude=(re.compile(r'\(Beta\)'),))


def test_filter_entries() -> None:
    '''The first clone that passes MUST become the parent of the others when the parent is rejected, fixing references to it.'''
    entries = (
        _clone('Game (Beta)', None, {'romof': 'bios'}),
        _clone('Game (USA)', 'Game (Beta)', {'romof': 'Game (Beta)', 'cloneofid': '1'}, merge='Game (Beta).bin'),
        _clone('Game (Europe)', 'Game (Beta)', {'romof': 'Game (Beta)', 'cloneofid': '1'}, merge='Game (Beta).bin'),
        _clone('Game (Japan) (Beta)', 'Game (Beta)'),
        _clone('Game (World)', 'Game (Beta)'),
        _clone('Other (Beta)', None),
        _clone('Other (USA)', 'Other (Beta)', {'romof': 'Other (Beta)', 'cloneofid': '5'}),
        _clone('Other (Japan)', 'Other (Beta)', {'romof': 'Other (Beta)'}),
        _clone('Third', None),
        _clone('Third (Rev 1)', 'Third', {'romof': 'Third'}, merge='Third.bin'),
        _clone('Orphan', 'Missing'),
    )
    usa = DatabaseEntry(
        name='Game (USA)', items=(EntryItem(name='Game (USA).bin', size=1),), identifiers=frozendict({'id': '2'}),
        parent='Game (Beta)', extra=frozendict({'romof': 'Game (Beta)', 'cloneofid': '1'}),
    )
    recorder = LossRecorder()
    kept, filtered = filter_entries((entries[0], usa, *entries[2:]), _NO_BETA, recorder)

    assert filtered == 3
    assert [(entry.name, entry.parent) for entry in kept] == [
        ('Game (USA)', None),
        ('Game (Europe)', 'Game (USA)'),
        ('Game (World)', 'Game (USA)'),
        ('Other (USA)', None),
        ('Other (Japan)', 'Other (USA)'),
        ('Third', None),
        ('Third (Rev 1)', 'Third'),
        ('Orphan', 'Missing'),
    ]
    assert kept[0].extra == {'romof': 'bios'}
    assert kept[1].extra == {'romof': 'Game (USA)', 'cloneofid': '2'}
    assert kept[1].items[0].extra == {}
    assert kept[2].extra == {}
    assert kept[3].extra == {}
    assert kept[4].extra == {'romof': 'Other (USA)'}
    assert kept[6] == entries[9]
    assert [(loss.kind, loss.field, loss.entry, loss.item) for loss in recorder.losses] == [
        (LossKind.CHANGED_VALUE, 'extra.romof', 'Game (USA)', None),
        (LossKind.CHANGED_VALUE, 'extra.cloneofid', 'Game (USA)', None),
        (LossKind.CHANGED_VALUE, 'extra.romof', 'Game (Europe)', None),
        (LossKind.CHANGED_VALUE, 'extra.cloneofid', 'Game (Europe)', None),
        (LossKind.CHANGED_VALUE, 'extra.merge', 'Game (Europe)', 'Game (Europe).bin'),
        (LossKind.CHANGED_VALUE, 'extra.romof', 'Other (USA)', None),
        (LossKind.CHANGED_VALUE, 'extra.cloneofid', 'Other (USA)', None),
        (LossKind.CHANGED_VALUE, 'extra.romof', 'Other (Japan)', None),
    ]
    assert recorder.losses[0].detail == "Changed to 'bios' because the parent 'Game (Beta)' was filtered out"
    assert recorder.losses[5].detail == "Removed because the parent 'Other (Beta)' was filtered out"
    assert recorder.losses[4].detail == "Removed because the parent 'Game (Beta)' was filtered out"


def test_filter_entries_chains() -> None:
    '''Clones of rejected clones MUST get their nearest ancestor that passes, or else elect one from their rejected ancestors.'''
    entries = (
        _clone('Game', None),
        _clone('Game (Beta)', 'Game'),
        _clone('Game (USA)', 'Game (Beta)', {'romof': 'Game (Beta)'}),
        _clone('Root (Beta)', None, {'romof': 'bios'}),
        _clone('Mid (Beta)', 'Root (Beta)', {'romof': 'Root (Beta)'}),
        _clone('Leaf', 'Mid (Beta)', {'romof': 'Mid (Beta)'}),
        _clone('Other Leaf', 'Root (Beta)', {'romof': 'Root (Beta)'}),
        _clone('Loop A (Beta)', 'Loop B (Beta)'),
        _clone('Loop B (Beta)', 'Loop A (Beta)'),
        _clone('Looped', 'Loop A (Beta)'),
    )
    recorder = LossRecorder()
    kept, filtered = filter_entries(entries, _NO_BETA, recorder)

    assert filtered == 5
    assert [(entry.name, entry.parent, entry.extra.get('romof')) for entry in kept] == [
        ('Game', None, None),
        ('Game (USA)', 'Game', 'Game'),
        ('Leaf', None, 'bios'),
        ('Other Leaf', 'Leaf', 'Leaf'),
        ('Looped', None, None),
    ]


def test_write_filtered(memory_database: Callable[..., ROMDatabase], tmp_path: Path) -> None:
    '''Only the entries that pass the filter MUST be written, and the number left out MUST be reported.'''
    database = memory_database((_GOOD, _rom('beta (Beta)', size=1), _EMULATOR), metadata=DatabaseMetadata(name='Test'))
    target = io.BytesIO()
    report = _Writable.write(database, target, entry_filter=_NO_BETA)

    assert target.getvalue() == b'Test|plain\ngood\n'
    assert (report.entries, report.filtered, len(report.losses)) == (1, 1, 1)
    assert report.info['filtered'] == 1
    assert _Writable.write(database, io.BytesIO(), entry_filter=EntryFilter()).filtered == 0

    path = tmp_path / 'out.wr'
    assert convert_database(database, _Writable, path, entry_filter=_NO_BETA).filtered == 1
    assert path.read_bytes() == b'Test|plain\ngood\n'
    reports = convert_collection((database,), _Writable, tmp_path / 'dir', entry_filter=_NO_BETA)
    assert [(report.path, report.filtered) for report in reports] == [(tmp_path / 'dir' / 'Test.wr', 1)]


def test_writable_format() -> None:
    '''Only registered writable formats MUST be returned.'''
    owner = object()
    DATABASE_REGISTRY.register(_Writable, owner=owner)

    try:
        assert writable_format('frit-writable-test-db') is _Writable
    finally:
        DATABASE_REGISTRY.unregister(_Writable, owner=owner)

    with pytest.raises(DATConversionError, match='cannot be written'):
        writable_format('openmsx-xml')

    with pytest.raises(DATConversionError, match='not a recognized'):
        writable_format('no-such-format')


def test_check_source_format() -> None:
    '''Registered formats that are not internal MUST be accepted as conversion sources, and others rejected.'''
    check_source_format('openmsx-xml')
    check_source_format('logiqx')

    for fmt in ('frit-dat-cache-v1', 'frit-ra-json'):
        with pytest.raises(DATConversionError, match='internal'):
            check_source_format(fmt)

    with pytest.raises(DATConversionError, match='not a recognized'):
        check_source_format('sqlite')


def test_convert_database(memory_database: Callable[..., ROMDatabase], tmp_path: Path) -> None:
    '''Conversion MUST write a new file, and MUST NOT replace an existing one or leave a file behind when strict writing fails.'''
    path = tmp_path / 'out.wr'
    report = convert_database(memory_database((_GOOD,), name='DB'), _Writable, path, {'mode': 'fancy'})

    assert path.read_bytes() == b'None|fancy\ngood\n'
    assert (report.path, report.entries, report.name) == (path, 1, 'DB')

    with pytest.raises(FileExistsError):
        convert_database(memory_database((_GOOD,)), _Writable, path)

    assert path.read_bytes() == b'None|fancy\ngood\n'

    with pytest.raises(DATWriteLossError):
        convert_database(memory_database((_EMULATOR,)), _Writable, tmp_path / 'strict.wr', strict=True)

    assert sorted(os.listdir(tmp_path)) == ['out.wr']


def test_output_name() -> None:
    '''Output names MUST be safe on every platform and unique without regard to case.'''
    used: set[str] = set()

    assert output_name('Nintendo - Game Boy', '.dat', used) == 'Nintendo - Game Boy.dat'
    assert output_name('nintendo - game boy', '.dat', used) == 'nintendo - game boy-1.dat'
    assert output_name('Nintendo - Game Boy', '.dat', used) == 'Nintendo - Game Boy-2.dat'
    assert output_name('a/b:c*?"<>|\\\x01. ', '.dat', used) == 'a_b_c________.dat'
    assert output_name('...', '.dat', used) == 'database.dat'
    assert used == {'nintendo - game boy.dat', 'nintendo - game boy-1.dat', 'nintendo - game boy-2.dat', 'a_b_c________.dat', 'database.dat'}


@pytest.mark.parametrize(('name', 'expected'), (
    ('NUL', 'NUL_.dat'),
    ('nul', 'nul_.dat'),
    ('Con ', 'Con_.dat'),
    ('aux.v2', 'aux_.v2.dat'),
    ('COM1', 'COM1_.dat'),
    ('lpt\u00b9', 'lpt\u00b9_.dat'),
    ('CONIN$', 'CONIN$_.dat'),
    ('PRN ', 'PRN_.dat'),
    ('NULL', 'NULL.dat'),
    ('COM0', 'COM0.dat'),
    ('Con - Game', 'Con - Game.dat'),
))
def test_output_name_reserved(name: str, expected: str) -> None:
    '''Names that Windows reserves for devices, whatever follows them, MUST be changed on every platform.'''
    assert output_name(name, '.dat', set()) == expected


def test_portable_component() -> None:
    '''Components MUST be made safe in the same way as output names, and MUST be empty if nothing is left of them.'''
    assert portable_component('a:b.nes') == 'a_b.nes'
    assert portable_component('aux.nes') == 'aux_.nes'
    assert portable_component('Dr. ') == 'Dr'
    assert portable_component('. .') == ''


def test_convert_collection(memory_database: Callable[..., ROMDatabase], tmp_path: Path) -> None:
    '''Each database MUST be written to its own file named after it, with the shortest extension of the format.'''
    directory = tmp_path / 'new' / 'dir'
    databases = (
        memory_database((_GOOD,), metadata=DatabaseMetadata(name='One')),
        memory_database((_HASHED,), metadata=DatabaseMetadata(name='one')),
        memory_database((_EMULATOR, _GOOD), name='Two'),
    )
    reports = convert_collection(databases, _Writable, directory)

    assert [(report.path, report.entries, len(report.losses)) for report in reports] == [
        (directory / 'One.wr', 1, 0),
        (directory / 'one-1.wr', 1, 0),
        (directory / 'Two.wr', 1, 1),
    ]
    assert (directory / 'one-1.wr').read_bytes() == b'one|plain\nhashed\n'

    (tmp_path / 'other').mkdir()
    (tmp_path / 'other' / 'One.wr').write_bytes(b'kept')

    with pytest.raises(FileExistsError):
        convert_collection(databases[2:] + databases[:1], _Writable, tmp_path / 'other')

    assert sorted(os.listdir(tmp_path / 'other')) == ['One.wr']
    assert (tmp_path / 'other' / 'One.wr').read_bytes() == b'kept'


def test_convert_collection_names(memory_database: Callable[..., ROMDatabase], tmp_path: Path) -> None:
    '''Files MUST have the given names, and nothing MUST be written unless there is one for each database and all of them differ.'''
    databases = (memory_database((_GOOD,), name='One'), memory_database((_GOOD,), name='One'))
    reports = convert_collection(databases, _Writable, tmp_path / 'dir', names=iter(('b.x', 'a.x')))
    assert [report.path for report in reports] == [tmp_path / 'dir' / 'b.x', tmp_path / 'dir' / 'a.x']

    made: list[int] = []

    def make() -> Iterator[ROMDatabase]:
        for number, database in enumerate(databases):
            written = tuple((tmp_path / 'lazy').glob('*/*'))
            assert len(written) == number, 'A database was taken before the one before it was written'
            made.append(number)
            yield database

    convert_collection(make(), _Writable, tmp_path / 'lazy', names=('a.x', 'b.x'))
    assert made == [0, 1]

    for names, message in ((('a.x', 'A.X'), 'have to be different'), (('a.x',), 'shorter')):
        with pytest.raises(ValueError, match=message):
            convert_collection(databases, _Writable, tmp_path / 'other', names=names)
    with pytest.raises(FileExistsError):
        convert_collection(databases, _Writable, tmp_path / 'dir', names=('c.x', 'a.x'))

    assert sorted(os.listdir(tmp_path)) == ['dir', 'lazy']
    assert sorted(os.listdir(tmp_path / 'dir')) == ['a.x', 'b.x']


def test_convert_collection_failure(memory_database: Callable[..., ROMDatabase], tmp_path: Path) -> None:
    '''If any database fails, none of the files MUST be left in place, and a directory the call created MUST be removed.'''
    databases = (memory_database((_GOOD,), name='One'), memory_database((_EMULATOR, _GOOD), name='Two'))
    directory = tmp_path / 'new'

    with pytest.raises(DATWriteLossError):
        convert_collection(databases, _Writable, directory, strict=True)

    assert not directory.exists()

    existing = tmp_path / 'existing'
    existing.mkdir()

    with pytest.raises(DATWriteLossError):
        convert_collection(databases, _Writable, existing, strict=True)

    assert os.listdir(existing) == []


def test_convert_collection_publish_failure(
    memory_database: Callable[..., ROMDatabase], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''If moving a file into place fails, the files already moved MUST be removed again.'''
    databases = (memory_database((_GOOD,), name='One'), memory_database((_GOOD,), name='Two'))
    published: list[Path] = []

    def publish(temporary: Path, target: Path) -> None:
        if published:
            raise OSError('publish failed')

        published.append(target)
        shutil.copyfile(temporary, target)

    monkeypatch.setattr(util, 'publish_new_output', publish)

    with pytest.raises(OSError, match='publish failed'):
        convert_collection(databases, _Writable, tmp_path)

    assert published == [tmp_path / 'One.wr']
    assert os.listdir(tmp_path) == []


def test_scalar_text() -> None:
    '''Single values MUST be converted to the text DAT files use for them, and other values MUST NOT.'''
    assert scalar_text('x') == 'x'
    assert (scalar_text(True), scalar_text(False)) == ('yes', 'no')
    assert scalar_text(LossKind.MOVED_FIELD) == 'moved-field'
    class Number(Enum):
        ONE = 1

    assert scalar_text(Number.ONE) == '1'
    assert (scalar_text(12), scalar_text(1.5)) == ('12', '1.5')

    values: tuple[InfoProp, ...] = (None, ('a',), frozendict({'a': 'b'}), frozenset({'a'}), b'a')

    for value in values:
        assert scalar_text(value) is None


def test_fallback_text() -> None:
    '''Binary values MUST be written as hexadecimal, and other values as their string representation.'''
    assert fallback_text(b'\x00\xff') == ('00ff', 'A binary value was written as hexadecimal')
    assert fallback_text(frozenset({1})) == ('frozenset({1})', 'A frozenset value was written as text')


def test_output_file(tmp_path: Path) -> None:
    '''An existing directory MUST be given a file named after the database, with the shortest extension of the format.'''
    assert output_extension(ClrMameProDAT) == '.dat'
    assert output_file(tmp_path / 'out.txt', 'A: B', ClrMameProDAT) == tmp_path / 'out.txt'
    assert output_file(tmp_path, 'A: B', ClrMameProDAT) == tmp_path / 'A_ B.dat'
