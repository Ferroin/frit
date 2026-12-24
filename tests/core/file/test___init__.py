# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.file.'''

from typing import TYPE_CHECKING, Final, cast
lazy import errno
lazy import gc
lazy import gzip
lazy import os

lazy from concurrent.futures import ThreadPoolExecutor
lazy from contextlib import suppress
lazy from io import BytesIO
lazy from threading import Event, Thread

import pytest

from frit.core.file.patch.bps import BPSPatch
from frit.core.file.patch.ips import IPSPatch
from frit.core.file.patch.ups import UPSPatch
lazy import frit.core.file as export_module

lazy from frit.core.file import FileObjectInfo, FileSource, SharedFileView, SourcedFile, file_source, hold_open_files, open_file
lazy from frit.core.file.patch import load_patch
lazy from frit.core.types.exceptions import SoftPatchFailed
lazy from frit.core.types.format import FormatMatch
lazy from frit.core.util import note_read_errors, replace_file

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Any, Literal, Self

    from frit.core.file.node import FileBase, Node
    from frit.core.file.patch import Patch
    from frit.core.file.patch.base import CreatablePatch
    from frit.core.file.tempfile import SpooledCompressedTempFile
    from frit.core.types.file import ROBinaryFile


def test_declared_exports() -> None:
    '''Every declared public export MUST be available at runtime.'''
    for name in export_module.__all__:
        assert hasattr(export_module, name), name


def test_file_lock_exception(tmp_path: Path) -> None:
    '''Exceptions MUST release file keys so retrying can succeed.'''
    key = _cache_key(tmp_path)
    with pytest.raises(ValueError):
        with export_module.__of_lock(key):
            raise ValueError('failure')
    with export_module.__of_lock(key):
        pass


def test_file_lock_contention(tmp_path: Path) -> None:
    '''A waiting file opener MUST be released after an exception.'''
    key = _cache_key(tmp_path)
    waiting = Event()

    def acquire() -> None:
        waiting.set()
        with export_module.__of_lock(key):
            pass

    with ThreadPoolExecutor(max_workers=1) as pool:
        with pytest.raises(ValueError):
            with export_module.__of_lock(key):
                future = pool.submit(acquire)
                assert waiting.wait(5)
                assert not future.done()
                with export_module.__of_lock(_cache_key(tmp_path / 'other')):
                    pass
                raise ValueError('failure')
        future.result(timeout=5)


@pytest.mark.parametrize('as_string', (False, True))
@pytest.mark.parametrize('patch_type, suffix', (
    (IPSPatch, '.ips'),
    (UPSPatch, '.ups'),
    (BPSPatch, '.bps'),
))
def test_open_file_patch_path(patch_type: type[CreatablePatch], suffix: str, as_string: bool, tmp_path: Path) -> None:
    '''Patch paths MUST be detected and applied regardless of format matcher order.'''
    source = bytes(range(16))
    target = bytes(reversed(source))
    rom = tmp_path / 'game.bin'
    rom.write_bytes(source)
    patch = tmp_path / f'game{suffix}'
    patch.write_bytes(patch_type.generate(BytesIO(source), BytesIO(target)))
    info = export_module.open_file(rom, patches=(str(patch) if as_string else patch,))
    assert info.file.read() == target
    assert len(info.patches) == 1
    assert isinstance(info.patches[0], patch_type)


DATA: Final = bytes(range(64))


@pytest.fixture
def data_file(tmp_path: Path) -> Path:
    '''A file with distinct byte values at each offset, absent from the open_file() cache.'''
    path = tmp_path / 'data.bin'
    path.write_bytes(DATA)
    return path


def _cache_key(path: Path) -> export_module._OpenFileKey:
    from frit.core.file.expansion import get_max_expanded_size
    from frit.core.file.patch import DEFAULT_LIMITS

    return (path, (), False, frozenset(), frozenset(), DEFAULT_LIMITS, get_max_expanded_size())


def cached_state(path: Path) -> export_module._OpenFileState:
    '''Return the cached shared state for a plain open_file() of path.'''
    return export_module._OPEN_FILE_CACHE[_cache_key(path)].state


def test_open_file_independent(data_file: Path) -> None:
    '''Each open_file() result MUST have its own file objects, positions, and closed state.'''
    first = open_file(data_file)
    second = open_file(data_file)
    assert first is not second
    assert first.file is not second.file
    assert isinstance(first.file, SharedFileView)
    first.file.seek(10)
    assert second.file.read(4) == DATA[:4]
    assert first.file.read(2) == DATA[10:12]
    assert first.unpatched_file.read(1) == DATA[:1]

    with first:
        pass

    assert first.closed
    assert first.unpatched_file.closed

    with pytest.raises(ValueError):
        first.file.read()

    assert not second.closed
    assert second.file.read(1) == DATA[4:5]
    assert open_file(data_file).file.read() == DATA


