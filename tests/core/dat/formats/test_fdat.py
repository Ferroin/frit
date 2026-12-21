# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.dat.formats.fdat.

   The expected behaviour follows the FDAT 1.0 specification in
   `doc/specs/fdat/v1.0.md` and the FDAT design in `doc/designs/fdat.md`.'''

import json
import logging
import sys

from dataclasses import replace
from typing import TYPE_CHECKING, cast
lazy import gzip

lazy from io import BytesIO
lazy from shutil import copyfile
lazy from threading import Thread
lazy from unittest.mock import patch

import pytest

from frit.core.dat.formats.fdat import HASH_REGISTRY
from frit.core.dat.registry import DATABASE_REGISTRY
lazy from frit.core.dat.formats import fdat
lazy from frit.core.dat.formats.clrmamepro import ClrMameProDAT
lazy from frit.core.dat.formats.fdat import HEADER_CAP, FDATFile
lazy from frit.core.dat.formats.frit_cache import DATCache, write_cache
lazy from frit.core.dat.formats.logiqx import LogiqxDAT
lazy from frit.core.dat.formats.mame_listxml import MAMEListXML
lazy from frit.core.dat.formats.smdb import SMDB
lazy from frit.core.dat.types import DatabaseEntry, DatabaseMetadata, DumpStatus, EntryItem, ItemKind, SupportStatus
lazy from frit.core.dat.write import DATConversionError, LossKind, LossRecorder, output_extension
lazy from frit.core.types.format import FormatMatch, InvalidFormat

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Final

    from frit.core.dat.base import ROMDatabase
    from frit.core.dat.write import WriteReport
    from frit.core.types.info import InfoProp

FIXTURES: Final = ('bom.fdat', 'full.fdat', 'full-terse.fdat', 'header-last.fdat', 'minimal.fdat', 'newer.fdat')


@pytest.fixture(autouse=True, params=('native', 'python'))
def native(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> bool:
    '''Run every test with frit.native.dat, when it is installed, and as if it were not installed.'''
    if request.param == 'python':
        monkeypatch.setitem(sys.modules, 'frit.native.dat', None)

    return bool(request.param == 'native')


@pytest.fixture
def fixture(get_test_data: Callable[[str], Path], tmp_path: Path) -> Callable[[str], Path]:
    '''Copy an FDAT fixture from `tests/data/fdat` to a file of its own.'''
    def f(name: str) -> Path:
        path = tmp_path / name
        copyfile(get_test_data(f'fdat/{name}'), path)
        return path

    return f


def _file(tmp_path: Path, document: object, name: str = 'test.fdat') -> Path:
    path = tmp_path / name
    path.write_bytes(document if isinstance(document, bytes) else json.dumps(document).encode('utf-8'))
    return path


def _doc(*entries: object, header: object = None, version: str = '1.0') -> dict[str, object]:
    ret: dict[str, object] = {'$fdat': version}

    if header is not None:
        ret['header'] = header

    ret['entries'] = list(entries)
    return ret


def _written(database: ROMDatabase, *, indent: bool = True) -> tuple[bytes, WriteReport]:
    target = BytesIO()
    report = FDATFile.write(database, target, {'indent': indent})
    return target.getvalue(), report


def _losses(report: WriteReport) -> set[tuple[LossKind, str | None, str | None, str]]:
    return {(loss.kind, loss.entry, loss.item, loss.field) for loss in report.losses}


def test_metadata() -> None:
    '''The format MUST be registered with the specified ID, extensions, and write flag.'''
    assert DATABASE_REGISTRY['fdat'] is FDATFile
    assert FDATFile.META.name == 'FRIT FDAT'
    assert FDATFile.META.file_extensions == {'.fdat', '.json'}
    assert FDATFile.META.writable
    assert not FDATFile.META.internal
    assert FDATFile.check_flags({}) == {'indent': True}
    assert output_extension(FDATFile) == '.fdat'
    assert fdat.FORMATS == (FDATFile,)


@pytest.mark.parametrize('name', FIXTURES)
def test_detection(fixture: Callable[[str], Path], name: str) -> None:
    '''Files starting with `$fdat`, after an optional byte-order mark and whitespace, MUST be detected.'''
    assert FDATFile.file_match(fixture(name)) is FormatMatch.FULL_MATCH


@pytest.mark.parametrize('data', (
    b'{"format": "frit-ra-json", "$fdat": "1.0"}',
    b'{"format": "frit-dat-cache-v0"}',
    b'{"entries": [], "$fdat": "1.0"}',
    b'[{"$fdat": "1.0"}]',
    b'',
))
def test_detection_negative(tmp_path: Path, data: bytes) -> None:
    '''JSON documents that do not start with the `$fdat` key MUST NOT be detected, and MUST NOT be loaded as FDAT.'''
    path = _file(tmp_path, data, 'index.json')

    assert FDATFile.file_match(path) is FormatMatch.BAD_STRUCTURE
    assert FDATFile.file_match(path, ignore_extensions=True) is FormatMatch.NO_MATCH

    with pytest.raises(InvalidFormat):
        FDATFile(path)


def test_full(fixture: Callable[[str], Path]) -> None:
    '''Every field MUST be read into the matching FRIT field.'''
    database = FDATFile(fixture('full.fdat'))
    first, second = tuple(database)

    assert database.metadata == DatabaseMetadata(
        name='Example System',
        description='Example System - Test DAT',
        version='20260621-151053',
        date='2026-06-21',
        author='Example Author',
        homepage='Example Group',
        url='https://example.org/',
        comment='A test DAT.',
        category='Example',
        extra=frozendict({
            'forcenodump': 'required',
            'meta:x-example': frozendict({'nested': frozendict({'list': (1, 'two', None, True)})}),
        }),
    )
    assert first.name == first.description == 'Example Game (World)'
    assert first.category == 'Games'
    assert first.serials == {'EX-0001', 'EX-0002'}
    assert first.extra == {
        'comment': 'An entry.',
        'year': '1994',
        'release': (frozendict({'name': 'Example Game (World)', 'region': 'World'}),),
        'meta:x-empty': frozendict(),
    }
    rom, disk, sample = first.items
    assert rom == EntryItem(
        name='Example Game (World).bin',
        size=3,
        serial='EX-0001-A',
        hashes=frozendict({'crc32': '0000abcd', 'md5': 'ab' * 16, 'sha1': 'cd' * 20, 'blake2b_256': 'ef' * 32, 'blake3': '12' * 32}),
        extra=frozendict({'comment': 'A file.', 'merge': 'base.bin'}),
    )
    assert (disk.kind, disk.dump_status, disk.hashes) == (ItemKind.DISK, DumpStatus.NODUMP, {})
    assert (sample.kind, sample.size) == (ItemKind.SAMPLE, 0)
    assert second.description == 'Example Game (World) (Revision 1)'
    assert second.parent == 'Example Game (World)'
    assert second.category is None
    assert second.items[0].dump_status is DumpStatus.VERIFIED


@pytest.mark.parametrize('name', ('minimal.fdat', 'bom.fdat'))
def test_minimal(fixture: Callable[[str], Path], name: str) -> None:
    '''A file without a header MUST have empty metadata, and a byte-order mark and leading whitespace MUST be accepted.'''
    database = FDATFile(fixture(name))

    assert database.metadata == DatabaseMetadata()
    assert tuple(database) == (DatabaseEntry(name='Minimal', description='Minimal', items=(EntryItem(name='minimal.bin', size=1),)),)


def test_header_prefix(fixture: Callable[[str], Path], monkeypatch: pytest.MonkeyPatch) -> None:
    '''A header following `$fdat` MUST be read without parsing the whole file.'''
    path = fixture('full.fdat')
    calls: list[str] = []
    loads = json.loads

    def spy(text: str, *args: object, **kwargs: object) -> object:
        calls.append(text)
        return loads(text, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(json, 'loads', spy)

    assert FDATFile(path).metadata.name == 'Example System'
    assert all(len(text) < 40 for text in calls)


def test_header_last(fixture: Callable[[str], Path]) -> None:
    '''A header after the entries MUST be read by parsing the whole file.'''
    assert FDATFile(fixture('header-last.fdat')).metadata == DatabaseMetadata(name='Header Last')


@pytest.mark.parametrize('header', (None, 'null'))
def test_header_missing(tmp_path: Path, header: str | None) -> None:
    '''A missing or null header MUST give empty metadata.'''
    data = b'{"$fdat": "1.0", "entries": []}' if header is None else b'{"$fdat": "1.0", "header": null, "entries": []}'

    assert FDATFile(_file(tmp_path, data)).metadata == DatabaseMetadata()


def test_header_strings(tmp_path: Path) -> None:
    '''Braces, brackets, quotes, and escaped backslashes in header strings MUST NOT end the header early.'''
    header = {'name': 'a}"]\\', 'comment': '{[\\\\"', 'meta': {'x-a': {'b': ['}', '\\']}}}

    assert FDATFile(_file(tmp_path, _doc(header=header))).metadata == DatabaseMetadata(
        name='a}"]\\', comment='{[\\\\"', extra=frozendict({'meta:x-a': frozendict({'b': ('}', '\\')})}),
    )


def test_header_cap(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A header that does not end within the cap MUST be rejected without reading the rest of the file.'''
    monkeypatch.setattr(fdat, 'HEADER_CAP', 1000)
    monkeypatch.setattr(fdat, 'HEADER_CHUNK', 100)
    path = _file(tmp_path, b'{"$fdat": "1.0", "header": {"name": "' + b'x' * 2000 + b'"}, "entries": []}')

    with pytest.raises(InvalidFormat, match='does not end within 1000 bytes'):
        FDATFile(path)

    assert HEADER_CAP == 16 * 1024 * 1024


