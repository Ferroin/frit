# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Regression tests for archive-to-archive copying.'''

from struct import pack, pack_into, unpack_from
from typing import TYPE_CHECKING, cast
lazy import zipfile
lazy import zlib

lazy from zipfile import BadZipFile, ZipFile

import pytest

from tests.helpers import executable_stub, requires_native
lazy from frit.core.file.container.zip import Zip, ZipSFX, _zip_start
lazy from frit.core.file.node import File, get_node
lazy from frit.core.registry import CONTAINER_REGISTRY
lazy from frit.core.rom.hash import RecordedDigest
lazy from frit.core.types.format import FormatMatch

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
            super().close()
            if not BrokenZipFile.failed:
                BrokenZipFile.failed = True
                raise OSError('simulated close failure')

    def fail_member(archive: ZipFile, name: str, data: ROBinary) -> None:
        raise ValueError('simulated member failure')

    monkeypatch.setattr(Zip, '_new_archive', classmethod(lambda cls, path, flags: BrokenZipFile(path, mode='x')))
    monkeypatch.setattr(Zip, '_new_member', fail_member)

    with pytest.raises(ValueError, match='simulated member failure'):
        Zip.create(source, target)

    assert not target.exists()


def test_create_cleanup_unlink_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    '''Errors while removing a failed archive MUST be logged and MUST NOT replace the original error.'''
    source = tmp_path / 'source.bin'
    source.write_bytes(b'source')
    target = tmp_path / 'target.zip'

    def fail_member(archive: ZipFile, name: str, data: ROBinary) -> None:
        raise ValueError('simulated member failure')

    def fail_unlink(path: Path, missing_ok: bool = False) -> None:
        raise PermissionError('simulated unlink failure')

    monkeypatch.setattr(Zip, '_new_archive', classmethod(lambda cls, path, flags: ZipFile(path, mode='x')))
    monkeypatch.setattr(Zip, '_new_member', fail_member)
    monkeypatch.setattr(type(target), 'unlink', fail_unlink)

    with pytest.raises(ValueError, match='simulated member failure'):
        Zip.create(source, target)

    assert f'Could not remove failed archive {target}' in caplog.text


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


@pytest.mark.parametrize('zip64', (False, True))
def test_split_zip(tmp_path: Path, zip64: bool) -> None:
    # Build per-disk offsets and end records per PKWARE APPNOTE sections 4.3 and 8.
    # https://pkware.cachefly.net/webdocs/casestudies/APPNOTE.TXT
    payload = bytes(range(256))
    path = tmp_path / 'set.zip'
    with ZipFile(path, 'w') as archive:
        archive.writestr('first.bin', payload)
        archive.writestr('second.bin', b'second')
    data = path.read_bytes()
    directory = data.index(b'PK\x01\x02')
    end = data.index(b'PK\x05\x06', directory)
    boundary = data.index(b'PK\x03\x04', 4) - 32
    # The first member's data cross the boundary. The second local header and
    # the directory start on disk 1, with offsets relative to that disk.
    first_cd = bytearray(data[directory:end])
    second_cd = first_cd.index(b'PK\x01\x02', 4)
    pack_into('<I', first_cd, 42, 4)
    second_offset, = unpack_from('<I', first_cd, second_cd + 42)
    pack_into('<H', first_cd, second_cd + 34, 1)
    pack_into('<I', first_cd, second_cd + 42, second_offset - boundary)
    if zip64:
        # The second member specifies its starting disk via its ZIP64 extra.
        pack_into('<H', first_cd, second_cd + 34, 0xffff)
        pack_into('<H', first_cd, second_cd + 30, 8)
        first_cd.extend(pack('<2HI', 1, 4, 1))
    tail = bytearray()
    if zip64:
        tail.extend(pack('<4sQ2H2I4Q', b'PK\x06\x06', 44, 45, 45, 1, 1, 2, 2, len(first_cd), directory - boundary))
        tail.extend(pack('<4sIQI', b'PK\x06\x07', 1, directory - boundary + len(first_cd), 2))
    tail.extend(pack('<4s4H2IH', b'PK\x05\x06', 1, 1, 2, 2, len(first_cd), directory - boundary, 0))
    first = path.with_suffix('.z01')
    first.write_bytes(b'PK\x07\x08' + data[:boundary])
    path.write_bytes(data[boundary:directory] + first_cd + tail)

    from frit.core.util import track_path_dependencies

    node = get_node(path)
    with track_path_dependencies() as dependencies:
        assert get_node(path) is node
    assert first in {volume for volume, _ in dependencies}
    assert isinstance(node, Zip)
    assert node.members == ('first.bin', 'second.bin')
    for name, expected in (('first.bin', payload), ('second.bin', b'second')):
        with node.open_member(name) as source:
            source.seek(2)
            assert source.read() == expected[2:]
        assert node.member_hashes(name)['crc32'].valid
    first.unlink()
    assert get_node(path) is not node
    assert not Zip.check_structure(path)
    with pytest.raises(BadZipFile, match='Missing ZIP volume'):
        Zip(path)


