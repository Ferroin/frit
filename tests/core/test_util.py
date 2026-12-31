# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.util'''

import errno
import sys

from contextlib import ExitStack
from io import BytesIO, UnsupportedOperation
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, Final, Self, cast
lazy import gc
lazy import os
lazy import weakref

lazy from annotationlib import Format
lazy from collections.abc import Mapping
lazy from zipfile import ZipFile
lazy from zlib import crc32, crc32_combine

import pytest

lazy import frit.core.util as export_module

lazy from frit.core.types.warnings import APIWarning, PluginWarning
lazy from frit.core.util import (
    CORE_PREFIX,
    ReflinkUnsupported,
    bytes_to_iec,
    combine_crc32,
    copy_file_data,
    file_size,
    get_sig,
    has_extension,
    is_1_adic,
    is_2_adic,
    is_3_adic,
    is_n_adic,
    is_power_of_two,
    iter_chunks,
    le_int,
    note_read_errors,
    open_shared,
    path_dependencies_unchanged,
    path_fingerprint,
    raise_open_file_limit,
    read_bounded,
    read_exact,
    record_path_dependency,
    reflink_file,
    skip_bounded,
    stream_lock,
    track_path_dependencies,
    track_read_errors,
    warn_with_cause,
    write_all,
)
lazy from tests.helpers import require_reflinks, require_symlinks

lazy from ..helpers import ShortStream, wait_for_new_timestamp

if TYPE_CHECKING:
    from collections.abc import Buffer, Callable
    from io import BufferedReader
    from pathlib import Path

    from frit.core.types.file import ROBinary, WRBinary


class BrokenWriter:
    __slots__ = ('count',)

    def __init__(self: Self, count: int) -> None:
        self.count = count

    def write(self: Self, data: bytes) -> int:
        return self.count


class BlockingWriter:
    '''Accepts one byte, then behaves like a non-blocking stream that cannot accept more data.'''
    __slots__ = ('written',)

    def __init__(self: Self) -> None:
        self.written = b''

    def write(self: Self, data: bytes) -> int | None:
        if self.written:
            return None

        self.written = data[:1]
        return 1


def test_copy_zero_buffer_preserves_streams() -> None:
    '''A zero buffer MUST fail before moving cursors or truncating the target.'''
    source = BytesIO(b'new')
    target = BytesIO(b'old')
    source.seek(1)
    target.seek(2)
    with pytest.raises(ValueError, match='Buffer size must be at least 1'):
        copy_file_data(source, target, buffer_size=0, truncate=True)
    assert source.tell() == 1
    assert target.tell() == 2
    assert target.getvalue() == b'old'


@pytest.mark.parametrize('v', (
    None,
    10.0,
    'foo',
    b'bar',
))
def test_bytes_to_iec_invalid_types(v: object) -> None:
    '''Test that bytes_to_iec rejects arguments of the wrong type.'''
    with pytest.raises(TypeError):
        bytes_to_iec(cast(int, v))


@pytest.mark.parametrize('v', (
    -1,
    -1000,
    -1000000,
))
def test_bytes_to_iec_invalid_values(v: int) -> None:
    '''Test that bytes_to_iec rejects arguments with invalid values.'''
    with pytest.raises(ValueError):
        bytes_to_iec(v)


@pytest.mark.parametrize('v,e', (
    (0, '0.000 B'),
    (10, '10.000 B'),
    (1000, '1000.000 B'),
    (1024, '1.000 KiB'),
    (1024 ** 2, '1.000 MiB'),
    (1024 ** 3, '1.000 GiB'),
    (1024 ** 4, '1.000 TiB'),
))
def test_iec_to_bytes(v: int, e: str) -> None:
    '''Test bytes_to_iec with valid arguments.'''
    assert bytes_to_iec(v) == e


def test_stringized_signature() -> None:
    '''Default signature inspection MUST preserve future-stringized annotations.'''
    def callback(value: 'int') -> 'int':
        return value

    signature = get_sig(callback)

    assert signature.parameters['value'].annotation == 'int'
    assert signature.return_annotation == 'int'


class _Nonseekable(BytesIO):
    __slots__ = ()

    def tell(self: Self) -> int:
        raise UnsupportedOperation('not seekable')

    def seek(self: Self, offset: int, whence: int = 0) -> int:
        raise UnsupportedOperation('not seekable')


class _Reader:
    __slots__ = ('stream',)

    def __init__(self: Self, data: bytes) -> None:
        self.stream = BytesIO(data)

    def read(self: Self, size: int = -1) -> bytes:
        return self.stream.read(size)


class _Writer:
    __slots__ = ('stream',)

    def __init__(self: Self) -> None:
        self.stream = BytesIO()

    def write(self: Self, data: bytes) -> int:
        return self.stream.write(data)


@pytest.mark.parametrize('source_type', (_Reader, _Nonseekable))
@pytest.mark.parametrize('target_type', (_Writer, _Nonseekable))
def test_nonseekable_copy(
    source_type: type[_Reader] | type[_Nonseekable], target_type: type[_Writer] | type[_Nonseekable],
) -> None:
    '''Copying MUST support streams with absent or unsupported positioning methods.'''
    source = source_type(b'contents')
    target = target_type()

    copy_file_data(cast('ROBinary', source), target, buffer_size=2)

    stream = target.stream if isinstance(target, _Writer) else target
    assert stream.getvalue() == b'contents'


def test_zip_write_stream(tmp_path: Path) -> None:
    '''A ZIP member write stream MUST accept data without seek/tell errors.'''
    path = tmp_path / 'target.zip'

    with ZipFile(path, 'w') as archive:
        with archive.open('member', 'w') as target:
            copy_file_data(BytesIO(b'contents'), target)

    with ZipFile(path) as archive:
        assert archive.read('member') == b'contents'


@pytest.mark.parametrize('transform', (False, True))
def test_seekable_copy(transform: bool) -> None:
    '''Offsets and saved stream positions MUST be preserved with default buffering.'''
    source = BytesIO(b'abcdef')
    target = BytesIO(b'12345678')
    source.seek(0x4)
    target.seek(0x3)

    copy_file_data(source, target, source_offset=0x2, target_offset=0x1, transform=bytes.upper if transform else None)

    assert source.tell() == 0x4
    assert target.tell() == 0x3
    assert target.getvalue() == (b'1CDEF678' if transform else b'1cdef678')


@pytest.mark.parametrize('source_offset, target_offset', ((-1, 0), (0, -1)))
def test_negative_offsets(source_offset: int, target_offset: int) -> None:
    '''Negative offsets MUST be rejected.'''
    with pytest.raises(ValueError, match='Offsets must be at least 0'):
        copy_file_data(BytesIO(), BytesIO(), source_offset=source_offset, target_offset=target_offset)


def test_invalid_buffer_size() -> None:
    '''Negative explicit buffer sizes MUST be rejected.'''
    with pytest.raises(ValueError, match='Buffer size must be at least 1'):
        copy_file_data(BytesIO(), BytesIO(), buffer_size=-2)


def test_source_offset_past_end() -> None:
    '''An invalid source offset MUST restore the original source position.'''
    source = BytesIO(b'abc')
    source.seek(0x1)

    with pytest.raises(ValueError, match='Offset is beyond end of source file'):
        copy_file_data(source, BytesIO(), source_offset=0x4)

    assert source.tell() == 0x1


@pytest.mark.parametrize('source_offset, target_offset, message', (
    (1, 0, 'Non-zero source offset'),
    (0, 1, 'Non-zero target offset'),
))
def test_nonseekable_offsets(source_offset: int, target_offset: int, message: str) -> None:
    '''Nonzero offsets on non-seekable streams MUST warn and copy the remaining data.'''
    target = _Writer()

    with pytest.warns(APIWarning, match=message) as caught:
        copy_file_data(
            cast('ROBinary', _Reader(b'abc')), cast('WRBinary', target),
            source_offset=source_offset, target_offset=target_offset,
        )

    # The warning MUST refer to the calling code.
    assert [warning.filename for warning in caught] == [__file__]
    assert target.stream.getvalue() == b'abc'


def _deferred_callbacks() -> tuple[Callable[..., int], ...]:
    def one(value: Path) -> int:
        return 1

    def two(value: Path, other: Path) -> int:
        return 2

    def three(value: Path, other: Path, last: Path) -> int:
        return 3

    return (one, two, three)


@pytest.mark.parametrize('arity', (1, 2, 3))
def test_deferred_arity(arity: int) -> None:
    '''Arity inspection MUST work when annotated names are unavailable at runtime.'''
    callback = _deferred_callbacks()[arity - 1]

    with pytest.raises(NameError, match='Path'):
        get_sig(callback)

    assert is_n_adic(callback, arity)

    assert is_1_adic(callback) is (arity == 1)
    assert is_2_adic(callback) is (arity == 2)
    assert is_3_adic(callback) is (arity == 3)


def test_signature_formats_and_cache() -> None:
    '''Signature formats MUST remain distinct and repeated requests MUST be cached.'''
    def callback(value: int) -> int:
        return value

    value_signature = get_sig(callback)
    string_signature = get_sig(callback, annotation_format=Format.STRING)

    assert value_signature.return_annotation is int
    assert value_signature.parameters['value'].annotation is int
    assert string_signature.return_annotation == 'int'
    assert string_signature.parameters['value'].annotation == 'int'
    assert get_sig(callback) is value_signature
    assert get_sig(callback, annotation_format=Format.STRING) is string_signature


@pytest.mark.parametrize('value, expected', ((-2, False), (0, False), (1, True), (2, True), (3, False), (1024, True)))
def test_power_of_two(value: int, expected: bool) -> None:
    '''Powers of two MUST exclude nonpositive integers and mixed bits.'''
    assert is_power_of_two(value) is expected


@pytest.mark.parametrize('value, expected', ((2 ** 50, '1.000 PiB'), (2 ** 60, '1.000 EiB'), (2 ** 70, '1024.000 EiB')))
def test_large_iec_values(value: int, expected: str) -> None:
    '''IEC formatting MUST retain the largest supported unit for larger values.'''
    assert bytes_to_iec(value) == expected


