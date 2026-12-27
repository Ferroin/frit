# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Exercise the native FDAT parser through its public API.'''

from typing import TYPE_CHECKING
lazy import json
lazy import pickle

lazy from concurrent.futures import ThreadPoolExecutor
lazy from threading import Barrier
lazy from typing import cast

import pytest

lazy from frit.native.dat import DatFDATError, parse_fdat

pytest.importorskip('frit.native.dat')

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Final

_HASHES: Final = frozendict({'crc32': 8, 'sha1': 40})
_TABLES: Final = frozendict({
    'header': frozendict({'frit': frozendict({'rootdir': 'text'})}),
    'entry': frozendict({
        'frit': frozendict({'year': 'text', 'release': 'any'}),
        'libretro': frozendict({'users': 'integer'}),
    }),
    'item': frozendict({'mame': frozendict({'index': 'text'})}),
})
_KINDS: Final = frozendict({'rom': 'ROM', 'disk': 'DISK'})
_STATUSES: Final = frozendict({'good': 'GOOD', 'nodump': 'NODUMP'})

type _Parsed = tuple[tuple[dict[str, object], ...], frozenset[str], frozenset[str], frozenset[str]]


def _parse(
    data: bytes,
    version: tuple[int, int] = (1, 0),
    kinds: Mapping[str, object] = _KINDS,
    tables: Mapping[str, Mapping[str, Mapping[str, str]]] = _TABLES,
) -> _Parsed:
    return cast('_Parsed', parse_fdat(data, version, _HASHES, tables, kinds, _STATUSES, dict, dict))


def test_parse() -> None:
    document = (
        b'\xef\xbb\xbf{"$fdat": "1.0", "header": {"name": [1e300, -0, true, null]}, "future": {"a": [1]}, "entries": [{'
        b'"n\\u0061me": "E\\u00e9\\ud83d\\ude00", "parent": "P", "category": null, "serials": ["b", "a", "a"],'
        b'"comment": "C", "unknown": {"x": 1},'
        b'"meta": {"frit": {"release": [{"a": 1.5, "b": false, "c": null, "c": "last"}], "year": "1990", "other": 1},'
        b'"x-private": {"k": [1, -2, {"z": "y"}]}, "libretro": {"users": 4}, "unreserved": {"q": 1}, "mame": null},'
        b'"items": [{"name": "r", "size": 9007199254740991, "hashes": {"sha1": null, "CRC32": 1, "crc32": "ABCDEF01"},'
        b'"serial": "S", "meta": {"mame": {"index": "1"}}, "comment": "I"},'
        b'{"name": "d", "kind": "disk", "status": "nodump", "size": null, "hashes": null, "meta": null}]},'
        b'{"name": "Second", "description": "Desc", "items": null, "serials": null, "meta": null}]}'
    )
    entries, hashes, kinds, statuses = _parse(document)
    first, second = entries

    assert first == {
        'name': 'E\u00e9\U0001f600', 'description': 'E\u00e9\U0001f600', 'parent': 'P', 'category': None,
        'serials': frozenset({'a', 'b'}), 'items': first['items'],
        'extra': {
            'comment': 'C', 'release': ({'a': 1.5, 'b': False, 'c': 'last'},), 'year': '1990',
            'meta:x-private': {'k': (1, -2, {'z': 'y'})}, 'users': 4,
        },
    }
    extra = cast('frozendict[str, object]', first['extra'])
    assert type(extra) is frozendict
    assert tuple(extra) == ('comment', 'release', 'year', 'meta:x-private', 'users')
    rom, disk = cast('tuple[dict[str, object], ...]', first['items'])
    assert rom == {
        'name': 'r', 'size': 2 ** 53 - 1, 'hashes': {'crc32': 'abcdef01'}, 'kind': 'ROM', 'dump_status': 'GOOD',
        'serial': 'S', 'extra': {'comment': 'I', 'index': '1'},
    }
    assert disk == {
        'name': 'd', 'size': None, 'hashes': {}, 'kind': 'DISK', 'dump_status': 'NODUMP', 'serial': None, 'extra': {},
    }
    assert second == {
        'name': 'Second', 'description': 'Desc', 'parent': None, 'category': None, 'serials': frozenset(), 'items': (),
        'extra': {},
    }
    assert (hashes, kinds, statuses) == ({'CRC32'}, set(), set())


