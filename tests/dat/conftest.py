# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Shared fixtures for frit.dat tests.

   The `test_format` fixture provides a minimal line-based ROM database
   format defined only for these tests, so that the base classes can be
   tested independently of any real database format. A file in the format
   starts with the line `FRITTESTDB`, followed by `key=value` metadata
   lines, `entry|name|parent|serials|support` lines, and
   `item|name|size|hashes|dump status|serial|kind` lines belonging to the
   preceding entry, where `hashes` is a `;`-separated list of `name=value`
   pairs and empty fields are missing values.'''

from typing import TYPE_CHECKING
lazy import errno
lazy import os

lazy from threading import Lock

import pytest

lazy import frit.dat._filelock as filelock_module

lazy from frit.core.types.format import InvalidFormat
lazy from frit.dat import collection
lazy from frit.dat.base import FileDatabase
lazy from frit.dat.registry import DatabaseRegistry
lazy from frit.dat.types import DatabaseEntry, DatabaseMetadata, DumpStatus, EntryItem, ItemKind, SupportStatus, normalize_hashes

if TYPE_CHECKING:
    from typing import Final, Self

    from frit.core.types.file import ROBinary

MAGIC: Final = b'FRITTESTDB'


class FakeMsvcrt:
    '''Emulates the byte-range locks of msvcrt.locking() on other platforms.

       As on Windows, locks are taken on the bytes from the position of the
       file descriptor, exclude overlapping locks taken through any other
       descriptor of the same file, and fail at once with OSError when they
       cannot be taken.'''
    __slots__ = ('__lock', 'ranges')

    LK_UNLCK: Final = 0
    LK_NBLCK: Final = 2

    def __init__(self: Self) -> None:
        self.__lock = Lock()
        self.ranges: dict[tuple[int, int], list[tuple[int, int, int]]] = {}

    def locking(self: Self, fd: int, mode: int, nbytes: int, /) -> None:
        stat = os.fstat(fd)
        start = os.lseek(fd, 0, os.SEEK_CUR)
        held = (start, start + nbytes, fd)

        with self.__lock:
            ranges = self.ranges.setdefault((stat.st_dev, stat.st_ino), [])

            if mode == self.LK_UNLCK:
                ranges.remove(held)
            elif any(other_start < held[1] and start < other_end for other_start, other_end, _ in ranges):
                raise OSError(errno.EACCES, 'Locked by another handle')
            else:
                ranges.append(held)


@pytest.fixture
def fake_windows(monkeypatch: pytest.MonkeyPatch) -> FakeMsvcrt:
    '''Make frit.dat._filelock take locks as on Windows, with FakeMsvcrt in place of msvcrt.'''
    fake = FakeMsvcrt()
    monkeypatch.setattr(filelock_module, '_windows', lambda: True)
    monkeypatch.setattr(filelock_module, '_msvcrt', lambda: fake)
    return fake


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
