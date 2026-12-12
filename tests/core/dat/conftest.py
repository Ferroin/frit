# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Shared fixtures for frit.core.dat tests.

   The `test_format` fixture provides a minimal line-based ROM database
   format defined only for these tests, so that the base classes can be
   tested independently of any real database format. A file in the format
   starts with the line `FRITTESTDB`, followed by `key=value` metadata
   lines, `entry|name|parent|serials|support` lines, and
   `item|name|size|hashes|dump status|serial|kind` lines belonging to the
   preceding entry, where `hashes` is a `;`-separated list of `name=value`
   pairs and empty fields are missing values.

   The `memory_database` fixture provides a factory for ROM databases held
   in memory, with the given metadata and entries, for testing code that
   writes databases independently of any format they could be read from.

   The `http_server` fixture provides a local HTTP server, described by
   HTTPServerStub, for testing code that makes web requests without
   external network access.'''

from typing import TYPE_CHECKING
lazy import socket
lazy import threading

lazy from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
lazy from socketserver import TCPServer

import pytest

lazy from frit.core.dat import collection
lazy from frit.core.dat.base import FileDatabase, ROMDatabase
lazy from frit.core.dat.registry import DatabaseRegistry
lazy from frit.core.dat.types import DatabaseEntry, DatabaseMetadata, DumpStatus, EntryItem, ItemKind, SupportStatus, normalize_hashes
lazy from frit.core.types.format import InvalidFormat

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator
    from typing import Final, Self

    from frit.core.types.file import ROBinary

MAGIC: Final = b'FRITTESTDB'


def _lines(file: ROBinary) -> list[str]:
    return file.read().decode('utf-8').splitlines()[1:]


def _entries(lines: list[str]) -> tuple[DatabaseEntry, ...]:
    entries: list[tuple[list[str], list[EntryItem]]] = []

    for line in lines:
        fields = line.split('|')

        if fields[0] == 'entry':
            entries.append((fields[1:], []))
        elif fields[0] == 'item':
            if not entries:
                raise InvalidFormat('Item outside of an entry')

            name, size, hashes, status, serial, kind = fields[1:]
            entries[-1][1].append(EntryItem(
                name=name,
                size=int(size) if size else None,
                hashes=normalize_hashes(dict(pair.split('=', 1) for pair in hashes.split(';') if pair)),
                dump_status=DumpStatus(status) if status else DumpStatus.GOOD,
                serial=serial or None,
                kind=ItemKind(kind) if kind else ItemKind.ROM,
            ))

    return tuple(
        DatabaseEntry(
            name=name,
            items=tuple(items),
            parent=parent or None,
            serials=frozenset(serial for serial in serials.split(',') if serial),
            support=SupportStatus(support) if support else None,
        )
        for (name, parent, serials, support), items in entries
    )


@pytest.fixture
def test_format(monkeypatch: pytest.MonkeyPatch) -> type[FileDatabase]:
    '''Provide the test database format, registered with a fresh registry in place of the global one.'''
    registry = DatabaseRegistry()
    monkeypatch.setattr(collection, 'DATABASE_REGISTRY', registry)

    class TestDatabase(FileDatabase, name='frit test database', id='frit-test-db', file_extensions=frozenset({'.testdb'})):
        __slots__ = ()

        @classmethod
        def _probe(cls: type[TestDatabase], head: bytes) -> bool:
            return head.startswith(MAGIC)

        def _load_metadata(self: Self, file: ROBinary) -> DatabaseMetadata:
            fields = dict(line.split('=', 1) for line in _lines(file) if '=' in line and '|' not in line)
            return DatabaseMetadata(
                name=fields.pop('name', None),
                description=fields.pop('description', None),
                extra=frozendict(fields),
            )

        def _load_entries(self: Self, file: ROBinary) -> tuple[DatabaseEntry, ...]:
            return _entries(_lines(file))

    registry.register(TestDatabase)
    return TestDatabase


type MemoryDatabaseFactory = Callable[..., ROMDatabase]


@pytest.fixture
def memory_database() -> MemoryDatabaseFactory:
    '''Provide a factory for ROM databases held in memory.

       The factory takes the entries of the database, and optionally its
       `metadata` and the `name` it falls back to when its metadata has no
       name.'''
    class MemoryDatabase(ROMDatabase):
        __slots__ = ('__entries', '__fallback', '__metadata')

        def __init__(self: Self, entries: Iterable[DatabaseEntry], metadata: DatabaseMetadata, name: str) -> None:
            self.__entries = tuple(entries)
            self.__metadata = metadata
            self.__fallback = name

        @property
        def metadata(self: Self) -> DatabaseMetadata:
            return self.__metadata

        @property
        def _entries(self: Self) -> tuple[DatabaseEntry, ...]:
            return self.__entries

        @property
        def _fallback_name(self: Self) -> str:
            return self.__fallback

    def factory(
        entries: Iterable[DatabaseEntry] = (), *, metadata: DatabaseMetadata | None = None, name: str = 'memory',
    ) -> ROMDatabase:
        return MemoryDatabase(entries, DatabaseMetadata() if metadata is None else metadata, name)

    return factory


class HTTPServerStub:
    '''A local HTTP/1.1 server returning queued responses.

       Each request is answered with the first response in `responses`, a
       tuple of the status, the headers, and the body, which is removed
       from the queue. Content-Length is set to the length of the body
       unless the headers include it, or omitted if it is given as None,
       and the connection is closed after the body is sent if the body is
       shorter or the length is omitted. Requests are recorded in
       `requests` as tuples of the method, the request target, and the
       headers. `url` is the base URL of the server, and `closed_url` the
       base URL of a port that no server listens on. Connections are
       handled in separate threads, which hold `lock` while they use
       `requests` and `responses`.'''
    __slots__ = ('closed_url', 'lock', 'requests', 'responses', 'url')

    def __init__(self: Self, port: int, closed_port: int) -> None:
        self.url = f'http://127.0.0.1:{port}'
        self.closed_url = f'http://127.0.0.1:{closed_port}'
        self.lock = threading.Lock()
        self.requests: list[tuple[str, str, dict[str, str]]] = []
        self.responses: list[tuple[int, dict[str, str | None], bytes]] = []


@pytest.fixture
def http_server(monkeypatch: pytest.MonkeyPatch) -> Iterator[HTTPServerStub]:
    '''Run an HTTPServerStub for the duration of a test, bypassing any configured proxies.'''
    for name in ('NO_PROXY', 'no_proxy'):
        monkeypatch.setenv(name, '*')

    with socket.socket() as unused:
        unused.bind(('127.0.0.1', 0))
        closed_port = unused.getsockname()[1]

    stub: HTTPServerStub | None = None

    class Handler(BaseHTTPRequestHandler):
        __slots__ = ()

        protocol_version = 'HTTP/1.1'

        def do_GET(self: Self) -> None:  # noqa: N802
            assert stub is not None
            with stub.lock:
                stub.requests.append(('GET', self.path, dict(self.headers)))
                status, headers, body = stub.responses.pop(0)
            self.send_response(status)
            headers = {'Content-Length': str(len(body)), **headers}
            for name, value in headers.items():
                if value is not None:
                    self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)
            length = headers['Content-Length']
            if length is None or int(length) != len(body):
                self.close_connection = True

        def log_message(self: Self, format: str, *args: object) -> None:  # noqa: A002
            pass

    class Server(ThreadingHTTPServer):
        '''A server that does not look up its host name, which can stall for a long time on some CI runners.'''

        def server_bind(self: Self) -> None:
            TCPServer.server_bind(self)
            self.server_name = '127.0.0.1'
            self.server_port = self.socket.getsockname()[1]

    server = Server(('127.0.0.1', 0), Handler)
    # Handler threads may wait on idle keep-alive connections of clients that are not closed, so they are not joined.
    server.daemon_threads = True
    server.block_on_close = False
    stub = HTTPServerStub(server.server_address[1], closed_port)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield stub
    finally:
        server.shutdown()
        thread.join()
        server.server_close()