def test_numbered_zip(tmp_path: Path) -> None:
    path = tmp_path / 'set.zip'
    with ZipFile(path, 'w') as archive:
        archive.writestr('first.bin', b'first')
        archive.writestr('second.bin', b'second')
    data = path.read_bytes()
    path.unlink()
    first = tmp_path / 'set.zip.001'
    first.write_bytes(data[:48])
    (tmp_path / 'set.zip.002').write_bytes(data[48:])
    node = get_node(first)
    assert isinstance(node, Zip)
    with node.open_member('second.bin') as source:
        assert source.read() == b'second'


def _local_header(name: bytes, extra: bytes = b'', *, extra_size: int | None = None) -> bytes:
    '''Build a local file header as described in section 4.3.7 of the PKWARE APPNOTE.'''
    size = len(extra) if extra_size is None else extra_size
    return pack('<4sHHHHHIIIHH', b'PK\x03\x04', 20, 0, 0, 0, 0, 0, 0, 0, len(name), size) + name + extra


@pytest.mark.parametrize(('data', 'expected'), (
    pytest.param(_local_header(b'a.bin'), True, id='local'),
    pytest.param(b'PK\x07\x08' + _local_header(b'a.bin'), True, id='spanned'),
    pytest.param(b'PK00' + _local_header(b'a.bin'), True, id='unspanned'),
    pytest.param(_local_header(b'a.bin')[:0x1D], False, id='local-truncated'),
    pytest.param(b'PK\x03\x04' + bytes(0x1A), False, id='local-zeros'),
    pytest.param(_local_header(b'a.bin\0\0'), True, id='name-padded'),
    pytest.param(_local_header(b'a\0b'), False, id='name-after-nul'),
    pytest.param(_local_header(b'a.bin')[:-1], False, id='name-truncated'),
    pytest.param(_local_header(b'a', pack('<HH', 1, 2) + b'xy'), True, id='extra'),
    pytest.param(_local_header(b'a', b'xy'), True, id='extra-short'),
    pytest.param(_local_header(b'a', pack('<HH', 1, 2), extra_size=6), False, id='extra-truncated'),
    pytest.param(_local_header(b'a', pack('<H', 1), extra_size=6), False, id='extra-header-truncated'),
    pytest.param(_local_header(b'a', pack('<HH', 1, 8) + b'xy'), True, id='extra-oversized'),
    pytest.param(_local_header(b'', pack('<HH', 1, 8) + b'xy'), False, id='extra-oversized-unnamed'),
    pytest.param(_local_header(b'a' * 0x201, pack('<HH', 1, 8) + b'xy'), False, id='extra-oversized-long-name'),
    pytest.param(b'PK\x05\x06' + bytes(0x12), True, id='empty'),
    pytest.param(b'PK\x05\x06' + bytes(0x11), False, id='empty-truncated'),
    pytest.param(b'PK\x05\x06' + pack('<4H2IH', 0, 0, 1, 1, 0x2E, 0, 0), False, id='not-empty'),
    pytest.param(pack('<4sQ', b'PK\x06\x06', 0x2C) + bytes(0x2C), True, id='empty-zip64'),
    pytest.param(pack('<4sQ', b'PK\x06\x06', 0x2C) + bytes(0x2B), False, id='empty-zip64-truncated'),
    pytest.param(pack('<4sQ', b'PK\x06\x06', 0x2B) + bytes(0x2C), False, id='zip64-record-size'),
    pytest.param(pack('<4sQ', b'PK\x06\x06', 0x2C + (1 << 20) + 1) + bytes(0x2C), False, id='zip64-record-too-large'),
    pytest.param(pack('<4sQ4xIIQ', b'PK\x06\x06', 0x2C, 0, 0, 1) + bytes(0x18), False, id='zip64-not-empty'),
    pytest.param(b'PK\x01\x02' + bytes(0x2A), False, id='central-directory'),
))
def test_zip_start(data: bytes, expected: bool) -> None:
    '''The start of a ZIP archive MUST be recognized as IsArc_Zip() in the 7-Zip ZIP handler does.'''
    assert _zip_start(memoryview(data)) is expected