@pytest.mark.parametrize('document', (b'{"$fdat": "1.0"}', b'{"$fdat": "1.0", "entries": null}', b'{"$fdat": "1.0", "entries": []}'))
def test_no_entries(document: bytes) -> None:
    assert _parse(document) == ((), frozenset(), frozenset(), frozenset())


def test_batches() -> None:
    '''Entries MUST keep their order across the batches in which their objects are built.'''
    names = [f'entry {index}' for index in range(300)]
    document = json.dumps({'$fdat': '1.0', 'entries': [{'name': name, 'items': [{'name': name}]} for name in names]})

    entries = _parse(document.encode())[0]

    assert [entry['name'] for entry in entries] == names


@pytest.mark.parametrize('version', ('1.1', '1.18446744073709551615'))
def test_newer(version: str) -> None:
    '''Unknown kinds and statuses of a newer minor version MUST be read as the defaults and returned.'''
    document = f'{{"$fdat": "{version}", "entries": [{{"name": "a", "items": [{{"name": "r", "kind": "new", "status": "odd"}}]}}]}}'

    entries, hashes, kinds, statuses = _parse(document.encode())

    item = cast('tuple[dict[str, object], ...]', entries[0]['items'])[0]
    assert (item['kind'], item['dump_status']) == ('ROM', 'GOOD')
    assert (hashes, kinds, statuses) == (set(), {'new'}, {'odd'})


_H: Final = b'{"$fdat": "1.0", "entries": ['


@pytest.mark.parametrize('document', (
    b'',
    b'[]',
    b'{"$fdat": "1.0"} {}',
    b'{"$fdat": "1.0", "entries": [}',
    b'{"entries": []}',
    b'{"entries": [], "$fdat": "1.0"}',
    b'{"$fdat": "2.0"}',
    b'{"$fdat": "1.00"}',
    b'{"$fdat": "01.0"}',
    b'{"$fdat": "1"}',
    b'{"$fdat": 1.0}',
    b'{"$fdat": "1.0", "$fdat": "1.0"}',
    b'{"$fdat": "1.0", "entries": {}}',
    b'{"$fdat": "1.0", "x": 1e400}',
    b'{"$fdat": "1.0", "x": [9223372036854775808]}',
    _H + b'5]}',
    _H + b'{}]}',
    _H + b'{"name": null}]}',
    _H + b'{"name": "a", "name": "b"}]}',
    _H + b'{"name": "\\ud800"}]}',
    _H + b'{"name": "\xff"}]}',
    _H + b'{"name": NaN}]}',
    _H + b'{"name": "a", "description": 1}]}',
    _H + b'{"name": "a", "serials": ["a", 1]}]}',
    _H + b'{"name": "a", "serials": {}}]}',
    _H + b'{"name": "a", "items": {}}]}',
    _H + b'{"name": "a", "items": [[]]}]}',
    _H + b'{"name": "a", "items": [{"size": 1}]}]}',
    _H + b'{"name": "a", "items": [{"name": "r", "size": -1}]}]}',
    _H + b'{"name": "a", "items": [{"name": "r", "size": 9007199254740992}]}]}',
    _H + b'{"name": "a", "items": [{"name": "r", "size": 1.0}]}]}',
    _H + b'{"name": "a", "items": [{"name": "r", "size": "1"}]}]}',
    _H + b'{"name": "a", "items": [{"name": "r", "kind": "sample"}]}]}',
    _H + b'{"name": "a", "items": [{"name": "r", "status": true}]}]}',
    _H + b'{"name": "a", "items": [{"name": "r", "hashes": []}]}]}',
    _H + b'{"name": "a", "items": [{"name": "r", "hashes": {"crc32": "0000000"}}]}]}',
    _H + b'{"name": "a", "items": [{"name": "r", "hashes": {"crc32": "0000000g"}}]}]}',
    _H + b'{"name": "a", "items": [{"name": "r", "hashes": {"crc32": 0}}]}]}',
    _H + b'{"name": "a", "items": [{"name": "r", "hashes": {"crc32": null, "crc32": "00000000"}}]}]}',
    _H + b'{"name": "a", "meta": 1}]}',
    _H + b'{"name": "a", "meta": {"unreserved": 1}}]}',
    _H + b'{"name": "a", "meta": {"frit": {"year": 1990}}}]}',
    _H + b'{"name": "a", "meta": {"frit": {"year": "1"}, "frit": null}}]}',
    _H + b'{"name": "a", "meta": {"frit": {"year": "1", "year": null}}}]}',
    _H + b'{"name": "a", "meta": {"libretro": {"users": 4.0}}}]}',
    _H + b'{"name": "a", "meta": {"x-d": {"v": ' + b'[' * 64 + b']' * 64 + b'}}}]}',
    _H + b'{"name": "a", "future": ' + b'[' * 200 + b']' * 200 + b'}]}',
    # A minor version too long for a u64.
    b'{"$fdat": "1.18446744073709551616", "entries": []}',
))
def test_fallback(document: bytes) -> None:
    with pytest.raises(DatFDATError):
        _parse(document)


