# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.dat.libretro.'''

import io
import os
import zipfile

from contextlib import contextmanager
from importlib import import_module
from typing import TYPE_CHECKING, Protocol, cast
lazy import json

import pytest

lazy from frit.core.dat import libretro
lazy from frit.core.dat.diskcache import INDEX_FILE, DiskCache
lazy from frit.core.dat.libretro import LibretroFetchError, fetch_database, load_database, lookup_database
lazy from frit.core.formats.sega.sms import SMSModern
lazy from frit.core.util import read_shared_bytes
lazy from frit.core.version import VERSION

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path
    from typing import Final, Self

    from frit.core.dat.plugin import ProgressUnit

    from .conftest import HTTPServerStub


class _Increments(list[int]):
    '''Records the increments of a progress step.'''
    __slots__ = ()

    def advance(self: Self, count: int = 1, /) -> None:
        self.append(count)

    def update(self: Self, completed: int, total: int | None, /) -> None:
        raise AssertionError('unexpected update')


class _Packer(Protocol):
    __slots__ = ()

    def packb(self: Self, value: object, /) -> bytes: ...


_MSGPACK: Final = cast('_Packer', import_module('msgpack'))
#: A recognizable modification time, in nanoseconds, that every supported file system can store exactly. NTFS stores
#: times in units of 100 ns.
_MARKER_NS: Final = 2_000_000_000


def _make_rdb(records: tuple[dict[str, object], ...]) -> bytes:
    body = b''.join(_MSGPACK.packb(record) for record in records) + _MSGPACK.packb(None)
    offset = 0x10 + len(body)
    return b'RARCHDB\0' + offset.to_bytes(8, 'big') + body + _MSGPACK.packb({'count': len(records)})