@pytest.mark.parametrize('name, extensions, expected', (
    ('game.nes', ('.nes',), True),
    ('GAME.NES', ('.nes',), True),
    ('game.nes', ('.NES',), True),
    ('game.nes', ('.sfc', '.nes'), True),
    ('game.nes', ('.sfc',), False),
    ('game.nes', (), False),
    ('game.p8.png', ('.p8.png',), True),
    ('Game.P8.PNG', ('.p8.png',), True),
    ('game.p8.png', ('.png',), True),
    ('game.png', ('.p8.png',), False),
    ('gamep8.png', ('.p8.png',), False),
    ('.nes', ('.nes',), False),
    ('.p8.png', ('.p8.png',), False),
    ('nes', ('.nes',), False),
    ('game.nes.txt', ('.nes',), False),
))
def test_has_extension(name: str, extensions: tuple[str, ...], expected: bool) -> None:
    '''Extensions MUST match whole trailing parts of a name without regard to case, and never a name that is only an extension.'''
    assert has_extension(name, extensions) is expected
    assert has_extension(name, frozenset(extensions)) is expected


def test_file_size_restores_position() -> None:
    '''Measuring a stream MUST preserve its current position.'''
    source = BytesIO(b'abcdef')
    source.seek(0x2)
    assert file_size(source) == 6
    assert source.tell() == 0x2


def test_declared_exports() -> None:
    '''Every declared public export MUST be available at runtime.'''
    for name in export_module.__all__:
        assert hasattr(export_module, name), name


def test_partial_transfers() -> None:
    assert read_exact(ShortStream(b'abc'), 3) == b'abc'
    assert read_exact(ShortStream(), 0) == b''
    with pytest.raises(IOError):
        read_exact(ShortStream(b'ab'), 3)
    output = ShortStream()
    write_all(output, b'abc')
    assert output.getvalue() == b'abc'
    write_all(output, b'')


def test_bounded_reads() -> None:
    '''Bounded reads MUST return complete records and reject truncated ones with ValueError.'''
    source = BytesIO(b'abcdef')
    assert read_bounded(source, 2) == b'ab'
    skip_bounded(source, 2, 6)
    assert source.tell() == 4
    with pytest.raises(ValueError, match='past the end'):
        skip_bounded(source, 3, 6)
    with pytest.raises(ValueError, match='Truncated'):
        read_bounded(source, 3)
    assert le_int(b'\x00\x34\x12', 1) == 0x1234
    assert le_int(b'\x01\x02\x03\x04', 0, 4) == 0x0403_0201


@pytest.mark.parametrize('aligned', (False, True))
def test_iter_chunks(aligned: bool) -> None:
    '''Chunks MUST be yielded with their tags and sizes, honoring padding after odd sizes when aligned.'''
    pad = b'\x00' if aligned else b''
    data = b'AAAA' + (3).to_bytes(4, 'little') + b'xyz' + pad + b'BBBB' + (0).to_bytes(4, 'little')
    source = BytesIO(data)
    assert list(iter_chunks(source, len(data), aligned=aligned)) == [(b'AAAA', 3), (b'BBBB', 0)]
    assert source.tell() == len(data)

    with pytest.raises(ValueError, match='past the end'):
        list(iter_chunks(BytesIO(data), 10, aligned=aligned))


@pytest.mark.parametrize('count', (0, -1, 4))
def test_stalled_writes(count: int) -> None:
    with pytest.raises(IOError):
        write_all(BrokenWriter(count), b'abc')


def test_signature_cache_releases_callables() -> None:
    '''Cached signatures MUST NOT keep their callables alive.'''
    callback = lambda value: value  # noqa: E731
    reference = weakref.ref(callback)
    assert get_sig(callback) is get_sig(callback)
    del callback
    gc.collect()
    assert reference() is None


def test_signature_unreferenceable_callable() -> None:
    '''Callables that do not support weak references MUST still be inspected.'''
    class Unreferenceable:
        __slots__ = ()

        def __call__(self: Self, value: int) -> int:
            return value

    callback = Unreferenceable()

    with pytest.raises(TypeError):
        weakref.ref(callback)

    assert tuple(get_sig(callback).parameters) == ('value',)
    assert get_sig(callback) == get_sig(callback)


def test_blocking_write() -> None:
    '''A non-blocking stream that cannot accept data MUST raise BlockingIOError with the bytes written so far.'''
    with pytest.raises(BlockingIOError) as error:
        write_all(cast('WRBinary', BlockingWriter()), b'abc')
    assert error.value.characters_written == 1


def test_path_fingerprint(tmp_path: Path) -> None:
    '''Fingerprints MUST change when a path is created, resized, or touched, and use the nearest existing ancestor.'''
    path = tmp_path / 'file'
    missing = path_fingerprint(path)
    assert missing is not None and missing[0] == tmp_path
    path.write_bytes(b'a')
    created = path_fingerprint(path)
    assert created is not None and created[0] == path
    assert created != missing
    path.write_bytes(b'ab')
    resized = path_fingerprint(path)
    assert resized != created
    os.utime(path, ns=(0, 0))
    assert path_fingerprint(path) != resized
    assert path_fingerprint(path / 'inner') == path_fingerprint(path)


