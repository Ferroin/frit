# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the helpers shared between test modules in tests/helpers.py.'''

from typing import TYPE_CHECKING
lazy import errno
lazy import os
lazy import stat
lazy import time

lazy from concurrent.futures import ThreadPoolExecutor
lazy from types import SimpleNamespace

import pytest

lazy import tests.helpers as helpers_module

lazy from frit.core.util import ReflinkUnsupported

if TYPE_CHECKING:
    from pathlib import Path


def _other_device(monkeypatch: pytest.MonkeyPatch, path: Path) -> None:
    '''Make `path` appear to be on another file system than the temporary directory.'''
    real_stat = os.stat

    def fake_stat(target: str | Path) -> os.stat_result:
        st = real_stat(target)
        if os.fspath(target) != os.fspath(path):
            return st
        fields = list(st)
        fields[2] = st.st_dev + 1
        return os.stat_result(fields, {'st_mtime_ns': st.st_mtime_ns})

    monkeypatch.setattr(helpers_module, 'os', SimpleNamespace(stat=fake_stat, path=os.path))


def test_wait_for_new_timestamp(tmp_path: Path) -> None:
    '''Files written after waiting MUST get later modification times than the path waited on.'''
    path = tmp_path / 'file'
    path.touch()
    helpers_module.wait_for_new_timestamp(path)
    (tmp_path / 'later').touch()
    assert (tmp_path / 'later').stat().st_mtime_ns > path.stat().st_mtime_ns


