# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.dat.libretro.'''

import io
import zipfile

from contextlib import contextmanager
from importlib import import_module
from typing import TYPE_CHECKING, Protocol, cast
lazy import json

import pytest

lazy from frit.core.formats.sega.sms import SMSModern
lazy from frit.dat import libretro
lazy from frit.dat.diskcache import INDEX_FILE, DiskCache
lazy from frit.dat.libretro import LibretroFetchError, fetch_database, load_database, lookup_database

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path
    from typing import Final, Self

    from frit.dat.libretro import FetchStage


class _Packer(Protocol):
    def packb(self: Self, value: object, /) -> bytes: ...


_MSGPACK: Final = cast('_Packer', import_module('msgpack'))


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


@pytest.mark.parametrize('url', ('', 'ftp://example.com/db.zip', 'https:///db.zip', 'not-a-url'))
def test_fetch_database_invalid_url(url: str, tmp_path: Path) -> None:
    '''fetch_database MUST reject non-HTTP/HTTPS or malformed URLs.'''
    with pytest.raises(ValueError, match='Invalid libretro database source URL'):
        fetch_database(url, tmp_path / 'lr_db', transport=lambda _: b'')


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


@pytest.mark.parametrize('member', ('../escape.rdb', '/abs/escape.rdb', 'sub/../../escape.rdb'))
def test_fetch_database_unsafe_member(member: str, tmp_path: Path) -> None:
    '''fetch_database MUST reject archive members with path traversal or absolute paths.'''
    archive = _make_zip({member: b'bad'})
    dest = tmp_path / 'lr_db'
    with pytest.raises(LibretroFetchError, match='Unsafe archive member path'):
        fetch_database('https://example.com/db.zip', dest, transport=lambda _: archive)
    assert not dest.exists()


def test_fetch_database_http_redirects_and_errors(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    '''_download_archive MUST follow redirects and report HTTP/network errors.'''
    archive = _make_zip({'Test.rdb': b'data'})
    calls: list[tuple[str, str, str]] = []

    class FakeResponse:
        def __init__(
            self: Self, status: int, reason: str, body: bytes, headers: dict[str, str] | None = None, *, length: int | None = None,
        ) -> None:
            self.status = status
            self.reason = reason
            self._body = io.BytesIO(body)
            self.length = length
            self._headers = headers or {}

        def getheader(self: Self, name: str) -> str | None:
            return self._headers.get(name)

        def read(self: Self, size: int = -1) -> bytes:
            return self._body.read(size)

    responses: list[FakeResponse] = [
        FakeResponse(302, 'Found', b'', {'Location': 'http://mirror.example.com/rdb.zip?v=1'}),
        FakeResponse(200, 'OK', archive),
    ]

    class FakeConn:
        def __init__(self: Self, scheme: str, netloc: str, timeout: float = 0.0) -> None:
            self._scheme = scheme
            self._netloc = netloc

        def request(self: Self, method: str, target: str, headers: dict[str, str] | None = None) -> None:
            calls.append((self._scheme, self._netloc, target))

        def getresponse(self: Self) -> FakeResponse:
            return responses.pop(0)

        def close(self: Self) -> None:
            pass

    monkeypatch.setattr(libretro, 'HTTPSConnection', lambda netloc, timeout=0.0: FakeConn('https', netloc, timeout))
    monkeypatch.setattr(libretro, 'HTTPConnection', lambda netloc, timeout=0.0: FakeConn('http', netloc, timeout))

    dest = tmp_path / 'lr_db'
    extracted = fetch_database('https://example.com/db.zip', dest)
    assert extracted == (dest / 'Test.rdb',)
    assert calls == [('https', 'example.com', '/db.zip'), ('http', 'mirror.example.com', '/rdb.zip?v=1')]

    events: list[tuple[FetchStage, int | None, list[int]]] = []

    @contextmanager
    def progress(stage: FetchStage, total: int | None) -> Iterator[Callable[[int], None]]:
        increments: list[int] = []
        events.append((stage, total, increments))
        yield increments.append

    chunk_size = 64
    monkeypatch.setattr(libretro, '_DOWNLOAD_CHUNK_SIZE', chunk_size)
    expected = [min(chunk_size, len(archive) - offset) for offset in range(0, len(archive), chunk_size)]
    for total in (len(archive), None):
        events.clear()
        responses[:] = [FakeResponse(200, 'OK', archive, length=total)]
        assert fetch_database('https://example.com/db.zip', dest, progress=progress) == extracted
        assert events == [('download', total, expected), ('extract', 1, [1])]

    events.clear()
    responses[:] = [FakeResponse(200, 'OK', archive, length=len(archive) + 1)]
    with pytest.raises(LibretroFetchError, match='1 more expected'):
        fetch_database('https://example.com/db.zip', dest, progress=progress)
    assert events == [('download', len(archive) + 1, expected)]

    # Missing Location header on redirect
    responses[:] = [FakeResponse(301, 'Moved', b'', {})]
    with pytest.raises(LibretroFetchError, match='missing a Location header'):
        fetch_database('https://example.com/db.zip', dest)

    # HTTP error status
    responses[:] = [FakeResponse(404, 'Not Found', b'')]
    with pytest.raises(LibretroFetchError, match='HTTP 404 Not Found'):
        fetch_database('https://example.com/db.zip', dest)

    # Too many redirects
    responses[:] = [FakeResponse(302, 'Found', b'', {'Location': '/loop'}) for _ in range(7)]
    with pytest.raises(LibretroFetchError, match='Too many redirects'):
        fetch_database('https://example.com/db.zip', dest)

    # Network exception
    class ErrorConn(FakeConn):
        def request(self: Self, method: str, target: str, headers: dict[str, str] | None = None) -> None:
            raise OSError('connection refused')

    monkeypatch.setattr(libretro, 'HTTPSConnection', lambda netloc, timeout=0.0: ErrorConn('https', netloc, timeout))
    with pytest.raises(LibretroFetchError, match='connection refused'):
        fetch_database('https://example.com/db.zip', dest)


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

    monkeypatch.setattr(libretro, 'LIBRETRO_RDB_AVAILABLE', False)
    with pytest.raises(LibretroFetchError, match='msgpack'):
        lookup_database(rom, local_db=db_dir)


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
                content = (dest / 'System.rdb').read_bytes()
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
