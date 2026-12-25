# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the disk cache of files submitted to the MCP server in frit.frontend.mcp.submissions.'''

from typing import TYPE_CHECKING
lazy import base64
lazy import hashlib
lazy import os
lazy import shutil
lazy import subprocess
lazy import sys

lazy from pathlib import Path
lazy from threading import Barrier, Thread
lazy from types import SimpleNamespace

import pytest

lazy from mcp.server.mcpserver.exceptions import ToolError

lazy import frit.frontend.mcp.submissions as submissions_module

lazy from frit.config import Config
lazy from frit.core.filelock import FileLock
lazy from frit.frontend.mcp.submissions import (
    DIR_LOCK_SUFFIX,
    LOCK_FILE,
    TEMP_PREFIX,
    SubmissionStore,
    decode_chunks,
    decoded_size,
    safe_filename,
    text_digest,
)
lazy from tests.helpers import require_symlinks, wait_for_new_timestamp

if TYPE_CHECKING:
    from collections.abc import Iterator

    from ...conftest import FakeMsvcrt


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode('ascii')


def _store(directory: Path, *, max_entries: int = 8, max_disk_usage: int = 1 << 30, max_size: int | None = None) -> SubmissionStore:
    return SubmissionStore(directory, max_entries=max_entries, max_disk_usage=max_disk_usage, max_size=max_size)


def _entries(directory: Path) -> list[Path]:
    '''Return the stored subdirectories of a cache directory.'''
    return sorted(x for x in directory.iterdir() if x.is_dir() and not x.name.startswith(TEMP_PREFIX))


@pytest.mark.parametrize('chunk_size', (4, 8, 4 << 20))
def test_decode_chunks(monkeypatch: pytest.MonkeyPatch, chunk_size: int) -> None:
    '''decode_chunks MUST decode valid Base64 in chunks and reject what base64.b64decode(validate=True) rejects.'''
    monkeypatch.setattr(submissions_module, 'DECODE_CHUNK_SIZE', chunk_size)
    raw = b'hello world'
    assert b''.join(decode_chunks(_b64(raw))) == raw
    assert b''.join(decode_chunks('')) == b''

    for invalid in ('invalid!base64!!', 'QQ==QUJD', 'QUJDQQ=', 'QUJD\n', 'é'):
        with pytest.raises(ValueError):
            base64.b64decode(invalid, validate=True)
        with pytest.raises(ToolError, match='Invalid base64-encoded file data'):
            b''.join(decode_chunks(invalid))


@pytest.mark.parametrize('chunk_size', (4, 8, 4 << 20))
def test_text_digest(monkeypatch: pytest.MonkeyPatch, chunk_size: int) -> None:
    '''text_digest MUST hash the text of the data in chunks, and reject text that is not ASCII.'''
    monkeypatch.setattr(submissions_module, 'DECODE_CHUNK_SIZE', chunk_size)
    text = _b64(b'hello world')
    assert text_digest(text) == hashlib.sha256(text.encode('ascii')).digest()
    assert text_digest('') == hashlib.sha256(b'').digest()

    with pytest.raises(ToolError, match='Invalid base64-encoded file data'):
        text_digest('QUJD' * 3 + 'é')


@pytest.mark.parametrize('size', (0, 1, 2, 3, 4, 5, 100))
def test_decoded_size(size: int) -> None:
    '''decoded_size MUST return the size of the decoded data without decoding it.'''
    assert decoded_size(_b64(bytes(size))) == size


def test_safe_filename() -> None:
    '''safe_filename MUST extract basename and reject empty names.'''
    assert safe_filename('test.bin') == 'test.bin'
    assert safe_filename('/path/to/game.nes') == 'game.nes'
    assert safe_filename('../../secret.rom') == 'secret.rom'
    assert safe_filename(r'C:\path\game.nes') == 'game.nes'

    with pytest.raises(ToolError, match='A valid, non-empty filename must be specified'):
        safe_filename('')

    with pytest.raises(ToolError, match='A valid, non-empty filename must be specified'):
        safe_filename('   ')