@pytest.mark.parametrize('kind', ('dos', 'pe', 'elf64'))
@pytest.mark.parametrize('zip64', (False, True))
def test_sfx(kind: str, zip64: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Self-extracting ZIP and ZIP64 archives MUST be detected and read after any valid executable stub.'''
    archive = tmp_path / 'archive.zip'

    if zip64:
        # Writing more members than the limit records the counts in a ZIP64 end of central directory record.
        monkeypatch.setattr(zipfile, 'ZIP_FILECOUNT_LIMIT', 1)

    with ZipFile(archive, 'w') as source:
        source.writestr('a.txt', b'first')
        source.writestr('sub/b.bin', b'second' * 0x100)

    data = archive.read_bytes()
    assert (b'PK\x06\x06' in data) is zip64
    path = tmp_path / 'setup.exe'
    path.write_bytes(executable_stub(kind) + data)
    assert CONTAINER_REGISTRY.detect_format(path) == [(ZipSFX, FormatMatch.FULL_MATCH)]
    assert ZipSFX.file_match(archive, ignore_extensions=True) is FormatMatch.NO_MATCH
    assert not ZipSFX.META.writable
    node = get_node(path)
    assert isinstance(node, ZipSFX)
    assert node.members == ('a.txt', 'sub/b.bin')

    with node.open_member('sub/b.bin') as member:
        assert member.read() == b'second' * 0x100

    assert node.member_digests('a.txt') == {'crc32': RecordedDigest(type='crc32', value=f'{zlib.crc32(b"first"):08x}')}


def test_sfx_without_archive(tmp_path: Path) -> None:
    '''Executables MUST NOT be detected as self-extracting ZIP archives without a ZIP archive start or central directory.'''
    path = tmp_path / 'setup.exe'
    # A central directory signature in the stub is not the start of an archive.
    path.write_bytes(executable_stub() + b'PK\x01\x02' + bytes(0x40))
    assert ZipSFX.file_match(path) is FormatMatch.NO_MATCH
    # A local header without a central directory is not an archive zipfile can read.
    path.write_bytes(executable_stub() + _local_header(b'a.bin'))
    assert ZipSFX.file_match(path) is FormatMatch.NO_MATCH
    assert not ZipSFX.check_structure(tmp_path / 'missing.exe')


def test_sfx_unreadable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Read errors while looking for the archive MUST mean that the file does not match.'''
    path = tmp_path / 'setup.exe'
    path.write_bytes(executable_stub())
    monkeypatch.setattr('frit.core.file.container.zip.find_archive', lambda *args: (_ for _ in ()).throw(OSError('failed')))
    assert not ZipSFX.check_structure(path)


@requires_native('zip')
def test_is_valid_output(tmp_path: Path) -> None:
    '''The deterministic types MUST only be valid for themselves, and any ZIP archive for the type `zip`, which is not the default.'''
    kinds = ('zip', 'torrentzip', 'rvzstd')
    source = tmp_path / 'source'
    source.write_bytes(b'data')
    paths = {kind: tmp_path / f'{kind}.zip' for kind in kinds}

    for kind, path in paths.items():
        Zip.create(source, path, {'type': kind})

    assert {kind: {other for other in kinds if Zip.is_valid_output(paths[other], {'type': kind})} for kind in kinds} == {
        'zip': set(kinds), 'torrentzip': {'torrentzip'}, 'rvzstd': {'rvzstd'},
    }
    assert [kind for kind in kinds if Zip.is_valid_output(paths[kind])] == ['torrentzip']

    # The comment no longer matches the central directory after a change to it.
    data = bytearray(paths['torrentzip'].read_bytes())
    data[data.index(b'PK\x01\x02') + 4] ^= 1
    changed = tmp_path / 'changed.zip'
    changed.write_bytes(data)
    assert Zip.is_valid_output(changed, {'type': 'zip'})
    assert not Zip.is_valid_output(changed, {'type': 'torrentzip'})