def test_nesting_limit() -> None:
    '''Values kept from `meta` MAY have 64 levels of nested arrays and objects, counting the private namespace.'''
    document = _H + b'{"name": "a", "meta": {"x-d": {"v": ' + b'[' * 63 + b']' * 63 + b'}}}]}'
    extra = cast('dict[str, dict[str, tuple[object, ...]]]', _parse(document)[0][0]['extra'])
    value = extra['meta:x-d']['v']
    depth = 1

    while value:
        value = cast('tuple[object, ...]', value[0])
        depth += 1

    assert (depth, value) == (63, ())


def test_constructor_errors() -> None:
    '''An exception from a constructor MUST raise DatFDATError, and any other error MUST propagate unchanged.'''
    class Stop(BaseException):
        pass

    def fail(**kwargs: object) -> None:
        raise RuntimeError('broken')

    stop = Stop()

    def interrupt(**kwargs: object) -> None:
        raise stop

    document = _H + b'{"name": "a", "items": [{"name": "r"}]}]}'

    with pytest.raises(DatFDATError):
        parse_fdat(document, (1, 0), _HASHES, _TABLES, _KINDS, _STATUSES, fail, dict)
    with pytest.raises(DatFDATError):
        parse_fdat(document, (1, 0), _HASHES, _TABLES, _KINDS, _STATUSES, dict, fail)
    with pytest.raises(Stop) as raised:
        parse_fdat(document, (1, 0), _HASHES, _TABLES, _KINDS, _STATUSES, interrupt, dict)
    assert raised.value is stop


@pytest.mark.parametrize(('kinds', 'tables'), (
    (frozendict({'disk': 'DISK'}), _TABLES),
    (_KINDS, frozendict({'entry': frozendict({'frit': frozendict({'year': 'float'})}), 'item': frozendict()})),
    (_KINDS, frozendict({'entry': frozendict()})),
))
def test_invalid_arguments(kinds: Mapping[str, object], tables: Mapping[str, Mapping[str, Mapping[str, str]]]) -> None:
    with pytest.raises((ValueError, KeyError)) as raised:
        _parse(b'{"$fdat": "1.0"}', kinds=kinds, tables=tables)
    assert not isinstance(raised.value, DatFDATError)


def test_parallel_parsing() -> None:
    barrier = Barrier(4)

    def parse(index: int) -> tuple[str, ...]:
        entry = {'name': str(index), 'items': [{'name': 'r', 'hashes': {'crc32': f'{index:08x}'}}], 'meta': {'x-a': {'b': [index]}}}
        document = json.dumps({'$fdat': '1.0', 'entries': [entry] * 131}).encode()
        barrier.wait(timeout=10)
        entries = _parse(document)[0]
        assert all(entry['extra'] == {'meta:x-a': {'b': (index,)}} for entry in entries)
        return tuple(cast('str', entry['name']) for entry in entries)

    with ThreadPoolExecutor(4) as pool:
        assert tuple(pool.map(parse, range(4))) == tuple((str(index),) * 131 for index in range(4))


def test_error_pickling() -> None:
    '''DatFDATError MUST survive pickling, so that it can cross process boundaries.'''
    error = DatFDATError('broken data')
    restored = pickle.loads(pickle.dumps(error))
    assert type(restored) is DatFDATError
    assert restored.args == error.args
