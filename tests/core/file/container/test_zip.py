# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Regression tests for archive-to-archive copying.'''

from typing import TYPE_CHECKING, cast
lazy import zlib

lazy from zipfile import ZipFile

import pytest

from tests.helpers import requires_native
lazy from frit.core.file.container.zip import Zip
lazy from frit.core.file.node import File
lazy from frit.core.rom.hash import RecordedDigest

if TYPE_CHECKING:
    from pathlib import Path

    from frit.core.types.file import ROBinary


@pytest.mark.parametrize('members', (
    (),
    (('alpha.bin', b'first'), ('nested/beta.bin', b'second')),
    (('r', b'literal r'), ('other.bin', b'other contents')),
))
@requires_native('zip')
def test_copy_archive(members: tuple[tuple[str, bytes], ...], tmp_path: Path) -> None:
    '''Copying an archive MUST retain each member name and its own contents.'''
    source_path = tmp_path / 'source.zip'
    target_path = tmp_path / 'target.zip'

    with ZipFile(source_path, 'w') as source:
        for name, data in members:
            source.writestr(name, data)

    result = Zip.create(Zip(source_path), target_path)

    assert isinstance(result, Zip)
    assert result.path == target_path

    with ZipFile(target_path) as target:
        # TorrentZip archives, which are written by default, are sorted by lowercase member name.
        assert target.namelist() == sorted((name for name, _ in members), key=str.lower)

        for name, data in members:
            assert target.read(name) == data


def test_copy_single_file(tmp_path: Path) -> None:
    '''Archive dispatch MUST retain support for regular files.'''
    source_path = tmp_path / 'source.bin'
    source_path.write_bytes(b'contents')
    target_path = tmp_path / 'target.zip'

    Zip.create(File(source_path), target_path)

    with ZipFile(target_path) as target:
        assert target.namelist() == ['source.bin']
        assert target.read('source.bin') == b'contents'


def test_create_existing_target(tmp_path: Path) -> None:
    '''Creating an archive over an existing file MUST raise the original error and leave the file untouched.'''
    source = tmp_path / 'source.bin'
    source.write_bytes(b'source')
    target = tmp_path / 'target.zip'
    target.write_bytes(b'existing')

    with pytest.raises(FileExistsError):
        Zip.create(source, target)

    assert target.read_bytes() == b'existing'


def test_create_member_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A failure while adding members MUST propagate and remove the partial archive.'''
    source = tmp_path / 'source'
    source.mkdir()
    (source / 'a.bin').write_bytes(b'first')
    (source / 'b.bin').write_bytes(b'second')
    target = tmp_path / 'target.zip'
    original = Zip._new_member
    calls = []

    def fail_second(archive: ZipFile, name: str, data: ROBinary) -> None:
        calls.append(name)

        if len(calls) == 2:
            raise OSError('simulated write failure')

        original(archive, name, data)

    monkeypatch.setattr(Zip, '_new_member', fail_second)

    with pytest.raises(OSError, match='simulated write failure'):
        Zip.create(source, target, {'type': 'zip'})

    assert len(calls) == 2
    assert not target.exists()


def test_create_close_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A failure while finalizing the archive MUST propagate and remove the partial archive.'''
    source = tmp_path / 'source.bin'
    source.write_bytes(b'source')
    target = tmp_path / 'target.zip'

    class FailingZipFile(ZipFile):
        __slots__ = ()
        failed = False

        def close(self: FailingZipFile) -> None:
            if not FailingZipFile.failed:
                FailingZipFile.failed = True
                raise OSError('simulated close failure')

            super().close()

    monkeypatch.setattr(Zip, '_new_archive', classmethod(lambda cls, path, flags: FailingZipFile(path, mode='x')))

    with pytest.raises(OSError, match='simulated close failure'):
        Zip.create(source, target)

    assert not target.exists()


