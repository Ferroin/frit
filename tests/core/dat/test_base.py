# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.dat.base, using the test database format from conftest.py.

   Expected hash values for ROMs are computed independently with hashlib and zlib.'''

from typing import TYPE_CHECKING, ClassVar, cast
lazy import gzip
lazy import hashlib
lazy import os
lazy import zlib

lazy from io import BytesIO
lazy from shutil import copyfile
lazy from types import SimpleNamespace, new_class
lazy from zipfile import ZipFile

import pytest

from frit.core.dat import collection
from frit.core.dat.match import MatchKind, MatchSubject, SubjectView
from tests.helpers import UNDERIVED_META, IdentifierROM, ViewHashes, write_dreamcast_sheet
lazy from frit.core.dat.base import FileDatabase, MemoryDatabase, SourceChanged
lazy from frit.core.dat.diskcache import DiskCache
lazy from frit.core.dat.formats.frit_cache import DATCache
lazy from frit.core.dat.lru import LRUCache
lazy from frit.core.dat.registry import DATABASE_REGISTRY
lazy from frit.core.dat.types import DatabaseEntry, DatabaseMetadata, DumpStatus, EntryItem, ItemKind, SupportStatus
lazy from frit.core.file import open_file
lazy from frit.core.file.patch.ips import IPSPatch
lazy from frit.core.formats.arcade.arcade import ArcadeROM
lazy from frit.core.formats.sega.sms import SMSModern
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom.base import ROMFile, ROMView, ROMViewRole
lazy from frit.core.rom.hash import hash_data
lazy from frit.core.types.format import FormatMatch, InvalidFormat
lazy from frit.core.util import path_fingerprint, replace_file
lazy from tests.disc_descriptors import DescriptorTrack, write_ccd

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Any, Final, Self

    from frit.core.rom.base import ROM
    from frit.core.types.file import ROBinary


def _write(path: Path, *lines: str) -> Path:
    path.write_text('\n'.join(('FRITTESTDB', *lines)) + '\n')
    return path


def _rom(get_test_data: Callable[[str], Path], tmp_path: Path, name: str = 'game.sms') -> Path:
    path = tmp_path / name
    copyfile(get_test_data('synthetic.sms'), path)
    return path


def _hashes(data: bytes) -> dict[str, str]:
    return {
        'crc32': f'{zlib.crc32(data):08x}',
        'md5': hashlib.md5(data, usedforsecurity=False).hexdigest(),
        'sha1': hashlib.sha1(data, usedforsecurity=False).hexdigest(),
    }


def test_default_detection_priority(test_format: type[FileDatabase], tmp_path: Path) -> None:
    '''A DAT with an explicit preferred priority wins over the default when both match.'''
    from frit.core.types.format import PRIORITY_DEFAULT, PRIORITY_STEP

    path = _write(tmp_path / 'db.testdb')
    registry = collection.DATABASE_REGISTRY
    assert test_format.META.priority == PRIORITY_DEFAULT
    assert registry.best_format(path) is test_format

    preferred = new_class('Preferred', (test_format,), {
        'name': 'Preferred DAT', 'id': 'preferred-dat', 'file_extensions': frozenset({'.testdb'}),
        'priority': PRIORITY_DEFAULT - PRIORITY_STEP,
    }, lambda ns: ns.update({'__slots__': ()}))
    registry.register(preferred)
    assert registry.best_format(path) is preferred


def test_load(test_format: type[FileDatabase], tmp_path: Path) -> None:
    '''Databases MUST read their metadata when loaded and act as a sequence of their entries.'''
    path = _write(
        tmp_path / 'db.testdb',
        'name=Test DB', 'version=1',
        'entry|Game A||SER-1|', 'item|a.bin|4|crc32=DEADBEEF|||',
        'entry|Game B|Game A||supported', 'item|b.bin|||nodump|SER-2|disk',
        'entry|Game A|||',
    )
    database = test_format(path)

    assert database.path == path
    assert database.skip_container_formats == frozenset()
    assert database.name == 'Test DB'
    assert database.metadata.extra == {'version': '1'}
    assert len(database) == 3
    assert database[0].name == 'Game A'
    assert database[0].serials == frozenset({'SER-1'})
    assert database[0].items[0].hashes == {'crc32': 'deadbeef'}
    assert database[1].parent == 'Game A'
    assert database[1].support is SupportStatus.SUPPORTED
    assert database[1].items[0].dump_status is DumpStatus.NODUMP
    assert database[1].items[0].kind is ItemKind.DISK
    assert database[1:] == (database[1], database[2])
    assert [entry.name for entry in database] == ['Game A', 'Game B', 'Game A']
    assert database.entries_named('Game A') == (database[0], database[2])
    assert database.info == {
        'path': path,
        'format': 'frit test database',
        'name': 'Test DB',
        'metadata': database.metadata.info,
        'entries': 3,
    }


@pytest.mark.parametrize('replace', [False, True])
def test_entries_from_changed_file(test_format: type[FileDatabase], tmp_path: Path, replace: bool) -> None:
    '''Entries MUST NOT be read from a file that has changed since the metadata of the database was read.'''
    path = _write(tmp_path / 'a.testdb', 'name=Old', 'entry|Old game|||')
    database = test_format(path)
    assert database.source_fingerprint == path_fingerprint(path)
    st = path.stat()

    if replace:
        # Replacing the file while keeping its modification time and size is noticed as well.
        replace_file(_write(tmp_path / 'b.testdb', 'name=New', 'entry|New game|||'), path)
        os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
    else:
        _write(path, 'name=New', 'entry|New game|||')
        os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 2_000_000_000))

    with pytest.raises(SourceChanged, match='has changed'):
        tuple(database)

    reloaded = test_format(path)
    assert reloaded.name == 'New'
    assert [e.name for e in reloaded] == ['New game']


def test_file_changed_while_entries_read(test_format: type[FileDatabase], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Entries MUST NOT be returned if the file changes while they are read.'''
    path = _write(tmp_path / 'a.testdb', 'name=Old', 'entry|Old game|||')
    database = test_format(path)
    load_entries = test_format._load_entries

    def change(self: FileDatabase, file: ROBinary) -> tuple[DatabaseEntry, ...]:
        entries = load_entries(self, file)
        replace_file(_write(tmp_path / 'b.testdb', 'name=New'), path)
        return entries

    monkeypatch.setattr(test_format, '_load_entries', change)

    with pytest.raises(SourceChanged):
        tuple(database)