def test_decodes_once(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    '''A submission MUST only be decoded to store it, not to find it again.'''
    store = _store(tmp_path)
    decoded: list[str] = []
    real = decode_chunks

    def chunks(data: str) -> Iterator[bytes]:
        decoded.append(data)
        return real(data)

    monkeypatch.setattr(submissions_module, 'decode_chunks', chunks)

    with store.file(_b64(b'one'), 'a.bin') as first, store.file(_b64(b'one'), 'a.bin') as again:
        assert first == again

    assert decoded == [_b64(b'one')]

    with pytest.raises(ToolError, match='Invalid base64-encoded file data'), store.file('QQ==QUJD', 'a.bin'):
        pass


def test_reuse(tmp_path: Path) -> None:
    '''Identical submissions MUST share one file, also between stores, and different contents or names MUST NOT.'''
    store = _store(tmp_path)

    with store.file(_b64(b'one'), 'dir/a.bin') as first:
        assert first.name == 'a.bin'
        assert first.parent.parent == tmp_path
        assert first.read_bytes() == b'one'

    with store.file(_b64(b'one'), 'a.bin') as again, store.file(_b64(b'two'), 'a.bin') as other, \
            _store(tmp_path).file(_b64(b'one'), 'b.bin') as renamed:
        assert again == first
        assert len({first, other, renamed}) == 3
        assert other.read_bytes() == b'two'
        assert renamed.read_bytes() == b'one'

    with _store(tmp_path).file(_b64(b'one'), 'a.bin') as reopened:
        assert reopened == first

    assert len(_entries(tmp_path)) == 3
    assert not [x for x in tmp_path.iterdir() if x.name.startswith(TEMP_PREFIX)]


def test_max_size(tmp_path: Path) -> None:
    '''Submissions decoding to more than max_size bytes MUST be rejected without storing them.'''
    store = _store(tmp_path, max_size=3)

    with store.file(_b64(b'abc'), 'a.bin') as path:
        assert path.read_bytes() == b'abc'

    with pytest.raises(ToolError, match='a.bin is 4 bytes, more than the limit of 3 bytes'), store.file(_b64(b'abcd'), 'a.bin'):
        pass

    assert len(_entries(tmp_path)) == 1


def test_eviction_by_count(tmp_path: Path) -> None:
    '''The least recently used files MUST be removed beyond max_entries, but only once no call uses them.'''
    store = _store(tmp_path, max_entries=1)

    with store.file(_b64(b'one'), 'a.bin') as held:
        with store.file(_b64(b'two'), 'a.bin') as second:
            assert held.exists()

        # The older file is in use, so the newer one has to go.
        assert held.exists()
        assert not second.exists()

    assert held.exists()

    with store.file(_b64(b'three'), 'a.bin') as third:
        assert not held.exists()

    assert third.exists()
    assert _entries(tmp_path) == [third.parent]
    assert sorted(x.name for x in tmp_path.iterdir()) == sorted((LOCK_FILE, third.parent.name, f'{third.parent.name}{DIR_LOCK_SUFFIX}'))

    with _store(tmp_path, max_entries=0).file(_b64(b'three'), 'a.bin'):
        assert third.exists()

    assert sorted(x.name for x in tmp_path.iterdir()) == [LOCK_FILE]


def test_eviction_order(tmp_path: Path) -> None:
    '''Files MUST be evicted least recently used first, counting reuse as use.

       Each use waits for a later modification time, so that coarse or lagging modification times set by the operating
       system cannot reorder them.'''
    store = _store(tmp_path, max_entries=2)

    with store.file(_b64(b'one'), 'a.bin') as one:
        pass

    wait_for_new_timestamp(one.parent)

    with store.file(_b64(b'two'), 'a.bin') as two:
        pass

    wait_for_new_timestamp(two.parent)

    with store.file(_b64(b'one'), 'a.bin') as again:
        pass

    wait_for_new_timestamp(again.parent)

    with store.file(_b64(b'three'), 'a.bin') as three:
        pass

    assert one.exists()
    assert not two.exists()
    assert three.exists()


def test_eviction_by_disk_usage(tmp_path: Path) -> None:
    '''Files MUST be evicted while their total size exceeds max_disk_usage, keeping files in use.'''
    store = _store(tmp_path, max_disk_usage=10)

    with store.file(_b64(bytes(6)), 'a.bin') as first:
        pass

    with store.file(_b64(bytes(4)), 'a.bin') as second:
        pass

    assert first.exists()
    assert second.exists()

    with store.file(_b64(bytes(20)), 'a.bin') as large:
        assert not first.exists()
        assert not second.exists()
        assert large.exists()

    assert not large.exists()


def test_held_by_other_process(tmp_path: Path) -> None:
    '''Files used by another process MUST NOT be deleted, and MUST be deleted once it is done with them.'''
    store = _store(tmp_path, max_entries=0)
    script = (
        'import sys\n'
        'from pathlib import Path\n'
        'from frit.frontend.mcp.submissions import SubmissionStore\n'
        'store = SubmissionStore(Path(sys.argv[1]), max_entries=0, max_disk_usage=0)\n'
        'with store.file(sys.argv[2], "a.bin") as path:\n'
        '    print(path, flush=True)\n'
        '    sys.stdin.read()\n'
    )
    process = subprocess.Popen(
        [sys.executable, '-c', script, str(tmp_path), _b64(b'shared')], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
    )

    try:
        assert process.stdout is not None
        path = Path(process.stdout.readline().strip())

        with store.file(_b64(b'shared'), 'a.bin') as again:
            assert again == path

        assert path.read_bytes() == b'shared'

        with store.file(_b64(b'other'), 'a.bin'):
            pass

        assert path.exists()
    finally:
        process.communicate('', timeout=10)

    assert process.returncode == 0
    assert not path.exists()


def test_concurrent_threads(tmp_path: Path) -> None:
    '''Concurrent submissions of the same file from several threads MUST all use one stored file.'''
    store = _store(tmp_path)
    barrier = Barrier(8, timeout=5.0)
    paths: list[Path] = []
    errors: list[BaseException] = []

    def submit() -> None:
        try:
            barrier.wait()

            with store.file(_b64(b'same'), 'a.bin') as path:
                assert path.read_bytes() == b'same'
                paths.append(path)
        except BaseException as e:
            errors.append(e)

    threads = [Thread(target=submit) for _ in range(8)]

    for thread in threads:
        thread.start()

    for thread in threads:
        thread.join(timeout=10.0)

    assert errors == []
    assert len(set(paths)) == 1
    assert len(_entries(tmp_path)) == 1
    assert not [x for x in tmp_path.iterdir() if x.name.startswith(TEMP_PREFIX)]


def test_race(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    '''A file stored concurrently by another call MUST be used, and the duplicate removed.'''
    store = _store(tmp_path)

    with store.file(_b64(b'one'), 'a.bin') as first:
        pass

    monkeypatch.setattr(SubmissionStore, '_SubmissionStore__open', lambda _self, _entry, _name: None)

    with store.file(_b64(b'one'), 'a.bin') as again:
        assert again == first

    assert first.exists()
    assert sorted(x.name for x in tmp_path.iterdir()) == sorted((LOCK_FILE, first.parent.name, f'{first.parent.name}{DIR_LOCK_SUFFIX}'))


def test_write_error(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    '''A failed write MUST remove the temporary directory and store nothing.'''
    store = _store(tmp_path)
    calls = 0

    def chunks(_data: str) -> Iterator[bytes]:
        nonlocal calls
        calls += 1
        yield b'x'
        if calls == 1:
            raise OSError('disk full')

    monkeypatch.setattr(submissions_module, 'decode_chunks', chunks)

    with pytest.raises(OSError, match='disk full'), store.file('eA==', 'a.bin'):
        pass

    assert sorted(x.name for x in tmp_path.iterdir()) == [LOCK_FILE]

    with store.file('eA==', 'a.bin') as path:
        assert path.read_bytes() == b'x'


def test_mkdir_error(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    '''A temporary directory that cannot be created MUST leave nothing behind.'''
    store = _store(tmp_path)

    with store.file(_b64(b'one'), 'a.bin'):
        pass

    def fail(*_args: object, **_kwargs: object) -> None:
        raise OSError('no space')

    monkeypatch.setattr(submissions_module.Path, 'mkdir', lambda self, *args, **kwargs: None if self == tmp_path else fail())

    with pytest.raises(OSError, match='no space'), store.file(_b64(b'two'), 'a.bin'):
        pass

    assert not [x for x in tmp_path.iterdir() if x.name.startswith(TEMP_PREFIX)]


def test_leftovers(tmp_path: Path) -> None:
    '''Leftovers of writers that are gone and stray lock files MUST be removed, but nothing else.'''
    store = _store(tmp_path)
    dead = tmp_path / f'{TEMP_PREFIX}{"0" * 32}'
    dead.mkdir()
    (dead / 'a.bin').write_bytes(b'partial')
    (tmp_path / f'{dead.name}{DIR_LOCK_SUFFIX}').touch()
    alive = tmp_path / f'{TEMP_PREFIX}{"1" * 32}'
    alive.mkdir()
    stray = tmp_path / f'{"a" * 64}{DIR_LOCK_SUFFIX}'
    stray.touch()
    held = tmp_path / f'{"b" * 64}{DIR_LOCK_SUFFIX}'
    unrelated = (tmp_path / 'notes.txt', tmp_path / 'other', tmp_path / 'other.lock', tmp_path / f'{"c" * 64}.bin')

    for path in unrelated:
        path.mkdir() if path.name == 'other' else path.touch()

    with FileLock(tmp_path / f'{alive.name}{DIR_LOCK_SUFFIX}'), FileLock(held), store.file(_b64(b'one'), 'a.bin'):
        pass

    assert not dead.exists()
    assert not (tmp_path / f'{dead.name}{DIR_LOCK_SUFFIX}').exists()
    assert alive.exists()
    assert not stray.exists()
    assert held.exists()

    for path in unrelated:
        assert path.exists()


@pytest.mark.parametrize('damage', ('file', 'link'))
def test_damaged_entry(damage: str, tmp_path: Path) -> None:
    '''A stored directory missing its file MUST be replaced, and one that is not a directory MUST NOT be used.'''
    store = _store(tmp_path)

    with store.file(_b64(b'one'), 'a.bin') as path:
        pass

    path.unlink()

    with store.file(_b64(b'one'), 'a.bin') as again:
        assert again == path
        assert again.read_bytes() == b'one'

    shutil.rmtree(path.parent)
    target = tmp_path.parent / f'{tmp_path.name}-target'

    if damage == 'file':
        path.parent.write_bytes(b'not a directory')
    else:
        require_symlinks(tmp_path)
        target.mkdir()
        (target / 'a.bin').write_bytes(b'outside')
        path.parent.symlink_to(target, target_is_directory=True)

    with store.file(_b64(b'one'), 'a.bin') as again:
        assert again == path
        assert again.read_bytes() == b'one'

    if damage == 'link':
        assert (target / 'a.bin').read_bytes() == b'outside'


def test_windows_locking(fake_windows: FakeMsvcrt, tmp_path: Path) -> None:
    '''The store MUST work with the byte-range locks used on Windows.'''
    store = _store(tmp_path, max_entries=1)

    with store.file(_b64(b'one'), 'a.bin') as held:
        with store.file(_b64(b'two'), 'a.bin') as second:
            pass

        assert held.exists()
        assert not second.exists()

    with store.file(_b64(b'three'), 'a.bin'):
        assert not held.exists()

    assert all(not ranges for ranges in fake_windows.ranges.values())


def test_from_config(monkeypatch: pytest.MonkeyPatch, cache_home: Path, tmp_path: Path) -> None:
    '''The defaults MUST be the `mcp-submission` subdirectory of the cache, twice the workers, 10% of the filesystem up to 64 GiB.'''
    sizes: list[Path] = []

    def disk_usage(path: Path) -> SimpleNamespace:
        sizes.append(Path(path))
        return SimpleNamespace(total=100 << 30)

    monkeypatch.setattr(submissions_module.shutil, 'disk_usage', disk_usage)
    monkeypatch.setattr(os, 'process_cpu_count', lambda: 3)
    store = SubmissionStore.from_config(Config(version=1))
    assert store.directory == cache_home / 'mcp-submission'
    assert sizes == [cache_home]
    assert store.max_entries == 6
    assert store.max_disk_usage == 10 << 30
    assert store.max_size == 16 << 30

    store = SubmissionStore.from_config(Config.model_validate({'version': 1, 'concurrency': {'workers': 0}}))
    assert store.max_entries == 2

    monkeypatch.setattr(submissions_module.shutil, 'disk_usage', lambda _path: SimpleNamespace(total=1 << 40))
    store = SubmissionStore.from_config(Config.model_validate({
        'version': 1,
        'mcp': {'max-submission-size': -1, 'submission-cache': {'path': str(tmp_path / 'sub'), 'max-entries': 3}},
    }))
    assert store.directory == tmp_path / 'sub'
    assert store.max_entries == 3
    assert store.max_disk_usage == 64 << 30
    assert store.max_size is None

    store = SubmissionStore.from_config(Config.model_validate({'version': 1, 'mcp': {'submission-cache': {'max-disk-usage': '1MiB'}}}))
    assert store.max_disk_usage == 1 << 20


def test_undeletable(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    '''Files that cannot be deleted, such as open files on Windows, MUST be kept with their lock and retried later.'''
    store = _store(tmp_path, max_entries=0)
    monkeypatch.setattr(submissions_module.shutil, 'rmtree', lambda *_args, **_kwargs: None)

    with store.file(_b64(b'one'), 'a.bin') as path:
        (path.parent / 'nested').mkdir()

    assert path.exists()
    assert (tmp_path / f'{path.parent.name}{DIR_LOCK_SUFFIX}').exists()
    monkeypatch.undo()

    with store.file(_b64(b'two'), 'a.bin'):
        pass

    assert sorted(x.name for x in tmp_path.iterdir()) == [LOCK_FILE]


def test_utime_error(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    '''A file that cannot be marked as used MUST NOT stay locked.'''
    store = _store(tmp_path)

    with store.file(_b64(b'one'), 'a.bin') as path:
        pass

    def fail(*_args: object) -> None:
        raise OSError('read-only')

    monkeypatch.setattr(submissions_module.os, 'utime', fail)

    with pytest.raises(OSError, match='read-only'), store.file(_b64(b'one'), 'a.bin'):
        pass

    monkeypatch.undo()
    lock = FileLock(tmp_path / f'{path.parent.name}{DIR_LOCK_SUFFIX}')
    assert lock.acquire(blocking=False)
    lock.release()


def test_replace_error(tmp_path: Path) -> None:
    '''A damaged entry that is in use MUST make storing fail, leaving no lock or temporary directory behind.'''
    store = _store(tmp_path)

    with store.file(_b64(b'one'), 'a.bin') as path:
        pass

    path.unlink()
    (path.parent / 'other.bin').write_bytes(b'other')
    lock_path = tmp_path / f'{path.parent.name}{DIR_LOCK_SUFFIX}'

    with FileLock(lock_path, shared=True), pytest.raises(OSError), store.file(_b64(b'one'), 'a.bin'):
        pass

    assert not [x for x in tmp_path.iterdir() if x.name.startswith(TEMP_PREFIX)]
    lock = FileLock(lock_path)
    assert lock.acquire(blocking=False)
    lock.release()


@pytest.mark.parametrize('stored', (False, True))
def test_trim_error(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, stored: bool) -> None:
    '''A failure while trimming after storing MUST NOT leave the stored file locked.'''
    store = _store(tmp_path)

    if stored:
        with store.file(_b64(b'one'), 'a.bin'):
            pass

        monkeypatch.setattr(SubmissionStore, '_SubmissionStore__open', lambda _self, _entry, _name: None)

    def fail(_self: SubmissionStore) -> None:
        raise OSError('scan failed')

    monkeypatch.setattr(SubmissionStore, '_SubmissionStore__trim', fail)

    with pytest.raises(OSError, match='scan failed'), store.file(_b64(b'one'), 'a.bin'):
        pass

    monkeypatch.undo()
    (entry,) = _entries(tmp_path)
    lock = FileLock(tmp_path / f'{entry.name}{DIR_LOCK_SUFFIX}')
    assert lock.acquire(blocking=False)
    lock.release()


def test_files(tmp_path: Path) -> None:
    '''A set of files MUST be stored together under their names, and be reused regardless of the order of its names.'''
    store = _store(tmp_path)
    files = {'disc.cue': _b64(b'sheet'), 'disc.bin': _b64(b'track')}

    with store.files('disc.cue', files) as primary:
        assert primary.name == 'disc.cue'
        assert primary.read_bytes() == b'sheet'
        assert (primary.parent / 'disc.bin').read_bytes() == b'track'

    with store.files('disc.bin', dict(reversed(files.items()))) as other:
        assert other == primary.with_name('disc.bin')

    with store.files('disc.cue', {**files, 'disc.bin': _b64(b'other')}) as changed:
        assert changed.parent != primary.parent
        assert (changed.parent / 'disc.bin').read_bytes() == b'other'

    with store.files('a.bin', {'a.bin': _b64(b'one')}) as single, store.file(_b64(b'one'), 'a.bin') as same:
        assert single == same

    assert len(_entries(tmp_path)) == 3


@pytest.mark.parametrize('filename', ('.', ' .. ', 'dir/..', 'invalid\0/name.bin'))
def test_file_invalid_name(tmp_path: Path, filename: str) -> None:
    '''Invalid names MUST fail before creating the submission cache.'''
    cache = tmp_path / 'cache'
    with pytest.raises(ToolError), _store(cache).file('AA==', filename):
        pass
    assert not cache.exists()


@pytest.mark.parametrize(('primary', 'files', 'message'), (
    ('a.bin', {}, 'must not be empty'),
    ('a.bin', {'b.bin': 'AA=='}, 'must be one of the submitted files'),
    ('a.bin', {'a.bin': 'AA==', 'dir/b.bin': 'AA=='}, 'not a plain filename'),
    ('a.bin', {'a.bin': 'AA==', '..': 'AA=='}, 'not a plain filename'),
    ('a.bin', {'a.bin': 'AA==', r'dir\b.bin': 'AA=='}, 'not a plain filename'),
    ('a.bin', {'a.bin': 'AA==', 'bad\0.bin': 'AA=='}, 'NUL'),
    ('a.bin', {'a.bin': 'AA==', ' b.bin': 'AA=='}, 'not a plain filename'),
    ('a.bin', {'a.bin': 'AA==', '': 'AA=='}, 'non-empty filename'),
    ('a.bin', {'a.bin': 'AA==', 'b.bin': 'QUJDRA=='}, 'b.bin is 4 bytes, more than the limit of 3 bytes'),
))
def test_files_invalid(tmp_path: Path, primary: str, files: dict[str, str], message: str) -> None:
    '''Invalid sets MUST be rejected without storing anything.'''
    with pytest.raises(ToolError, match=message), _store(tmp_path, max_size=3).files(primary, files):
        pass

    assert not tmp_path.exists() or not _entries(tmp_path)


def test_files_damaged_and_evicted(tmp_path: Path) -> None:
    '''A stored set missing a file MUST be stored again, and a set MUST be evicted as one entry.'''
    store = _store(tmp_path, max_entries=1)
    files = {'disc.cue': _b64(b'sheet'), 'disc.bin': _b64(b'track')}

    with store.files('disc.cue', files) as primary:
        pass

    (primary.parent / 'disc.bin').unlink()

    with store.files('disc.cue', files) as again:
        assert again == primary
        assert (again.parent / 'disc.bin').read_bytes() == b'track'

    with store.file(_b64(b'one'), 'a.bin') as other:
        pass

    assert _entries(tmp_path) == [other.parent]


def test_stat_and_prune(tmp_path: Path) -> None:
    '''stat() MUST count stored files and their size, and prune() MUST delete those beyond the limits.'''
    assert _store(tmp_path / 'missing').stat() == (0, 0)
    assert _store(tmp_path / 'missing').prune() == (0, 0)
    store = _store(tmp_path)

    with store.file(_b64(b'one'), 'a.bin'), store.file(_b64(b'four'), 'b.bin'):
        pass

    assert store.stat() == (2, 7)
    assert store.prune() == (0, 0)
    removed, freed = _store(tmp_path, max_entries=1).prune()
    assert removed == 1
    assert freed in (3, 4)
    assert store.stat() == (1, 7 - freed)