def test_wait_for_new_timestamp_other_file_system(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''For a path on another file system than the temporary directory, waiting MUST also last until the clock passes
       the coarsest common timestamp resolution after its modification time.'''
    path = tmp_path / 'file'
    path.touch()
    now = time.time_ns()
    os.utime(path, ns=(now, now))
    _other_device(monkeypatch, path)
    helpers_module.wait_for_new_timestamp(path)
    # The filesystem may round the time that was set.
    assert time.time_ns() > path.stat().st_mtime_ns + helpers_module.TIMESTAMP_RESOLUTION_NS


def test_wait_for_new_timestamp_other_file_system_timeout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Waiting for the clock MUST stop with TimeoutError once the timeout passes.'''
    path = tmp_path / 'file'
    path.touch()
    future = time.time_ns() + 60_000_000_000
    os.utime(path, ns=(future, future))
    _other_device(monkeypatch, path)
    with pytest.raises(TimeoutError, match='clock did not advance'):
        helpers_module.wait_for_new_timestamp(path, timeout=0.05)


@pytest.fixture
def filesystem(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Forget which features filesystems support.'''
    monkeypatch.setattr(helpers_module, '_FILESYSTEM_PROBLEMS', {})


def _unsupported(*_: object, **__: object) -> None:
    raise PermissionError(errno.EPERM, 'Operation not permitted')


def _ignored(*_: object, **__: object) -> None:
    '''Do nothing, as filesystems do for some features that they do not support.'''


def _link_copy(source: str, target: str) -> None:
    with open(source, 'rb') as stream, open(target, 'wb') as output:
        output.write(stream.read())


def _allocated_stat(fd: int) -> object:
    '''Report that a file takes up 128 MiB, and leave directories as they are.'''
    result = os.stat(fd)
    return result if stat.S_ISDIR(result.st_mode) else SimpleNamespace(st_blocks=1 << 18)


@pytest.mark.usefixtures('filesystem')
@pytest.mark.parametrize(('function', 'name', 'replacement', 'message'), (
    ('require_symlinks', 'symlink', _unsupported, 'following symbolic links is not supported here: .*not permitted'),
    ('require_symlinks', 'symlink', _ignored, 'following symbolic links is not supported here: '),
    ('require_hard_links', 'link', _unsupported, 'hard links are not supported here: .*not permitted'),
    ('require_hard_links', 'link', _link_copy, 'links are separate files'),
    ('require_named_pipes', 'mkfifo', _unsupported, 'named pipes are not supported here: .*not permitted'),
    ('require_named_pipes', 'mkfifo', None, 'the system has none'),
    ('require_permissions', 'chmod', _unsupported, 'POSIX permissions are not supported here: .*not permitted'),
    ('require_permissions', 'chmod', _ignored, 'a file has mode'),
    ('require_executables', 'access', lambda *_: False, 'files cannot be made executable'),
    ('require_sparse_files', 'fstat', _allocated_stat, 'bytes are used for 4 bytes of data'),
))
def test_require_unsupported(
    function: str, name: str, replacement: object, message: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''Tests MUST be skipped if the filesystem does not support a feature, which is only checked once, without leaving files.'''
    require = getattr(helpers_module, function)
    with monkeypatch.context() as patch:
        patch.setattr(os, name, replacement, raising=False)
        with pytest.raises(pytest.skip.Exception, match=message):
            require(tmp_path)

    assert not list(tmp_path.iterdir())
    with pytest.raises(pytest.skip.Exception, match=message):
        require(tmp_path)


@pytest.mark.usefixtures('filesystem')
def test_require_threads(tmp_path: Path) -> None:
    '''Several threads that need the same feature MUST only check for it once.'''
    calls: list[str] = []

    def probe(directory: str) -> None:
        calls.append(directory)
        time.sleep(0.05)

    with ThreadPoolExecutor(4) as pool:
        list(pool.map(lambda _: helpers_module._require(tmp_path, 'test', probe), range(4)))
    assert len(calls) == 1


@pytest.mark.usefixtures('filesystem')
@pytest.mark.parametrize('windows', (False, True))
def test_require_executables_all(windows: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Filesystems on which every file is executable MUST only be accepted on Windows.'''
    fake = SimpleNamespace(
        name='nt' if windows else 'posix', stat=os.stat, path=os.path, chmod=_ignored, access=lambda *_: True, X_OK=os.X_OK)
    monkeypatch.setattr(helpers_module, 'os', fake)
    if windows:
        helpers_module.require_executables(tmp_path)
    else:
        with pytest.raises(pytest.skip.Exception, match='every file is executable'):
            helpers_module.require_executables(tmp_path)


@pytest.mark.usefixtures('filesystem')
def test_require_symlinks_not_followed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Links that can be created, but not followed, MUST only be enough for tests that do not follow them.'''
    monkeypatch.setattr(os, 'symlink', _ignored)
    helpers_module.require_symlinks(tmp_path, follow=False)
    with pytest.raises(pytest.skip.Exception):
        helpers_module.require_symlinks(tmp_path)


@pytest.mark.usefixtures('filesystem')
def test_require_file_name(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Tests MUST only be skipped for names that the filesystem does not support or changes.'''
    helpers_module.require_file_name(tmp_path, 'name')
    with pytest.raises(pytest.skip.Exception, match='the file name .* is not supported here: '):
        helpers_module.require_file_name(tmp_path, 'missing/name')
    monkeypatch.setattr(os, 'listdir', lambda _: ['OTHER'])
    with pytest.raises(pytest.skip.Exception, match='the file is named'):
        helpers_module.require_file_name(tmp_path, 'other')


@pytest.mark.usefixtures('filesystem')
@pytest.mark.parametrize('unsupported', (True, False))
def test_require_reflinks(unsupported: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Tests MUST be skipped if reflinks are not supported, but not if making one fails for another reason.'''
    def fail(source: Path, target: Path) -> None:
        raise ReflinkUnsupported('unsupported') if unsupported else OSError(errno.EIO, 'broken')

    monkeypatch.setattr(helpers_module, 'reflink_file', fail)
    if unsupported:
        with pytest.raises(pytest.skip.Exception, match='reflinks are not supported here: unsupported'):
            helpers_module.require_reflinks(tmp_path)
    else:
        with pytest.raises(RuntimeError, match='Could not check for reflinks'):
            helpers_module.require_reflinks(tmp_path)