def _make_zip(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


def test_fetch_database_extracts_files(tmp_path: Path) -> None:
    '''fetch_database MUST extract archive entries into target_dir.'''
    rdb = _make_rdb(({'name': 'Test', 'crc': bytes.fromhex('12345678')},))
    archive = _make_zip({'dir/': b'', 'Sega - Master System.rdb': rdb, 'sub/extra.rdb': rdb})
    dest = tmp_path / 'lr_db'
    extracted = fetch_database('https://example.com/db.zip', dest, transport=lambda url: archive)
    assert set(extracted) == {dest / 'Sega - Master System.rdb', dest / 'sub' / 'extra.rdb'}
    assert (dest / 'Sega - Master System.rdb').read_bytes() == rdb
    assert (dest / 'sub' / 'extra.rdb').read_bytes() == rdb


def test_fetch_database_pattern(tmp_path: Path) -> None:
    '''fetch_database MUST extract only members whose basenames match `pattern`, case-sensitively.'''
    archive = _make_zip({'Sega - Master System.rdb': b'a', 'sub/Sega - Genesis.rdb': b'b', 'sega - lower.rdb': b'c', 'Nintendo.rdb': b'd'})
    dest = tmp_path / 'lr_db'
    extracted = fetch_database('https://example.com/db.zip', dest, pattern='Sega*', transport=lambda url: archive)
    assert set(extracted) == {dest / 'Sega - Master System.rdb', dest / 'sub' / 'Sega - Genesis.rdb'}
    assert sorted(p.relative_to(dest).as_posix() for p in dest.rglob('*.rdb')) == ['Sega - Master System.rdb', 'sub/Sega - Genesis.rdb']


@pytest.mark.parametrize('url', ('', 'ftp://example.com/db.zip', 'https:///db.zip', 'not-a-url'))
def test_fetch_database_invalid_url(url: str, tmp_path: Path) -> None:
    '''fetch_database MUST reject non-HTTP/HTTPS or malformed URLs.'''
    with pytest.raises(ValueError, match='Invalid libretro database source URL'):
        fetch_database(url, tmp_path / 'lr_db', transport=lambda _: b'')


def test_fetch_database_without_remote(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    '''Without niquests, fetch_database MUST refuse to download, but MUST still accept a transport.'''
    monkeypatch.setattr(libretro, 'REMOTE_AVAILABLE', False)
    with pytest.raises(LibretroFetchError, match='niquests'):
        fetch_database('https://example.com/db.zip', tmp_path / 'lr_db')
    assert not (tmp_path / 'lr_db').exists()

    archive = _make_zip({'test.rdb': b'data'})
    assert fetch_database('https://example.com/db.zip', tmp_path / 'lr_db', transport=lambda _: archive) == (tmp_path / 'lr_db' / 'test.rdb',)


def test_fetch_database_target_not_dir(tmp_path: Path) -> None:
    '''fetch_database MUST raise NotADirectoryError if target_dir is a file.'''
    target = tmp_path / 'file'
    target.write_text('x')
    with pytest.raises(NotADirectoryError):
        fetch_database('https://example.com/db.zip', target, transport=lambda _: b'')


def test_fetch_database_bad_zip(tmp_path: Path) -> None:
    '''fetch_database MUST raise LibretroFetchError on corrupt archives.'''
    with pytest.raises(LibretroFetchError, match='Invalid zip archive'):
        fetch_database('https://example.com/db.zip', tmp_path / 'lr_db', transport=lambda _: b'not-a-zip')


@pytest.mark.parametrize('member', (
    '../escape.rdb', '/abs/escape.rdb', 'sub/../../escape.rdb', 'C:/escape.rdb', 'C:escape.rdb', 'sub\\..\\..\\escape.rdb',
))
def test_fetch_database_unsafe_member(member: str, tmp_path: Path) -> None:
    '''fetch_database MUST reject archive members with path traversal, absolute paths, drives, or backslashes.'''
    archive = _make_zip({member: b'bad'})
    dest = tmp_path / 'lr_db'
    with pytest.raises(LibretroFetchError, match='Unsafe archive member path'):
        fetch_database('https://example.com/db.zip', dest, transport=lambda _: archive)
    assert not dest.exists()


def test_fetch_database_member_in_linked_directory(tmp_path: Path) -> None:
    '''fetch_database MUST reject archive members in directories that lead outside the target directory.'''
    dest = tmp_path / 'lr_db'
    dest.mkdir()
    (tmp_path / 'outside').mkdir()
    try:
        (dest / 'sub').symlink_to(tmp_path / 'outside', target_is_directory=True)
    except OSError:
        pytest.skip('symbolic links cannot be created here')

    with pytest.raises(LibretroFetchError, match='Unsafe archive member path'):
        fetch_database('https://example.com/db.zip', dest, transport=lambda _: _make_zip({'sub/escape.rdb': b'bad'}))
    assert not any((tmp_path / 'outside').iterdir())


def test_fetch_database_nested_member(tmp_path: Path) -> None:
    '''fetch_database MUST extract archive members in subdirectories of the target directory.'''
    dest = tmp_path / 'lr_db'
    fetch_database('https://example.com/db.zip', dest, transport=lambda _: _make_zip({'sub/game.rdb': b'data'}))
    assert (dest / 'sub' / 'game.rdb').read_bytes() == b'data'


def test_fetch_database_http_redirects_and_errors(http_server: HTTPServerStub, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    '''_download_archive MUST follow redirects and report HTTP/network errors.'''
    pytest.importorskip('niquests')
    archive = _make_zip({'Test.rdb': b'data'})
    url = f'{http_server.url}/db.zip'
    http_server.responses[:] = [(302, {'Location': '/rdb.zip?v=1'}, b''), (200, {}, archive)]

    dest = tmp_path / 'lr_db'
    extracted = fetch_database(url, dest)
    assert extracted == (dest / 'Test.rdb',)
    assert [target for _, target, _ in http_server.requests] == ['/db.zip', '/rdb.zip?v=1']
    headers = http_server.requests[0][2]
    assert (headers['User-Agent'], headers['Accept-Encoding']) == (f'frit/{VERSION}', 'identity')

    events: list[tuple[str, int | None, list[int]]] = []

    @contextmanager
    def progress(label: str, total: int | None, unit: ProgressUnit) -> Iterator[_Increments]:
        increments = _Increments()
        stage = 'download' if label == libretro.DOWNLOAD_LABEL else 'extract'
        assert unit.value == ('bytes' if stage == 'download' else 'items')
        events.append((stage, total, increments))
        yield increments

    chunk_size = 64
    monkeypatch.setattr(libretro, '_DOWNLOAD_CHUNK_SIZE', chunk_size)
    expected = [min(chunk_size, len(archive) - offset) for offset in range(0, len(archive), chunk_size)]
    for length, total in ((str(len(archive)), len(archive)), (None, None)):
        events.clear()
        http_server.responses[:] = [(200, {'Content-Length': length, 'Connection': 'close'}, archive)]
        assert fetch_database(url, dest, progress=progress) == extracted
        assert events == [('download', total, expected), ('extract', 1, [1])]

    # Body shorter than Content-Length
    events.clear()
    http_server.responses[:] = [(200, {'Content-Length': str(len(archive) + 1)}, archive)]
    with pytest.raises(LibretroFetchError, match='Failed to download'):
        fetch_database(url, dest, progress=progress)
    assert [(stage, total) for stage, total, _ in events] == [('download', len(archive) + 1)]

    # Retry interrupted downloads from the beginning before extracting files.
    events.clear()
    incomplete: tuple[int, dict[str, str | None], bytes] = (200, {'Content-Length': str(len(archive) + 1)}, archive)
    http_server.responses[:] = [incomplete] * 3 + [(200, {}, archive)]
    assert fetch_database(url, dest, progress=progress, connection_retries=3) == extracted
    assert [(stage, total) for stage, total, _ in events] == [
        *[('download', len(archive) + 1)] * 3,
        ('download', len(archive)),
        ('extract', 1),
    ]
    assert not http_server.responses

    http_server.responses[:] = [incomplete] * 4
    with pytest.raises(LibretroFetchError, match='Failed to download'):
        fetch_database(url, dest, connection_retries=3)
    assert not http_server.responses

    # Redirect without a Location header
    http_server.responses[:] = [(301, {}, b'')]
    with pytest.raises(LibretroFetchError, match='HTTP 301 Moved Permanently'):
        fetch_database(url, dest)

    # HTTP error status
    http_server.responses[:] = [(404, {}, b'')]
    with pytest.raises(LibretroFetchError, match='HTTP 404 Not Found'):
        fetch_database(url, dest, connection_retries=3)

    # Too many redirects
    http_server.responses[:] = [(302, {'Location': '/loop'}, b'') for _ in range(6)]
    with pytest.raises(LibretroFetchError, match='Too many redirects'):
        fetch_database(url, dest)
    assert not http_server.responses

    # Network error
    with pytest.raises(LibretroFetchError, match='Failed to download'):
        fetch_database(f'{http_server.closed_url}/db.zip', dest)


def test_lookup_database(tmp_path: Path, get_test_data: Callable[[str], Path], monkeypatch: pytest.MonkeyPatch) -> None:
    '''lookup_database MUST match ROMs against local RDBs and validate prerequisites.'''
    path = get_test_data('synthetic.sms')
    rom = SMSModern(path, autopatch=False)
    db_dir = tmp_path / 'lr_db'
    with pytest.raises(ValueError, match='directory does not exist'):
        lookup_database(rom, local_db=db_dir)

    db_dir.mkdir()
    crc = rom.hashes['crc32']
    assert crc is not None
    rdb_data = _make_rdb(({
        'name': 'Synthetic SMS',
        'rom_name': 'synthetic.sms',
        'size': path.stat().st_size,
        'crc': bytes.fromhex(crc),
    },))
    (db_dir / 'Sega - Master System.rdb').write_bytes(rdb_data)
    matches, errors = lookup_database(rom, local_db=db_dir)
    assert len(matches) == 1
    assert matches[0].entry.name == 'Synthetic SMS'
    assert errors == ()


def test_lookup_database_executor(tmp_path: Path, get_test_data: Callable[[str], Path]) -> None:
    '''lookup_database MUST cache the databases that are not cached yet as tasks of `executor`, with the same matches.'''
    from concurrent.futures import Future, ThreadPoolExecutor

    path = get_test_data('synthetic.sms')
    rom = SMSModern(path, autopatch=False)
    crc = rom.hashes['crc32']
    assert crc is not None
    db_dir = tmp_path / 'lr_db'
    db_dir.mkdir()
    record = {'name': 'Synthetic SMS', 'rom_name': 'synthetic.sms', 'size': path.stat().st_size, 'crc': bytes.fromhex(crc)}
    (db_dir / 'Sega - Master System.rdb').write_bytes(_make_rdb((record,)))
    (db_dir / 'Sega - Game Gear.rdb').write_bytes(_make_rdb(({'name': 'Other', 'crc': bytes.fromhex('01234567')},)))
    submitted: list[Path] = []

    class Executor(ThreadPoolExecutor):
        __slots__ = ()

        def submit[T](self: Self, fn: Callable[..., T], /, *args: object, **kwargs: object) -> Future[T]:
            submitted.append(cast('Path', args[0]))
            return super().submit(fn, *args, **kwargs)

    cache = DiskCache(tmp_path / 'cache')

    with Executor(2) as executor:
        matches, errors = lookup_database(rom, local_db=db_dir, disk_cache=cache, executor=executor)

    assert sorted(submitted) == sorted(db_dir.iterdir())
    assert [match.entry.name for match in matches] == ['Synthetic SMS']
    assert errors == ()
    assert cache.stat().entries == 2
    assert [match.entry.name for match in lookup_database(rom, local_db=db_dir, disk_cache=cache)[0]] == ['Synthetic SMS']


def test_database_cache_revision(tmp_path: Path) -> None:
    '''RDB caches from before the raw name fields were preserved MUST be rebuilt.'''
    db_dir = tmp_path / 'db'
    db_dir.mkdir()
    rdb = db_dir / 'Test.rdb'
    rdb.write_bytes(_make_rdb(({'name': 'Game', 'crc': bytes.fromhex('01234567')},)))
    cache = DiskCache(tmp_path / 'cache')

    load_database(local_db=db_dir, disk_cache=cache)
    old_header = cache.lookup(rdb, 'libretro-rdb')
    assert old_header is not None
    index = cache.directory / INDEX_FILE
    data = json.loads(index.read_text(encoding='utf-8'))
    del data['entries'][0]['format_revision']
    index.write_text(json.dumps(data), encoding='utf-8')

    assert not cache.is_cached(rdb, 'libretro-rdb')
    load_database(local_db=db_dir, disk_cache=cache)
    assert cache.is_cached(rdb, 'libretro-rdb')
    assert not old_header.exists()
    collection = load_database(local_db=db_dir, disk_cache=cache)
    assert collection[0][0].extra['rom_name'] is None


def test_fetch_database_concurrent_atomic(tmp_path: Path) -> None:
    '''Concurrent fetch_database calls MUST atomically replace files without corruption or leftover temp files.'''
    from threading import Barrier, Thread

    rdb_a = _make_rdb(({'name': 'Game A', 'crc': bytes.fromhex('11111111')},))
    rdb_b = _make_rdb(({'name': 'Game B', 'crc': bytes.fromhex('22222222')},))
    zip_a = _make_zip({'System.rdb': rdb_a})
    zip_b = _make_zip({'System.rdb': rdb_b})
    dest = tmp_path / 'lr_db'
    barrier = Barrier(4)
    errors: list[BaseException] = []

    def worker(payload: bytes) -> None:
        barrier.wait()
        try:
            for _ in range(5):
                fetch_database('https://example.com/db.zip', dest, transport=lambda _: payload)
                content = read_shared_bytes(dest / 'System.rdb')
                assert content in (rdb_a, rdb_b)
        except BaseException as exc:  # pragma: no cover
            errors.append(exc)

    threads = [Thread(target=worker, args=(zip_a if i % 2 == 0 else zip_b,)) for i in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert errors == []
    assert [p.name for p in dest.iterdir()] == ['System.rdb']


def test_fetch_database_skip_unchanged(tmp_path: Path) -> None:
    '''With skip_unchanged, files matching the archive MUST be kept, and changed files MUST be replaced.'''
    dest = tmp_path / 'lr_db'
    archive = _make_zip({'a.rdb': b'aaaa', 'b.rdb': b'bbbb'})
    steps: list[tuple[str, int | None, _Increments]] = []

    @contextmanager
    def progress(label: str, total: int | None, unit: ProgressUnit) -> Iterator[_Increments]:
        increments = _Increments()
        steps.append((label, total, increments))
        yield increments

    fetch_database('https://example.com/db.zip', dest, transport=lambda _: archive, progress=progress)
    assert steps == [(libretro.DOWNLOAD_LABEL, None, [len(archive)]), (libretro.EXTRACT_LABEL, 2, [1, 1])]
    os.utime(dest / 'a.rdb', ns=(_MARKER_NS, _MARKER_NS))
    os.utime(dest / 'b.rdb', ns=(_MARKER_NS, _MARKER_NS))
    (dest / 'b.rdb').write_bytes(b'bbbx')
    os.utime(dest / 'b.rdb', ns=(_MARKER_NS, _MARKER_NS))

    steps.clear()
    paths = fetch_database('https://example.com/db.zip', dest, transport=lambda _: archive, progress=progress, skip_unchanged=True)
    assert paths == (dest / 'a.rdb', dest / 'b.rdb')
    assert steps[1] == (libretro.EXTRACT_LABEL, 2, [1, 1])
    assert (dest / 'a.rdb').stat().st_mtime_ns == _MARKER_NS
    assert (dest / 'b.rdb').read_bytes() == b'bbbb'
    assert (dest / 'b.rdb').stat().st_mtime_ns != _MARKER_NS

    (dest / 'a.rdb').unlink()
    (dest / 'a.rdb').mkdir()
    with pytest.raises(OSError):
        fetch_database('https://example.com/db.zip', dest, transport=lambda _: archive, skip_unchanged=True)


def test_fetch_database_skip_unchanged_unreadable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Files that cannot be read to compare them MUST be replaced.'''
    dest = tmp_path / 'lr_db'
    archive = _make_zip({'a.rdb': b'aaaa'})
    fetch_database('https://example.com/db.zip', dest, transport=lambda _: archive)
    fetch_database('https://example.com/db.zip', dest, transport=lambda _: archive, skip_unchanged=True)
    os.utime(dest / 'a.rdb', ns=(_MARKER_NS, _MARKER_NS))

    class _Failing:
        __slots__ = ()

        @staticmethod
        def crc32(data: bytes, value: int = 0) -> int:
            raise OSError('unreadable')

    monkeypatch.setattr(libretro, 'zlib', _Failing)
    fetch_database('https://example.com/db.zip', dest, transport=lambda _: archive, skip_unchanged=True)
    assert (dest / 'a.rdb').stat().st_mtime_ns != _MARKER_NS