def test_path_fingerprint_existing_path_skips_parents(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(_path: Path) -> Path:
        pytest.fail('Parent paths were evaluated for an existing path.')

    with monkeypatch.context() as patch:
        patch.setattr(type(tmp_path), 'parent', property(fail))
        patch.setattr(type(tmp_path), 'parents', property(fail))
        fingerprint = path_fingerprint(tmp_path)

    assert fingerprint is not None and fingerprint[0] == tmp_path


def test_path_fingerprint_unreachable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A path with no accessible ancestor MUST have no fingerprint.'''
    def fail(_path: Path) -> os.stat_result:
        raise PermissionError('simulated stat failure')

    monkeypatch.setattr(os, 'stat', fail)
    assert path_fingerprint(tmp_path / 'missing') is None
    assert path_fingerprint(tmp_path.relative_to(tmp_path) / 'relative' / 'missing') is None


def test_path_fingerprint_relative(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A missing relative path MUST be fingerprinted by its nearest existing ancestor, ending at the current directory.'''
    monkeypatch.chdir(tmp_path)
    current = tmp_path.relative_to(tmp_path)
    fingerprint = path_fingerprint(current / 'missing' / 'file')
    assert fingerprint is not None and fingerprint[0] == current


@pytest.mark.parametrize('data', (b'', b'contents'))
def test_write_all_negative_buffer_size(data: bytes) -> None:
    with BytesIO() as file:
        write_all(file, data, buffer_size=-1)
        assert file.getvalue() == data


def test_stream_lock_identity() -> None:
    '''stream_lock() MUST return one reentrant lock for each stream, and different locks for different streams.'''
    first = BytesIO(b'first')
    second = BytesIO(b'second')
    lock = stream_lock(first)

    assert stream_lock(first) is lock
    assert stream_lock(second) is not lock

    with lock:
        with stream_lock(first):
            assert getattr(lock, '_is_owned')()


def test_stream_lock_forgets_collected_streams() -> None:
    '''The lock of a stream MUST be dropped once the stream is collected, and a reused identity MUST get a new lock.'''
    stream = BytesIO()
    key = id(stream)
    stream_lock(stream)
    assert key in export_module._STREAM_LOCKS

    del stream
    gc.collect()
    assert key not in export_module._STREAM_LOCKS

    # An entry whose stream was collected without its callback having run yet MUST NOT be returned for a new stream.
    other = BytesIO()
    stale: weakref.ReferenceType[object] = weakref.ref(BytesIO())
    gc.collect()
    old_lock = export_module.RLock()
    export_module._STREAM_LOCKS[id(other)] = (stale, old_lock)
    assert stream_lock(other) is not old_lock

    # The callback of the stale entry MUST NOT remove the entry that replaced it.
    export_module._forget_stream(id(other), stale)
    assert export_module._STREAM_LOCKS[id(other)][1] is stream_lock(other)


def test_stream_lock_unreferenceable() -> None:
    '''Streams that do not support weak references MUST share one lock.'''
    class Unreferenceable:
        __slots__ = ()

    assert stream_lock(Unreferenceable()) is stream_lock(Unreferenceable())
    assert stream_lock(Unreferenceable()) is not stream_lock(BytesIO())


def test_path_dependencies(tmp_path: Path) -> None:
    '''Recorded paths MUST be collected by the innermost block, and passed on to enclosing blocks when it exits.'''
    present = tmp_path / 'present'
    present.write_bytes(b'a')
    missing = tmp_path / 'missing'

    # Nothing is recorded outside of a block.
    record_path_dependency(present)

    with track_path_dependencies() as outer:
        record_path_dependency(present)

        with track_path_dependencies() as inner:
            record_path_dependency(missing)
            record_path_dependency(present, None)

        assert inner == {(missing, path_fingerprint(missing)), (present, None)}

    assert outer == {(present, path_fingerprint(present)), (missing, path_fingerprint(missing)), (present, None)}
    assert path_dependencies_unchanged(outer - {(present, None)})
    assert not path_dependencies_unchanged(outer)

    # Creating a missing path changes the fingerprint recorded for it.
    missing.write_bytes(b'b')
    assert not path_dependencies_unchanged(inner - {(present, None)})


def test_path_dependencies_per_thread(tmp_path: Path) -> None:
    '''Paths recorded in another context MUST NOT be recorded in a block of the current context.'''
    from contextvars import Context
    from threading import Thread

    with track_path_dependencies() as dependencies:
        thread = Thread(target=record_path_dependency, args=(tmp_path,), context=Context())
        thread.start()
        thread.join()

    assert dependencies == set()


def test_get_node_records_dependency(tmp_path: Path) -> None:
    from frit.core.file.node import get_node

    with track_path_dependencies() as dependencies:
        get_node(tmp_path)

    assert dependencies == {(tmp_path, path_fingerprint(tmp_path))}


_INFINITY: Final = 0xffff_ffff_ffff_ffff


class _FakeLimits:
    '''A stand-in for the open file limits of the resource module, refusing limits above `maximum`.'''
    __slots__ = ('calls', 'limits', 'maximum')

    def __init__(self: Self, soft: int, hard: int, maximum: int | None = None) -> None:
        self.limits = (soft, hard)
        self.maximum = maximum
        self.calls: list[int] = []

    def getrlimit(self: Self, resource: int) -> tuple[int, int]:
        return self.limits

    def setrlimit(self: Self, resource: int, limits: tuple[int, int]) -> None:
        self.calls.append(limits[0])

        if self.maximum is not None and (limits[0] == _INFINITY or limits[0] > self.maximum):
            raise ValueError('not allowed to raise maximum limit')

        self.limits = limits


@pytest.mark.skipif(sys.platform == 'win32', reason='Windows has no resource limits')
@pytest.mark.parametrize('soft, hard, maximum, expected, calls', (
    (1024, 524288, None, 524288, [524288]),
    (1024, _INFINITY, None, _INFINITY, [_INFINITY]),
    (256, _INFINITY, 10240, 10240, [_INFINITY, 10240]),
    (20000, _INFINITY, 10240, 20000, [_INFINITY]),
    (1024, 4096, 2048, 1024, [4096]),
    (4096, 4096, None, 4096, []),
    (_INFINITY, _INFINITY, None, _INFINITY, []),
))
def test_raise_open_file_limit(
    monkeypatch: pytest.MonkeyPatch, soft: int, hard: int, maximum: int | None, expected: int, calls: list[int],
) -> None:
    '''The soft limit on open files MUST be raised as far as allowed towards the hard limit, and never lowered.'''
    import resource

    fake = _FakeLimits(soft, hard, maximum)
    monkeypatch.setattr(resource, 'RLIM_INFINITY', _INFINITY)
    monkeypatch.setattr(resource, 'getrlimit', fake.getrlimit)
    monkeypatch.setattr(resource, 'setrlimit', fake.setrlimit)
    assert raise_open_file_limit() == expected
    assert fake.calls == calls
    assert fake.limits == (expected, hard)


def test_raise_open_file_limit_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Raising the limit on open files MUST do nothing on Windows, which has no resource limits.'''
    monkeypatch.setattr(sys, 'platform', 'win32')
    assert raise_open_file_limit() is None


@pytest.mark.skipif(sys.platform == 'win32', reason='Windows has no resource limits')
def test_raise_open_file_limit_process() -> None:
    '''A new process MUST end up with a soft limit on open files no lower than it started with.'''
    import subprocess

    script = (
        'import resource\n'
        'from frit.core.util import raise_open_file_limit\n'
        'before = resource.getrlimit(resource.RLIMIT_NOFILE)\n'
        'after = raise_open_file_limit()\n'
        'assert after == resource.getrlimit(resource.RLIMIT_NOFILE)[0]\n'
        'assert after == before[1] or after >= before[0]\n'
    )
    subprocess.run([sys.executable, '-c', script], check=True)


def test_new_output_cleanup_and_exclusive_publish(tmp_path: Path) -> None:
    from frit.core.util import new_output

    path = tmp_path / 'output'
    with pytest.raises(OSError, match='write failed'), new_output(path) as output:
        output.write(b'partial')
        assert not path.exists()
        raise OSError('write failed')
    assert not list(tmp_path.iterdir())

    with new_output(path) as output:
        output.write(b'complete')
    with pytest.raises(FileExistsError), new_output(path):
        pytest.fail('a pre-existing file must not be replaced')
    assert path.read_bytes() == b'complete'


def _staged(directory: Path, target: dict[str, bytes], *, primary: bool = True) -> Path:
    '''Write files to publish to `directory / 'staging'`, and `target` to its parent, and return the former.'''
    staging = directory / 'staging'
    staging.mkdir()
    for name in ('a', 'z', *(('m',) if primary else ())):
        (staging / name).write_bytes(b'new ' + name.encode())
    for name, data in target.items():
        (directory / name).write_bytes(data)
    return staging


def _published(directory: Path) -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in directory.iterdir() if path.is_file()}


@pytest.mark.parametrize('primary', ('m', None))
def test_publish_outputs(primary: str | None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''All regular files MUST be published, the primary file last.'''
    from frit.core import util

    staging = _staged(tmp_path, {}, primary=primary is not None)
    (staging / 'folder').mkdir()
    order: list[str] = []
    publish = util.publish_new_output

    def record(temporary: Path, target: Path) -> None:
        order.append(target.name)
        publish(temporary, target)

    monkeypatch.setattr(util, 'publish_new_output', record)
    expected = ['a', 'z', 'm'] if primary else ['a', 'z']
    assert util.publish_outputs(staging, tmp_path, primary) == tuple(tmp_path / name for name in expected)
    assert order == expected
    assert _published(tmp_path) == {name: b'new ' + name.encode() for name in expected}


@pytest.mark.parametrize('name', ('a', 'm'))
@pytest.mark.parametrize('kind', ('file', 'folder', 'link'))
def test_publish_outputs_existing(kind: str, name: str, tmp_path: Path) -> None:
    '''Nothing MUST be published if one of the paths exists, and only files MUST be replaceable.'''
    from frit.core.util import publish_outputs, set_aside_outputs

    staging = _staged(tmp_path, {'old': b'old'})
    match kind:
        case 'file':
            (tmp_path / name).write_bytes(b'old')
        case 'folder':
            (tmp_path / name).mkdir()
        case 'link':
            require_symlinks(tmp_path)
            (tmp_path / name).symlink_to('old')

    before = _published(tmp_path)
    with pytest.raises(FileExistsError):
        publish_outputs(staging, tmp_path, 'm')
    if kind != 'file':
        with pytest.raises(OSError, match=name), set_aside_outputs() as set_aside:
            publish_outputs(staging, tmp_path, 'm', set_aside=set_aside)
    assert _published(tmp_path) == before


def test_publish_outputs_replacing(tmp_path: Path) -> None:
    '''Old files MUST all be set aside before anything is published, the primary file first.'''
    from frit.core.util import publish_outputs, set_aside_outputs

    staging = _staged(tmp_path, {'a': b'old', 'm': b'old', 'other': b'other'})
    asked: list[tuple[str, bool]] = []

    with set_aside_outputs() as set_aside:
        def record(path: Path) -> bool:
            assert len(_published(staging)) == 3
            moved = set_aside(path)
            asked.append((path.name, moved))
            return moved

        publish_outputs(staging, tmp_path, 'm', set_aside=record)

    assert asked == [('m', True), ('z', False), ('a', True)]
    assert _published(tmp_path) == {'a': b'new a', 'm': b'new m', 'z': b'new z', 'other': b'other'}


@pytest.mark.parametrize('replacing', (False, True))
@pytest.mark.parametrize('position', (0, 1, 2))
def test_publish_outputs_failure(position: int, replacing: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''If a file cannot be published, the others MUST be deleted, and the old files MUST be restorable.'''
    from frit.core import util

    old = {'a': b'old a', 'm': b'old m'} if replacing else {}
    staging = _staged(tmp_path, old)
    published: list[Path] = []
    publish = util.publish_new_output

    def fail(temporary: Path, target: Path) -> None:
        if len(published) == position:
            raise OSError('publish failed')
        publish(temporary, target)
        published.append(target)

    monkeypatch.setattr(util, 'publish_new_output', fail)
    with pytest.raises(OSError, match='publish failed'), util.set_aside_outputs() as set_aside:
        util.publish_outputs(staging, tmp_path, 'm', set_aside=set_aside if replacing else None)

    assert len(published) == position
    assert _published(tmp_path) == old


def _link_error(monkeypatch: pytest.MonkeyPatch, code: int) -> None:
    def link(*args: object, **kwargs: object) -> None:
        raise OSError(code, os.strerror(code))

    monkeypatch.setattr(os, 'link', link)


@pytest.mark.parametrize('code', sorted({errno.EPERM, errno.ENOTSUP, errno.EOPNOTSUPP, errno.ENOSYS, errno.EMLINK, errno.EXDEV}))
def test_publish_new_output_without_links(code: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Unavailable hard links MUST allow publication, while a late destination collision MUST fail.'''
    _link_error(monkeypatch, code)
    path = tmp_path / 'output'
    with export_module.new_output(path) as output:
        output.write(b'complete')
    assert path.read_bytes() == b'complete'
    assert list(tmp_path.iterdir()) == [path]

    path.unlink()
    with pytest.raises(FileExistsError), export_module.new_output(path) as output:
        output.write(b'complete')
        path.write_bytes(b'other writer')
    assert path.read_bytes() == b'other writer'
    assert list(tmp_path.iterdir()) == [path]


@pytest.mark.parametrize('code', [None, *sorted({errno.ENOSYS, errno.EINVAL, errno.ENOTSUP, errno.EOPNOTSUPP})])
def test_publish_new_output_without_exclusive_rename(code: int | None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A missing symbol or unsupported native rename MUST fall back to checking and renaming.'''
    import ctypes

    _link_error(monkeypatch, errno.EPERM)
    monkeypatch.setattr(sys, 'platform', 'linux')

    def rename_at2(*args: object) -> int:
        assert code is not None
        ctypes.set_errno(code)
        return -1

    library = SimpleNamespace() if code is None else SimpleNamespace(renameat2=rename_at2)
    monkeypatch.setattr(ctypes, 'CDLL', lambda *args, **kwargs: library)

    target = tmp_path / 'output'
    with export_module.new_output(target) as output:
        output.write(b'complete')
    assert target.read_bytes() == b'complete'

    temporary = tmp_path / 'temporary'
    temporary.write_bytes(b'new')
    with pytest.raises(FileExistsError):
        export_module.publish_new_output(temporary, target)
    assert target.read_bytes() == b'complete'
    assert temporary.read_bytes() == b'new'


@pytest.mark.parametrize(('platform', 'symbol', 'cwd', 'flags'), (
    ('linux', 'renameat2', -100, 0x1),
    ('darwin', 'renameatx_np', -2, 0x4),
))
@pytest.mark.parametrize('dir_fd', (None, 42))
@pytest.mark.parametrize('code', (0, errno.EEXIST, errno.EACCES))
def test_exclusive_rename_call(
    platform: str, symbol: str, cwd: int, flags: int, dir_fd: int | None, code: int, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''Each native rename MUST encode the paths and propagate collisions and other errors.'''
    import ctypes

    from pathlib import Path

    calls = []

    def rename(*args: object) -> int:
        calls.append(args)
        ctypes.set_errno(code)
        return -1 if code else 0

    library = SimpleNamespace(**{symbol: rename})
    monkeypatch.setattr(sys, 'platform', platform)
    monkeypatch.setattr(ctypes, 'CDLL', lambda name, *, use_errno: library if name is None and use_errno else None)
    _link_error(monkeypatch, errno.EPERM)

    if code:
        with pytest.raises(OSError) as exc:
            export_module.publish_new_output('temporary', Path('output'), dir_fd=dir_fd)
        assert exc.value.errno == code
        assert isinstance(exc.value, FileExistsError) == (code == errno.EEXIST)
    else:
        export_module.publish_new_output('temporary', Path('output'), dir_fd=dir_fd)
    fd = cwd if dir_fd is None else dir_fd
    assert calls == [(fd, b'temporary', fd, b'output', flags)]


@pytest.mark.parametrize('fallback', (False, True))
def test_new_output_dir_fd(fallback: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Publication without hard links MUST resolve both paths against the anchored directory.'''
    from pathlib import Path

    if os.rename not in os.supports_dir_fd:
        pytest.skip('Directory-relative rename is unavailable')
    _link_error(monkeypatch, errno.EPERM)
    if fallback:
        monkeypatch.setattr(sys, 'platform', 'other')
    directory = tmp_path / 'destination'
    directory.mkdir()
    monkeypatch.chdir(tmp_path)
    local_target = tmp_path / 'output'
    local_target.write_bytes(b'outside')
    dir_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        with export_module.new_output(Path('output'), dir_fd=dir_fd) as output:
            output.write(b'complete')
        (directory / 'temporary').write_bytes(b'new')
        with pytest.raises(FileExistsError):
            export_module.publish_new_output('temporary', Path('output'), dir_fd=dir_fd)
        assert (directory / 'temporary').read_bytes() == b'new'
        (directory / 'temporary').unlink()
    finally:
        os.close(dir_fd)
    assert local_target.read_bytes() == b'outside'
    assert (directory / 'output').read_bytes() == b'complete'
    assert list(directory.iterdir()) == [directory / 'output']


@pytest.mark.parametrize('exists', (False, True))
def test_new_output_replace(exists: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Replacement MUST skip hard links and publish atomically after closing the output.'''
    target = tmp_path / 'output'
    if exists:
        target.write_bytes(b'original')
    _link_error(monkeypatch, errno.EIO)
    with export_module.new_output(target, replace=True) as output:
        output.write(b'complete')
        if exists:
            assert target.read_bytes() == b'original'
        else:
            assert not target.exists()
    assert target.read_bytes() == b'complete'
    assert list(tmp_path.iterdir()) == [target]


@pytest.mark.parametrize(('kind', 'error'), (
    ('directory', IsADirectoryError),
    ('symlink', FileExistsError),
    ('dangling', FileExistsError),
))
def test_new_output_replace_rejects_nonfiles(kind: str, error: type[OSError], tmp_path: Path) -> None:
    '''Both entry and publication MUST reject a directory or symbolic link, even a dangling one.'''
    target = tmp_path / 'output'
    referent = tmp_path / 'referent'

    def create_target() -> None:
        if kind == 'directory':
            target.mkdir()
        else:
            require_symlinks(tmp_path)
            if kind == 'symlink':
                referent.write_bytes(b'original')
            target.symlink_to(referent)

    with pytest.raises(error), export_module.new_output(target, replace=True) as output:
        output.write(b'complete')
        create_target()
    with pytest.raises(error), export_module.new_output(target, replace=True):
        pytest.fail('invalid destination was accepted')
    assert target.is_dir() if kind == 'directory' else target.is_symlink()
    assert not list(tmp_path.glob('.frit-*'))
    if kind == 'symlink':
        assert referent.read_bytes() == b'original'


def test_output_replace_rejects_dir_fd(tmp_path: Path) -> None:
    target = tmp_path / 'output'
    with pytest.raises(ValueError, match='replace cannot be combined'), export_module.new_output(target, dir_fd=0, replace=True):
        pytest.fail('replacement with dir_fd was accepted')
    with pytest.raises(ValueError, match='replace cannot be combined'):
        export_module.publish_new_output(tmp_path / 'temporary', target, dir_fd=0, replace=True)


def test_set_aside_outputs_commit(tmp_path: Path) -> None:
    '''Successful replacement MUST remove the backup and keep the replacement.'''
    target = tmp_path / 'game.bin'
    target.write_bytes(b'original')
    with export_module.set_aside_outputs() as set_aside:
        assert not set_aside(tmp_path / 'missing')
        assert set_aside(target)
        assert not target.exists()
        backup, = tmp_path.iterdir()
        assert backup.name.startswith('.frit-backup-')
        assert backup.name.endswith('-game.bin')
        assert backup.read_bytes() == b'original'
        with export_module.new_output(target) as output:
            output.write(b'replacement')
        with pytest.raises(ValueError, match='already set aside'):
            set_aside(target)
    assert target.read_bytes() == b'replacement'
    assert not backup.exists()


@pytest.mark.parametrize(('code', 'winerror'), ((errno.ENAMETOOLONG, None), (errno.EINVAL, 123), (errno.ENOENT, 206)))
def test_set_aside_outputs_long_name(code: int, winerror: int | None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''An overlong backup name MUST be retried without the original name.'''
    target = tmp_path / 'game.bin'
    target.write_bytes(b'original')
    real_rename = export_module._rename_new_output

    def rename(source: Path, destination: Path) -> None:
        if destination.name.endswith('-game.bin'):
            error = OSError(code, os.strerror(code), destination)
            setattr(error, 'winerror', winerror)
            raise error
        real_rename(source, destination)

    monkeypatch.setattr(export_module, '_rename_new_output', rename)
    with export_module.set_aside_outputs() as set_aside:
        assert set_aside(target)
        backup, = tmp_path.iterdir()
        assert backup.name.startswith('.frit-backup-')
        assert not backup.name.endswith('-game.bin')
        assert backup.read_bytes() == b'original'
    assert not list(tmp_path.iterdir())


def test_set_aside_outputs_commit_cleanup_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Failed cleanup MUST preserve its backup and continue removing the other backups.'''
    primary = tmp_path / 'primary'
    secondary = tmp_path / 'secondary'
    primary.write_bytes(b'old primary')
    secondary.write_bytes(b'old secondary')
    original_unlink = type(primary).unlink
    failure = PermissionError(errno.EACCES, os.strerror(errno.EACCES))

    def unlink(path: Path, missing_ok: bool = False) -> None:
        if path.name.endswith('-primary'):
            raise failure
        original_unlink(path, missing_ok=missing_ok)

    monkeypatch.setattr(type(primary), 'unlink', unlink)
    with pytest.raises(ExceptionGroup, match='Could not remove all output backups') as exc, export_module.set_aside_outputs() as set_aside:
        for target in (primary, secondary):
            assert set_aside(target)
            with export_module.new_output(target) as output:
                output.write(b'replacement')

    assert exc.value.exceptions == (failure,)
    assert primary.read_bytes() == secondary.read_bytes() == b'replacement'
    backup, = tmp_path.glob('.frit-backup-*')
    assert backup.name.endswith('-primary')
    assert backup.read_bytes() == b'old primary'


@pytest.mark.parametrize('restore_error', (False, True))
def test_set_aside_outputs_rollback(restore_error: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Rollback MUST restore originals and retain both files if an atomic restore fails.'''
    primary = tmp_path / 'primary'
    secondary = tmp_path / 'secondary'
    primary.write_bytes(b'old primary')
    secondary.write_bytes(b'old secondary')

    real_replace = export_module.replace_file

    def replace(source: Path, destination: Path) -> None:
        if restore_error and destination == secondary:
            assert destination.read_bytes() == b'new secondary'
            raise PermissionError(errno.EACCES, os.strerror(errno.EACCES), source, None, destination)
        real_replace(source, destination)

    monkeypatch.setattr(export_module, 'replace_file', replace)
    failure = RuntimeError('publishing failed')
    with pytest.raises(ExceptionGroup if restore_error else RuntimeError) as exc, export_module.set_aside_outputs() as set_aside:
        assert set_aside(primary)
        assert set_aside(secondary)
        if restore_error:
            with export_module.new_output(secondary) as output:
                output.write(b'new secondary')
        raise failure

    assert primary.read_bytes() == b'old primary'
    if restore_error:
        assert isinstance(exc.value, ExceptionGroup)
        restore_failure, = exc.value.exceptions
        assert isinstance(restore_failure, PermissionError)
        backup, = tmp_path.glob('.frit-backup-*-secondary')
        assert backup.read_bytes() == b'old secondary'
        assert secondary.read_bytes() == b'new secondary'
        assert exc.value.__context__ is failure
    else:
        assert exc.value is failure
        assert secondary.read_bytes() == b'old secondary'
        assert not list(tmp_path.glob('.frit-backup-*'))


def test_set_aside_outputs_rollback_with_reader(tmp_path: Path) -> None:
    '''A reader with shared delete access MUST remain able to read through rollback.'''
    target = tmp_path / 'output'
    target.write_bytes(b'original')

    with ExitStack() as readers:
        with pytest.raises(RuntimeError, match='publishing failed'), export_module.set_aside_outputs() as set_aside:
            assert set_aside(target)
            with export_module.new_output(target) as output:
                output.write(b'replacement')
            reader = readers.enter_context(export_module.open_shared(target))
            raise RuntimeError('publishing failed')

        assert reader.read() == b'replacement'
        assert export_module.read_shared_bytes(target) == b'original'

    assert list(tmp_path.iterdir()) == [target]


@pytest.mark.parametrize('code', (errno.EACCES, errno.ENOSPC, errno.EIO))
def test_publish_new_output_other_errors(code: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Link failures other than missing hard link support MUST be raised without publishing anything.'''
    from frit.core.util import new_output

    _link_error(monkeypatch, code)
    path = tmp_path / 'output'
    with pytest.raises(OSError, match=os.strerror(code)), new_output(path) as output:
        output.write(b'complete')
    assert not list(tmp_path.iterdir())


def test_publish_new_output_windows(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''On Windows the fallback MUST rename without a reservation, and MUST NOT replace an existing destination.'''
    from frit.core import util

    _link_error(monkeypatch, errno.EPERM)
    monkeypatch.setattr(util.sys, 'platform', 'win32')
    opened: list[object] = []
    real_open = os.open

    def open_(path: str | os.PathLike[str], *args: Any, **kwargs: Any) -> int:
        opened.append(path)
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(os, 'open', open_)
    real_rename = os.rename

    def rename(source: str, target: Path) -> None:
        # rename() replaces existing files on POSIX, but not on Windows.
        if os.path.lexists(target):
            raise FileExistsError(errno.EEXIST, 'File exists', str(target))
        real_rename(source, target)

    monkeypatch.setattr(os, 'rename', rename)
    temporary = tmp_path / 'temporary'
    temporary.write_bytes(b'complete')
    path = tmp_path / 'output'
    util.publish_new_output(temporary, path)
    assert path.read_bytes() == b'complete'
    assert not temporary.exists()
    assert opened == []

    temporary.write_bytes(b'new')
    with pytest.raises(FileExistsError):
        util.publish_new_output(temporary, path)
    assert path.read_bytes() == b'complete'


class _FailingStream(BytesIO):
    '''A stream whose named operation fails, optionally only once it has been called `after` times.'''

    def __init__(self: Self, data: bytes = b'', *, fail: str = '', after: int = 0) -> None:
        super().__init__(data)
        self.fail = fail
        self.after = after

    def __check(self: Self, name: str) -> None:
        if name == self.fail:
            if self.after <= 0:
                raise OSError(f'{name} failed')
            self.after -= 1

    def read(self: Self, size: int | None = -1, /) -> bytes:
        self.__check('read')
        return super().read(size)

    def write(self: Self, data: Buffer, /) -> int:
        self.__check('write')
        return super().write(data)

    def tell(self: Self) -> int:
        self.__check('tell')
        return super().tell()

    def seek(self: Self, offset: int, whence: int = 0, /) -> int:
        self.__check('seek')
        return super().seek(offset, whence)

    def truncate(self: Self, size: int | None = None, /) -> int:
        self.__check('truncate')
        return super().truncate(size)


def _fail_transform(data: bytes) -> bytes:
    raise ValueError('transform failed')


def test_copy_restores_positions_after_transform_error() -> None:
    '''A failed transform MUST leave both streams at their original positions.'''
    source, target = BytesIO(b'abcdef'), BytesIO(b'xyz')
    source.seek(2)
    target.seek(1)
    with pytest.raises(ValueError, match='transform failed'):
        copy_file_data(source, target, source_offset=3, target_offset=0, transform=_fail_transform)
    assert (source.tell(), target.tell()) == (2, 1)


@pytest.mark.parametrize(('side', 'fail'), (('source', 'read'), ('target', 'write')))
def test_copy_restores_positions_after_io_error(side: str, fail: str) -> None:
    '''Read and write errors MUST leave both streams at their original positions.'''
    source = _FailingStream(b'abcdef', fail=fail if side == 'source' else '', after=1)
    target = _FailingStream(b'xyz', fail=fail if side == 'target' else '', after=1)
    source.seek(2)
    target.seek(1)
    with pytest.raises(OSError, match=f'{fail} failed'):
        copy_file_data(source, target, buffer_size=2)
    source.fail = target.fail = ''
    assert (source.tell(), target.tell()) == (2, 1)


@pytest.mark.parametrize('fail', ('seek', 'tell'))
def test_copy_restores_source_after_target_setup_error(fail: str) -> None:
    '''A target that cannot be positioned MUST NOT leave the source displaced.'''
    source = BytesIO(b'abcdef')
    source.seek(2)
    # tell() is only called once and seek() once while saving the position, so the first positioning seek fails.
    target = _FailingStream(b'xyz', fail=fail, after=0 if fail == 'tell' else 1)
    if fail == 'tell':
        # A failed tell() makes the target non-seekable, so the copy succeeds without positioning it.
        copy_file_data(source, target)
    else:
        with pytest.raises(OSError, match='seek failed'):
            copy_file_data(source, target)
    assert source.tell() == 2


def test_copy_restores_positions_after_truncate_error() -> None:
    '''A failed truncation MUST still restore both positions.'''
    source, target = BytesIO(b'abc'), _FailingStream(b'xyzxyz', fail='truncate')
    source.seek(1)
    target.seek(2)
    with pytest.raises(OSError, match='truncate failed'):
        copy_file_data(source, target, truncate=True)
    assert (source.tell(), target.tell()) == (1, 2)
    assert target.getvalue() == b'abcxyz'


def test_copy_failure_is_not_truncated() -> None:
    '''A failed copy MUST NOT truncate the target.'''
    target = BytesIO(b'xyzxyz')
    with pytest.raises(ValueError, match='transform failed'):
        copy_file_data(BytesIO(b'abc'), target, truncate=True, transform=_fail_transform)
    assert target.getvalue() == b'xyzxyz'


def test_copy_restore_failure_keeps_original_error() -> None:
    '''A restoration failure MUST NOT replace the original error, and MUST NOT stop other restorations.'''
    source = BytesIO(b'abcdef')
    source.seek(2)
    # The target saves its position with one seek and positions itself with another, then restoring it fails.
    target = _FailingStream(b'xyz', fail='seek', after=2)
    target.seek(1)
    target.after = 2
    with pytest.raises(ValueError, match='transform failed') as raised:
        copy_file_data(source, target, transform=_fail_transform)
    assert any('seek failed' in note for note in raised.value.__notes__)
    assert source.tell() == 2


def test_copy_restore_failure_after_success() -> None:
    '''A restoration failure after a successful copy MUST be raised once every other stream is restored.'''
    source = BytesIO(b'abcdef')
    source.seek(2)
    target = _FailingStream(b'xyz', fail='seek', after=2)
    with pytest.raises(OSError, match='seek failed'):
        copy_file_data(source, target)
    assert source.tell() == 2
    assert target.getvalue() == b'abcdef'


def test_copy_none_offset_advances_after_failure() -> None:
    '''A stream given no offset MUST stay advanced after a failure, while the other is restored.'''
    source, target = BytesIO(b'abcdef'), _FailingStream(fail='write', after=1)
    source.seek(1)
    with pytest.raises(OSError, match='write failed'):
        copy_file_data(source, target, source_offset=None, target_offset=0, buffer_size=2)
    target.fail = ''
    assert source.tell() == 5
    assert target.tell() == 0


@pytest.mark.parametrize('kind', ('missing', 'file', 'directory', 'dangling'))
def test_refuse_existing_path(kind: str, tmp_path: Path) -> None:
    '''Existing paths, including dangling symbolic links, MUST be refused, and missing paths MUST be accepted.'''
    path = tmp_path / 'target'
    if kind == 'file':
        path.write_bytes(b'')
    elif kind == 'directory':
        path.mkdir()
    elif kind == 'dangling':
        require_symlinks(tmp_path)
        path.symlink_to(tmp_path / 'missing')

    if kind == 'missing':
        export_module.refuse_existing_path(path)
    else:
        with pytest.raises(FileExistsError):
            export_module.refuse_existing_path(path)


def test_open_shared(tmp_path: Path) -> None:
    '''A file opened with open_shared() MUST stay readable while it is renamed and deleted, as on POSIX systems.'''
    path = tmp_path / 'file'
    path.write_bytes(b'data')

    with export_module.open_shared(path) as file:
        assert file.name == str(path)
        assert file.read(2) == b'da'
        moved = path.rename(tmp_path / 'moved')
        assert file.read() == b'ta'
        moved.unlink()
        file.seek(0)
        assert file.read() == b'data'

    assert not moved.exists()


def test_open_shared_errors(tmp_path: Path) -> None:
    '''open_shared() MUST raise the usual errors, naming the file, for missing files and directories.'''
    with pytest.raises(FileNotFoundError) as error:
        export_module.open_shared(tmp_path / 'missing')
    assert error.value.filename == str(tmp_path / 'missing')

    with pytest.raises((IsADirectoryError, PermissionError)):
        export_module.open_shared(tmp_path)


def test_read_shared(tmp_path: Path) -> None:
    '''read_shared_bytes() and read_shared_text() MUST read whole files, the latter translating newlines.'''
    path = tmp_path / 'file'
    path.write_bytes(b'one\r\ntwo\xff')
    assert export_module.read_shared_bytes(path) == b'one\r\ntwo\xff'
    assert export_module.read_shared_text(path, errors='replace') == 'one\ntwo�'
    with pytest.raises(UnicodeDecodeError):
        export_module.read_shared_text(path)


def test_replace_file_open_target(tmp_path: Path) -> None:
    '''replace_file() MUST replace a target that is open with open_shared(), which keeps reading the old data.'''
    source, target = tmp_path / 'source', tmp_path / 'target'
    source.write_bytes(b'new')
    target.write_bytes(b'old')

    with export_module.open_shared(target) as file:
        export_module.replace_file(source, target)
        assert file.read() == b'old'

    assert target.read_bytes() == b'new'
    assert not source.exists()


def test_rename_path_open_member(tmp_path: Path) -> None:
    '''rename_path() MUST rename a directory holding a file that is open with open_shared() on POSIX systems, and MUST
       fail without renaming it on Windows, which does not allow it.'''
    source, target = tmp_path / 'source', tmp_path / 'target'
    source.mkdir()
    (source / 'file').write_bytes(b'data')

    with export_module.open_shared(source / 'file') as file:
        if os.name == 'nt':
            with pytest.raises(PermissionError):
                export_module.rename_path(source, target)
            assert not target.exists()
            return

        export_module.rename_path(source, target)
        assert file.read() == b'data'

    assert (target / 'file').read_bytes() == b'data'
    assert not source.exists()


def test_rename_path_open_file(tmp_path: Path) -> None:
    '''rename_path() MUST rename a file that is open with open_shared(), which keeps reading it.'''
    source, target = tmp_path / 'source', tmp_path / 'target'
    source.write_bytes(b'data')

    with export_module.open_shared(source) as file:
        export_module.rename_path(source, target)
        assert file.read() == b'data'

    assert target.read_bytes() == b'data'


class _FakeWindows:
    '''Stand-ins for the Windows parts of _winapi and ctypes used by _posix_rename().'''
    def __init__(self: Self, result: int = 1, error: int = 0, open_error: OSError | None = None) -> None:
        self.result, self.error, self.open_error = result, error, open_error
        self.opened: list[tuple[object, ...]] = []
        self.closed: list[int] = []
        self.renames: list[tuple[int, int, int, str]] = []

    def CreateFile(self: Self, *args: object) -> int:  # noqa: N802
        if self.open_error is not None:
            raise self.open_error
        self.opened.append(args)
        return 7

    def CloseHandle(self: Self, handle: int) -> None:  # noqa: N802
        self.closed.append(handle)

    def WinDLL(self: Self, name: str, use_last_error: bool) -> object:  # noqa: N802
        import ctypes

        assert (name, use_last_error) == ('kernel32', True)

        def set_information(handle: int, information_class: int, information: Any, size: int) -> int:
            info = information._obj
            assert size == ctypes.sizeof(info)
            assert len(info.FileName) == info.FileNameLength // 2 + 1 and info.FileName[-1] == 0
            name = bytes(info.FileName)[:info.FileNameLength].decode('utf-16-le')
            self.renames.append((handle, information_class, info.Flags, name))
            return self.result

        return SimpleNamespace(SetFileInformationByHandle=set_information)


@pytest.fixture
def fake_windows(monkeypatch: pytest.MonkeyPatch) -> Callable[..., _FakeWindows]:
    '''Make _posix_rename() use _FakeWindows, as configured by the arguments of the returned function.'''
    import ctypes

    def install(*args: Any, **kwargs: Any) -> _FakeWindows:
        fake = _FakeWindows(*args, **kwargs)
        original = export_module.import_module
        monkeypatch.setattr(export_module, 'import_module', lambda name: fake if name == '_winapi' else original(name))
        monkeypatch.setattr(ctypes, 'WinDLL', fake.WinDLL, raising=False)
        monkeypatch.setattr(ctypes, 'get_last_error', lambda: fake.error, raising=False)
        monkeypatch.setattr(ctypes, 'FormatError', lambda code: f'error {code}', raising=False)
        return fake

    return install


@pytest.mark.parametrize(('replace', 'flags'), ((True, 3), (False, 2)))
@pytest.mark.parametrize('target', ('target', 'target\U0001f3ae\U0001f3ae.bin'))
def test_posix_rename(
    tmp_path: Path, fake_windows: Callable[..., _FakeWindows], replace: bool, flags: int, target: str,
) -> None:
    '''_posix_rename() MUST open the source for deletion with all sharing modes and rename it to the absolute target
       with FileRenameInfoEx and POSIX semantics, giving the name in UTF-16 code units, and close the handle.'''
    fake = fake_windows()
    assert export_module._posix_rename(tmp_path / 'source', target, replace)
    assert fake.opened == [(str(tmp_path / 'source'), 0x10000, 0x7, 0, 3, 0x02200000, 0)]
    assert fake.renames == [(7, 22, flags, os.path.abspath(target))]
    assert fake.closed == [7]


@pytest.mark.parametrize('code', (1, 50, 87))
def test_posix_rename_unsupported(fake_windows: Callable[..., _FakeWindows], code: int) -> None:
    '''_posix_rename() MUST report file systems that do not support POSIX renames, closing the handle.'''
    fake = fake_windows(0, code)
    assert not export_module._posix_rename('source', 'target', True)
    assert fake.closed == [7]


def test_posix_rename_errors(fake_windows: Callable[..., _FakeWindows]) -> None:
    '''_posix_rename() MUST raise errors naming both paths when the source cannot be opened or renamed.'''
    fake = fake_windows(0, 5)
    with pytest.raises(OSError) as error:
        export_module._posix_rename('source', 'target', True)
    assert (error.value.strerror, error.value.filename, error.value.filename2) == ('error 5', 'source', os.path.abspath('target'))
    assert getattr(error.value, 'winerror', 5) == 5
    assert fake.closed == [7]

    fake_windows(open_error=OSError(errno.ENOENT, 'missing'))
    with pytest.raises(FileNotFoundError) as error:
        export_module._posix_rename('source', 'target', False)
    assert (error.value.filename, error.value.filename2) == ('source', os.path.abspath('target'))


@pytest.mark.parametrize('renamed', (True, False))
@pytest.mark.parametrize(('name', 'function', 'replace'), (('replace_file', 'replace', True), ('rename_path', 'rename', False)))
def test_windows_rename_helpers(monkeypatch: pytest.MonkeyPatch, renamed: bool, name: str, function: str, replace: bool) -> None:
    '''On Windows, the rename helpers MUST use _posix_rename(), falling back to os where it is unsupported.'''
    calls: list[tuple[object, ...]] = []
    monkeypatch.setattr(export_module, 'os', SimpleNamespace(
        name='nt', **{function: lambda *args: calls.append((function, *args))}))

    def posix_rename(*args: object) -> bool:
        calls.append(('posix', *args))
        return renamed

    monkeypatch.setattr(export_module, '_posix_rename', posix_rename)
    getattr(export_module, name)('source', 'target')
    assert calls == [('posix', 'source', 'target', replace)] + ([] if renamed else [(function, 'source', 'target')])


@pytest.fixture
def original(tmp_path: Path) -> Path:
    '''A file to make reflinks of.'''
    path = tmp_path / 'original'
    path.write_bytes(b'data' * 2500)
    return path


@pytest.mark.parametrize('size', (0, 1, 4095, 4096, 4097, 65536, 200_001))
def test_reflink_file(size: int, tmp_path: Path) -> None:
    '''A reflink MUST have the data of the source, whatever its size, and MUST NOT change with it.'''
    require_reflinks(tmp_path)
    source, target = tmp_path / 'source', tmp_path / 'target'
    data = bytes(range(251)) * (size // 251 + 1)
    source.write_bytes(data[:size])
    reflink_file(source, target)

    assert target.read_bytes() == data[:size]
    with open(source, 'r+b') as stream:
        stream.write(b'\xff')
    assert target.read_bytes() == data[:size]

    with pytest.raises(FileExistsError):
        reflink_file(source, target)
    assert target.read_bytes() == data[:size]


def test_reflink_file_missing(tmp_path: Path) -> None:
    '''A source that does not exist MUST be an error of its own, and MUST NOT leave a file.'''
    with pytest.raises(FileNotFoundError):
        reflink_file(tmp_path / 'missing', tmp_path / 'target')
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize('dangling', (True, False))
def test_reflink_file_existing_link(dangling: bool, original: Path, tmp_path: Path) -> None:
    '''A symbolic link at the target MUST be left alone.'''
    require_symlinks(tmp_path)
    destination = tmp_path / 'destination'
    if not dangling:
        destination.write_bytes(b'old')
    target = tmp_path / 'target'
    target.symlink_to(destination)

    with pytest.raises(FileExistsError):
        reflink_file(original, target)
    assert target.is_symlink()
    assert destination.read_bytes() == b'old' if not dangling else not destination.exists()


def test_reflink_file_race(original: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A file that another program creates after the check MUST be kept.'''
    monkeypatch.setattr(sys, 'platform', 'linux')
    monkeypatch.setattr(export_module, 'refuse_existing_path', lambda path: path.write_bytes(b'other'))
    monkeypatch.setattr(export_module, 'import_module', _with_modules(fcntl=SimpleNamespace()))

    with pytest.raises(FileExistsError):
        reflink_file(original, tmp_path / 'target')
    assert (tmp_path / 'target').read_bytes() == b'other'


def test_reflink_file_other_system(original: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Systems without support for reflinks MUST report this.'''
    monkeypatch.setattr(sys, 'platform', 'freebsd15')
    with pytest.raises(ReflinkUnsupported):
        reflink_file(original, tmp_path / 'target')
    assert not (tmp_path / 'target').exists()


def _with_modules(**modules: object) -> Callable[[str], object]:
    '''Return a replacement for import_module() that gives the stand-ins for some modules.'''
    real = export_module.import_module
    return lambda name: modules[name] if name in modules else real(name)


# The error codes of a reflink that fails, and whether they mean that it is not supported.
_REFLINK_CODES: Final = (
    (errno.EOPNOTSUPP, True), (errno.EXDEV, True), (errno.EINVAL, True), (errno.ENOTTY, True), (errno.ENOSPC, False), (errno.EIO, False),
)


def _check_reflink_error(source: Path, target: Path, code: int, unsupported: bool) -> None:
    '''Check that a reflink fails with the given code, and leaves no file.'''
    with pytest.raises(OSError) as error:
        reflink_file(source, target)
    assert (error.value.errno, error.value.filename, error.value.filename2) == (code, str(source), str(target))
    assert isinstance(error.value, ReflinkUnsupported) == unsupported
    assert not target.exists()


@pytest.mark.parametrize(('code', 'unsupported'), ((0, False), *_REFLINK_CODES))
def test_reflink_linux(code: int, unsupported: bool, original: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Linux MUST use the FICLONE operation of the new file.'''
    def ioctl(clone: int, operation: int, source: int) -> None:
        assert operation == 0x40049409
        os.write(clone, os.read(source, 1_000_000))
        if code:
            raise OSError(code, 'Failed')

    monkeypatch.setattr(sys, 'platform', 'linux')
    monkeypatch.setattr(export_module, 'import_module', _with_modules(fcntl=SimpleNamespace(FICLONE=0x40049409, ioctl=ioctl)))
    target = tmp_path / 'target'

    if code:
        _check_reflink_error(original, target, code, unsupported)
    else:
        reflink_file(original, target)
        assert target.read_bytes() == original.read_bytes()


@pytest.mark.parametrize(('code', 'unsupported'), ((0, False), *_REFLINK_CODES, (None, True)))
def test_reflink_darwin(
    code: int | None, unsupported: bool, original: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''macOS MUST use clonefile(), and the file MUST get the attributes of a new file instead of those of the source.

       `code` is None if the system does not have the function.'''
    import ctypes

    target = tmp_path / 'target'
    flags: list[tuple[Path, int]] = []

    def clonefile(source: bytes, clone: bytes, options: int) -> int:
        assert (source, clone, options) == (os.fsencode(original), os.fsencode(target), 0)
        assert not target.exists()
        if code:
            ctypes.set_errno(code)
            return -1
        target.write_bytes(original.read_bytes())
        os.utime(target, (1_000_000_000, 1_000_000_000))
        target.chmod(0o444)
        return 0

    library = SimpleNamespace() if code is None else SimpleNamespace(clonefile=clonefile)
    monkeypatch.setattr(sys, 'platform', 'darwin')
    monkeypatch.setattr(ctypes, 'CDLL', lambda name, *, use_errno: library if name is None and use_errno else None)
    monkeypatch.setattr(os, 'chflags', lambda path, value: flags.append((path, value)), raising=False)

    if code != 0:
        _check_reflink_error(original, target, errno.ENOSYS if code is None else code, unsupported)
        return

    reflink_file(original, target)
    assert target.read_bytes() == original.read_bytes()
    assert target.stat().st_mode == original.stat().st_mode
    assert target.stat().st_mtime > 1_000_000_000
    assert flags == [(target, 0)]


@pytest.mark.parametrize('kind', ('directory', 'missing'))
def test_reflink_darwin_not_a_file(kind: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''On macOS, a source that is not a file MUST be an error before anything is created, as clonefile() also copies directories.'''
    import ctypes

    source, directory = tmp_path / 'source', tmp_path / 'directory'
    directory.mkdir()
    if kind == 'directory':
        source.mkdir()

    library = SimpleNamespace(clonefile=lambda *args: pytest.fail('clonefile() was called'))
    monkeypatch.setattr(sys, 'platform', 'darwin')
    monkeypatch.setattr(ctypes, 'CDLL', lambda name, *, use_errno: library)
    before = directory.stat().st_mtime_ns
    wait_for_new_timestamp(directory)

    # Python reports opening a directory as PermissionError on Windows.
    with pytest.raises(FileNotFoundError if kind == 'missing' else (IsADirectoryError, PermissionError)):
        reflink_file(source, directory / 'target')

    assert list(directory.iterdir()) == []
    assert directory.stat().st_mtime_ns == before


class _FakeReFS:
    '''Stand-ins for the parts of Windows used by reflink_file(), where the handle of a file is its descriptor.

       `fail` is the code of the operation that fails with `error`, or 0 for
       setting the length of the file. `checksums` holds the types of
       checksums of the source and the new file.'''
    CLUSTER: Final = 4096

    def __init__(self: Self, *, flags: int = 0x08000000, fail: int | None = None, error: int = 0, checksums: tuple[int, int] = (0, 0)) -> None:
        self.flags, self.fail, self.error = flags, fail, error
        self.checksums = list(checksums)
        self.calls: list[tuple[int, ...]] = []

    def record(self: Self, *call: int) -> int:
        '''Record an operation, and return whether it works.'''
        self.calls.append(call)
        return int(call[0] != self.fail)

    def WinDLL(self: Self, name: str, use_last_error: bool) -> object:  # noqa: N802
        import ctypes

        assert (name, use_last_error) == ('kernel32', True)

        def volume_information(_handle: int, _name: None, _size: int, _serial: None, _length: None, flags: Any, _fs: None, _fs_size: int) -> int:
            flags._obj.value = self.flags
            return 1

        def set_information(handle: int, information_class: int, information: Any, size: int) -> int:
            assert (information_class, size) == (6, 8)
            os.truncate(handle, information._obj.value)
            return self.record(0, information._obj.value)

        def control(
            handle: int, code: int, data: Any, size: int, result: Any, result_size: int, returned: Any, overlapped: None,
        ) -> int:
            assert returned is not None and overlapped is None

            match code:
                case 0x9027C:
                    assert result_size == 16
                    result._obj.ChecksumAlgorithm = self.checksums[sum(call[0] == code for call in self.calls)]
                    result._obj.ClusterSizeInBytes = self.CLUSTER
                    return self.record(code)
                case 0x9C280:
                    assert size == 8
                    return self.record(code, data._obj.ChecksumAlgorithm)
                case 0x98344:
                    extents = data._obj
                    assert size == ctypes.sizeof(extents) and extents.SourceFileOffset == extents.TargetFileOffset
                    with open(handle, 'r+b', closefd=False) as clone, open(extents.FileHandle, 'rb', closefd=False) as source:
                        source.seek(extents.SourceFileOffset)
                        clone.seek(extents.TargetFileOffset)
                        clone.write(source.read(extents.ByteCount))
                    return self.record(code, extents.SourceFileOffset, extents.ByteCount)
                case _:
                    assert code == 0x900C4 and size == (0 if data is None else 1)
                    return self.record(code, 1 if data is None else data._obj.value)

        return SimpleNamespace(
            DeviceIoControl=_Function(control), GetVolumeInformationByHandleW=_Function(volume_information),
            SetFileInformationByHandle=_Function(set_information),
        )


class _Function:
    '''A function whose attributes can be set, as for those of ctypes.'''
    def __init__(self: Self, function: Callable[..., int]) -> None:
        self.__function = function

    def __call__(self: Self, *args: Any) -> int:
        return self.__function(*args)


@pytest.fixture
def fake_refs(monkeypatch: pytest.MonkeyPatch) -> Callable[..., _FakeReFS]:
    '''Make reflink_file() use _FakeReFS, as configured by the arguments of the returned function.'''
    import ctypes

    def install(**kwargs: Any) -> _FakeReFS:
        fake = _FakeReFS(**kwargs)
        msvcrt = SimpleNamespace(get_osfhandle=lambda fd: fd)
        if os.name == 'nt':
            # The source is still opened with the real function.
            msvcrt.open_osfhandle = getattr(export_module.import_module('msvcrt'), 'open_osfhandle')
        monkeypatch.setattr(export_module, 'import_module', _with_modules(msvcrt=msvcrt))
        monkeypatch.setattr(sys, 'platform', 'win32')
        monkeypatch.setattr(ctypes, 'WinDLL', fake.WinDLL, raising=False)
        monkeypatch.setattr(ctypes, 'get_last_error', lambda: fake.error, raising=False)
        monkeypatch.setattr(ctypes, 'FormatError', lambda code: f'error {code}', raising=False)
        return fake

    return install


@pytest.mark.parametrize(('size', 'pieces'), (
    (0, ()),
    (1, ((0, 4096),)),
    (4096, ((0, 4096),)),
    (8193, ((0, 8192), (8192, 4096))),
    (16384, ((0, 8192), (8192, 8192))),
))
def test_reflink_windows(
    size: int, pieces: tuple[tuple[int, int], ...], tmp_path: Path, fake_refs: Callable[..., _FakeReFS], monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''Windows MUST set the length of the new file first, while it is sparse, so that this takes up no space.

       It MUST then share whole clusters in pieces of a limited size.'''
    source, target = tmp_path / 'source', tmp_path / 'target'
    source.write_bytes(bytes(range(256)) * (size // 256) + bytes(size % 256))
    monkeypatch.setattr(export_module, '_REFLINK_PIECE', 8192)
    fake = fake_refs()
    reflink_file(source, target)

    assert fake.calls == [
        (0x900C4, 1), (0x9027C,), (0x9027C,), (0, size), *((0x98344, *piece) for piece in pieces), (0x900C4, 0),
    ]
    assert target.read_bytes() == source.read_bytes()


def test_reflink_windows_piece() -> None:
    '''The pieces MUST be smaller than 4 GiB, and MUST consist of whole clusters of any size.'''
    assert export_module._REFLINK_PIECE < 2 ** 32
    assert export_module._REFLINK_PIECE % (2 ** 21) == 0


def test_reflink_windows_attributes(
    original: Path, tmp_path: Path, fake_refs: Callable[..., _FakeReFS], monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''The new file MUST have checksums before it has any data, and MUST stay sparse, if this is the case for the source.'''
    fake = fake_refs(checksums=(2, 0))
    real = os.fstat

    def fstat(fd: int) -> object:
        status = real(fd)
        return SimpleNamespace(st_dev=status.st_dev, st_size=status.st_size, st_file_attributes=0x200)

    with monkeypatch.context() as context:
        context.setattr(export_module, 'os', _Delegate(os, fstat=fstat))
        reflink_file(original, tmp_path / 'target')

    assert fake.calls == [(0x900C4, 1), (0x9027C,), (0x9027C,), (0x9C280, 2), (0, 10_000), (0x98344, 0, 12_288)]
    assert (tmp_path / 'target').read_bytes() == original.read_bytes()


class _Delegate:
    '''Has the attributes of a module, except for those that are given.'''
    def __init__(self: Self, module: object, **attributes: object) -> None:
        self.__module = module
        self.__dict__.update(attributes)

    def __getattr__(self: Self, name: str) -> object:
        return getattr(self.__module, name)


@pytest.mark.parametrize('fail', (0, 0x900C4, 0x9027C, 0x98344))
@pytest.mark.parametrize(('error', 'unsupported'), ((1, True), (17, True), (50, True), (87, True), (347, True), (5, False), (112, False)))
def test_reflink_windows_errors(
    fail: int, error: int, unsupported: bool, original: Path, tmp_path: Path, fake_refs: Callable[..., _FakeReFS],
) -> None:
    '''Each operation that fails MUST be an error that says whether reflinks are supported, and MUST NOT leave a file.'''
    fake_refs(fail=fail, error=error)
    with pytest.raises(OSError) as raised:
        reflink_file(original, tmp_path / 'target')
    assert raised.value.strerror == f'error {error}'
    assert isinstance(raised.value, ReflinkUnsupported) == unsupported
    assert not (tmp_path / 'target').exists()


def test_reflink_windows_stays_sparse(
    original: Path, tmp_path: Path, fake_refs: Callable[..., _FakeReFS], monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''A finished reflink MUST be kept if it cannot be made an ordinary file again.'''
    fake = fake_refs(error=50)
    sparse = iter((None, 0x900C4))
    result = fake.record

    def record(*call: int) -> int:
        if call[0] == 0x900C4:
            fake.fail = next(sparse)
        return result(*call)

    monkeypatch.setattr(fake, 'record', record)
    reflink_file(original, tmp_path / 'target')
    assert fake.calls[-1] == (0x900C4, 0)
    assert (tmp_path / 'target').read_bytes() == original.read_bytes()


@pytest.mark.parametrize('same', (True, False))
def test_reflink_windows_volume(
    same: bool, tmp_path: Path, fake_refs: Callable[..., _FakeReFS], monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''An empty file MUST NOT seem to work on a volume without reflinks, or between two volumes.'''
    (tmp_path / 'empty').touch()
    fake = fake_refs(flags=0 if same else 0x08000000)
    real = os.fstat
    devices = iter((1, 1 if same else 2))

    with monkeypatch.context() as context:
        context.setattr(export_module, 'os', _Delegate(os, fstat=lambda fd: SimpleNamespace(st_dev=next(devices), st_size=real(fd).st_size)))
        with pytest.raises(ReflinkUnsupported):
            reflink_file(tmp_path / 'empty', tmp_path / 'target')

    assert fake.calls == []
    assert not (tmp_path / 'target').exists()


def test_path_fingerprint_directory_contents(tmp_path: Path) -> None:
    '''The fingerprint of a directory MUST change when files are added to or removed from it.'''
    directory = tmp_path / 'directory'
    directory.mkdir()
    first = export_module.path_fingerprint(directory)
    wait_for_new_timestamp(directory)
    (directory / 'file').touch()
    second = export_module.path_fingerprint(directory)
    wait_for_new_timestamp(directory)
    (directory / 'file').unlink()
    assert len({first, second, export_module.path_fingerprint(directory)}) == 3


class _FakeHandles:
    '''Stand-ins for the parts of _winapi and msvcrt used to read the status of a directory from a handle.'''
    def __init__(self: Self, path: Path, error: OSError | None = None, wrap_error: OSError | None = None) -> None:
        self.path, self.error, self.wrap_error = path, error, wrap_error
        self.opened: list[tuple[object, ...]] = []
        self.closed: list[int] = []
        self.fds: list[int] = []

    def CreateFile(self: Self, *args: object) -> int:  # noqa: N802
        if self.error is not None:
            raise self.error
        self.opened.append(args)
        return 7

    def CloseHandle(self: Self, handle: int) -> None:  # noqa: N802
        self.closed.append(handle)

    def open_osfhandle(self: Self, handle: int, flags: int) -> int:
        assert (handle, flags) == (7, os.O_RDONLY)
        if self.wrap_error is not None:
            raise self.wrap_error
        # Windows cannot open directories with os.open(), so a file stands in for the directory's handle.
        self.fds.append(os.open(self.path / 'status', os.O_RDONLY))
        return self.fds[-1]


@pytest.mark.parametrize(('error', 'wrap_error'), ((None, None), (PermissionError('denied'), None), (None, OSError('bad'))))
def test_path_fingerprint_windows_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: OSError | None, wrap_error: OSError | None,
) -> None:
    '''On Windows, the fingerprint of a directory MUST come from a handle to it, falling back to its listed status if it
       cannot be opened, and the handle MUST be closed.'''
    (tmp_path / 'status').write_bytes(b'data')
    fake = _FakeHandles(tmp_path, error, wrap_error)
    original = export_module.import_module
    monkeypatch.setattr(export_module, 'import_module', lambda name: fake if name in ('_winapi', 'msvcrt') else original(name))
    monkeypatch.setattr(export_module, '_windows_directory', lambda st: True)
    # The handle's status is that of the stand-in file, so it can be told apart from the directory's listed status.
    st = os.stat(tmp_path / 'status' if error is None and wrap_error is None else tmp_path)
    assert export_module.path_fingerprint(tmp_path) == (tmp_path, st.st_dev, st.st_ino, st.st_mode, st.st_size, st.st_mtime_ns)

    if error is None:
        assert fake.opened == [(str(tmp_path), 0x80, 0x7, 0, 3, 0x02000000, 0)]
    assert fake.closed == ([7] if wrap_error is not None else [])
    for fd in fake.fds:
        with pytest.raises(OSError):
            os.fstat(fd)


@pytest.mark.parametrize(('name', 'directory', 'expected'), (('nt', True, True), ('nt', False, False), ('posix', True, False)))
def test_windows_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, directory: bool, expected: bool) -> None:
    '''Directories MUST only be stated through a handle on Windows.'''
    path = tmp_path / 'entry'
    path.mkdir() if directory else path.touch()
    st = os.stat(path)
    monkeypatch.setattr(export_module.os, 'name', name)
    try:
        result = export_module._windows_directory(st)
    finally:
        monkeypatch.undo()
    assert result is expected


def test_open_shared_closes_windows_handle_if_descriptor_creation_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_windows: Callable[..., _FakeWindows],
) -> None:
    fake = fake_windows()
    module_import = export_module.import_module
    path = tmp_path / 'game.bin'

    def fail(handle: int, flags: int) -> int:
        assert handle == 7
        assert flags == os.O_RDONLY | getattr(os, 'O_BINARY', 0)
        raise OSError('could not allocate a file descriptor')

    monkeypatch.setattr(export_module, 'os', SimpleNamespace(
        name='nt', path=os.path, fspath=os.fspath, O_RDONLY=os.O_RDONLY, O_BINARY=getattr(os, 'O_BINARY', 0),
    ))
    monkeypatch.setattr(
        export_module, 'import_module',
        lambda name: SimpleNamespace(open_osfhandle=fail) if name == 'msvcrt' else module_import(name),
    )
    with pytest.raises(OSError, match='could not allocate a file descriptor'):
        export_module.open_shared(path)
    assert fake.opened == [(str(path), 0x80000000, 0x7, 0, 3, 0x80, 0)]
    assert fake.closed == [7]


def _break_reads(file: BufferedReader) -> None:
    '''Make the system report an error for each read of an open file, by replacing it with one that is only open for writing.'''
    with open(os.devnull, 'wb') as output:
        os.dup2(output.fileno(), file.fileno())


@pytest.mark.parametrize('size', (-1, 1, 0x10_0000))
def test_track_read_errors_reading(size: int, tmp_path: Path) -> None:
    '''Errors when reading a file opened with open_shared() MUST be noted, even when it was opened before.'''
    path = tmp_path / 'file'
    path.write_bytes(b'data')
    with track_read_errors() as errors, open_shared(path) as file:
        assert file.read(size) == b'data'[:size if size > 0 else None]
    assert not errors.found

    with open_shared(path) as file:
        _break_reads(file)
        # Without a block, errors are only raised.
        with pytest.raises(OSError):
            file.read(size)
        with track_read_errors() as errors:
            with pytest.raises(OSError):
                file.read(size)
            assert errors.found


def test_track_read_errors_unbuffered(tmp_path: Path) -> None:
    '''Errors MUST be noted for each method of the unbuffered file.'''
    path = tmp_path / 'file'
    path.write_bytes(b'data')
    with open_shared(path) as file:
        _break_reads(file)
        raw = cast('Any', file.raw)
        for read in (lambda: raw.read(1), raw.readall, lambda: raw.readinto(bytearray(1))):
            with track_read_errors() as errors, pytest.raises(OSError):
                read()
            assert errors.found


def test_track_read_errors_opening(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Errors when opening a file MUST be noted, except for missing files and directories.'''
    (tmp_path / 'file').write_bytes(b'')
    with track_read_errors() as errors:
        for name in ('missing', 'file/below', ''):
            with pytest.raises(OSError):
                open_shared(tmp_path / name)
    assert not errors.found

    def fail(*args: object, **kwargs: object) -> None:
        raise PermissionError(errno.EACCES, 'denied')

    monkeypatch.setattr(export_module, '_SharedFile', fail)
    with track_read_errors() as errors, pytest.raises(PermissionError):
        export_module._open_noting(tmp_path / 'file')
    assert errors.found
    with track_read_errors() as errors, pytest.raises(PermissionError):
        export_module._open_noting(tmp_path)
    assert not errors.found


def test_open_shared_closes_file_on_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The unbuffered file MUST be closed when no buffer can be created for it.'''
    opened: list[Any] = []

    def fail(file: Any, _size: int) -> None:
        opened.append(file)
        raise MemoryError

    monkeypatch.setattr(export_module.io, 'BufferedReader', fail)
    path = tmp_path / 'file'
    path.write_bytes(b'')
    with pytest.raises(MemoryError):
        export_module._open_noting(path)
    assert opened[0].closed


def test_track_read_errors_nested() -> None:
    '''An error in an inner block MUST be noted for enclosing blocks, but not for blocks beside it.'''
    with track_read_errors() as outer:
        with track_read_errors() as first:
            pass
        with pytest.raises(OSError), track_read_errors() as second, note_read_errors():
            raise OSError(errno.EIO, 'failed')
        with track_read_errors() as third:
            pass
    assert (outer.found, first.found, second.found, third.found) == (True, False, True, False)


@pytest.mark.parametrize('error, found', (
    (OSError(errno.EIO, 'failed'), True),
    (OSError(errno.ENOENT, 'missing'), False),
    (OSError('damaged data'), False),
    (ValueError('invalid'), False),
))
def test_note_read_errors(error: Exception, found: bool) -> None:
    '''note_read_errors() MUST only note errors from the system for files that exist, also when they caused another error.'''
    with track_read_errors() as errors, pytest.raises(type(error)), note_read_errors():
        raise error
    assert errors.found is found

    with track_read_errors() as errors, pytest.raises(RuntimeError), note_read_errors():
        raise RuntimeError('wrapped') from error
    assert errors.found is found

    # Without a block, errors are only raised.
    with pytest.raises(type(error)), note_read_errors():
        raise error


def test_warn_with_cause_location() -> None:
    '''Warnings MUST refer to external code, even if it calls frit.core through the standard library, and keep their cause.'''
    cause = ValueError('original')

    def getitem(self: object, key: str) -> str:
        warn_with_cause('broken', PluginWarning, cause)
        return key

    # The method of the mapping is made to look like code of frit.core.
    getitem.__code__ = getitem.__code__.replace(co_filename=f'{CORE_PREFIX}example.py')
    example = type('_Example', (Mapping,), {'__getitem__': getitem, '__iter__': lambda _: iter(('key',)), '__len__': lambda _: 1})()

    with pytest.warns(PluginWarning, match='broken') as caught:
        assert list(example.items()) == [('key', 'key')]

    assert caught[0].filename == __file__
    assert isinstance(caught[0].message, PluginWarning)
    assert caught[0].message.__cause__ is cause


@pytest.mark.parametrize('length', (0, 1, 2 ** 30 - 1, 2 ** 30, 2 ** 30 + 1, 2 ** 31 - 1, 2 ** 31, 2 ** 31 + 1))
def test_combine_crc32(length: int, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The CRC32 of combined data MUST be right for any length, with only lengths that zlib accepts on every platform.'''
    lengths = []

    def combine(first: int, second: int, length: int) -> int:
        lengths.append(length)
        return crc32_combine(first, second, length)

    monkeypatch.setattr(export_module, 'crc32_combine', combine)
    block = bytes(range(256)) * 65536
    second, expected = 0, crc32(b'first')
    for size in (len(block),) * (length // len(block)) + (length % len(block),):
        second, expected = crc32(block[:size], second), crc32(block[:size], expected)
    assert combine_crc32(crc32(b'first'), second, length) == expected
    assert max(lengths) < 2 ** 31


def test_combine_crc32_of_negative_length() -> None:
    '''A negative length MUST be rejected.'''
    with pytest.raises(ValueError, match='must not be negative'):
        combine_crc32(0, 0, -1)
