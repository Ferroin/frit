# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Exercise the native XML parser through its public API.'''

lazy import pickle
lazy import subprocess
lazy import sys
lazy import sysconfig

lazy from concurrent.futures import ThreadPoolExecutor
lazy from io import BytesIO
lazy from threading import Barrier
lazy from typing import cast

import pytest

lazy from frit.native.dat import DatXMLError, parse_xml

pytest.importorskip('frit.native.dat')


def _declarations(prolog: bytes, root: str) -> dict[str, list[tuple[str, bool, str | None]]]:
    assert prolog in (b'', b'\xef\xbb\xbf<?xml version="1.0"?>\n')
    assert root in ('datafile', 'mame')
    return {'rom': [('region', False, 'default')]}


def test_parse_stream() -> None:
    payload = (
        b'\xef\xbb\xbf<?xml version="1.0"?>\n<datafile>'
        b'<machine name="Clone" id="2" cloneof="Parent">'
        b'<description> First &amp; <![CDATA[second]]><nested/>ignored</description>'
        b'<category>Example</category><year>1999</year><year exact="no">2000</year>'
        b'<rom name="file\r\nname" size="4" sha1=" AB " status="Baddump" serial="S&#10;1"/>'
        b'<disk name="image" region=" a  b "/><sample name="sound"/>'
        b'</machine></datafile>'
    )
    stream = BytesIO(payload)

    def read(size: int) -> bytes:
        # Deliberately split names, attributes, and end tags across reads.
        return stream.read(min(size, 13))

    (entry,) = parse_xml(read, 'datafile', _declarations, dict[str, object], dict, str, str)
    assert entry['name'] == 'Clone'
    assert entry['description'] == 'First & second'
    assert entry['parent'] == 'Parent'
    assert entry['category'] == 'Example'
    assert entry['serials'] == frozenset({'S\n1'})
    assert entry['identifiers'] == {'id': '2'}
    assert entry['extra'] == {'year': ('1999', {'exact': 'no', 'text': '2000'}), 'type': 'machine'}
    rom, disk, sample = cast('tuple[dict[str, object], ...]', entry['items'])
    assert rom == {
        'name': 'file name', 'size': 4, 'serial': 'S\n1', 'kind': 'rom', 'dump_status': 'baddump',
        'hashes': {'sha1': 'ab'}, 'extra': {'region': 'default'},
    }
    assert disk['kind'] == 'disk'
    assert disk['extra'] == {'region': ' a  b '}
    assert sample['kind'] == 'sample'


@pytest.mark.parametrize('payload', (
    b'',
    b'<mame/>',
    b'<datafile/><datafile/>',
    b'<datafile><game/></datafile',
    b'<datafile><game a="1"b="2"/></datafile>',
    b'<datafile><game xmlns="urn:test"/></datafile>',
    b'<datafile><game>&unknown;</game></datafile>',
    b'<datafile><game>&#x0;</game></datafile>',
    b'<datafile><game bad="\x00"/></datafile>',
    b'<datafile><game><!-- bad -- comment --></game></datafile>',
    b'<datafile><game><rom size="-1"/></game></datafile>',
))
def test_xml_fallback(payload: bytes) -> None:
    with pytest.raises(DatXMLError):
        parse_xml(BytesIO(payload).read, 'datafile', _declarations, dict, dict, str, str)


def test_read_error() -> None:
    error = OSError('broken stream')

    def read(size: int) -> bytes:
        raise error

    with pytest.raises(OSError) as raised:
        parse_xml(read, 'datafile', _declarations, dict, dict, str, str)
    assert raised.value is error


def test_parallel_parsing() -> None:
    barrier = Barrier(4)

    def parse(index: int) -> tuple[str, ...]:
        machine = f'<machine name="{index}"><chip/></machine>'
        document = f'<mame>{machine * 131}</mame>'.encode()
        barrier.wait(timeout=10)
        entries = parse_xml(BytesIO(document).read, 'mame', _declarations, dict[str, object], dict, str, str)
        assert all(entry['extra'] == {} for entry in entries)
        return tuple(cast('str', entry['name']) for entry in entries)

    with ThreadPoolExecutor(4) as pool:
        assert tuple(pool.map(parse, range(4))) == tuple((str(index),) * 131 for index in range(4))


def test_import_preserves_free_threading() -> None:
    if sysconfig.get_config_var('Py_GIL_DISABLED'):
        result = subprocess.run(
            (sys.executable, '-I', '-W', 'error', '-c',
             'import sys; assert not sys._is_gil_enabled(); import frit.native.dat; assert not sys._is_gil_enabled()'),
            capture_output=True, text=True, check=False, timeout=15,
        )
        assert result.returncode == 0, result.stderr


def test_error_pickling() -> None:
    '''DatXMLError MUST survive pickling, so that it can cross process boundaries.'''
    error = DatXMLError('broken data')
    restored = pickle.loads(pickle.dumps(error))
    assert type(restored) is DatXMLError
    assert restored.args == error.args