def test_header_compressed(tmp_path: Path) -> None:
    '''A compressed file with a small header MUST be listed without decompressing the whole file.'''
    entries = [{'name': f'Game {index}', 'items': [{'name': f'{index}.bin', 'size': index}]} for index in range(20000)]
    path = tmp_path / 'big.fdat.gz'
    path.write_bytes(gzip.compress(json.dumps(_doc(*entries, header={'name': 'Big'})).encode('utf-8')))
    database = FDATFile(path)

    assert database.metadata.name == 'Big'
    assert len(database) == 20000


def test_header_preview(tmp_path: Path) -> None:
    '''A duplicate header MUST load with the last value, and a header followed by invalid JSON MUST fail when the entries are loaded.'''
    duplicate = FDATFile(_file(tmp_path, b'{"$fdat": "1.0", "header": {"name": "a"}, "entries": [], "header": {"name": "b"}}', 'a.fdat'))
    broken = FDATFile(_file(tmp_path, b'{"$fdat": "1.0", "header": {"name": "a"}, "entries": [', 'b.fdat'))

    assert duplicate.metadata.name == 'a'
    assert len(duplicate) == 0
    assert broken.metadata.name == 'a'

    with pytest.raises(InvalidFormat, match='Invalid JSON'):
        tuple(broken)


@pytest.mark.parametrize('value', ('null', '{}'))
def test_null_fields(tmp_path: Path, value: str) -> None:
    '''`null` MUST be the same as a missing value for every optional field.'''
    keys = ('description', 'parent', 'category', 'serials', 'comment', 'meta', 'items')
    item_keys = ('kind', 'size', 'status', 'serial', 'hashes', 'comment', 'meta')
    entry = '{"name": "a", ' + ', '.join(f'"{key}": null' for key in keys) + '}'
    item = '{"name": "b", ' + ', '.join(f'"{key}": null' for key in item_keys) + ', "hashes": {"crc32": null}, "meta": {"frit": null}}'
    data = f'{{"$fdat": "1.0", "header": {value}, "entries": [{entry}, {{"name": "c", "items": [{item}]}}]}}'
    first, second = FDATFile(_file(tmp_path, data.encode('utf-8')))

    assert first == DatabaseEntry(name='a', description='a')
    assert second.items == (EntryItem(name='b'),)


@pytest.mark.parametrize('name', tuple(HASH_REGISTRY))
def test_hashes(tmp_path: Path, name: str) -> None:
    '''Every registry hash MUST be read, in any case, and stored in lower case.'''
    value = ('aB' * 64)[:HASH_REGISTRY[name]]
    entry = next(iter(FDATFile(_file(tmp_path, _doc({'name': 'a', 'items': [{'name': 'b', 'hashes': {name: value}}]})))))

    assert entry.items[0].hashes == {name: value.lower()}


@pytest.mark.parametrize(('hashes', 'match'), (
    ({'crc32': '0000abc'}, 'hashes.crc32 must be 8'),
    ({'crc32': '000abcd'}, 'hashes.crc32 must be 8'),
    ({'crc32': '0000abcg'}, 'hashes.crc32 must be 8'),
    ({'crc32': 12}, 'hashes.crc32 must be 8'),
    ({'md5': ''}, 'hashes.md5 must be 32'),
    ([], 'hashes must be an object'),
))
def test_bad_hashes(tmp_path: Path, hashes: object, match: str) -> None:
    '''Hash values that are not strings of hex digits of the registry length MUST be rejected with their location.'''
    database = FDATFile(_file(tmp_path, _doc({'name': 'a'}, {'name': 'b', 'items': [{'name': 'c', 'hashes': hashes}]})))

    with pytest.raises(InvalidFormat, match=rf'entries\[1\]: items\[0\]: {match}'):
        tuple(database)


