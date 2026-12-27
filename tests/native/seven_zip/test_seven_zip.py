# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests of the public 7-Zip engine bindings.'''

from importlib import import_module
from typing import TYPE_CHECKING
lazy import pickle
lazy import subprocess
lazy import sys
lazy import sysconfig

lazy from concurrent.futures import ThreadPoolExecutor
lazy from io import BytesIO

import pytest

if TYPE_CHECKING:
    from typing import Final, Self

try:
    _ENGINE: Final = import_module('frit.native.seven_zip')
except ModuleNotFoundError as exc:
    if exc.name not in ('frit.native', 'frit.native.seven_zip'):
        raise
    pytest.skip('frit.native.seven_zip is unavailable', allow_module_level=True)

_CONTENT: Final = b'stored example data' * 128


@pytest.mark.parametrize(('size', 'data', 'error'), (
    (0, b'', None),
    (3, b'abc', None),
    (3, b'ab', 'ended before'),
    (3, b'abcd', 'exceeds'),
    (0, b'a', 'exceeds'),
))
def test_write_source_size(size: int, data: bytes, error: str | None) -> None:
    class PartialSource:
        __slots__ = ('_input',)

        def __init__(self: Self, payload: bytes) -> None:
            self._input = BytesIO(payload)

        def read(self: Self, count: int) -> bytes:
            return self._input.read(min(count, 1))

        @property
        def bytes_read(self: Self) -> int:
            return self._input.tell()

    archive = BytesIO()
    source = PartialSource(data)
    entry = _ENGINE.WriteMember(member=_ENGINE.Member(name='bounded', size=size), source=source)
    if error is None:
        _ENGINE.write(archive, (entry,))
        assert _ENGINE.members(archive)[0].size == size
    else:
        with pytest.raises(OSError, match=f'bounded.*{error}'):
            _ENGINE.write(archive, (entry,))
        assert source.bytes_read <= size + 1


@pytest.mark.parametrize('method', ('Copy', 'LZMA', 'LZMA2', 'BZip2', 'Deflate', 'Deflate64', 'PPMd'))
def test_methods(method: str) -> None:
    archive = BytesIO()
    name = 'dir/résumé 📚.bin'
    member = _ENGINE.Member(name=name, size=len(_CONTENT), attributes=32, mtime=132_000_000_000_000_000)
    _ENGINE.write(archive, (
        _ENGINE.WriteMember(member=member, source=BytesIO(_CONTENT)),
        _ENGINE.WriteMember(member=_ENGINE.Member(name='empty', directory=True)),
    ), properties={'0': method, 's': True, 'x': 5, 'tm': True})
    entries = _ENGINE.members(archive)
    indices = {entry.name: index for index, entry in enumerate(entries)}
    listed = entries[indices[name]]
    assert (listed.name, listed.size, listed.attributes, listed.mtime) == (name, len(_CONTENT), member.attributes, member.mtime)
    assert entries[indices['empty']].directory
    out = BytesIO()
    _ENGINE.extract(archive, {indices[name]: out})
    assert out.getvalue() == _CONTENT


def test_encrypted_solid_archive() -> None:
    archive = BytesIO()
    phrase = '秘密'
    _ENGINE.write(archive, (
        _ENGINE.WriteMember(member=_ENGINE.Member(name='first', size=3), source=BytesIO(b'one')),
        _ENGINE.WriteMember(member=_ENGINE.Member(name='second', size=3), source=BytesIO(b'two')),
    ), password=phrase, properties={'he': True, 's': True})
    with pytest.raises(_ENGINE.ArchiveError, match='list'):
        _ENGINE.members(archive, password=f'{phrase}!')
    assert [entry.name for entry in _ENGINE.members(archive, password=phrase)] == ['first', 'second']
    target = BytesIO()
    _ENGINE.extract(archive, {1: target}, password=phrase)
    assert target.getvalue() == b'two'