def test_entries_loaded_lazily(test_format: type[FileDatabase], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Entries MUST only be read the first time they are needed, and only once.'''
    calls = []
    load = test_format._load_entries

    def counted(self: FileDatabase, file: ROBinary) -> tuple[DatabaseEntry, ...]:
        calls.append(1)
        return load(self, file)

    monkeypatch.setattr(test_format, '_load_entries', counted)
    database = test_format(_write(tmp_path / 'db.testdb', 'entry|Game|||'))

    assert calls == []
    assert len(database) == 1
    assert database[0].name == 'Game'
    assert calls == [1]


def test_name_fallback(test_format: type[FileDatabase], tmp_path: Path) -> None:
    '''Databases MUST be named by their description, or else by their file name, if their metadata has no name.'''
    assert test_format(_write(tmp_path / 'described.testdb', 'description=Described')).name == 'Described'
    assert test_format(_write(tmp_path / 'unnamed.testdb')).name == 'unnamed'


def test_load_containers(test_format: type[FileDatabase], tmp_path: Path) -> None:
    '''Databases MUST be loadable from compressed files and archive members, but not from archives as a whole.'''
    data = _write(tmp_path / 'db.testdb', 'name=Packed').read_bytes()
    compressed = tmp_path / 'db.testdb.gz'
    compressed.write_bytes(gzip.compress(data))
    archive = tmp_path / 'dbs.zip'

    with ZipFile(archive, 'w') as output:
        output.writestr('db.testdb', data)

    assert test_format(compressed).name == 'Packed'
    assert test_format(archive / 'db.testdb').name == 'Packed'

    with pytest.raises(InvalidFormat):
        test_format(archive)

    with pytest.raises(InvalidFormat):
        test_format(compressed, skip_container_formats=('gzip',))


def test_load_invalid(test_format: type[FileDatabase], tmp_path: Path) -> None:
    '''Files not in the format MUST be rejected, and patching MUST NOT be allowed.'''
    path = tmp_path / 'db.testdb'
    path.write_text('something else\n')

    with pytest.raises(InvalidFormat):
        test_format(path)

    _write(path)

    for kwargs in ({'patches': ('fix.ips',)}, {'autopatch': True}):
        with pytest.raises(TypeError):
            test_format(path, **kwargs)


def test_definition_not_registered(test_format: type[FileDatabase]) -> None:
    '''Defining a format MUST NOT register it, as formats are registered by the plugins providing them.'''
    new_class('Intermediate', (test_format,), {'base': True}, lambda ns: ns.update({'__slots__': ()}))
    new_class(
        'Other', (test_format,), {'name': 'Other', 'id': 'frit-test-other-db', 'file_extensions': frozenset({'.otherdb'})},
        lambda ns: ns.update({'__slots__': ()}),
    )

    assert collection.DATABASE_REGISTRY['frit-test-db'] is test_format
    assert len(collection.DATABASE_REGISTRY) == 1
    assert 'frit-test-other-db' not in DATABASE_REGISTRY


def test_match_format(test_format: type[FileDatabase], tmp_path: Path) -> None:
    '''Format matches MUST depend on the start of the data and on the extension.'''
    good = _write(tmp_path / 'good.testdb')
    renamed = _write(tmp_path / 'good.txt')
    bad = tmp_path / 'bad.testdb'
    bad.write_text('nothing\n')
    other = tmp_path / 'other.txt'
    other.write_text('nothing\n')
    archive = tmp_path / 'dbs.zip'

    with ZipFile(archive, 'w') as output:
        output.writestr('good.testdb', good.read_bytes())

    assert test_format.file_match(good) is FormatMatch.FULL_MATCH
    assert test_format.file_match(good, ignore_extensions=True) is FormatMatch.STRUCTURE_MATCH
    assert test_format.file_match(renamed) is FormatMatch.STRUCTURE_MATCH
    assert test_format.file_match(bad) is FormatMatch.BAD_STRUCTURE
    assert test_format.file_match(other) is FormatMatch.NO_MATCH
    assert test_format.file_match(archive) is FormatMatch.UNDETECTABLE
    assert test_format.file_match(archive / 'good.testdb') is FormatMatch.FULL_MATCH
    assert test_format.file_match(tmp_path) is FormatMatch.NO_MATCH

    with open_file(good) as info:
        info.file.seek(3)
        assert test_format.file_match(info) is FormatMatch.FULL_MATCH
        assert info.file.tell() == 3


def test_match_rom(test_format: type[FileDatabase], get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''ROMs MUST match entries by their data, strongest first, recording what matched.'''
    rom = SMSModern(_rom(get_test_data, tmp_path))
    data = (tmp_path / 'game.sms').read_bytes()
    hashes = _hashes(data)
    database = test_format(_write(
        tmp_path / 'db.testdb',
        'entry|Partial|||', f'item|game.sms|{len(data)}|crc32={hashes["crc32"]}|||', 'item|other.sms|1|crc32=00000000|||',
        'entry|Exact|||', f'item|game.sms|{len(data)}|crc32={hashes["crc32"]};sha1={hashes["sha1"]}|||',
        'entry|Weak|||', f'item|game.sms||crc32={hashes["crc32"]}|baddump||',
        'entry|Wrong size|||', f'item|game.sms|1|crc32={hashes["crc32"]}|||',
        'entry|Wrong hash|||', f'item|game.sms||crc32={hashes["crc32"]};md5={"0" * 32}|||',
    ))
    matches = database.match(rom)

    assert [(match.entry.name, match.kind) for match in matches] == [
        ('Exact', MatchKind.EXACT),
        ('Weak', MatchKind.EXACT),
        ('Partial', MatchKind.PARTIAL),
    ]
    exact, weak, partial = matches
    assert exact.database is database
    assert exact.index == 1
    assert exact.items[0].item is exact.entry.items[0]
    assert exact.items[0].view is not None and exact.items[0].view.view.part == 'raw'
    assert exact.items[0].matched == frozenset({'crc32', 'sha1'})
    assert (exact.weak, exact.bad_dump, exact.support, exact.identifiers) == (False, False, SupportStatus.RECOGNIZED, frozenset())
    assert (weak.weak, weak.bad_dump) == (True, True)
    assert partial.items[0].item is partial.entry.items[0]
    assert [match.entry.name for match in database.match(rom, minimum=MatchKind.EXACT)] == ['Exact', 'Weak']
    assert exact.info['database'] == database.name
    assert exact.info['kind'] == 'EXACT'


def test_match_rom_size_filter(test_format: type[FileDatabase], get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''ROMs whose data has no recorded size MUST NOT match, and support MUST come from the matched file before the entry.'''
    rom = SMSModern(_rom(get_test_data, tmp_path))
    data = (tmp_path / 'game.sms').read_bytes()
    crc = _hashes(data)['crc32']

    assert test_format(_write(tmp_path / 'sized.testdb', 'entry|Game|||', f'item|game.sms|1|crc32={crc}|||')).match(rom) == ()

    database = test_format(_write(tmp_path / 'support.testdb', 'entry|Game|||no-content', f'item|game.sms||crc32={crc}|||'))
    assert database.match(rom)[0].support is SupportStatus.NO_CONTENT


@pytest.mark.parametrize(('fixture', 'overall'), (
    ('chd-raw.chd', bytes.fromhex('6c96e06d b071f85d a8bb601b e46c1e67 974a65c5').hex()),
    ('chd-hard-disk.chd', bytes.fromhex('35ab87fb 6232a836 2085d92e 4fa38b56 9103cb2d').hex()),
))
def test_match_disk_without_whole_file_hash(
    test_format: type[FileDatabase], get_test_data: Callable[[str], Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    fixture: str, overall: str,
) -> None:
    '''Disks MUST match by header at unlisted sizes without causing other unlisted sizes to be hashed.'''
    game = tmp_path / 'game'
    game.mkdir()
    copyfile(get_test_data(fixture), game / 'disk.chd')
    (game / 'chip.bin').write_bytes(b'unlisted size')
    database = test_format(_write(
        tmp_path / 'db.testdb',
        'entry|Disk|||', f'item|disk||sha1={overall}|||disk',
        'entry|Mixed|||', f'item|disk||sha1={overall}|||disk', 'item|chip.bin|1|crc32=00000000|||',
        'entry|Hashless|||', 'item|undumped.bin|||nodump||',
    ))

    def unexpected_hash(view: SubjectView) -> None:
        pytest.fail(f'Unexpected whole-file hash of {view.name}')

    monkeypatch.setattr(SubjectView, 'hashes', property(unexpected_hash))
    rom = ArcadeROM(game)
    matches = database.match(rom)
    assert [(match.entry.name, match.kind) for match in matches] == [
        ('Disk', MatchKind.DERIVED), ('Mixed', MatchKind.PARTIAL),
    ]
    assert matches[0].items[0].matched == frozenset({'sha1'})
    assert database.match(rom, minimum=MatchKind.EXACT) == ()


def test_match_derived(test_format: type[FileDatabase], tmp_path: Path) -> None:
    '''Patched ROMs MUST match only by their patched data as DERIVED matches.'''
    path = tmp_path / 'game.sms'
    data = bytearray(0x8000)
    data[0x7ff0:0x7ff8] = b'TMR SEGA'
    data[0x7fff] = 0x4c
    original = bytes(data)
    path.write_bytes(original)
    patched = b'\xff' + original[1:]
    patch = tmp_path / 'fix.ips'
    patch.write_bytes(IPSPatch.generate(BytesIO(original), BytesIO(patched)))
    rom = SMSModern(path, patches=(patch,))
    database = test_format(_write(
        tmp_path / 'db.testdb',
        'entry|Clean|||', f'item|game.sms||sha1={_hashes(original)["sha1"]}|||',
        'entry|Patched|||', f'item|game.sms||sha1={_hashes(patched)["sha1"]}|||',
    ))

    assert [(match.entry.name, match.kind) for match in database.match(rom)] == [
        ('Patched', MatchKind.DERIVED),
    ]


def test_match_identifiers(test_format: type[FileDatabase], get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''ROMs MUST match by their identifiers as IDENTIFIER matches.'''
    rom = SMSModern(_rom(get_test_data, tmp_path))
    data = (tmp_path / 'game.sms').read_bytes()
    hashes = _hashes(data)
    database = test_format(_write(
        tmp_path / 'db.testdb',
        'entry|RA|||supported', f'item|game.sms||retroachievements_hash={hashes["md5"].upper()}|||',
        'entry|libretro|||', 'item|game.sms||libretro_crc=00000000|||',
        'entry|Other|||', 'item|game.sms||retroachievements_hash=0|||',
    ))
    matches = database.match(rom)

    assert [(match.entry.name, match.kind, match.identifiers, match.support) for match in matches] == [
        ('RA', MatchKind.IDENTIFIER, frozenset({'retroachievements_hash'}), SupportStatus.SUPPORTED),
    ]
    assert matches[0].items[0].view is None
    assert matches[0].weak is False


def test_unsized_identifiers(
    test_format: type[FileDatabase], get_test_data: Callable[[str], Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''Files recorded with only identifiers and no size MUST NOT cause the data of ROMs of other sizes to be hashed.'''
    rom = SMSModern(_rom(get_test_data, tmp_path))
    identifier = rom.hashes['retroachievements_hash']
    lines = ('entry|Identified|||', f'item|game.sms||retroachievements_hash={identifier}|||', 'entry|Sized|||', 'item|x.sms|1|crc32=00000000|||')
    database = test_format(_write(tmp_path / 'identifier.testdb', *lines))
    hashed = test_format(_write(tmp_path / 'hashed.testdb', *lines, 'entry|Hashed|||', 'item|y.sms||crc32=00000000|||'))

    assert hashed._index.unsized
    assert not database._index.unsized
    monkeypatch.setattr(SubjectView, 'hashes', property(lambda _self: pytest.fail('The data was hashed')))
    assert [(match.entry.name, match.kind) for match in database.match(rom)] == [('Identified', MatchKind.IDENTIFIER)]


class _FakeROM:
    '''Stand-in for a ROM with a serial number and no usable identifiers.'''

    __slots__ = ('hashes', 'match_unreproducible', 'match_views', 'path', 'serial')
    META: ClassVar[SimpleNamespace] = UNDERIVED_META

    def __init__(self: Self, path: Path, views: tuple[ROMView, ...] = (), unreproducible: frozenset[str] = frozenset()) -> None:
        self.path = path
        self.serial = 'SLUS-00001'
        self.hashes = ViewHashes({'retroachievements_hash': 'Not Supported', 'libretro_crc': ''})
        self.match_views = views
        self.match_unreproducible = unreproducible


@pytest.mark.parametrize(('libretro_id', 'derived_id', 'derived_first', 'minimum', 'expected', 'computed'), (
    ('CRC', 'SERIAL', True, MatchKind.DERIVED_IDENTIFIER, ('Serial', 'DERIVED_IDENTIFIER'), 'D'),
    ('CRC', 'SERIAL', False, MatchKind.DERIVED_IDENTIFIER, ('CRC', 'IDENTIFIER'), 'L'),
    ('CRC', 'Not Supported', True, MatchKind.DERIVED_IDENTIFIER, ('CRC', 'IDENTIFIER'), 'DL'),
    ('MISSING', 'SERIAL', False, MatchKind.DERIVED_IDENTIFIER, ('Serial', 'DERIVED_IDENTIFIER'), 'LD'),
    ('CRC', 'SERIAL', True, MatchKind.IDENTIFIER, ('CRC', 'IDENTIFIER'), 'L'),
    ('MISSING', 'SERIAL', True, MatchKind.IDENTIFIER, None, 'L'),
))
@pytest.mark.parametrize('cached', (False, True))
def test_match_derived_identifier(
    cached: bool, libretro_id: str, derived_id: str, derived_first: bool, minimum: MatchKind, expected: tuple[str, str] | None,
    computed: str, test_format: type[FileDatabase], tmp_path: Path, caplog: pytest.LogCaptureFixture,
) -> None:
    '''A single database MUST be searched for the second libretro ID of a ROM only if it does not have the first one.'''
    caplog.set_level('DEBUG', 'frit.core.dat.base')
    path = _write(
        tmp_path / 'db.testdb', 'entry|Serial|||', 'item|x.bin||libretro_serial=serial|||', 'entry|CRC|||', 'item|x.bin||libretro_crc=crc|||',
    )
    database = test_format(path)
    if cached:
        disk = DiskCache(tmp_path / 'cache')
        disk.store(database)
        database = disk.load_cached(((path, test_format),))[0]

    for batch in (1, 2):
        roms = [IdentifierROM(libretro_id, derived_id, derived_first=derived_first, path=tmp_path / 'game.isz') for _ in range(batch)]
        caplog.clear()
        for matches in database.match_subjects(tuple(MatchSubject(cast('ROM', rom)) for rom in roms), minimum=minimum):
            assert [(match.entry.name, match.kind.name) for match in matches] == ([] if expected is None else [expected])
        assert [rom.computed for rom in roms] == [[{'L': 'libretro_crc', 'D': 'libretro_derived_id'}[name] for name in computed]] * batch
        logged = [record for record in caplog.records if 'by its libretro_derived_id' in record.getMessage()]
        assert len(logged) == (batch if expected == ('Serial', 'DERIVED_IDENTIFIER') else 0)


@pytest.mark.parametrize('hashes', ('crc32=00000000', 'retroachievements_hash=0'))
def test_fallback_without_identifiers(hashes: str, test_format: type[FileDatabase], tmp_path: Path) -> None:
    '''Neither libretro ID of a ROM MUST be computed to search a cached database that lists none for the second one.'''
    path = _write(tmp_path / 'db.testdb', 'entry|Game|||', f'item|x.bin|1|{hashes}|||')
    disk = DiskCache(tmp_path / 'cache')
    disk.store(test_format(path))
    database = disk.load_cached(((path, test_format),))[0]
    rom = IdentifierROM('CRC', 'SERIAL', derived_first=True, path=tmp_path / 'game.isz')
    subject = MatchSubject(cast('ROM', rom))

    assert database._match_fallback((subject,), MatchKind.DERIVED_IDENTIFIER) == (None,)
    assert rom.computed == []


def test_fallback_hit_index_queries(test_format: type[FileDatabase], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The index of a cached database MUST be opened once to match a batch by fallback identifiers, without repeating a lookup.'''
    path = _write(
        tmp_path / 'db.testdb', 'entry|Serial|||', 'item|x.bin||libretro_serial=serial|||', 'entry|Other|||', 'item|x.bin||libretro_crc=other|||',
    )
    disk = DiskCache(tmp_path / 'cache')
    disk.store(test_format(path))
    database = disk.load_cached(((path, test_format),))[0]
    subjects = tuple(
        MatchSubject(cast('ROM', IdentifierROM('MISSING', derived, derived_first=False, path=tmp_path / 'game.isz')))
        for derived in ('SERIAL', 'Not Supported', 'SERIAL')
    )
    with database._open_index() as index:
        connection = cast('Any', index)._SQLiteIndex__db
    queries: list[str] = []
    opened: list[DATCache] = []
    original = DATCache._open_index

    def open_index(cache: DATCache) -> object:
        opened.append(cache)
        return original(cache)

    monkeypatch.setattr(DATCache, '_open_index', open_index)
    connection.set_trace_callback(queries.append)
    try:
        results = database._match_fallback(subjects, MatchKind.DERIVED_IDENTIFIER)
    finally:
        connection.set_trace_callback(None)

    expected = [('Serial', MatchKind.DERIVED_IDENTIFIER)]
    assert [None if result is None else [(match.entry.name, match.kind) for match in result] for result in results] == [expected, None, expected]
    # The names of the hashes a cache records are also read from its index.
    assert len(opened) == 2
    # One lookup is for the first identifier of all ROMs, and one for the second.
    assert sum('JOIN hashes' in query or 'FROM hashes' in query for query in queries) == 2


def test_match_serial_and_name(test_format: type[FileDatabase], tmp_path: Path) -> None:
    '''ROMs MUST match by serial number as IDENTIFIER matches, and by name as NAME matches only when requested.'''
    database = test_format(_write(
        tmp_path / 'db.testdb',
        'entry|By Entry Serial||slus-00001|', 'item|x.bin|1|crc32=00000000|||',
        'entry|By Item Serial|||', 'item|x.bin|1|crc32=00000000||SLUS-00001|',
        'entry|Game|||', 'item|x.bin|1|crc32=00000000|||',
        'entry|Other|||', 'item|Game.bin|1|crc32=00000000|||',
        'entry|Unrelated|||', 'item|x.bin|1|crc32=00000000|||',
        'entry|RA only|||', 'item|x.bin||retroachievements_hash=0|||',
    ))
    subject = MatchSubject(cast('ROM', _FakeROM(tmp_path / 'game.iso')))

    assert [(match.entry.name, match.kind) for match in database.match_subject(subject)] == [
        ('By Entry Serial', MatchKind.IDENTIFIER),
        ('By Item Serial', MatchKind.IDENTIFIER),
    ]
    assert database.match_subject(subject)[0].identifiers == frozenset({'serial'})
    assert [(match.entry.name, match.kind) for match in database.match_subject(subject, minimum=MatchKind.NAME)] == [
        ('By Entry Serial', MatchKind.IDENTIFIER),
        ('By Item Serial', MatchKind.IDENTIFIER),
        ('Game', MatchKind.NAME),
        ('Other', MatchKind.NAME),
    ]


@pytest.mark.parametrize(('recorded', 'selected', 'weak'), (
    (('crc32',), ('crc32',), True),
    (('xxh3_64',), ('xxh3_64',), True),
    (('crc32', 'xxh3_64', 'xxh3_128'), ('crc32', 'xxh3_64', 'xxh3_128'), True),
    (('crc32', 'xxh3_128', 'md5'), ('crc32', 'xxh3_128', 'md5'), False),
    (('crc32', 'md5'), ('crc32',), True),
    (('sha3_224',), ('sha3_224', 'crc32'), False),
))
def test_match_weak(
    test_format: type[FileDatabase], tmp_path: Path, recorded: tuple[str, ...], selected: tuple[str, ...], weak: bool,
) -> None:
    '''Matches MUST be weak if only CRC32 and XXH3 hashes matched, alone or together.'''
    if any(name.startswith('xxh3') for name in recorded):
        pytest.importorskip('xxhash')

    data = b'weak match data'
    part = ROMFile(file=BytesIO(data), name='game.bin')
    values = ';'.join(f'{name}={value}' for name, value in hash_data(part, recorded).items())
    database = test_format(_write(tmp_path / 'db.testdb', 'entry|Game|||', f'item|game.bin|{len(data)}|{values}|||'))
    rom = cast('ROM', _FakeROM(tmp_path / 'game.bin', (ROMView(name='game.bin', role=ROMViewRole.STORED, data=part),)))
    match = database.match_subject(MatchSubject(rom, selected))[0]

    assert match.kind is MatchKind.EXACT
    assert match.items[0].matched == frozenset(recorded).intersection(selected)
    assert match.weak is weak


def test_match_disk_without_sha1(
    test_format: type[FileDatabase], get_test_data: Callable[[str], Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''Lookups MUST NOT read CHD headers or find disks unless SHA-1 is selected.'''
    game = tmp_path / 'game'
    game.mkdir()
    copyfile(get_test_data('chd-raw.chd'), game / 'disk.chd')
    overall = bytes.fromhex('6c96e06d b071f85d a8bb601b e46c1e67 974a65c5').hex()
    database = test_format(_write(tmp_path / 'db.testdb', 'entry|Disk|||', f'item|disk||sha1={overall}|||disk'))
    rom = ArcadeROM(game)

    assert [match.entry.name for match in database.match_subject(MatchSubject(rom, ('sha1',)))] == ['Disk']
    monkeypatch.setattr('frit.core.dat.match.read_header_sha1', lambda *_args: pytest.fail('CHD header was read'))
    assert database.match_subject(MatchSubject(rom, ('sha256', 'md5'))) == ()


def test_match_unreproducible(test_format: type[FileDatabase], tmp_path: Path) -> None:
    '''Files the ROM cannot reproduce MUST NOT prevent a complete, but DERIVED, match.'''
    data = b'track data'
    track = ROMView(name='track01.bin', role=ROMViewRole.DERIVED, data=ROMFile(file=BytesIO(data), name='track01.bin'))
    database = test_format(_write(
        tmp_path / 'db.testdb',
        'entry|Disc|||', 'item|Disc.cue|10|sha1=0000000000000000000000000000000000000000|||',
        f'item|Disc (Track 1).bin|{len(data)}|sha1={_hashes(data)["sha1"]}|||',
    ))

    assert database.match_subject(MatchSubject(cast('ROM', _FakeROM(tmp_path / 'disc.chd', (track,)))))[0].kind is MatchKind.PARTIAL
    assert database.match_subject(MatchSubject(cast('ROM', _FakeROM(tmp_path / 'disc.chd', (track,), frozenset({'.cue'})))))[0].kind is \
        MatchKind.DERIVED


#: What an entry records about the sheet of a disc, the ROM, the kind of the match, and whether files are missing or unverified.
SHEETS: Final = (
    ('none', 'cue', 'DERIVED', (), ('sheet',)),
    ('none', 'chd', 'DERIVED', (), ('sheet',)),
    ('none', 'track', 'PARTIAL', ('sheet', 'track 1'), ()),
    ('none', 'damaged', 'PARTIAL', ('track 1',), ('sheet',)),
    ('none', 'ccd', 'PARTIAL', ('sheet',), ()),
    ('same', 'cue', 'EXACT', (), ()),
    ('same', 'damaged', 'PARTIAL', ('track 1',), ()),
    ('other', 'cue', 'PARTIAL', ('sheet',), ()),
    ('other', 'chd', 'DERIVED', (), ('sheet',)),
    ('size', 'cue', 'PARTIAL', ('sheet',), ()),
    ('baddump', 'cue', 'PARTIAL', ('sheet',), ()),
    ('nodump', 'cue', 'EXACT', (), ()),
    ('nodump', 'chd', 'DERIVED', (), ()),
    ('two', 'cue', 'PARTIAL', ('sheet 2',), ('sheet',)),
)


@pytest.mark.parametrize(('recorded', 'source', 'kind', 'missing', 'unverified'), SHEETS)
def test_match_sheet(
    recorded: str,
    source: str,
    kind: str,
    missing: tuple[str, ...],
    unverified: tuple[str, ...],
    get_test_data: Callable[[str], Path],
    tmp_path: Path,
) -> None:
    '''A sheet without a size and hashes MUST be required, but not checked if the ROM has a sheet of the same kind.'''
    if source == 'ccd':
        path = write_ccd(tmp_path, (DescriptorTrack(number=1, mode='MODE1', data=bytes(2352), lba=0),))
        sheet, tracks = path.read_bytes(), [path.with_suffix('.img').read_bytes()]
        rom = FORMAT_REGISTRY['unknown-ccd'](path)
    else:
        chd = get_test_data('dreamcast-synthetic.chd')
        files = write_dreamcast_sheet(chd, tmp_path)
        sheet = files.pop('disc.cue')
        tracks = list(files.values())
        first, last = min(files), max(files)

        if source == 'damaged':
            (tmp_path / first).write_bytes(tracks[0][:-1] + b'?')

        rom = {
            'chd': lambda: FORMAT_REGISTRY['sega-dreamcast-chd'](chd),
            'track': lambda: FORMAT_REGISTRY['unknown-raw'](tmp_path / last),
        }.get(source, lambda: FORMAT_REGISTRY['sega-dreamcast-cue'](tmp_path / 'disc.cue'))()

    items = [EntryItem(name=f'track {number}', size=len(data), hashes=frozendict(_hashes(data))) for number, data in enumerate(tracks, 1)]
    items[:0] = {
        'none': (EntryItem(name='sheet.cue'),),
        'same': (EntryItem(name='sheet.cue', size=len(sheet), hashes=frozendict(_hashes(sheet))),),
        'other': (EntryItem(name='sheet.cue', size=3, hashes=frozendict(_hashes(b'???'))),),
        'size': (EntryItem(name='sheet.cue', size=len(sheet)),),
        'baddump': (EntryItem(name='sheet.cue', dump_status=DumpStatus.BAD),),
        'nodump': (EntryItem(name='sheet.cue', dump_status=DumpStatus.NODUMP),),
        'two': (EntryItem(name='sheet.cue'), EntryItem(name='sheet 2.CUE')),
    }[recorded]

    if source == 'track':
        missing = ('sheet', *(item.name for item in items[1:-1]))

    match, = MemoryDatabase((DatabaseEntry(name='Disc', items=tuple(items)),)).match(rom, minimum=MatchKind.PARTIAL)
    assert match.kind is MatchKind[kind]
    assert tuple(name.partition('.')[0] for name in match.missing) == missing
    assert tuple(name.partition('.')[0] for name in match.unverified) == unverified
    assert (match.info['missing'], match.info['unverified']) == (match.missing, match.unverified)


def test_match_without_data(tmp_path: Path) -> None:
    '''Matches only by name or serial number MUST NOT list any file as missing or unverified.'''
    rom = cast('ROM', _FakeROM(tmp_path / 'Disc.chd', (), frozenset({'.cue'})))
    entries = (
        DatabaseEntry(name='Disc', items=(EntryItem(name='Disc.cue'), EntryItem(name='Disc.bin', size=1))),
        DatabaseEntry(name='Other', serials=frozenset({'SLUS-00001'}), items=(EntryItem(name='Other.cue'),)),
    )
    matches = MemoryDatabase(entries).match(rom, minimum=MatchKind.NAME)
    assert [(match.kind, match.missing, match.unverified) for match in matches] == [
        (MatchKind.IDENTIFIER, (), ()), (MatchKind.NAME, (), ()),
    ]


def test_rom_database() -> None:
    '''Databases not loaded from files MUST provide the same sequence, naming, and info behavior.'''
    entries = (DatabaseEntry(name='Game'),)

    database = MemoryDatabase(entries, name='In Memory')

    assert database.name == 'In Memory'
    assert database[0] is entries[0]
    assert database.info == {'name': 'In Memory', 'metadata': DatabaseMetadata().info, 'entries': 1}


def test_memory_database(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''Databases held in memory MUST match ROMs, and use the name in their metadata before the one given for them.'''
    path = _rom(get_test_data, tmp_path)
    data = path.read_bytes()
    entries = [DatabaseEntry(name='Game', items=(EntryItem(name='x.sms', size=len(data), hashes=frozendict(_hashes(data))),))]
    database = MemoryDatabase(entries, DatabaseMetadata(name='Named'), name='Other')
    entries.clear()

    assert database.name == 'Named'
    assert len(database) == 1
    assert database.recorded_hashes == frozenset(_hashes(data))
    assert [match.kind for match in database.match_subject(MatchSubject(SMSModern(path)))] == [MatchKind.EXACT]
    assert MemoryDatabase().name == 'memory'
    assert not MemoryDatabase().match_subject(MatchSubject(SMSModern(path)))


def test_entry_cache(test_format: type[FileDatabase], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Databases given an entry cache MUST keep their entries in it, and read them again if it discards them.'''
    calls: list[str] = []
    load = test_format._load_entries

    def counted(self: FileDatabase, file: ROBinary) -> tuple[DatabaseEntry, ...]:
        calls.append(self.name)
        return load(self, file)

    monkeypatch.setattr(test_format, '_load_entries', counted)
    cache: LRUCache[FileDatabase, tuple[DatabaseEntry, ...]] = LRUCache(1)
    first = test_format(_write(tmp_path / 'a.testdb', 'name=A', 'entry|Game A|||'), entry_cache=cache)
    second = test_format(_write(tmp_path / 'b.testdb', 'name=B', 'entry|Game B|||'), entry_cache=cache)

    assert first[0].name == 'Game A'
    assert first[0].name == 'Game A'
    assert second[0].name == 'Game B'
    assert first in cache or second in cache
    assert first[0].name == 'Game A'
    assert calls == ['A', 'B', 'A']


def test_index_candidates(test_format: type[FileDatabase], get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''The candidates of a match MUST be exactly the entries the lookups of matching find.'''
    path = _rom(get_test_data, tmp_path)
    rom = SMSModern(path)
    data = path.read_bytes()
    hashes = _hashes(data)
    database = test_format(_write(
        tmp_path / 'db.testdb',
        'entry|By hash|||', f'item|x.sms|{len(data)}|crc32={hashes["crc32"]}|||',
        'entry|Wrong size|||', f'item|x.sms|1|crc32={hashes["crc32"]}|||',
        'entry|By RA hash|||', f'item|x.sms||retroachievements_hash={hashes["md5"]}|||',
        'entry|game|||', 'item|y.sms|1|crc32=00000000|||',
        'entry|Unrelated|||', 'item|z.sms|1|crc32=00000000|||',
    ))
    subject = MatchSubject(rom)

    assert database._index.candidates(subject, MatchKind.IDENTIFIER) == frozenset({0, 1, 2})
    assert database._index.candidates(subject, MatchKind.NAME) == frozenset({0, 1, 2, 3})

    sized = test_format(_write(tmp_path / 'sized.testdb', 'entry|Wrong size|||', f'item|x.sms|1|crc32={hashes["crc32"]}|||'))
    assert sized._index.candidates(subject, MatchKind.IDENTIFIER) == frozenset()

    serial = MatchSubject(cast('ROM', _FakeROM(tmp_path / 'other.iso')))
    by_serial = test_format(_write(tmp_path / 'serial.testdb', 'entry|S||SLUS-00001|', 'item|x.bin|1|crc32=00000000|||'))
    assert by_serial._index.candidates(serial, MatchKind.IDENTIFIER) == frozenset({0})

    unidentified = test_format(_write(tmp_path / 'ra.testdb', 'entry|RA|||', 'item|x.bin||retroachievements_hash=0|||'))
    assert unidentified._index.candidates(serial, MatchKind.IDENTIFIER) == frozenset()