def test_patch_close_independent(tmp_path: Path) -> None:
    '''Closing a patch loaded from an open_file() result MUST NOT affect other results.'''
    path = tmp_path / 'test.ips'
    path.write_bytes(b'PATCH' + bytes((0, 0, 0, 0, 1)) + b'X' + b'EOF')
    other = open_file(path)
    load_patch(open_file(path), IPSPatch).close()
    assert other.file.read() == path.read_bytes()


def test_patch_file_released(tmp_path: Path) -> None:
    '''Loading a patch for open_file() MUST NOT keep a view of the patch file open.'''
    source, target = bytes(range(16)), bytes(reversed(range(16)))
    rom = tmp_path / 'game.bin'
    rom.write_bytes(source)
    patch = tmp_path / 'game.bps'
    patch.write_bytes(BPSPatch.generate(BytesIO(source), BytesIO(target)))
    info = open_file(rom, patches=(patch,))
    state = cached_state(patch)
    del export_module._OPEN_FILE_CACHE[_cache_key(patch)]
    assert state.closed
    assert info.file.read() == target


def test_view_seek(data_file: Path) -> None:
    '''Views MUST implement standard seek semantics against the stream size.'''
    view = open_file(data_file).file
    assert str(view.name) == str(data_file)
    assert view.seek(8) == 8
    assert view.seek(4, os.SEEK_CUR) == 12
    assert view.tell() == 12
    assert view.seek(-4, os.SEEK_END) == 60
    assert view.read() == DATA[60:]
    assert view.seek(100) == 100
    assert view.read(4) == b''
    assert view.tell() == 100

    with pytest.raises(ValueError):
        view.seek(-1)

    with pytest.raises(ValueError):
        view.seek(0, 3)

    view.close()

    for operation in (view.tell, view.read, lambda: view.seek(0)):
        with pytest.raises(ValueError):
            operation()


def test_evicted_view_usable(data_file: Path) -> None:
    '''An open result MUST remain readable after its cache entry is evicted.'''
    info = open_file(data_file)
    state = cached_state(data_file)

    for idx in range(export_module._OPEN_FILE_CACHE.maxsize):
        other = data_file.with_name(f'other{idx}.bin')
        other.write_bytes(b'x')
        open_file(other).close()

    assert _cache_key(data_file) not in export_module._OPEN_FILE_CACHE
    assert not state.closed
    assert info.file.read() == DATA
    info.close()
    assert state.closed


def test_deleted_views_close_streams(data_file: Path) -> None:
    '''Deleting every result of an evicted entry MUST close its streams without waiting for garbage collection.'''
    info = open_file(data_file)
    state = cached_state(data_file)
    stream = state.unpatched_file
    del export_module._OPEN_FILE_CACHE[_cache_key(data_file)]
    enabled = gc.isenabled()
    gc.disable()

    try:
        assert not stream.closed
        del info
        assert stream.closed
    finally:
        if enabled:
            gc.enable()


def test_closed_views_close_streams(data_file: Path) -> None:
    '''Closing the last view of an evicted entry MUST close its streams even while the view still exists.'''
    first = open_file(data_file)
    second = open_file(data_file)
    state = cached_state(data_file)
    del export_module._OPEN_FILE_CACHE[_cache_key(data_file)]
    first.close()
    first.close()
    first.file.close()
    assert not state.closed
    assert second.file.read(2) == DATA[:2]
    second.close()
    assert state.unpatched_file.closed
    assert second.file.closed


def test_cached_streams_reused(data_file: Path) -> None:
    '''Closing every view of a cached entry MUST keep its streams open for reuse.'''
    open_file(data_file).close()
    state = cached_state(data_file)
    assert not state.closed

    with open_file(data_file) as info:
        assert cached_state(data_file) is state
        assert info.file.read(3) == DATA[:3]


def test_closed_cache_entry_replaced(data_file: Path) -> None:
    '''A cache entry whose streams were closed externally MUST be replaced.'''
    open_file(data_file).close()
    state = cached_state(data_file)
    state.file.close()
    info = open_file(data_file)
    assert cached_state(data_file) is not state
    assert info.file.read() == DATA


def test_changed_file_reopened(data_file: Path) -> None:
    '''Cached data MUST NOT be reused once the file has changed on disk, while open views keep the old data.'''
    old = open_file(data_file)
    state = cached_state(data_file)
    replacement = data_file.with_name('replacement.bin')
    replacement.write_bytes(b'new data')
    replace_file(replacement, data_file)

    with open_file(data_file) as info:
        assert info.file.read() == b'new data'
        assert cached_state(data_file) is not state

    assert old.file.read() == DATA
    old.close()
    assert state.closed