def test_unknown_hashes(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    '''Unknown hash names MUST be dropped, with one warning for each name in a load.'''
    items = [{'name': str(index), 'hashes': {'sha9': 'ab', 'crc32': '0000abcd'}} for index in range(100)]
    path = _file(tmp_path, _doc({'name': 'a', 'items': items}))

    with caplog.at_level(logging.WARNING, logger=fdat.__name__):
        entry, = FDATFile(path)

    assert all(item.hashes == {'crc32': '0000abcd'} for item in entry.items)
    assert [record.getMessage() for record in caplog.records] == [f"{path}: ignoring unknown hash name 'sha9'"]


@pytest.mark.parametrize('size', (0, 2 ** 53 - 1))
def test_sizes(tmp_path: Path, size: int) -> None:
    '''Sizes from 0 to 2^53 - 1 MUST be accepted.'''
    entry, = FDATFile(_file(tmp_path, _doc({'name': 'a', 'items': [{'name': 'b', 'size': size}]})))

    assert entry.items[0].size == size


@pytest.mark.parametrize('size', ('-1', str(2 ** 53), 'true', '1.0', '1e3', '"1"'))
def test_bad_sizes(tmp_path: Path, size: str) -> None:
    '''Sizes that are not JSON integers from 0 to 2^53 - 1 MUST be rejected.'''
    path = _file(tmp_path, f'{{"$fdat": "1.0", "entries": [{{"name": "a", "items": [{{"name": "b", "size": {size}}}]}}]}}'.encode())

    with pytest.raises(InvalidFormat, match=r'entries\[0\]: items\[0\]: size must be'):
        tuple(FDATFile(path))


@pytest.mark.parametrize(('field', 'value'), (('kind', 'cassette'), ('status', 'partial'), ('kind', 1), ('status', True)))
def test_unknown_values(tmp_path: Path, field: str, value: object) -> None:
    '''Unknown kinds and statuses MUST be rejected in files whose minor version the reader knows.'''
    path = _file(tmp_path, _doc({'name': 'a', 'items': [{'name': 'b', field: value}]}))

    with pytest.raises(InvalidFormat, match=f'unknown {field}'):
        tuple(FDATFile(path))


def test_newer(fixture: Callable[[str], Path], caplog: pytest.LogCaptureFixture) -> None:
    '''In a file from a newer minor version, unknown kinds and statuses MUST be read as the defaults, and unknown keys ignored.'''
    path = fixture('newer.fdat')

    with caplog.at_level(logging.WARNING, logger=fdat.__name__):
        database = FDATFile(path)
        entry, = database

    assert database.metadata == DatabaseMetadata(name='Newer')
    assert entry.items == (
        EntryItem(name='newer.bin', size=2, hashes=frozendict({'crc32': '0000abcd'})),
        EntryItem(name='newer2.bin', size=2),
    )
    assert sorted(record.getMessage() for record in caplog.records) == sorted((
        f"{path}: ignoring unknown hash name 'sha10'",
        f"{path}: ignoring unknown hash name 'sha9'",
        f"{path}: reading unknown file kind 'cassette' as rom",
        f"{path}: reading unknown dump status 'partial' as good",
    ))


def test_newer_wrong_type(tmp_path: Path) -> None:
    '''A kind that is not a string MUST be rejected even in a file from a newer minor version.'''
    with pytest.raises(InvalidFormat, match='unknown kind'):
        tuple(FDATFile(_file(tmp_path, _doc({'name': 'a', 'items': [{'name': 'b', 'kind': 5}]}, version='1.1'))))


@pytest.mark.parametrize('version', ('1.0', '1.9', '1.10'))
def test_versions(tmp_path: Path, version: str) -> None:
    '''Every minor version of major version 1 MUST be read.'''
    assert len(FDATFile(_file(tmp_path, _doc({'name': 'a'}, header={'name': 'x'}, version=version)))) == 1


@pytest.mark.parametrize('version', ('2.0', '0.9', '1', '01.0', '1.01', ' 1.0', '1.0.0'))
@pytest.mark.parametrize('header', (True, False))
def test_bad_versions(tmp_path: Path, version: str, header: bool) -> None:
    '''Other major versions and versions that are not `major.minor` strings MUST be rejected.'''
    with pytest.raises(InvalidFormat, match=r'\$fdat'):
        FDATFile(_file(tmp_path, _doc(header={'name': 'x'} if header else None, version=version)))


def test_numeric_version(tmp_path: Path) -> None:
    '''A version written as a number MUST be rejected.'''
    with pytest.raises(InvalidFormat, match=r'\$fdat'):
        FDATFile(_file(tmp_path, b'{"$fdat": 1.0, "header": {}}'))


@pytest.mark.parametrize(('data', 'match'), (
    (b'{"$fdat": "1.0", "entries": [NaN]}', '(?i)invalid JSON'),
    (b'{"$fdat": "1.0", "entries": [{"name": "a", "meta": {"x-a": Infinity}}]}', '(?i)invalid JSON'),
    (b'{"$fdat": "1.0", "entries": [{"name": "a", "meta": {"x-a": {"a": ' + b'[' * 64 + b']' * 64 + b'}}}]}',
     r'entries\[0\]: meta\.x-a: nested more than 64 levels deep'),
    (b'{"$fdat": "1.0", "entries": [{"name": "a", "meta": {"frit": {"release": ' + b'[' * 65 + b']' * 65 + b'}}}]}',
     r'entries\[0\]: meta\.frit\.release: nested more than 64 levels deep'),
    (b'{"$fdat": "1.0", "entries": [{"name": "a\xff"}]}', '(?i)invalid JSON'),
    (b'{"$fdat": "1.0", "entries": {}}', 'entries must be an array'),
    (b'{"$fdat": "1.0", "entries": [{"name": "a", "items": {}}]}', r'entries\[0\]: items must be an array'),
    (b'{"$fdat": "1.0", "entries": [[]]}', r'entries\[0\]: must be an object'),
    (b'{"$fdat": "1.0", "entries": [{"name": "a", "items": [5]}]}', r'items\[0\]: must be an object'),
    (b'{"$fdat": "1.0", "entries": [{}]}', 'name must be a string'),
    (b'{"$fdat": "1.0", "entries": [{"name": "a", "items": [{"name": null}]}]}', 'name must be a string'),
    (b'{"$fdat": "1.0", "entries": [{"name": "a", "parent": 1}]}', 'parent must be a string'),
    (b'{"$fdat": "1.0", "entries": [{"name": "a", "serials": ["a", 1]}]}', 'serials must be an array of strings'),
    (b'{"$fdat": "1.0", "entries": [{"name": "a", "meta": []}]}', 'meta must be an object'),
    (b'{"$fdat": "1.0", "entries": [{"name": "a", "meta": {"frit": 5}}]}', 'meta.frit must be an object'),
    (b'{"$fdat": "1.0", "entries": [{"name": "a", "meta": {"frit": {"year": 1994}}}]}', 'meta.frit.year must be a string'),
    (b'{"$fdat": "1.0", "entries": [{"name": "a", "meta": {"libretro": {"users": "1"}}}]}', 'meta.libretro.users must be an integer'),
))
def test_bad_entries(tmp_path: Path, data: bytes, match: str) -> None:
    '''Invalid JSON and values of the wrong type MUST be rejected when the entries are loaded, with their location.'''
    with pytest.raises(InvalidFormat, match=match):
        tuple(FDATFile(_file(tmp_path, data)))


def test_depth_limit(tmp_path: Path) -> None:
    '''Kept values with up to 64 levels of nesting MUST be read, in the header and in the entries.'''
    value = json.loads('[' * 63 + ']' * 63)
    path = _file(tmp_path, _doc({'name': 'a', 'meta': {'x-a': {'a': value}}}, header={'meta': {'x-a': {'a': value}}}))
    database = FDATFile(path)

    assert database.metadata.extra['meta:x-a'] == tuple(database)[0].extra['meta:x-a']

    with pytest.raises(InvalidFormat, match=r'header: meta\.x-a: nested more than 64'):
        _ = FDATFile(_file(tmp_path, _doc(header={'meta': {'x-a': {'a': [value]}}}), 'b.fdat')).metadata


def test_deep_nesting(tmp_path: Path) -> None:
    '''Nesting too deep for the JSON parser, even under ignored keys, MUST be rejected or ignored, never raised as RecursionError.'''
    data = b'{"$fdat": "1.0", "entries": [{"name": "a", "ignored": ' + b'[' * 100000 + b']' * 100000 + b'}]}'
    try:
        entries = tuple(FDATFile(_file(tmp_path, data)))
    except InvalidFormat as e:
        assert 'invalid json' in str(e).lower()
    else:
        # The parser had stack space enough for the nesting, which depends on the platform.
        assert [entry.name for entry in entries] == ['a']


@pytest.mark.parametrize('native', ('python',), indirect=True)
def test_recursion_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A RecursionError from the JSON parser MUST be reported as invalid JSON, for the header and for the entries.'''
    def loads(*args: object, **kwargs: object) -> object:
        raise RecursionError('too deep')

    path = _file(tmp_path, _doc({'name': 'a'}, header={'name': 'n'}))
    monkeypatch.setattr(fdat.json, 'loads', loads)
    monkeypatch.setattr(fdat.json.JSONDecoder, 'raw_decode', loads)

    with pytest.raises(InvalidFormat, match='(?i)invalid JSON.*too deep'):
        _ = FDATFile(path).metadata
    with pytest.raises(InvalidFormat, match='(?i)invalid JSON.*too deep'):
        fdat.FDATFile._load_entries(object.__new__(FDATFile), BytesIO(path.read_bytes()))


@pytest.mark.parametrize(('data', 'match'), (
    (b'{"$fdat": "1.0", "header": []}', 'header must be an object'),
    (b'{"$fdat": "1.0", "header": "x"}', 'header must be an object'),
    (b'{"$fdat": "1.0", "header": {"name": "a"', '(?i)invalid JSON'),
    (b'{"$fdat": "1.0", "header": {"name": 5}}', 'name must be a string'),
    (b'{"$fdat": "1.0", "header": {"meta": {"libretro": {"count": "1"}}}}', 'meta.libretro.count must be an integer'),
    (b'{"$fdat": "1.0", "header": {"name": "\xff"}}', '(?i)invalid JSON'),
    (b'{"$fdat": "1.0", "header": {"name": NaN}}', '(?i)invalid JSON'),
    (b'{"$fdat": "1.0", "entries": [], "header": []}', 'header must be an object'),
    (b'{"$fdat": "1.0", "entries": [], "header": {"name": "\xff"}}', '(?i)invalid JSON'),
))
def test_bad_header(tmp_path: Path, data: bytes, match: str) -> None:
    '''An invalid header MUST be rejected when the database is opened.'''
    with pytest.raises(InvalidFormat, match=match):
        FDATFile(_file(tmp_path, data))


def test_no_entries(tmp_path: Path) -> None:
    '''A file without `entries` MUST have no entries.'''
    assert len(FDATFile(_file(tmp_path, b'{"$fdat": "1.0"}'))) == 0


@pytest.mark.parametrize('native', ('python',), indirect=True)
def test_build_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Any other error while building an entry MUST be reported as a format error with its location.'''
    def fail(*args: object) -> None:
        raise RuntimeError('broken')

    database = FDATFile(_file(tmp_path, _doc({'name': 'a'})))
    monkeypatch.setattr(fdat, '_entry', fail)

    with pytest.raises(InvalidFormat, match=r'entries\[0\]: broken'):
        tuple(database)


def test_unknown_keys(tmp_path: Path) -> None:
    '''Unknown keys MUST be ignored at every level, as MUST unknown namespaces and unlisted keys of reserved namespaces.'''
    meta = {'frit': {'year': '1', 'unlisted': 2}, 'other': {'a': 1}, 'logiqx': {}}
    document = {
        '$fdat': '1.0', 'header': {'name': 'h', 'future': 1, 'meta': meta}, 'future': [1],
        'entries': [{'name': 'a', 'future': {}, 'meta': meta, 'items': [{'name': 'b', 'future': None, 'meta': meta}]}],
    }
    database = FDATFile(_file(tmp_path, document))
    entry, = database

    assert database.metadata == DatabaseMetadata(name='h')
    assert entry == DatabaseEntry(name='a', description='a', items=(EntryItem(name='b'),), extra=frozendict({'year': '1'}))


def test_namespaces(tmp_path: Path) -> None:
    '''Keys of every reserved namespace MUST be read into their `extra` keys at each level.'''
    document = _doc(
        {
            'name': 'a',
            'meta': {
                'frit': {'region': 'World', 'driver': {'status': 'good'}},
                'logiqx': {'cloneofid': '1'},
                'clrmamepro': {'driverstatus': 'good'},
                'libretro': {'releaseyear': 1994, 'genre': 'Action'},
                'bizhawk': {'core': 'x'},
                'openmsx': {'company': 'c'},
                'ares': {'label': 'l'},
            },
            'items': [{'name': 'b', 'meta': {'mame': {'index': '1'}, 'openmsx': {'original': {'value': True}}, 'logiqx': {'mia': 'yes'}}}],
        },
        header={'meta': {'clrmamepro': {'forcezipping': 'zip'}, 'mame': {'debug': 'no'}, 'ares': {'romset': 'x'}, 'openmsx': {'timestamp': '1'}}},
    )
    database = FDATFile(_file(tmp_path, document))
    entry, = database

    assert database.metadata.extra == {'forcezipping': 'zip', 'debug': 'no', 'romset': 'x', 'timestamp': '1'}
    assert entry.extra == {
        'region': 'World', 'driver': frozendict({'status': 'good'}), 'cloneofid': '1', 'driverstatus': 'good', 'releaseyear': 1994,
        'genre': 'Action', 'core': 'x', 'company': 'c', 'label': 'l',
    }
    assert entry.items[0].extra == {'index': '1', 'original': frozendict({'value': True}), 'mia': 'yes'}


def test_namespace_tables() -> None:
    '''Each pair of level and `extra` key MUST appear in at most one row of the namespace tables, none naming `comment` or `meta:`.'''
    keys = [(level, key) for _namespace, level, key, _kind in fdat._NAMESPACE_ROWS]

    assert len(keys) == len(set(keys))
    assert not any(key == 'comment' or key.startswith('meta:') for _level, key in keys)


@pytest.mark.parametrize('indent', (True, False))
def test_round_trip(fixture: Callable[[str], Path], indent: bool) -> None:
    '''Writing a file that was read MUST give the same bytes, in both forms.'''
    path = fixture('full.fdat' if indent else 'full-terse.fdat')
    data, report = _written(FDATFile(path), indent=indent)

    assert report.losses == ()
    assert data == path.read_bytes()


def test_write_layout(memory_database: Callable[..., ROMDatabase]) -> None:
    '''Output MUST start with `$fdat` and `header`, leave out defaults, order hashes and serials, and use UTF-8 without escapes.'''
    item = EntryItem(name='é.bin', size=1, hashes=frozendict({'sha1': 'cd' * 20, 'crc32': '0000abcd'}))
    entry = DatabaseEntry(name='Ü', description='Ü', serials=frozenset({'b', 'a'}), items=(item,))
    data, report = _written(memory_database((entry,), metadata=DatabaseMetadata(name='n')))
    text = data.decode('utf-8')

    assert report.losses == ()
    assert not data.startswith(b'\xef\xbb\xbf')
    assert '\r' not in text and text.endswith('}\n')
    assert text.startswith('{\n "$fdat": "1.0",\n "header": {\n  "name": "n"\n },\n "entries": [\n')
    assert '"name": "Ü"' in text and '"description"' not in text and '"kind"' not in text and '"status"' not in text
    assert text.index('"crc32"') < text.index('"sha1"')
    assert '"serials": [\n    "a",\n    "b"\n   ]' in text


def test_write_terse(memory_database: Callable[..., ROMDatabase]) -> None:
    '''The terse form MUST have no whitespace outside strings.'''
    entry = DatabaseEntry(name='a b', items=(EntryItem(name='c', size=1),))
    data, _report = _written(memory_database((entry,)), indent=False)

    assert data == b'{"$fdat":"1.0","entries":[{"name":"a b","items":[{"name":"c","size":1}]}]}\n'


def test_write_depth(memory_database: Callable[..., ROMDatabase], tmp_path: Path) -> None:
    '''Kept values nested more than 64 levels deep MUST be dropped with a loss, so the file reads back, and others MUST be written.'''
    def nested(depth: int) -> InfoProp:
        value: InfoProp = ()

        for _ in range(depth - 1):
            value = (value,)

        return value

    extra: frozendict[str, InfoProp] = frozendict({
        'release': nested(65), 'chip': nested(64), 'meta:x-a': frozendict({'a': nested(64)}), 'meta:x-b': frozendict({'a': nested(63)}),
    })
    entry = DatabaseEntry(name='a', items=(EntryItem(name='a', size=1),), extra=extra)
    data, report = _written(memory_database((entry,)))

    assert {(loss.kind, loss.field) for loss in report.losses} == {
        (LossKind.DROPPED_FIELD, 'extra.release'), (LossKind.DROPPED_FIELD, 'extra.meta:x-a'),
    }
    assert tuple(FDATFile(_file(tmp_path, data)))[0].extra == {'chip': nested(64), 'meta:x-b': frozendict({'a': nested(63)})}


def test_write_losses(memory_database: Callable[..., ROMDatabase], tmp_path: Path) -> None:
    '''Data FDAT cannot hold MUST be dropped or converted, with each loss recorded, and the result MUST read back.'''
    items = (
        EntryItem(
            name='a',
            size=2 ** 53,
            hashes=cast('frozendict[str, str]', frozendict({'crc32': 'ABCD', 'md5': 'xyz', 'sha224': 'ab', 'sha1': 'CD' * 20, 'sha256': 5})),
            support=SupportStatus.SUPPORTED,
            extra=frozendict({'comment': ('x', 'y'), 'merge': 5, 'unknown': 1}),
        ),
    )
    entry = DatabaseEntry(
        name='e',
        items=items,
        identifiers=frozendict({'id': '1'}),
        support=SupportStatus.SUPPORTED,
        extra=frozendict({
            'comment': 7,
            'release': frozenset({'b', 'a'}),
            'driver': cast('InfoProp', frozendict({
                1: 'one', '1': 'uno', 2.0: float('nan'), 'k': ItemKind.ROM, 'b': b'\x01', 'f': 1.5, (1, 2): 't',
            })),
            'year': None,
            'users': 1,
            'releaseyear': '1994',
            'meta:x-a': frozendict({'v': float('inf')}),
            'meta:x-b': 'not a mapping',
        }),
    )
    metadata = DatabaseMetadata(comment='c', extra=frozendict({'comment': frozendict({'a': '1'}), 'count': True}))
    data, report = _written(memory_database((entry,), metadata=metadata))

    assert _losses(report) == {
        (LossKind.DROPPED_FIELD, None, None, 'metadata.extra.comment'),
        (LossKind.DROPPED_FIELD, None, None, 'metadata.extra.count'),
        (LossKind.DROPPED_FIELD, 'e', None, 'identifiers'),
        (LossKind.DROPPED_FIELD, 'e', None, 'support'),
        (LossKind.CHANGED_VALUE, 'e', None, 'extra.comment'),
        (LossKind.CHANGED_VALUE, 'e', None, 'extra.release'),
        (LossKind.DROPPED_FIELD, 'e', None, 'extra.driver.1'),
        (LossKind.CHANGED_VALUE, 'e', None, 'extra.driver.2.0'),
        (LossKind.CHANGED_VALUE, 'e', None, 'extra.driver.k'),
        (LossKind.CHANGED_VALUE, 'e', None, 'extra.driver.b'),
        (LossKind.DROPPED_FIELD, 'e', None, 'extra.releaseyear'),
        (LossKind.CHANGED_VALUE, 'e', None, 'extra.meta:x-a.v'),
        (LossKind.DROPPED_FIELD, 'e', None, 'extra.meta:x-b'),
        (LossKind.DROPPED_FIELD, 'e', 'a', 'size'),
        (LossKind.DROPPED_FIELD, 'e', 'a', 'support'),
        (LossKind.CHANGED_VALUE, 'e', 'a', 'hashes.crc32'),
        (LossKind.CHANGED_VALUE, 'e', 'a', 'hashes.sha1'),
        (LossKind.DROPPED_FIELD, 'e', 'a', 'hashes.md5'),
        (LossKind.DROPPED_FIELD, 'e', 'a', 'hashes.sha256'),
        (LossKind.CHANGED_VALUE, 'e', None, 'extra.driver.(1, 2)'),
        (LossKind.DROPPED_FIELD, 'e', 'a', 'hashes.sha224'),
        (LossKind.CHANGED_VALUE, 'e', 'a', 'extra.comment'),
        (LossKind.CHANGED_VALUE, 'e', 'a', 'extra.merge'),
        (LossKind.DROPPED_FIELD, 'e', 'a', 'extra.unknown'),
    }
    copy, = FDATFile(_file(tmp_path, data))
    assert copy.items[0].hashes == {'crc32': '0000abcd', 'sha1': 'cd' * 20}
    assert copy.items[0].extra == {'comment': 'x\ny', 'merge': '5'}
    assert copy.extra['release'] == ('a', 'b')
    assert copy.extra['driver'] == {'1': 'uno', '2.0': 'nan', 'k': 'rom', 'b': '01', 'f': 1.5, '(1, 2)': 't'}
    assert 'year' not in copy.extra
    assert copy.extra['meta:x-a'] == {'v': 'inf'}
    assert copy.extra['users'] == 1


def test_write_header_comment(memory_database: Callable[..., ROMDatabase], tmp_path: Path) -> None:
    '''A header `extra` comment MUST be written as the header comment when the header has none.'''
    metadata = DatabaseMetadata(name='n', extra=frozendict({'comment': ('a', 'b')}))
    data, report = _written(memory_database((), metadata=metadata))

    assert _losses(report) == {(LossKind.CHANGED_VALUE, None, None, 'metadata.extra.comment')}
    assert FDATFile(_file(tmp_path, data)).metadata == DatabaseMetadata(name='n', comment='a\nb')


def test_write_no_items() -> None:
    '''An entry without files MUST be written without an `items` array.'''
    target = BytesIO()
    FDATFile._write(DatabaseMetadata(), (DatabaseEntry(name='a'),), target, FDATFile.check_flags({'indent': False}), LossRecorder())

    assert target.getvalue() == b'{"$fdat":"1.0","entries":[{"name":"a"}]}\n'


def test_write_header_cap(tmp_path: Path) -> None:
    '''A header that would not fit within HEADER_CAP MUST fail to be written, and one that fits MUST read back.'''
    target = BytesIO()

    with pytest.raises(DATConversionError, match='header'):
        FDATFile._write(DatabaseMetadata(comment='x' * HEADER_CAP), (), target, FDATFile.check_flags({}), LossRecorder())

    assert target.getvalue() == b''

    comment = 'x' * (HEADER_CAP - 64)
    FDATFile._write(DatabaseMetadata(comment=comment), (), target, FDATFile.check_flags({}), LossRecorder())
    assert FDATFile(_file(tmp_path, target.getvalue())).metadata.comment == comment


def test_write_surrogates(tmp_path: Path) -> None:
    '''A lone surrogate read from an escape MUST be written as an escape, and read back unchanged.'''
    path = _file(tmp_path, b'{"$fdat": "1.0", "entries": [{"name": "a\\ud800\\\\\\udfff", "items": [{"name": "b", "size": 1}]}]}')
    database = FDATFile(path)
    target = BytesIO()
    FDATFile._write(database.metadata, tuple(database), target, FDATFile.check_flags({'indent': False}), LossRecorder())

    assert target.getvalue() == b'{"$fdat":"1.0","entries":[{"name":"a\\ud800\\\\\\udfff","items":[{"name":"b","size":1}]}]}\n'
    assert [entry.name for entry in FDATFile(_file(tmp_path, target.getvalue(), 'b.fdat'))] == ['a\ud800\\\udfff']


@pytest.mark.parametrize('number', ('1e400', '-1e400', '1.5e999'))
def test_large_numbers(tmp_path: Path, number: str) -> None:
    '''A number too large for a float MUST be rejected, in the header and in the entries, rather than read as infinity.'''
    entry = _file(tmp_path, f'{{"$fdat": "1.0", "entries": [{{"name": "a", "meta": {{"x-data": {{"n": {number}}}}}}}]}}'.encode())
    header = _file(tmp_path, f'{{"$fdat": "1.0", "header": {{"meta": {{"x-data": {{"n": {number}}}}}}}}}'.encode(), 'h.fdat')

    with pytest.raises(InvalidFormat, match='too large'):
        tuple(FDATFile(entry))
    with pytest.raises(InvalidFormat, match='too large'):
        _ = FDATFile(header).metadata


def test_write_empty() -> None:
    '''A database with no header data and no entries MUST be written as `$fdat` alone.'''
    target = BytesIO()
    FDATFile._write(DatabaseMetadata(), (), target, FDATFile.check_flags({'indent': False}), LossRecorder())

    assert target.getvalue() == b'{"$fdat":"1.0"}\n'


def test_write_entries(memory_database: Callable[..., ROMDatabase], tmp_path: Path) -> None:
    '''Entries with a registry hash MUST be written, and entries with no size or registry hash MUST be left out.'''
    entries = (
        DatabaseEntry(name='blake3', items=(EntryItem(name='a', hashes=frozendict({'blake3': '12' * 32})),)),
        DatabaseEntry(name='bad', items=(EntryItem(name='a', size=-1, hashes=frozendict({'blake3': 'x', 'ra': '1'})),)),
        DatabaseEntry(name='nodump', items=(EntryItem(name='a', dump_status=DumpStatus.NODUMP),)),
        DatabaseEntry(name='size', items=(EntryItem(name='a', size=0),)),
    )
    data, report = _written(memory_database(entries))

    assert {(loss.kind, loss.entry) for loss in report.losses if loss.kind is LossKind.OMITTED_ENTRY} == {
        (LossKind.OMITTED_ENTRY, 'bad'), (LossKind.OMITTED_ENTRY, 'nodump'),
    }
    assert [entry.name for entry in FDATFile(_file(tmp_path, data))] == ['blake3', 'size']


@pytest.mark.parametrize('indent', (True, False))
def test_logiqx_round_trip(tmp_path: Path, indent: bool) -> None:
    '''A Logiqx DAT converted to FDAT and back MUST read back the same.'''
    path = tmp_path / 'source.dat'
    path.write_text(
        '<?xml version="1.0"?>\n<datafile><header><name>N</name><description>D</description><email>e@x</email>'
        '<clrmamepro forcenodump="required"/></header>'
        '<game name="g" cloneof="p" isbios="yes"><description>G</description><year>1994</year><manufacturer>M</manufacturer>'
        '<release name="g" region="USA"/><rom name="g.bin" size="3" crc="0000abcd" sha1="' + 'cd' * 20 + '" merge="p.bin"/></game>'
        '<machine name="m"><description>m</description><rom name="m.bin" size="1" status="baddump"/></machine></datafile>\n',
        encoding='utf-8',
    )
    source = LogiqxDAT(path)
    data, report = _written(source, indent=indent)
    middle = FDATFile(_file(tmp_path, data))
    target = BytesIO()
    LogiqxDAT.write(middle, target)
    copy = LogiqxDAT(_file(tmp_path, target.getvalue(), 'copy.dat'))

    assert report.losses == ()
    assert copy.metadata == middle.metadata == source.metadata
    assert tuple(copy) == tuple(middle) == tuple(source)


def test_clrmamepro_round_trip(tmp_path: Path) -> None:
    '''A ClrMamePro DAT converted to FDAT and back MUST read back the same.'''
    path = tmp_path / 'source.dat'
    path.write_text(
        'clrmamepro ( name N description D forcezipping zip forcenodump required )\n'
        'game ( name g description G year 1994 driverstatus good rom ( name g.bin size 3 crc 0000abcd merge p.bin ) )\n'
        'resource ( name r description R rom ( name r.bin size 1 ) )\n',
        encoding='utf-8',
    )
    source = ClrMameProDAT(path)
    data, report = _written(source)
    middle = FDATFile(_file(tmp_path, data))
    target = BytesIO()
    ClrMameProDAT.write(middle, target)
    copy = ClrMameProDAT(_file(tmp_path, target.getvalue(), 'copy.dat'))

    assert report.losses == ()
    assert copy.metadata == middle.metadata == source.metadata
    assert tuple(copy) == tuple(middle) == tuple(source)


def test_mame_listxml(tmp_path: Path) -> None:
    '''A MAME machine list converted to FDAT MUST read back the same.'''
    path = tmp_path / 'mame.xml'
    path.write_text(
        '<?xml version="1.0"?>\n<mame build="0.1" debug="no" mameconfig="10">'
        '<machine name="m" sourcefile="s.cpp" cloneof="p"><description>M</description><year>1980</year><manufacturer>X</manufacturer>'
        '<rom name="m.bin" size="2" crc="0000abcd" sha1="' + 'cd' * 20 + '" region="maincpu" offset="0"/>'
        '<disk name="d" sha1="' + 'cd' * 20 + '" index="0" writable="no"/><sample name="s"/></machine></mame>\n',
        encoding='utf-8',
    )
    source = MAMEListXML(path)
    data, report = _written(source)
    copy = FDATFile(_file(tmp_path, data))

    assert report.losses == ()
    assert copy.metadata.extra == source.metadata.extra
    assert tuple(copy) == tuple(source)


def test_smdb(tmp_path: Path) -> None:
    '''An SMDB file converted to FDAT MUST read back the same.'''
    path = tmp_path / 'pack.txt'
    path.write_text(f'{"ef" * 32}\tSystem/Game.bin\t{"cd" * 20}\t{"ab" * 16}\t0000abcd\t4\n', encoding='utf-8')
    source = SMDB(path)
    data, report = _written(source)

    assert report.losses == ()
    # SMDB entries have no description, so they read back with the default description, their name.
    assert tuple(FDATFile(_file(tmp_path, data))) == tuple(replace(entry, description=entry.name) for entry in source)


def test_disk_cache(fixture: Callable[[str], Path], tmp_path: Path) -> None:
    '''Entries with nested private namespace data MUST go through the disk cache unchanged.'''
    database = FDATFile(fixture('full.fdat'))
    cache = DATCache(write_cache(database, tmp_path / 'cache'))

    assert cache.metadata == database.metadata
    assert tuple(cache) == tuple(database)


def test_threads(fixture: Callable[[str], Path]) -> None:
    '''Several threads parsing the same file at once MUST get the same results.'''
    path = fixture('full.fdat')
    expected = tuple(FDATFile(path))
    results: list[object] = []
    threads = [Thread(target=lambda: results.append(tuple(FDATFile(path)))) for _ in range(8)]

    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert results == [expected] * 8


_NATIVE_DOCUMENTS: Final = (
    b'{"$fdat": "1.0", "entries": [{"name": "a"}]}',
    b'\xef\xbb\xbf{"$fdat": "1.0", "entries": [{"name": "a"}]}  \n',
    b'{"$fdat": "1.0"}',
    b'{"$fdat": "1.0", "entries": null, "header": {"x": [1e300, -0, true, null]}, "future": {}}',
    b'{"$fdat": "1.0", "entries": [{"n\\u0061me": "\\u00e9\\ud83d\\ude00\\n\\"", "items": [{"name": "r", "size": 0, '
    b'"hashes": {"crc32": "ABCDEF01", "sha1": null, "sha9": [1, {"a": 2}]}}]}]}',
    b'{"$fdat": "1.0", "entries": [{"name": "a", "description": null, "parent": "p", "category": "c", '
    b'"serials": ["b", "a", "a"], "comment": "c", "meta": {"frit": {"year": "1990", "release": [{"a": 1.5e3, "b": true, '
    b'"c": null}], "unlisted": {"x": 1}}, "x-foo": {"k": [1, 2, {"z": -0}], "k": 3}, "other": {"q": 1}, '
    b'"libretro": {"users": 4}, "logiqx": null}}]}',
    b'{"$fdat": "1.0", "entries": [{"meta": {"frit": {"year": "1990"}}, "comment": "after", "name": "a"}]}',
    b'{"$fdat": "1.0", "entries": [{"name": "a", "items": [{"name": "r", "kind": "disk", "status": "nodump", "serial": "s", '
    b'"comment": "c", "meta": {"mame": {"index": "1"}, "openmsx": {"original": {"v": [true]}}, "x-y": {}}}, '
    b'{"name": "s", "size": 9007199254740991, "kind": null, "status": null, "hashes": null, "meta": null}]}]}',
    b'{"$fdat": "1.7", "entries": [{"name": "a", "items": [{"name": "r", "kind": "bios", "status": "weird"}]}]}',
    b'{"$fdat": "1.18446744073709551615", "entries": [{"name": "a", "items": [{"name": "r", "kind": "bios"}]}]}',
    b'{"$fdat": "1.0", "entries": [{"name": "a", "meta": {"x-d": {"v": ' + b'[' * 62 + b']' * 62 + b'}}}]}',
)


@pytest.mark.parametrize('native', ('native',), indirect=True)
@pytest.mark.parametrize('data', _NATIVE_DOCUMENTS)
def test_native_parity(tmp_path: Path, data: bytes, caplog: pytest.LogCaptureFixture) -> None:
    '''Files that frit.native.dat reads MUST read to the same entries, with the same warnings, as with the Python reader.'''
    pytest.importorskip('frit.native.dat')
    path = _file(tmp_path, data)

    with caplog.at_level(logging.WARNING, logger=fdat.__name__):
        with pytest.MonkeyPatch.context() as monkeypatch:
            monkeypatch.setitem(sys.modules, 'frit.native.dat', None)
            expected = tuple(FDATFile(path))
        python_warnings = [record.getMessage() for record in caplog.records]
        caplog.clear()

        database = FDATFile(path)
        _ = database.metadata

        with patch.object(fdat, '_parse', side_effect=AssertionError('Entry parsing fell back to Python')):
            actual = tuple(database)
        native_warnings = [record.getMessage() for record in caplog.records]

    assert actual == expected
    assert [tuple(entry.extra) for entry in actual] == [tuple(entry.extra) for entry in expected]
    assert [tuple(item.hashes) for entry in actual for item in entry.items] == [
        tuple(item.hashes) for entry in expected for item in entry.items
    ]
    assert native_warnings == python_warnings


@pytest.mark.parametrize('native', ('native',), indirect=True)
@pytest.mark.parametrize('name', FIXTURES)
def test_native_fixtures(fixture: Callable[[str], Path], name: str) -> None:
    '''Every FDAT fixture MUST be read by frit.native.dat to the same entries as with the Python reader.'''
    pytest.importorskip('frit.native.dat')
    path = fixture(name)

    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setitem(sys.modules, 'frit.native.dat', None)
        expected = tuple(FDATFile(path))
    database = FDATFile(path)
    _ = database.metadata

    with patch.object(fdat, '_parse', side_effect=AssertionError('Entry parsing fell back to Python')):
        assert tuple(database) == expected


_H: Final = b'{"$fdat": "1.0", "entries": ['


@pytest.mark.parametrize('native', ('native',), indirect=True)
@pytest.mark.parametrize('data', (
    # Values that the Python reader rejects.
    _H + b'{"name": "a", "items": [{"name": "r", "size": 9007199254740992}]}]}',
    _H + b'{"name": "a", "items": [{"name": "r", "size": 1.0}]}]}',
    _H + b'{"name": "a", "items": [{"name": "r", "size": -1}]}]}',
    _H + b'{"name": "a", "items": [{"name": "r", "size": "1"}]}]}',
    _H + b'{"name": "a", "items": [{"name": "r", "kind": "bios"}]}]}',
    _H + b'{"name": "a", "items": [{"name": "r", "status": 1}]}]}',
    _H + b'{"name": "a", "items": [{"name": "r", "hashes": {"crc32": "0000000"}}]}]}',
    _H + b'{"name": "a", "items": [{"name": "r", "hashes": {"crc32": "0000000g"}}]}]}',
    _H + b'{"name": "a", "items": [{"name": "r", "hashes": []}]}]}',
    _H + b'{"name": "a", "items": [{"name": "r", "serial": 1}]}]}',
    _H + b'{"name": "a", "items": [{"size": 1}]}]}',
    _H + b'{"name": "a", "items": [5]}]}',
    _H + b'{"name": "a", "items": {}}]}',
    _H + b'{"name": "a", "serials": ["a", null]}]}',
    _H + b'{"name": "a", "serials": "a"}]}',
    _H + b'{"name": "a", "comment": 1}]}',
    _H + b'{"name": 5}]}',
    _H + b'{"description": "x"}]}',
    _H + b'5]}',
    _H + b'{"name": "a", "meta": []}]}',
    _H + b'{"name": "a", "meta": {"frit": {"year": 5}}}]}',
    _H + b'{"name": "a", "meta": {"libretro": {"users": 4.0}}}]}',
    _H + b'{"name": "a", "meta": {"other": 5}}]}',
    _H + b'{"name": "a", "meta": {"x-d": {"v": ' + b'[' * 64 + b']' * 64 + b'}}}]}',
    _H + b'{"name": "\\ud800"}]}',
    _H + b'{"name": "\xff"}]}',
    _H + b'{"name": "a\tb"}]}',
    _H + b'{"name": NaN}]}',
    _H + b'{"name": "a"}]} {}',
    b'{"$fdat": "1.0", "header": {"x": [1e400]}, "entries": []}',
    b'{"$fdat": "1.0", "x": 123456789012345678901234567890, "entries": []}',
    b'{"$fdat": "1.0", "entries": {}}',
    b'{"$fdat": "2.0", "entries": []}',
    b'{"$fdat": "1.00", "entries": []}',
    b'{"$fdat": 1, "entries": []}',
    b'{"entries": [], "$fdat": "1.0"}',
    b'{"entries": []}',
    b'[]',
    # Duplicate keys, which the Python reader resolves to their last values.
    _H + b'{"name": "a", "name": "b"}]}',
    _H + b'{"name": "a", "items": [{"name": "r", "hashes": {"crc32": "00000000", "crc32": null}}]}]}',
    _H + b'{"name": "a", "meta": {"frit": {"year": "1"}, "frit": {"region": "2"}}}]}',
    _H + b'{"name": "a", "meta": {"frit": {"year": "1", "year": null}}}]}',
    b'{"$fdat": "1.0", "$fdat": "1.0", "entries": []}',
    # Values deeper than the native parser's nesting limit.
    _H + b'{"name": "a", "future": ' + b'[' * 200 + b']' * 200 + b'}]}',
    # A minor version too long for a u64, which the Python reader reads as newer.
    b'{"$fdat": "1.18446744073709551616", "entries": [{"name": "a", "items": [{"name": "r", "kind": "bios"}]}]}',
))
def test_native_fallback(tmp_path: Path, data: bytes) -> None:
    '''Files that frit.native.dat does not read MUST be read by the Python reader, with the same results and errors.'''
    pytest.importorskip('frit.native.dat')
    from frit.native.dat import DatFDATError, parse_fdat

    with pytest.raises(DatFDATError):
        parse_fdat(data, fdat.FDAT_VERSION, HASH_REGISTRY, fdat._READ_TABLES, fdat._KINDS, fdat._STATUSES, DatabaseEntry, EntryItem)

    path = _file(tmp_path, data)

    def load() -> tuple[str, object]:
        try:
            return ('ok', FDATFile._load_entries(FDATFile(path), BytesIO(data)))
        except InvalidFormat as e:
            return ('error', str(e))

    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setitem(sys.modules, 'frit.native.dat', None)
        expected = load()
    assert load() == expected


@pytest.mark.parametrize('native', ('native',), indirect=True)
def test_native_build_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''An error while frit.native.dat builds an entry MUST be reported by the Python reader, with its location.'''
    pytest.importorskip('frit.native.dat')

    def fail(**kwargs: object) -> None:
        raise RuntimeError('broken')

    database = FDATFile(_file(tmp_path, _doc({'name': 'a'})))
    monkeypatch.setattr(fdat, 'DatabaseEntry', fail)

    with pytest.raises(InvalidFormat, match=r'entries\[0\]: broken'):
        tuple(database)