def test_create_cleanup_close_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Errors while closing a failed archive MUST NOT replace the original error.'''
    source = tmp_path / 'source.bin'
    source.write_bytes(b'source')
    target = tmp_path / 'target.zip'

    class BrokenZipFile(ZipFile):
        __slots__ = ()
        failed = False

        def close(self: BrokenZipFile) -> None:
            if not BrokenZipFile.failed:
                BrokenZipFile.failed = True
                raise OSError('simulated close failure')

            super().close()

    def fail_member(archive: ZipFile, name: str, data: ROBinary) -> None:
        raise ValueError('simulated member failure')

    monkeypatch.setattr(Zip, '_new_archive', classmethod(lambda cls, path, flags: BrokenZipFile(path, mode='x')))
    monkeypatch.setattr(Zip, '_new_member', fail_member)

    with pytest.raises(ValueError, match='simulated member failure'):
        Zip.create(source, target)

    assert not target.exists()


@pytest.mark.parametrize('kind', ('missing', 'unsupported'))
def test_create_bad_source(kind: str, tmp_path: Path) -> None:
    '''Unusable sources MUST raise ValueError and leave no archive behind.'''
    target = tmp_path / 'target.zip'
    source = tmp_path / 'missing' if kind == 'missing' else cast('Path', object())

    with pytest.raises(ValueError):
        Zip.create(source, target)

    assert not target.exists()


def test_create_directory(tmp_path: Path) -> None:
    '''Creating an archive from a directory MUST include each regular file under its relative name.'''
    source = tmp_path / 'source'
    (source / 'nested').mkdir(parents=True)
    (source / 'a.bin').write_bytes(b'first')
    (source / 'nested' / 'b.bin').write_bytes(b'second')
    target = tmp_path / 'target.zip'

    Zip.create(source, target)

    with ZipFile(target) as archive:
        assert {name: archive.read(name) for name in archive.namelist()} == {'a.bin': b'first', 'nested/b.bin': b'second'}


def test_concurrent_open_member_and_eviction(tmp_path: Path) -> None:
    '''Concurrent open_member(), close(), and handle eviction on a shared Zip node MUST NOT corrupt _fileRefCnt.'''
    from threading import Barrier, Event, Thread

    from frit.core.file.node import _ARCHIVE_HANDLES

    archive_path = tmp_path / 'concurrent.zip'
    payloads = {f'file{i}.bin': bytes([i]) * 4096 for i in range(8)}
    with ZipFile(archive_path, mode='w') as zf:
        for name, data in payloads.items():
            zf.writestr(name, data)

    node = Zip(archive_path)
    stop = Event()
    barrier = Barrier(5)
    errors: list[BaseException] = []

    def evictor() -> None:
        barrier.wait()
        try:
            for _ in range(100):
                _ARCHIVE_HANDLES.clear()
        except BaseException as exc:
            errors.append(exc)
        finally:
            stop.set()

    def reader(offset: int) -> None:
        barrier.wait()
        names = tuple(payloads)
        try:
            i = offset
            while not stop.is_set():
                name = names[i % len(names)]
                i += 1
                with node.open_member(name) as stream:
                    assert stream.read() == payloads[name]
        except BaseException as exc:
            errors.append(exc)

    threads = [Thread(target=evictor), *(Thread(target=reader, args=(i,)) for i in range(4))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert errors == []


def test_member_digests(tmp_path: Path) -> None:
    '''Recorded member CRC32s MUST be returned without verification, under the keys member_hashes() uses.'''
    path = tmp_path / 'archive.zip'
    with ZipFile(path, 'w') as source:
        source.writestr('game.bin', b'contents')

    archive = Zip(path)
    checksum = f'{zlib.crc32(b"contents"):08x}'
    assert archive.member_digests('game.bin') == {'crc32': RecordedDigest(type='crc32', value=checksum)}
    assert archive.member_digests('game.bin').keys() == archive.member_hashes('game.bin').keys()