def test_change_check_interval(data_file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Cached data MUST be checked for changes at most once per interval, and MUST be checked again once it passes.'''
    from frit.core import util as util_module

    now = 1_000_000_000
    checks = 0
    unchanged = util_module.path_dependencies_unchanged

    def count(dependencies: Any) -> bool:
        nonlocal checks
        checks += 1
        return unchanged(dependencies)

    export_module.set_change_check_interval(0.01)
    monkeypatch.setattr(export_module.time, 'monotonic_ns', lambda: now)
    monkeypatch.setattr(export_module, 'path_dependencies_unchanged', count)
    open_file(data_file).close()
    state = cached_state(data_file)
    replacement = data_file.with_name('replacement.bin')
    replacement.write_bytes(b'new data')
    replace_file(replacement, data_file)
    now += 9_999_999

    with open_file(data_file) as info:
        assert info.file.read() == DATA
        assert cached_state(data_file) is state

    assert checks == 0
    now += 1

    with open_file(data_file) as info:
        assert info.file.read() == b'new data'

    assert checks == 1
    state = cached_state(data_file)
    now += 10_000_000

    with open_file(data_file) as info:
        assert cached_state(data_file) is state

    assert checks == 2
    now += 9_999_999
    open_file(data_file).close()
    assert checks == 2


def test_change_check_interval_setting() -> None:
    '''The change check interval MUST round-trip through its setter and MUST reject negative values.'''
    export_module.set_change_check_interval(export_module.DEFAULT_CHANGE_CHECK_INTERVAL)
    assert export_module.get_change_check_interval() == 0.01
    export_module.set_change_check_interval(0)
    assert export_module.get_change_check_interval() == 0

    with pytest.raises(ValueError):
        export_module.set_change_check_interval(-0.001)

    assert export_module.get_change_check_interval() == 0


def test_new_softpatch_reapplied(data_file: Path) -> None:
    '''Cached autopatched data MUST NOT be reused once a softpatch file is created next to the file.'''
    with open_file(data_file, autopatch=True) as info:
        assert info.file.read() == DATA
        assert info.patches == ()

    # An IPS patch replacing the first byte with 0xAA.
    data_file.with_suffix('.ips').write_bytes(b'PATCH\x00\x00\x00\x00\x01\xaaEOF')

    with open_file(data_file, autopatch=True) as info:
        assert info.file.read(2) == b'\xaa' + DATA[1:2]
        assert len(info.patches) == 1


def test_reuse_records_dependencies(data_file: Path) -> None:
    '''Reusing cached data MUST record the paths it depends on for an enclosing track_path_dependencies() block.'''
    from frit.core.util import path_fingerprint, track_path_dependencies

    open_file(data_file).close()

    with track_path_dependencies() as dependencies, open_file(data_file):
        pass

    assert (data_file, path_fingerprint(data_file)) in dependencies


def test_concurrent_views(data_file: Path) -> None:
    '''Concurrent reads through different views of one stream MUST each return the bytes at their own position.'''
    def worker(offset: int) -> bool:
        view = open_file(data_file).file

        for _ in range(200):
            view.seek(offset)

            if view.read(4) != DATA[offset:offset + 4]:
                return False

        return True

    with ThreadPoolExecutor(max_workers=8) as executor:
        assert all(executor.map(worker, range(0, 64, 4)))


class _Closable:
    '''Minimal stream or patch stand-in that records close() calls and can fail them.'''
    __slots__ = ('calls', 'closed', 'fail')

    def __init__(self: Self, *, closed: bool = False, fail: bool = False) -> None:
        self.calls = 0
        self.closed = closed
        self.fail = fail

    def close(self: Self) -> None:
        self.calls += 1

        if self.fail:
            raise OSError('simulated close failure')

        self.closed = True


def test_close_streams_errors() -> None:
    '''Closing shared streams MUST skip closed objects and close everything else despite OSError.'''
    closed_patch, failing_patch = _Closable(closed=True), _Closable(fail=True)
    failing_file, unpatched = _Closable(fail=True), _Closable()
    export_module._close_streams(
        cast('ROBinaryFile', failing_file),
        cast('ROBinaryFile', unpatched),
        cast('tuple[Patch, ...]', (closed_patch, failing_patch)),
    )
    assert (closed_patch.calls, failing_patch.calls, failing_file.calls, unpatched.calls) == (0, 1, 1, 1)
    assert unpatched.closed


def test_open_file_reentrant(data_file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A nested open_file() of the same key from within open_file() MUST NOT deadlock.'''
    real_get_node = export_module.get_node
    entered = Event()
    nested: list[FileObjectInfo] = []

    def get_node(path: Path, skip_container_formats: frozenset[str] = frozenset()) -> Node:
        if not entered.is_set():
            entered.set()
            nested.append(open_file(path))

        return real_get_node(path, skip_container_formats=skip_container_formats)

    monkeypatch.setattr(export_module, 'get_node', get_node)
    result: list[FileObjectInfo] = []
    thread = Thread(target=lambda: result.append(open_file(data_file)), daemon=True)
    thread.start()
    thread.join(5)
    assert not thread.is_alive()
    assert len(nested) == 1
    assert result[0].file.read() == DATA
    assert nested[0].file.read() == DATA


@pytest.mark.parametrize('kind', ('unknown', 'multiple', 'invalid'))
def test_soft_patch_failure_messages(kind: str, data_file: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Softpatch failures MUST name the offending patch.'''
    patch = tmp_path / 'unknown.dat'
    patch.write_bytes(b'not a patch')
    spec: object = patch
    match kind:
        case 'unknown':
            message = f'Could not determine format of {patch} patch file'
        case 'multiple':
            registry = export_module.patch.REGISTRY
            original = type(registry).detect_format
            both = [(IPSPatch, FormatMatch.FULL_MATCH), (UPSPatch, FormatMatch.FULL_MATCH)]
            monkeypatch.setattr(
                type(registry), 'detect_format', lambda self, file, **kwargs: both if self is registry else original(self, file, **kwargs),
            )
            message = f'Multiple patch formats match {patch}'
        case _:
            spec = 42
            message = 'Invalid patch specification: 42'

    with pytest.raises(SoftPatchFailed) as error:
        open_file(data_file, patches=cast('tuple[Path]', (spec,)))

    assert str(error.value) == message


def test_soft_patch_skip_formats(data_file: Path, tmp_path: Path) -> None:
    '''Patch files given by path MUST NOT be detected as an excluded patch format.'''
    patch = tmp_path / 'fix.ips'
    patch.write_bytes(IPSPatch.generate(BytesIO(DATA), BytesIO(DATA[::-1])))
    assert open_file(data_file, patches=(patch,)).file.read() == DATA[::-1]

    with pytest.raises(SoftPatchFailed) as error:
        open_file(data_file, patches=(patch,), skip_patch_formats=('ips',))

    assert str(error.value) == f'Could not determine format of {patch} patch file'


def test_entry_evicted_after_lookup(data_file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''An entry evicted by another thread after it was looked up MUST be replaced rather than fail.'''
    open_file(data_file).close()
    state = cached_state(data_file)
    original = export_module._new_info
    evicted = False

    def evict_then_create(*args: Any) -> FileObjectInfo:
        nonlocal evicted

        if not evicted:
            # Simulate another thread evicting the entry, which closes its unused streams.
            evicted = True
            del export_module._OPEN_FILE_CACHE[_cache_key(data_file)]

        return original(*args)

    monkeypatch.setattr(export_module, '_new_info', evict_then_create)

    with open_file(data_file) as info:
        assert evicted
        assert state.closed
        assert cached_state(data_file) is not state
        assert info.file.read() == DATA


def test_file_source(tmp_path: Path) -> None:
    '''Views from open_file() MUST identify their path, on-disk state, patches, and autopatching, and other objects MUST have no source.'''
    path = tmp_path / 'source.bin'
    path.write_bytes(b'abcd')
    patch = tmp_path / 'change.ips'
    patch.write_bytes(IPSPatch.generate(BytesIO(b'abcd'), BytesIO(b'abce')))

    with open_file(path) as plain, open_file(path, patches=(patch,)) as patched:
        plain_source = file_source(plain.file)
        assert plain_source is not None
        assert plain_source[0] == path
        assert plain_source[2:] == ((), False, frozenset(), frozenset())
        assert file_source(patched.file) == (path, plain_source[1], (patch,), False, frozenset(), frozenset())
        assert file_source(patched.unpatched_file) == plain_source
        assert cast(SharedFileView, patched.file).source == file_source(patched.file)

    assert file_source(BytesIO(b'abcd')) is None


def test_file_source_tracks_disk_state(tmp_path: Path) -> None:
    '''Rewriting a file MUST change the source of views opened afterwards.'''
    path = tmp_path / 'source.bin'
    path.write_bytes(b'abcd')

    with open_file(path) as before:
        first = file_source(before.file)

    path.write_bytes(b'abcdef')
    os.utime(path, ns=(0, 0))
    export_module._OPEN_FILE_CACHE.clear()

    with open_file(path) as after:
        assert file_source(after.file) != first


def test_sourced_file_wrapper(tmp_path: Path) -> None:
    '''Wrappers implementing SourcedFile MUST report the source they declare.'''
    path = tmp_path / 'source.bin'
    path.write_bytes(b'abcd')

    with open_file(path) as info:
        source = file_source(info.file)

        class Wrapper:
            __slots__ = ()

            @property
            def data_source(self: Wrapper) -> FileSource | None:
                return source

        assert isinstance(Wrapper(), SourcedFile)
        assert file_source(Wrapper()) == source


def test_open_file_skip_container_formats(tmp_path: Path) -> None:
    '''Excluded container formats MUST NOT be decompressed, including for patch files, and MUST be part of the source.'''
    path = tmp_path / 'game.bin.gz'
    compressed = gzip.compress(DATA)
    path.write_bytes(compressed)

    assert open_file(path).file.read() == DATA

    with open_file(path, skip_container_formats=('gzip',)) as info:
        assert info.file.read() == compressed
        source = file_source(info.file)
        assert source is not None
        assert source[0] == path
        assert source[2:] == ((), False, frozenset(), frozenset({'gzip'}))
        assert info.node.skip_container_formats == frozenset({'gzip'})

    patch = tmp_path / 'game.ips.gz'
    patch.write_bytes(gzip.compress(b'PATCH\x00\x00\x00\x00\x01XEOF'))
    plain = tmp_path / 'game.bin'
    plain.write_bytes(DATA)

    assert open_file(plain, patches=(patch,)).file.read(2) == b'X' + DATA[1:2]

    with pytest.raises(SoftPatchFailed):
        open_file(plain, patches=(patch,), skip_container_formats=('gzip',))


def test_open_file_patch_limits(tmp_path: Path) -> None:
    '''open_file() MUST enforce `patch_limits` for both explicit patches and autopatches.'''
    from frit.core.file.patch import InvalidPatch, PatchLimits

    rom = tmp_path / 'game.bin'
    rom.write_bytes(DATA)
    patch = tmp_path / 'game.ips'
    patch.write_bytes(b'PATCH\x00\x00\x00\x00\x01XEOF')

    tight = PatchLimits(max_patch_size=1)

    with pytest.raises(InvalidPatch, match='exceeds configured resource budget'):
        open_file(rom, patches=(patch,), patch_limits=tight)

    with open_file(rom, autopatch=True, patch_limits=tight) as info:
        assert info.patches == ()
        assert info.file.read(1) == DATA[:1]


def test_open_file_caller_patch_not_closed_on_eviction_and_concurrent_apply(tmp_path: Path) -> None:
    '''Caller-supplied Patch objects MUST NOT be closed on cache eviction and MUST support concurrent apply() and with_source().'''
    from io import BytesIO
    from threading import Barrier, Thread

    from frit.core.file import _OPEN_FILE_CACHE
    from frit.core.file.patch.vcdiff import VCDIFFPatch
    from frit.core.file.tempfile import SpooledCompressedTempFile

    source_data = b'A' * 8192 + b'B' * 8192
    target_data = b'A' * 8192 + b'C' * 8192
    patch_path = tmp_path / 'change.xdelta'
    patch_path.write_bytes(VCDIFFPatch.generate(BytesIO(source_data), BytesIO(target_data)))

    rom_a = tmp_path / 'a.bin'
    rom_b = tmp_path / 'b.bin'
    rom_a.write_bytes(source_data)
    rom_b.write_bytes(source_data)

    shared_patch = VCDIFFPatch(patch_path)
    try:
        with open_file(rom_a, patches=(shared_patch,)) as info:
            assert info.file.read() == target_data

        _OPEN_FILE_CACHE.clear()
        assert not shared_patch.closed

        barrier = Barrier(4)
        errors: list[BaseException] = []

        def worker(rom_path: Path, copy_source: bool) -> None:
            barrier.wait()
            try:
                for _ in range(15):
                    if copy_source:
                        with shared_patch.with_source(BytesIO(source_data)) as bound:
                            assert bound.read() == target_data
                    else:
                        with SpooledCompressedTempFile() as out_buf:
                            shared_patch.apply(BytesIO(source_data), out_buf)
                            out_buf.seek(0)
                            assert out_buf.read() == target_data
                        with open_file(rom_path, patches=(shared_patch,)) as foi:
                            assert foi.file.read() == target_data
            except BaseException as exc:
                errors.append(exc)

        threads = [
            Thread(target=worker, args=(rom_a, False)),
            Thread(target=worker, args=(rom_b, False)),
            Thread(target=worker, args=(rom_a, True)),
            Thread(target=worker, args=(rom_b, True)),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        assert errors == []
        assert not shared_patch.closed
    finally:
        shared_patch.close()
        assert shared_patch.closed


@pytest.fixture
def opened_streams(data_file: Path, monkeypatch: pytest.MonkeyPatch) -> list[ROBinaryFile]:
    '''Record the streams open_file() opens for `data_file` and the temporary files it creates.

       Patch files given by path are opened through open_file() itself, and stay open in its cache, so their streams
       are not recorded.'''
    import frit.core.file.patch.base as patch_base

    streams: list[ROBinaryFile] = []
    node_type = cast('type[FileBase]', type(export_module.get_node(data_file)))
    original_open = node_type.open
    original_temp = export_module.tempfile.SpooledCompressedTempFile
    # Patches import SpooledCompressedTempFile lazily, so it is resolved here, before it is replaced below. Otherwise,
    # if no patch had been created yet, they would bind the replacement for good, and record their own storage here
    # and in every later use of this fixture.
    assert patch_base.SpooledCompressedTempFile is original_temp

    def node_open(self: FileBase, mode: Literal['r']) -> ROBinaryFile:
        stream = original_open(self, mode)

        if self.path == data_file:
            streams.append(stream)

        return stream

    def temp(*args: Any, **kwargs: Any) -> SpooledCompressedTempFile:
        stream = original_temp(*args, **kwargs)
        streams.append(stream)
        return stream

    monkeypatch.setattr(node_type, 'open', node_open)
    monkeypatch.setattr(export_module.tempfile, 'SpooledCompressedTempFile', temp)
    return streams


def test_soft_patch_failure_closes_streams(data_file: Path, opened_streams: list[ROBinaryFile], tmp_path: Path) -> None:
    '''A softpatch failure MUST close the file, the intermediate results, and the patches loaded by open_file().'''
    fix = tmp_path / 'fix.ips'
    fix.write_bytes(IPSPatch.generate(BytesIO(DATA), BytesIO(DATA[::-1])))
    unknown = tmp_path / 'unknown.dat'
    unknown.write_bytes(b'not a patch')
    loaded: list[Patch] = []
    original = export_module.patch.load_patch

    def load_patch(*args: Any, **kwargs: Any) -> Patch:
        loaded.append(original(*args, **kwargs))
        return loaded[-1]

    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setattr(export_module.patch, 'load_patch', load_patch)

        with pytest.raises(SoftPatchFailed):
            open_file(data_file, patches=(fix, unknown))

    # The file itself, the result of the first patch, and any storage of the loaded patch.
    assert len(opened_streams) >= 2
    assert all(stream.closed for stream in opened_streams)
    assert len(loaded) == 1
    assert loaded[0].closed


def test_soft_patch_apply_failure_closes_streams(data_file: Path, opened_streams: list[ROBinaryFile], tmp_path: Path) -> None:
    '''A failure while applying a patch MUST close the file and the new result, and leave patches given as objects open.'''
    fix = tmp_path / 'fix.ips'
    fix.write_bytes(IPSPatch.generate(BytesIO(DATA), BytesIO(DATA[::-1])))
    given = load_patch(fix, IPSPatch)

    def apply(*args: object) -> None:
        raise KeyboardInterrupt

    try:
        with pytest.MonkeyPatch.context() as monkeypatch:
            monkeypatch.setattr(type(given), 'apply', apply)

            with pytest.raises(KeyboardInterrupt):
                open_file(data_file, patches=(given,))

        assert len(opened_streams) == 2
        assert all(stream.closed for stream in opened_streams)
        assert not given.closed
    finally:
        given.close()


def test_soft_patch_closes_intermediate_results(data_file: Path, opened_streams: list[ROBinaryFile], tmp_path: Path) -> None:
    '''Applying several patches MUST close every intermediate result, and keep the file and the final result open.'''
    first = tmp_path / 'first.ips'
    first.write_bytes(IPSPatch.generate(BytesIO(DATA), BytesIO(DATA[::-1])))
    second = tmp_path / 'second.ips'
    second.write_bytes(IPSPatch.generate(BytesIO(DATA[::-1]), BytesIO(DATA)))

    with open_file(data_file, patches=(first, second)) as info:
        assert info.file.read() == DATA
        assert [stream.closed for stream in opened_streams] == [False, True, False]


def _count_opens(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    '''Record the path of every file open_file() opens instead of reusing.'''
    opened: list[Path] = []
    original = export_module._open_file

    def counting(filename: Path, *args: Any) -> tuple[FileObjectInfo, export_module._OpenFileState]:
        opened.append(filename)
        return original(filename, *args)

    monkeypatch.setattr(export_module, '_open_file', counting)
    return opened


def _many_files(tmp_path: Path) -> list[Path]:
    '''Create more files than fit in the open_file() cache.'''
    paths = [tmp_path / f'file{idx}.bin' for idx in range(export_module._OPEN_FILE_CACHE.maxsize + 8)]

    for idx, path in enumerate(paths):
        path.write_bytes(bytes((idx,)))

    return paths


def test_hold_open_files_reuses_evicted_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Files opened within a hold_open_files() block MUST be reused after leaving the cache, until the block ends.'''
    paths = _many_files(tmp_path)
    opened = _count_opens(monkeypatch)

    with hold_open_files():
        for _ in range(3):
            for idx, path in enumerate(paths):
                with open_file(path) as info:
                    assert info.file.read() == bytes((idx,))

        assert opened == paths
        state = export_module._HELD_FILES.get()
        assert state is not None
        entry = state.get(_cache_key(paths[0]))
        assert entry is not None
        assert _cache_key(paths[0]) not in export_module._OPEN_FILE_CACHE

    assert export_module._HELD_FILES.get() is None
    assert entry.state.closed

    for path in paths:
        open_file(path).close()

    assert opened == paths * 2


def test_hold_open_files_nested(data_file: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Files opened in a nested block MUST be held until the outermost block ends.'''
    paths = _many_files(tmp_path)

    with hold_open_files():
        outer = export_module._HELD_FILES.get()

        with hold_open_files():
            assert export_module._HELD_FILES.get() is outer
            open_file(data_file).close()
            state = cached_state(data_file)

        for path in paths:
            open_file(path).close()

        assert not state.closed
        opened = _count_opens(monkeypatch)
        open_file(data_file).close()
        assert opened == []

    assert state.closed


def test_hold_open_files_changed_file(data_file: Path, tmp_path: Path) -> None:
    '''A held file MUST NOT be reused once it has changed on disk.'''
    paths = _many_files(tmp_path)

    with hold_open_files():
        open_file(data_file).close()

        for path in paths:
            open_file(path).close()

        replacement = data_file.with_name('replacement.bin')
        replacement.write_bytes(b'new data')
        replace_file(replacement, data_file)

        with open_file(data_file) as info:
            assert info.file.read() == b'new data'

        held = export_module._HELD_FILES.get()
        assert held is not None
        entry = held.get(_cache_key(data_file))
        assert entry is not None
        assert entry.state is cached_state(data_file)


def test_hold_open_files_closed_on_error(data_file: Path) -> None:
    '''Held files MUST be released when the block exits with an exception.'''
    with pytest.raises(KeyboardInterrupt), hold_open_files():
        open_file(data_file).close()
        state = cached_state(data_file)
        raise KeyboardInterrupt

    del export_module._OPEN_FILE_CACHE[_cache_key(data_file)]
    assert state.closed


def test_hold_open_files_concurrent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Threads sharing a hold_open_files() block MUST each read the right data, opening every file once.'''
    import contextvars

    paths = _many_files(tmp_path)
    opened = _count_opens(monkeypatch)

    def read_all() -> None:
        for _ in range(3):
            for idx, path in enumerate(paths):
                with open_file(path) as info:
                    assert info.file.read() == bytes((idx,))

    with hold_open_files(), ThreadPoolExecutor(max_workers=4) as executor:
        futures = [executor.submit(contextvars.copy_context().run, read_all) for _ in range(4)]

        for future in futures:
            future.result()

    assert sorted(opened) == sorted(paths)



class _EndSeekCounter:
    '''Wraps a stream, counting the seeks relative to its end.'''
    __slots__ = ('__stream', 'end_seeks')

    def __init__(self: Self, stream: ROBinaryFile) -> None:
        self.__stream = stream
        self.end_seeks = 0

    def seek(self: Self, offset: int, whence: int = 0) -> int:
        if whence == os.SEEK_END:
            self.end_seeks += 1

        return self.__stream.seek(offset, whence)

    def __getattr__(self: Self, name: str) -> Any:
        return getattr(self.__stream, name)


def _count_end_seeks(path: Path, monkeypatch: pytest.MonkeyPatch) -> list[_EndSeekCounter]:
    '''Record the streams opened for the node of `path`, wrapped to count the seeks relative to their end.'''
    node_type = cast('type[FileBase]', type(export_module.get_node(path)))
    original_open = node_type.open
    streams: list[_EndSeekCounter] = []

    def node_open(self: FileBase, mode: Literal['r']) -> ROBinaryFile:
        streams.append(_EndSeekCounter(original_open(self, mode)))
        return cast('ROBinaryFile', streams[-1])

    monkeypatch.setattr(node_type, 'open', node_open)
    return streams


@pytest.mark.parametrize('recorded', (True, False))
def test_open_file_size(recorded: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Views MUST use the size the format records, and otherwise measure it once for each stream.'''
    import lzma

    path = tmp_path / 'data.xz'
    path.write_bytes(lzma.compress(DATA))
    streams = _count_end_seeks(path, monkeypatch)

    if not recorded:
        monkeypatch.setattr(type(export_module.get_node(path)), 'recorded_size', lambda _self: None)

    for _ in range(3):
        with open_file(path) as info:
            assert info.file.seek(0, os.SEEK_END) == len(DATA)
            assert info.unpatched_file.seek(-4, os.SEEK_END) == len(DATA) - 4
            assert info.unpatched_file.read() == DATA[-4:]

    assert len(streams) == 1
    assert streams[0].end_seeks == (0 if recorded else 1)


def test_open_file_patched_size(tmp_path: Path) -> None:
    '''Patched views MUST report the size of the patched data, which can differ from that of the file.'''
    import lzma

    path = tmp_path / 'data.xz'
    path.write_bytes(lzma.compress(DATA))
    fix = tmp_path / 'fix.ips'
    fix.write_bytes(IPSPatch.generate(BytesIO(DATA), BytesIO(DATA + b'extended')))

    with open_file(path, patches=(fix,)) as info:
        assert info.file.seek(0, os.SEEK_END) == len(DATA) + 8
        assert info.unpatched_file.seek(0, os.SEEK_END) == len(DATA)
        assert info.file.read() == b''
        info.file.seek(0)
        assert info.file.read() == DATA + b'extended'


def test_recorded_size_failure_closes_streams(data_file: Path, opened_streams: list[ROBinaryFile],
                                              monkeypatch: pytest.MonkeyPatch) -> None:
    '''A failure to look up the recorded size MUST close the file.'''
    def fail(_self: FileBase) -> int:
        raise OSError('unreadable')

    monkeypatch.setattr(type(export_module.get_node(data_file)), 'recorded_size', fail)

    with pytest.raises(OSError, match='unreadable'):
        open_file(data_file)

    assert len(opened_streams) == 1
    assert opened_streams[0].closed


def test_open_file_size_cached(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The size of the data MUST be reused by later opens of the same file with other options, until the file changes.'''
    import lzma

    path = tmp_path / 'data.xz'
    path.write_bytes(lzma.compress(DATA))
    streams = _count_end_seeks(path, monkeypatch)
    monkeypatch.setattr(type(export_module.get_node(path)), 'recorded_size', lambda _self: None)

    with open_file(path) as info:
        assert info.unpatched_file.seek(0, os.SEEK_END) == len(DATA)

    with open_file(path, autopatch=True) as info:
        assert info.unpatched_file.seek(0, os.SEEK_END) == len(DATA)

    assert [stream.end_seeks for stream in streams] == [1, 0]

    path.write_bytes(lzma.compress(DATA[:-8]))
    export_module._OPEN_FILE_CACHE.clear()

    with open_file(path) as info:
        assert info.unpatched_file.seek(0, os.SEEK_END) == len(DATA) - 8

    assert [stream.end_seeks for stream in streams] == [1, 0, 1]


def test_unpatched_size_without_dependencies(tmp_path: Path) -> None:
    '''A size determined without any recorded path dependencies MUST NOT be cached, as it could never be invalidated.'''
    import lzma

    path = tmp_path / 'data.xz'
    path.write_bytes(lzma.compress(DATA))
    node = cast('FileBase', export_module.get_node(path))

    with node.open('r') as file:
        assert export_module._unpatched_size(path, frozenset(), node, file, frozenset()) == len(DATA)

    assert (path, frozenset()) not in export_module._SIZE_CACHE


def test_plain_file_size_not_cached(data_file: Path) -> None:
    '''The size of a plain file MUST NOT be cached, as seeking to its end is cheaper than checking a cache entry.'''
    with open_file(data_file) as info:
        assert info.file.seek(0, os.SEEK_END) == len(DATA)

    assert (data_file, frozenset()) not in export_module._SIZE_CACHE


def test_open_file_size_cache_concurrent(tmp_path: Path) -> None:
    '''Opening the same file with different options from several threads at once MUST report its size consistently.'''
    import lzma

    path = tmp_path / 'data.xz'
    path.write_bytes(lzma.compress(DATA))

    def measure(autopatch: bool) -> int:
        with open_file(path, autopatch=autopatch) as info:
            return info.unpatched_file.seek(0, os.SEEK_END)

    with ThreadPoolExecutor(max_workers=8) as executor:
        sizes = tuple(executor.map(measure, (idx % 2 == 0 for idx in range(32))))

    assert sizes == (len(DATA),) * 32
    assert export_module._SIZE_CACHE[(path, frozenset())][1] == len(DATA)


def test_open_file_read_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A file that was opened in spite of a read error MUST be opened again the next time.'''
    path = tmp_path / 'file'
    path.write_bytes(b'data')
    get_node = export_module.get_node
    calls: list[Path] = []

    def fail(path: Path, *args: Any, **kwargs: Any) -> Any:
        calls.append(path)
        if len(calls) == 1:
            with suppress(OSError), note_read_errors():
                raise OSError(errno.EIO, 'failed')
        return get_node(path, *args, **kwargs)

    monkeypatch.setattr(export_module, 'get_node', fail)
    first = open_file(path)
    opened = len(calls)
    second = open_file(path)
    assert len(calls) > opened
    opened = len(calls)
    open_file(path)
    assert len(calls) == opened
    assert first.file.read() == second.file.read() == b'data'