def test_bcj2() -> None:
    archive = BytesIO()
    _ENGINE.write(archive, (
        _ENGINE.WriteMember(member=_ENGINE.Member(name='relative-jump.bin', size=len(_CONTENT)), source=BytesIO(_CONTENT)),
    ), properties={'0': 'BCJ2', '1': 'LZMA2'})
    output = BytesIO()
    _ENGINE.extract(archive, {0: output})
    assert output.getvalue() == _CONTENT


def test_selected_member_crc_and_callback_error() -> None:
    archive = BytesIO()
    _ENGINE.write(archive, (
        _ENGINE.WriteMember(member=_ENGINE.Member(name='test', size=len(_CONTENT)), source=BytesIO(_CONTENT)),
    ), properties={'0': 'Copy'})
    data = archive.getvalue().replace(_CONTENT, _CONTENT[::-1])
    assert data != archive.getvalue()
    with pytest.raises(_ENGINE.ChecksumError):
        _ENGINE.extract(BytesIO(data), {0: BytesIO()})

    target = BytesIO()
    target.close()
    with pytest.raises(ValueError, match='closed'):
        _ENGINE.extract(archive, {0: target})


@pytest.mark.parametrize(('index', 'error'), (
    (-1, IndexError), ((1 << 32) - 1, IndexError), (1 << 32, IndexError), ('0', TypeError),
))
def test_extract_invalid_member_index(index: int | str, error: type[Exception]) -> None:
    target = BytesIO(b'unchanged')
    with pytest.raises(error):
        _ENGINE.extract(BytesIO(), {index: target})
    assert target.getvalue() == b'unchanged'


@pytest.mark.parametrize(('field', 'value', 'message'), (
    ('size', -1, 'member size'), ('size', 1 << 64, 'member size'),
    ('attributes', -1, 'member attributes'), ('attributes', 1 << 32, 'member attributes'),
    ('ctime', -1, 'member timestamp'), ('mtime', 1 << 64, 'member timestamp'),
    ('property', -1, 'property value'), ('property', 1 << 32, 'property value'),
))
def test_write_out_of_range_integer(field: str, value: int, message: str) -> None:
    options = {} if field == 'property' else {field: value}
    props = {'x': value} if field == 'property' else None
    member = _ENGINE.Member(name='file', **options)
    target = BytesIO(b'unchanged')
    with pytest.raises(ValueError, match=message):
        _ENGINE.write(target, [_ENGINE.WriteMember(member=member, source=BytesIO())], properties=props)
    assert target.getvalue() == b'unchanged'

def test_concurrent_encrypted_round_trips() -> None:
    with ThreadPoolExecutor(max_workers=4) as executor:
        for future in [executor.submit(test_encrypted_solid_archive) for _ in range(4)]:
            future.result()



def test_import_preserves_free_threading() -> None:
    '''Importing the package on a free-threaded build MUST NOT enable the GIL.'''
    if sysconfig.get_config_var('Py_GIL_DISABLED'):
        result = subprocess.run(
            (sys.executable, '-I', '-W', 'error', '-c',
             'import sys; assert not sys._is_gil_enabled(); '
             'from frit.native.seven_zip import members; assert callable(members); assert not sys._is_gil_enabled()'),
            capture_output=True, text=True, check=False, timeout=15,
        )
        assert result.returncode == 0, result.stderr


def test_self_extracting_stub() -> None:
    archive = BytesIO()
    stub = b'Example stub' * 100
    _ENGINE.write(archive, (
        _ENGINE.WriteMember(member=_ENGINE.Member(name='member', size=7), source=BytesIO(b'payload')),
    ), sfx_stub=stub)
    assert archive.getvalue().startswith(stub)
    assert _ENGINE.members(archive)[0].name == 'member'
    output = BytesIO()
    _ENGINE.extract(archive, {0: output})
    assert output.getvalue() == b'payload'


@pytest.mark.parametrize('kind', (_ENGINE.ArchiveError, _ENGINE.ChecksumError))
def test_error_pickling(kind: type[Exception]) -> None:
    '''Exceptions MUST survive pickling, so that they can cross process boundaries.'''
    error = kind('broken data')
    restored = pickle.loads(pickle.dumps(error))
    assert type(restored) is kind
    assert restored.args == error.args
