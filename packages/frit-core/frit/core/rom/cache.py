# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''A disk cache for the formats, hashes, and metadata of ROMs, shared by threads and processes.

   The cache is one SQLite database, which holds two kinds of record. A
   selection record says which format, archive member, and patches some
   settings lead to for a path. A content record belongs to data that was
   loaded in one way, and has the hashes and metadata of that data. What
   the keys of the records contain is decided by the users of the cache,
   as are the rules for using a record made with other plugins.

   Looking up a record takes no lock of FRIT's own, unless the database has
   to be created or switched to another journal mode first, and only writes
   the first time that a record is used again. Four files next to each other
   are used, here for a database named `cache-v1.sqlite3`:

   - `cache-v1.sqlite3`: The database, with the journal files of SQLite.
   - `cache-v1.lock`: Locked exclusively for each write.
   - `cache-v1.cleanup`: Locked exclusively by the process that cleans up
     the database, which takes many writes.
   - `cache-v1.users`: Each process holds a shared lock on it while it has
     a connection to the database, so that a damaged database is only
     deleted if no other process uses it.

   Records are removed when the database reaches its size limit. A new
   record has a `mark` of 0, one that was used again a mark of 1, and one
   that was used since the removal last came to it a mark of 2. If more
   than a tenth of the records are new, the oldest of those are removed,
   and parts of their keys are kept in the table `removed`. A record whose
   key is found there counts as used when it is stored again. Otherwise,
   frit.core.sqlite.clock_scan() decides which used records are removed.

   Each write only removes a few records. If the database still reaches
   105% of its limit, such as after the limit was lowered, nothing is
   stored until one process has cleaned it up by the same rules.'''

import logging
import os

from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from functools import lru_cache
from threading import Lock
from typing import TYPE_CHECKING, Literal
from weakref import WeakSet
lazy import json
lazy import sqlite3
lazy import stat
lazy import time

lazy from collections import Counter, deque
lazy from compression import zstd
lazy from contextlib import closing, suppress
lazy from itertools import batched
lazy from pathlib import Path
lazy from threading import Condition

from ..types.exceptions import FRITException
lazy from .hash import IDENTIFIER_HASHES
lazy from .helpers.playlist import PlaylistROM
lazy from ..filelock import FileLock
lazy from ..plugin import ROMInfoCacheAction
lazy from ..registry import FORMAT_REGISTRY
lazy from ..sqlite import clock_scan, connect, get_journal_mode
lazy from ..util import path_fingerprint

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
    from contextlib import AbstractContextManager
    from typing import Any, Final, Self

    from ..types.info import SafeInfoProp
    from ..util import PathDependency

_JSON_ENCODING: Final = 'json'
_ZSTD_ENCODING: Final = 'json-zstd'
_COMPRESSION_LEVEL: Final = 1
_AUTO_MIN_BYTES: Final = 512

_SCHEMA_VERSION: Final = 1
_PAGE_SIZE: Final = 4096
# The most ROMs that one transaction stores or reads, and how many marks are collected before they are saved.
_BATCH: Final = 32
# The most marks that one transaction saves. More than _BATCH only accumulate while the database is busy.
_MARK_BATCH: Final = 1024
# The most ROMs whose results are held in memory while the database is busy.
_MAX_HELD: Final = 10_000
# How long to wait for a lock, in seconds.
_LOCK_TIMEOUT: Final = 5.0
# The most records, and the most rows of metadata, that one transaction looks at to remove entries.
_STEP_LIMIT: Final = 2048
# How many of them are looked at between checks of the size.
_SCAN_ROWS: Final = 64
# How long a cleanup writes before it commits, and how long it then waits so that others can write, in seconds.
_CLEANUP_COMMIT: Final = 0.25
_CLEANUP_PAUSE: Final = 0.05
# The size of the write-ahead log above which a cleanup empties it.
_MAX_LOG_SIZE: Final = 32 << 20
# How many records are checked at once when pruning.
_PRUNE_BATCH: Final = 1024
# How much of a key is remembered after its record was removed.
_REMEMBERED_BYTES: Final = 8
# An estimate of what a row of metadata takes in addition to its values, including its index entry and unused space on its page.
_METADATA_OVERHEAD: Final = 160

_SELECTION: Final = 0
_CONTENT: Final = 1

_SCHEMA: Final = (
    '''CREATE TABLE environment (
        id INTEGER PRIMARY KEY, selection_signature TEXT NOT NULL, content_signature TEXT NOT NULL, plugins TEXT NOT NULL,
        version TEXT NOT NULL, UNIQUE (selection_signature, content_signature, plugins, version)
    )''',
    # AUTOINCREMENT keeps new records behind all others, and marks that are saved late from reaching another record.
    '''CREATE TABLE record (
        id INTEGER PRIMARY KEY AUTOINCREMENT, key BLOB NOT NULL UNIQUE, kind INTEGER NOT NULL, mark INTEGER NOT NULL,
        environment INTEGER NOT NULL, path BLOB NOT NULL, dependencies BLOB NOT NULL, format TEXT NOT NULL,
        member BLOB, match_level INTEGER, patches TEXT
    )''',
    '''CREATE TABLE hash (
        content INTEGER NOT NULL, view TEXT NOT NULL, algorithm TEXT NOT NULL, value BLOB, valid INTEGER,
        PRIMARY KEY (content, view, algorithm)
    ) WITHOUT ROWID''',
    '''CREATE TABLE metadata (
        id INTEGER PRIMARY KEY, content INTEGER NOT NULL, variant BLOB NOT NULL, mark INTEGER NOT NULL, environment INTEGER NOT NULL,
        dependencies BLOB NOT NULL, encoding TEXT NOT NULL, report BLOB NOT NULL, UNIQUE (content, variant)
    )''',
    'CREATE TABLE removed (id INTEGER PRIMARY KEY, key BLOB NOT NULL UNIQUE)',
    'CREATE TABLE state (name TEXT PRIMARY KEY, value INTEGER NOT NULL) WITHOUT ROWID',
)
_TABLES: Final = frozenset({'environment', 'record', 'hash', 'metadata', 'removed', 'state'})

_SELECT_RECORD: Final = '''
    SELECT r.id, r.kind, r.mark, r.path, r.dependencies, r.format, r.member, r.match_level, r.patches, r.environment,
        e.selection_signature, e.content_signature, e.plugins, e.version
    FROM record AS r LEFT JOIN environment AS e ON e.id = r.environment WHERE r.key = ?
'''
_SELECT_RECORD_BY_ID: Final = '''
    SELECT r.id, r.kind, r.mark, r.path, r.dependencies, r.format, r.member, r.match_level, r.patches, r.environment,
        e.selection_signature, e.content_signature, e.plugins, e.version
    FROM record AS r LEFT JOIN environment AS e ON e.id = r.environment WHERE r.id = ?
'''
_SELECT_HASHES: Final = 'SELECT view, algorithm, value, valid FROM hash WHERE content = ?'
_SELECT_METADATA: Final = '''
    SELECT m.id, m.mark, m.dependencies, m.encoding, m.report, e.selection_signature, e.content_signature, e.plugins, e.version
    FROM metadata AS m LEFT JOIN environment AS e ON e.id = m.environment WHERE m.content = ? AND m.variant = ?
'''
_SELECT_METADATA_BY_ID: Final = '''
    SELECT m.id, m.mark, m.dependencies, m.encoding, m.report, e.selection_signature, e.content_signature, e.plugins, e.version
    FROM metadata AS m LEFT JOIN environment AS e ON e.id = m.environment WHERE m.id = ?
'''

_SELECT_RECORD_BATCH: Final = '''
    SELECT r.id, r.kind, r.mark, r.path, r.dependencies, r.format, r.member, r.match_level, r.patches, r.environment,
        e.selection_signature, e.content_signature, e.plugins, e.version
    FROM record AS r LEFT JOIN environment AS e ON e.id = r.environment WHERE r.id > ? ORDER BY r.id LIMIT ?
'''
_SELECT_METADATA_OF_RECORD: Final = '''
    SELECT m.id, m.mark, m.dependencies, m.encoding, m.report, e.selection_signature, e.content_signature, e.plugins, e.version
    FROM metadata AS m LEFT JOIN environment AS e ON e.id = m.environment WHERE m.content = ?
'''

_LOGGER: Final = logging.getLogger(__name__)

type ROMInfoCompression = Literal['auto', 'always', 'never']
type RecordKind = Literal['selection', 'content', 'metadata']

# The inode, mode, size, and modification time of a file, or None if it does not exist.
type _State = tuple[int, int, int, int] | None
type _States = dict[str, _State]
# The table and id of a row.
type _RowID = tuple[Literal['record', 'metadata'], int]


@dataclass(frozen=True, kw_only=True, slots=True)
class RecordEnvironment:
    '''What a record depends on, other than the files it was made from and what is part of its key.'''
    selection_signature: str
    '''Identifies everything that can change which format, archive member, or patches are found.'''
    content_signature: str
    '''Identifies everything that can change the hashes or metadata of a ROM whose format is known.'''
    plugins: frozendict[str, str]
    '''The versions of the plugins, which are not part of the signatures.'''
    version: str
    '''The version of FRIT.'''


@dataclass(frozen=True, kw_only=True, slots=True)
class HashValue:
    '''A hash of a view of a ROM, or a checksum that a container records about its own data.'''
    view: str
    '''What was hashed: `rom` for the whole ROM and its identifiers, `rom/components/NAME` for a component, and
       `container/NAME` for a checksum of the container. Other views that are matched against DATs start with `match/`.
       If it is not at the top level of the ROM, its location comes first, as in `parts/1/rom`.'''
    algorithm: str
    value: str | None
    '''The value, or None if the hash does not apply to the view.'''
    size: int | None = None
    '''The number of bytes hashed, or None for a value already accepted by the cache.'''
    valid: bool | None = None
    '''Whether the checksum of a container is right, or None if this is not known.'''


@dataclass(frozen=True, kw_only=True, slots=True)
class Selection:
    '''The format, archive member, and patches that some settings lead to for a path.'''
    format_id: str
    member: str | None
    match_level: int | None
    '''How well the format matches, or None if it is not known.'''
    patches: tuple[tuple[Path, str], ...]
    '''The path and format of each patch, in the order they are applied.'''


@dataclass(frozen=True, kw_only=True, slots=True)
class LookupRequest:
    '''What to look up for one ROM.'''
    path: Path
    '''The path of the file, or of the archive that holds it. Symbolic links in it are not followed.'''
    selection_key: bytes | None
    '''The key of the selection record, or None to only look up the content record.'''
    content_key: bytes | Callable[[Selection], bytes]
    '''The key of the content record, or a function that returns it for the selection that was found.

       The function is called while the database is being read, so it must
       be fast. It may be called with a selection that turns out to be out
       of date. A function requires a `selection_key`.'''
    variant: bytes | None = None
    '''Identifies what changes the metadata but not the data. The metadata is only looked up if this is given.'''


@dataclass(frozen=True, kw_only=True, slots=True)
class LookupResult:
    '''What was found for a LookupRequest. Parts that are missing, out of date, or damaged are left out.'''
    selection: Selection | None = None
    hashes: tuple[HashValue, ...] = ()
    report: SafeInfoProp | None = None


@dataclass(frozen=True, kw_only=True, slots=True)
class ROMResult:
    '''The results of loading a ROM.

       Each group of dependencies has the state that its files had before
       they were read, as recorded by frit.core.util.track_path_dependencies().'''
    path: Path
    '''The path as in LookupRequest.'''
    environment: RecordEnvironment
    format_id: str
    content_key: bytes
    dependencies: tuple[PathDependency, ...]
    '''The files that the hashes depend on.'''
    hashes: tuple[HashValue, ...] = ()
    selection_key: bytes | None = None
    '''The key of the selection record, or None if the next detection could give another result.'''
    selection: Selection | None = None
    selection_dependencies: tuple[PathDependency, ...] = ()
    '''The files that the choice of the format, archive member, and patches depends on.'''
    variant: bytes | None = None
    report: SafeInfoProp | None = None
    '''The metadata, which is only stored if `variant` is given too.'''
    report_dependencies: tuple[PathDependency, ...] = ()
    '''The files that the metadata depends on.'''


@dataclass(frozen=True, kw_only=True, slots=True)
class ROMCacheStats:
    '''The number of entries of each kind in a cache, and its size in bytes.'''
    selection: int
    content: int
    metadata: int
    size: int
    '''The size of the parts of the database that are in use, which is compared with the limit.'''
    file_size: int
    '''The size of the database and its write-ahead log on the disk.'''
    max_size: int
    '''The limit.'''


@dataclass(frozen=True, kw_only=True, slots=True)
class ROMCachePruneResult:
    '''How many entries of each kind ROMDiskCache.prune() has removed, and what this achieved.'''
    selection: int
    content: int
    metadata: int
    freed: int
    '''By how many bytes `file_size` has become smaller.'''
    compacted: bool
    '''Whether unused space was returned to the filesystem, which something else that uses the database can prevent.'''


type EnvironmentCheck = Callable[[RecordEnvironment, RecordKind, str], ROMInfoCacheAction]


class _Busy(FRITException):
    '''A lock could not be acquired in time.'''


class _Damaged(FRITException):
    '''The database does not have the expected tables.'''


class _InUse(FRITException):
    '''A damaged database cannot be replaced, as something else uses it.'''


@dataclass(frozen=True, kw_only=True, slots=True)
class _Record:
    '''A decoded row of the table `record`.'''
    id: int
    mark: int
    environment_id: int
    environment: RecordEnvironment
    path: bytes
    states: _States
    format_id: str
    selection: Selection | None


@dataclass(frozen=True, kw_only=True, slots=True)
class _Metadata:
    '''A decoded row of the table `metadata`.'''
    id: int
    mark: int
    environment: RecordEnvironment
    states: _States
    report: SafeInfoProp


@dataclass(frozen=True, kw_only=True, slots=True)
class _Found:
    '''The records read for a request, before checking whether they are out of date.'''
    selection: _Record | None = None
    content: _Record | None = None
    hashes: tuple[HashValue, ...] = ()
    metadata: _Metadata | None = None


@dataclass(frozen=True, kw_only=True, slots=True)
class _Prepared:
    '''A result that is ready to be written.'''
    environment: tuple[str, str, str, str]
    path: bytes
    selection_key: bytes | None
    selection: Selection | None
    selection_dependencies: str | bytes
    content_key: bytes | None
    '''The key of the content record, or None if there is nothing to store for it.'''
    format_id: str
    states: _States
    '''The files that the content record depends on.'''
    hashes: tuple[tuple[str, str, str | bytes | None, bool | None], ...]
    metadata: tuple[bytes, str | bytes, str, str | bytes] | None
    '''The variant, dependencies, encoding, and report.'''


@dataclass(frozen=True, kw_only=True, slots=True)
class _Batch:
    '''What one transaction writes, and the generation of the database that the ids belong to.'''
    generation: int
    results: list[_Prepared] = field(default_factory=list)
    marks: list[_RowID] = field(default_factory=list)
    damaged: list[_RowID] = field(default_factory=list)


@dataclass(kw_only=True, slots=True)
class _Passes:
    '''Counts how often a cleanup went through a table without removing anything. Instances MUST NOT be shared between threads.'''
    whole: bool = False
    '''Whether the current pass covers the whole table. The first one only covers the rest of the round that CLOCK is in.'''
    removed: bool = False
    '''Whether the current pass has removed something.'''
    idle: int = 0
    '''How many whole passes in a row have removed nothing.'''

    def end(self: Self) -> None:
        if self.removed:
            self.idle = 0
        elif self.whole:
            self.idle += 1
        self.whole, self.removed = True, False


@dataclass(kw_only=True, slots=True)
class _Cleanup:
    '''The progress of a cleanup in this process. Instances MUST NOT be shared between threads.'''
    records: _Passes = field(default_factory=_Passes)
    metadata: _Passes = field(default_factory=_Passes)
    done: bool = False
    reached: bool = True
    '''Whether the size ended up below the one at which a cleanup starts.'''


def _dump(value: object) -> str:
    return json.dumps(value, separators=(',', ':'))


def _pack_report(value: SafeInfoProp) -> SafeInfoProp:
    '''Escape integer keys without conflating them with strings in JSON objects.'''
    match value:
        case dict():
            return {
                f'~{key}' if isinstance(key, int) or key.startswith('~') else key: _pack_report(item)
                for key, item in value.items()
            }
        case list():
            return [_pack_report(item) for item in value]
        case _:
            return value


def _unpack_report(value: SafeInfoProp) -> SafeInfoProp:
    match value:
        case dict():
            return {
                key[1:] if key.startswith('~~') else int(key[1:]) if key.startswith('~') else key: _unpack_report(item)
                for key, item in value.items() if isinstance(key, str)
            }
        case list():
            return [_unpack_report(item) for item in value]
        case _:
            return value


def _encode_report(report: SafeInfoProp, compression: ROMInfoCompression) -> tuple[str, str | bytes]:
    text = _dump(_pack_report(report))
    if compression == 'never':
        return _JSON_ENCODING, text
    data = text.encode()
    if compression == 'auto' and len(data) <= _AUTO_MIN_BYTES:
        return _JSON_ENCODING, text
    compressed = zstd.compress(data, level=_COMPRESSION_LEVEL)
    # Compare exactly, so a saving of precisely one percent qualifies.
    if compression == 'always' or len(compressed) * 100 <= len(data) * 99:
        return _ZSTD_ENCODING, compressed
    return _JSON_ENCODING, text


def _decode_report(encoding: str, data: str | bytes) -> SafeInfoProp:
    if encoding == _JSON_ENCODING and isinstance(data, str):
        text = data
    elif encoding == _ZSTD_ENCODING and isinstance(data, bytes):
        try:
            text = zstd.decompress(data).decode()
        except zstd.ZstdError as error:
            raise ValueError('Invalid Zstd ROM report') from error
    else:
        raise ValueError('Unsupported ROM report encoding')
    report = _unpack_report(json.loads(text))
    if not isinstance(report, dict):
        raise ValueError('Invalid ROM report')
    return report


def _encode_text(value: str) -> bytes:
    '''Encode a path or the name of an archive member, which can have lone surrogates that a TEXT value cannot hold.'''
    return value.encode('utf-8', 'surrogatepass')


def _decode_text(value: object) -> str:
    if not isinstance(value, bytes):
        raise ValueError('Invalid text in the ROM cache')
    return value.decode('utf-8', 'surrogatepass')


def _text_factory(value: bytes) -> str:
    '''Read TEXT values without raising an error for invalid ones, so that the checks of the values find them.'''
    return value.decode('utf-8', 'surrogateescape')


def _valid_path(value: object) -> str:
    if not isinstance(value, str) or '\0' in value or not os.path.isabs(value):
        raise ValueError('Invalid path in the ROM cache')
    return value


def _pack_states(states: Mapping[str, _State]) -> str | bytes:
    '''Encode the states of files as JSON, or as bytes with Zstd if that is smaller.'''
    text = _dump(sorted(states.items(), key=lambda item: item[0]))
    compressed = zstd.compress(text.encode(), level=_COMPRESSION_LEVEL)
    return compressed if len(compressed) < len(text) else text


def _load_list(text: str) -> list[Any]:
    '''Decode a JSON array. Other empty values would look like an empty one if they were not refused.'''
    values = json.loads(text)
    if not isinstance(values, list):
        raise ValueError('Invalid list in the ROM cache')
    return values


def _unpack_states(data: object) -> _States:
    if isinstance(data, bytes):
        try:
            data = zstd.decompress(data).decode()
        except zstd.ZstdError as error:
            raise ValueError('Invalid Zstd dependencies in the ROM cache') from error
    if not isinstance(data, str):
        raise ValueError('Invalid dependencies in the ROM cache')
    result: _States = {}
    for path, state in _load_list(data):
        if state is not None:
            inode, mode, size, mtime = state
            if any(type(value) is not int for value in state):
                raise ValueError('Invalid file state in the ROM cache')
            state = (inode, mode, size, mtime)
        result[_valid_path(path)] = state
    return result


def _recorded_states(dependencies: Iterable[PathDependency]) -> _States | None:
    '''Return the states of the files among recorded dependencies, or None if a file was seen in two states.

       A path in an archive stands for the archive. A path whose nearest
       existing ancestor is a directory does not exist, whatever the state
       of that directory is.'''
    result: _States = {}
    for path, fingerprint in dependencies:
        state: _State = None
        if fingerprint is not None and (fingerprint[0] == path or not stat.S_ISDIR(fingerprint[3])):
            path = fingerprint[0]
            state = fingerprint[2:]
        if result.setdefault(str(path.absolute()), state) != state:
            return None
    return result


def _current_state(path: str) -> _State:
    '''Return the state of a file as _recorded_states() does.

       If the path now leads into an archive, this is the state of the
       archive, which is not that of any state recorded for the path.'''
    try:
        status = os.stat(path)
    except OSError as error:
        # Usually, the directory exists and the file does not. Windows uses another code if a directory in the path is missing.
        if isinstance(error, FileNotFoundError) and getattr(error, 'winerror', None) in (None, 2):
            return None
    else:
        # The status of directories needs the special handling that path_fingerprint() has on Windows.
        if not stat.S_ISDIR(status.st_mode):
            return (status.st_ino, status.st_mode, status.st_size, status.st_mtime_ns)

    fingerprint = path_fingerprint(Path(path))
    if fingerprint is None or (fingerprint[0] != Path(path) and stat.S_ISDIR(fingerprint[3])):
        return None
    return fingerprint[2:]


def _unchanged(states: Mapping[str, _State], known: _States) -> bool:
    '''Return whether files still have the given states, adding the states of those that are looked at to `known`.'''
    for path, state in states.items():
        if path not in known:
            known[path] = _current_state(path)
        if known[path] != state:
            return False
    return True


def _file_size(path: Path) -> int:
    '''Return the size of a file, or 0 if it does not exist.'''
    try:
        return path.stat().st_size
    except FileNotFoundError:
        return 0


def _has_entries(directory: str) -> bool:
    '''Return whether a directory exists and is not empty. The directory where a drive is mounted is empty without the drive.'''
    try:
        with os.scandir(directory) as entries:
            return next(entries, None) is not None
    except OSError:
        return False


def _is_deleted(path: str, occupied: dict[str, bool]) -> bool:
    '''Return whether a missing file was deleted, and is not just on a drive that is not connected or cannot be read.

       `occupied` keeps the results of _has_entries() for the directories
       that were looked at.'''
    try:
        os.stat(path)
    except (FileNotFoundError, NotADirectoryError):
        # A link can lead to a drive that is not connected.
        directory = os.path.dirname(os.path.realpath(path))
        if directory not in occupied:
            occupied[directory] = _has_entries(directory)
        return occupied[directory]
    except OSError:
        pass
    # The file cannot be read, or exists again.
    return False


def _is_outdated(states: Mapping[str, _State], known: _States, occupied: dict[str, bool]) -> bool:
    '''Return whether pruning drops an entry, because one of its files has changed, was deleted, or did not exist before.

       `known` is used as in _unchanged(), and `occupied` as in
       _is_deleted().'''
    for path, state in states.items():
        if path not in known:
            known[path] = _current_state(path)
        current = known[path]
        if current == state:
            continue
        if current is None:
            if _is_deleted(path, occupied):
                return True
        # A directory that is empty now can also be one where a drive was mounted.
        elif state is None or not stat.S_ISDIR(current[1]) or _has_entries(path):
            return True
    return False


@lru_cache(maxsize=64)
def _decode_environment(selection: object, content: object, plugins: object, version: object) -> RecordEnvironment:
    '''Decode the columns of the table `environment`. Few are in use at once, and most records share one.'''
    if not (isinstance(selection, str) and isinstance(content, str) and isinstance(plugins, str) and isinstance(version, str)):
        raise ValueError('Invalid environment in the ROM cache')
    versions = json.loads(plugins)
    if not isinstance(versions, dict) or any(not isinstance(value, str) for value in versions.values()):
        raise ValueError('Invalid plugin versions in the ROM cache')
    return RecordEnvironment(
        selection_signature=selection, content_signature=content, plugins=frozendict(versions), version=version,
    )


def _decode_record(row: Sequence[object], kind: int) -> _Record:
    '''Decode a row read with _SELECT_RECORD. Raises one of _INVALID if it is damaged or of another kind.'''
    record, stored_kind, mark, path, dependencies, format_id, member, match_level, patches, environment, *columns = row
    if stored_kind != kind or type(record) is not int or type(environment) is not int:
        raise ValueError('Invalid record in the ROM cache')
    # CLOCK never removes a row with another mark.
    if type(mark) is not int or mark not in (0, 1, 2):
        raise ValueError('Invalid mark in the ROM cache')
    if not isinstance(path, bytes) or not isinstance(format_id, str):
        raise ValueError('Invalid path or format in the ROM cache')
    selection = None
    if kind == _SELECTION:
        if not isinstance(patches, str) or (match_level is not None and type(match_level) is not int):
            raise ValueError('Invalid selection in the ROM cache')
        applied = []
        for patch, patch_format in _load_list(patches):
            if not isinstance(patch_format, str):
                raise ValueError('Invalid patch in the ROM cache')
            applied.append((Path(_valid_path(patch)), patch_format))
        selection = Selection(
            format_id=format_id, member=None if member is None else _decode_text(member), match_level=match_level, patches=tuple(applied),
        )
    elif (member, match_level, patches) != (None, None, None):
        raise ValueError('Invalid content record in the ROM cache')
    return _Record(
        id=record, mark=mark, environment_id=environment, environment=_decode_environment(*columns), path=path,
        states=_unpack_states(dependencies), format_id=format_id, selection=selection,
    )


def _decode_metadata(row: Sequence[object]) -> _Metadata:
    '''Decode a row read with _SELECT_METADATA. Raises one of _INVALID if it is damaged.'''
    metadata, mark, dependencies, encoding, report, *columns = row
    if type(metadata) is not int or not isinstance(encoding, str) or not isinstance(report, (str, bytes)):
        raise ValueError('Invalid metadata in the ROM cache')
    # Metadata is never new.
    if type(mark) is not int or mark not in (1, 2):
        raise ValueError('Invalid mark in the ROM cache')
    return _Metadata(
        id=metadata, mark=mark, environment=_decode_environment(*columns), states=_unpack_states(dependencies),
        report=_decode_report(encoding, report),
    )


def _encode_hash(value: str | None) -> str | bytes | None:
    '''Store lowercase hexadecimal values in binary, and all others, such as those of libretro, as text.'''
    if value is None:
        return None
    try:
        data = bytes.fromhex(value)
    except ValueError:
        return value
    return data if data.hex() == value else value


def _decode_hash(row: Sequence[object]) -> HashValue:
    '''Decode a row read with _SELECT_HASHES. Raises one of _INVALID if it is damaged.'''
    view, algorithm, value, valid = row
    if not isinstance(view, str) or not isinstance(algorithm, str) or valid not in (None, 0, 1):
        raise ValueError('Invalid hash in the ROM cache')
    if isinstance(value, bytes):
        value = value.hex()
    elif value is not None and not isinstance(value, str):
        raise ValueError('Invalid hash value in the ROM cache')
    return HashValue(view=view, algorithm=algorithm, value=value, valid=None if valid is None else bool(valid))


def _read_content(db: sqlite3.Connection, row: Sequence[object]) -> tuple[_Record, tuple[HashValue, ...]]:
    '''Decode a content record with its hashes, which are only used together.'''
    record = _decode_record(row, _CONTENT)
    return record, tuple(map(_decode_hash, db.execute(_SELECT_HASHES, (record.id,))))


def _is_container_view(view: str) -> bool:
    '''Return whether a view is a checksum of a container, and not a component whose name looks like one.'''
    for part in view.split('/'):
        if part == 'container':
            return True
        if part in ('rom', 'match'):
            return False
    return False


def is_playlist(format_id: str) -> bool:
    '''Return whether the identifiers of a ROM format are those of the first entry of a playlist.'''
    rom_format = FORMAT_REGISTRY.formats.get(format_id)
    return rom_format is not None and issubclass(rom_format, PlaylistROM)


def _is_busy(error: BaseException) -> bool:
    '''Return whether an error only means that something else uses the database.'''
    if isinstance(error, _Busy):
        return True
    # The low byte of an extended error code is the primary one. Errors that do not come from SQLite have none.
    code = getattr(error, 'sqlite_errorcode', 0) & 0xFF
    return isinstance(error, sqlite3.Error) and code in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)


def _is_damage(error: BaseException) -> bool:
    '''Return whether an error means that the database is damaged.

       The statements are fixed, so SQLITE_ERROR means that the tables are
       not the expected ones.'''
    if isinstance(error, _Damaged):
        return True
    code = getattr(error, 'sqlite_errorcode', 0) & 0xFF
    return isinstance(error, sqlite3.Error) and code in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB, sqlite3.SQLITE_ERROR)


def _check_database(path: Path) -> bool:
    '''Return whether the database at `path` is damaged, reading all of it.'''
    try:
        with closing(connect(path, read_only=True)) as db:
            version = db.execute('PRAGMA user_version').fetchone()[0]
            tables = {name for name, in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            result: object = db.execute('PRAGMA quick_check(1)').fetchone()[0]
            return version != _SCHEMA_VERSION or not tables >= _TABLES or result != 'ok'
    except sqlite3.Error as error:
        if _is_damage(error):
            return True
        raise


# What decoding a damaged value can raise. RuntimeError includes the RecursionError of deeply nested JSON.
_INVALID: Final = (ValueError, TypeError, RuntimeError, OverflowError)


def _over(size: int, limit: int, removing: bool) -> bool:
    '''Return whether to remove entries, which starts at the limit and ends below 95% of it.'''
    return size >= limit or (removing and size * 100 >= limit * 95)


def _oversized(size: int, limit: int) -> bool:
    '''Return whether a cleanup is needed, which is the case from 105% of the limit on.'''
    return size * 100 >= limit * 105


def _used_size(db: sqlite3.Connection) -> int:
    '''Return the size of the pages in use, which SQLite knows without reading the tables.'''
    pages, = db.execute('PRAGMA page_count').fetchone()
    free, = db.execute('PRAGMA freelist_count').fetchone()
    size, = db.execute('PRAGMA page_size').fetchone()
    return int((pages - free) * size)


class _Counters:
    '''The values in the table `state`, which are written back at the end of a transaction.

       Instances MUST NOT be shared between threads.'''
    __slots__ = (
        '__saved', 'cleaning', 'clock_end', 'clock_position', 'metadata_end', 'metadata_position', 'metadata_removing',
        'metadata_size', 'new_position', 'new_records', 'records', 'remembered', 'removing',
    )

    NAMES: Final = (
        'cleaning', 'clock_end', 'clock_position', 'metadata_end', 'metadata_position', 'metadata_removing', 'metadata_size',
        'new_position', 'new_records', 'records', 'remembered', 'removing',
    )

    cleaning: int
    clock_end: int
    clock_position: int
    metadata_end: int
    metadata_position: int
    metadata_removing: int
    metadata_size: int
    new_position: int
    new_records: int
    records: int
    remembered: int
    removing: int

    def __init__(self: Self, db: sqlite3.Connection) -> None:
        self.__saved = {name: value for name, value in db.execute('SELECT name, value FROM state') if type(value) is int and value >= 0}
        for name in self.NAMES:
            setattr(self, name, self.__saved.get(name, 0))

    def save(self: Self, db: sqlite3.Connection) -> None:
        # A value below 0 can only come from a damaged one. Counting starts at 0 again in this case.
        values = {name: max(0, getattr(self, name)) for name in self.NAMES}
        db.executemany(
            'INSERT OR REPLACE INTO state (name, value) VALUES (?, ?)',
            [(name, value) for name, value in values.items() if value != self.__saved.get(name)],
        ).close()


class _Transaction:
    '''The changes that one transaction makes to the tables. Instances MUST NOT be shared between threads.'''
    __slots__ = ('__check', '__counters', '__db', '__environments', '__removed')

    def __init__(self: Self, db: sqlite3.Connection, check: EnvironmentCheck, removed: Counter[RecordKind]) -> None:
        self.__db = db
        # Counts the entries of each kind that are deleted.
        self.__removed = removed
        self.__check = check
        self.__counters = _Counters(db)
        self.__environments: dict[tuple[str, str, str, str], int] = {}

    def finish(self: Self) -> None:
        self.__counters.save(self.__db)

    def mark(self: Self, rows: Iterable[_RowID]) -> None:
        '''Mark rows as used since the removal last came to them.'''
        rows = tuple(rows)
        records = [(row,) for table, row in rows if table == 'record']
        metadata = [(row,) for table, row in rows if table == 'metadata']
        self.__counters.new_records -= self.__db.executemany('UPDATE record SET mark = 2 WHERE id = ? AND mark = 0', records).rowcount
        self.__db.executemany('UPDATE record SET mark = 2 WHERE id = ? AND mark = 1', records).close()
        self.__db.executemany('UPDATE metadata SET mark = 2 WHERE id = ? AND mark = 1', metadata).close()

    def drop_damaged(self: Self, table: Literal['record', 'metadata'], row_id: int) -> None:
        '''Delete a row that was found to be damaged, unless another process has replaced it since.'''
        row = self.__db.execute(_SELECT_RECORD_BY_ID if table == 'record' else _SELECT_METADATA_BY_ID, (row_id,)).fetchone()
        if row is None:
            return
        try:
            if table == 'metadata':
                _decode_metadata(row)
            elif row[1] == _CONTENT:
                _read_content(self.__db, row)
            else:
                _decode_record(row, _SELECTION)
        except _INVALID:
            if table == 'record':
                self.__delete_record(row_id)
            else:
                self.__delete_metadata('id', row_id)

    def drop_outdated(self: Self, table: Literal['record', 'metadata'], row_id: int, dependencies: object) -> None:
        '''Delete a row whose files have changed, unless another process has changed its dependencies since they were read.'''
        if table == 'record':
            row = self.__db.execute('SELECT dependencies FROM record WHERE id = ?', (row_id,)).fetchone()
            if row == (dependencies,):
                self.__delete_record(row_id)
        else:
            row = self.__db.execute('SELECT dependencies FROM metadata WHERE id = ?', (row_id,)).fetchone()
            if row == (dependencies,):
                self.__delete_metadata('id', row_id)

    def drop_unused_environments(self: Self) -> None:
        self.__db.execute('''
            DELETE FROM environment WHERE id NOT IN (SELECT environment FROM record UNION SELECT environment FROM metadata)
        ''').close()

    def __delete_metadata(self: Self, column: Literal['id', 'content'], value: int) -> None:
        select, delete = {
            'id': (
                'SELECT length(dependencies) + length(encoding) + length(report) + length(variant) FROM metadata WHERE id = ?',
                'DELETE FROM metadata WHERE id = ?',
            ),
            'content': (
                'SELECT length(dependencies) + length(encoding) + length(report) + length(variant) FROM metadata WHERE content = ?',
                'DELETE FROM metadata WHERE content = ?',
            ),
        }[column]
        rows = self.__db.execute(select, (value,)).fetchall()
        if rows:
            self.__counters.metadata_size -= sum(size + _METADATA_OVERHEAD for size, in rows)
            self.__removed['metadata'] += len(rows)
            self.__db.execute(delete, (value,)).close()

    def __delete_record(self: Self, record: int) -> None:
        '''Delete a record with everything that belongs to it.'''
        kind, mark = self.__db.execute('SELECT kind, mark FROM record WHERE id = ?', (record,)).fetchone()
        self.__delete_metadata('content', record)
        self.__db.execute('DELETE FROM hash WHERE content = ?', (record,)).close()
        self.__db.execute('DELETE FROM record WHERE id = ?', (record,)).close()
        self.__removed['selection' if kind == _SELECTION else 'content'] += 1
        self.__counters.records -= 1
        if mark == 0:
            self.__counters.new_records -= 1

    def __environment(self: Self, values: tuple[str, str, str, str]) -> int:
        '''Return the id of an environment, adding it if it is not stored.'''
        if values not in self.__environments:
            self.__db.execute(
                'INSERT OR IGNORE INTO environment (selection_signature, content_signature, plugins, version) VALUES (?, ?, ?, ?)', values,
            ).close()
            self.__environments[values], = self.__db.execute('''
                SELECT id FROM environment WHERE selection_signature = ? AND content_signature = ? AND plugins = ? AND version = ?
            ''', values).fetchone()
        return self.__environments[values]

    def __usable(self: Self, record: _Record, kind: RecordKind, path: bytes, known: _States) -> bool:
        '''Return whether a stored record is not out of date, so that a new result can be added to it.'''
        return (
            record.path == path and _unchanged(record.states, known)
            and self.__check(record.environment, kind, record.format_id) is not ROMInfoCacheAction.REFRESH_ALL
        )

    def __insert(self: Self, key: bytes, kind: int, values: tuple[object, ...]) -> int:
        '''Add a record, which counts as used if its key is remembered.'''
        remembered = self.__db.execute('DELETE FROM removed WHERE key = ?', (key[:_REMEMBERED_BYTES],)).rowcount
        cursor = self.__db.execute('''
            INSERT INTO record (key, kind, mark, environment, path, dependencies, format, member, match_level, patches)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (key, kind, 1 if remembered else 0, *values))
        self.__counters.remembered -= remembered
        self.__counters.records += 1
        self.__counters.new_records += 0 if remembered else 1
        assert cursor.lastrowid is not None
        return cursor.lastrowid

    def __existing(self: Self, key: bytes, kind: int) -> _Record | None:
        '''Read the record with a key. If it is damaged, it is deleted.'''
        row = self.__db.execute(_SELECT_RECORD, (key,)).fetchone()
        if row is None:
            return None
        try:
            return _decode_record(row, kind)
        except _INVALID:
            self.__delete_record(row[0])
            return None

    def store(self: Self, result: _Prepared) -> None:
        '''Store the results of loading a ROM.'''
        environment = self.__environment(result.environment)
        if result.selection is not None and result.selection_key is not None:
            self.__store_selection(result, environment, result.selection_key, result.selection)
        if result.content_key is not None:
            content = self.__store_content(result, environment, result.content_key)
            if result.metadata is not None:
                self.__store_metadata(content, environment, *result.metadata)

    def __store_selection(self: Self, result: _Prepared, environment: int, key: bytes, selection: Selection) -> None:
        old = self.__existing(key, _SELECTION)
        level = selection.match_level
        if old is not None and old.selection is not None and level is None and old.selection.match_level is not None:
            # A command that does not know the match level must not remove what another one found.
            same = (old.selection.format_id, old.selection.member, old.selection.patches) == (
                selection.format_id, selection.member, selection.patches,
            )
            if same and self.__usable(old, 'selection', result.path, {}):
                level = old.selection.match_level
        values = (
            environment, result.path, result.selection_dependencies, selection.format_id,
            None if selection.member is None else _encode_text(selection.member), level,
            _dump([(str(path), patch_format) for path, patch_format in selection.patches]),
        )
        if old is None:
            self.__insert(key, _SELECTION, values)
        else:
            # The condition avoids writing the page if nothing has changed.
            self.__db.execute('''
                UPDATE record SET environment = ?1, path = ?2, dependencies = ?3, format = ?4, member = ?5, match_level = ?6, patches = ?7
                WHERE id = ?8
                    AND (environment, path, dependencies, format, member, match_level, patches) IS NOT (?1, ?2, ?3, ?4, ?5, ?6, ?7)
            ''', (*values, old.id)).close()

    def __store_content(self: Self, result: _Prepared, environment: int, key: bytes) -> int:
        old = self.__existing(key, _CONTENT)
        states = result.states
        if old is None:
            content = self.__insert(key, _CONTENT, (environment, result.path, _pack_states(states), result.format_id, None, None, None))
        else:
            content = old.id
            if self.__usable(old, 'content', result.path, dict(states)):
                # Hashes that were already stored may depend on files that the new ones do not need, and the reverse.
                states = old.states | states
            else:
                self.__db.execute('DELETE FROM hash WHERE content = ?', (content,)).close()
                self.__delete_metadata('content', content)
            if (environment, result.path, states, result.format_id) != (old.environment_id, old.path, old.states, old.format_id):
                self.__db.execute(
                    'UPDATE record SET environment = ?, path = ?, dependencies = ?, format = ? WHERE id = ?',
                    (environment, result.path, _pack_states(states), result.format_id, content),
                ).close()
        self.__db.executemany(
            'INSERT OR IGNORE INTO hash (content, view, algorithm, value, valid) VALUES (?, ?, ?, ?, ?)',
            [(content, *values) for values in result.hashes],
        ).close()
        return content

    def __store_metadata(
        self: Self, content: int, environment: int, variant: bytes, dependencies: str | bytes, encoding: str, report: str | bytes,
    ) -> None:
        size = len(dependencies) + len(encoding) + len(report) + len(variant) + _METADATA_OVERHEAD
        row = self.__db.execute('''
            SELECT id, environment, dependencies, encoding, report, length(dependencies) + length(encoding) + length(report) + length(variant)
            FROM metadata WHERE content = ? AND variant = ?
        ''', (content, variant)).fetchone()
        if row is None:
            self.__db.execute('''
                INSERT INTO metadata (content, variant, mark, environment, dependencies, encoding, report) VALUES (?, ?, 1, ?, ?, ?, ?)
            ''', (content, variant, environment, dependencies, encoding, report)).close()
            self.__counters.metadata_size += size
        elif row[1:5] != (environment, dependencies, encoding, report):
            self.__db.execute(
                'UPDATE metadata SET environment = ?, dependencies = ?, encoding = ?, report = ? WHERE id = ?',
                (environment, dependencies, encoding, report, row[0]),
            ).close()
            self.__counters.metadata_size += size - row[5] - _METADATA_OVERHEAD

    def remove(self: Self, max_size: int) -> None:
        '''Remove entries if the database or the metadata in it has reached its limit, looking at _STEP_LIMIT rows of each.'''
        counters = self.__counters
        counters.removing = self.__remove(lambda: _used_size(self.__db), max_size, counters.removing, self.__remove_records)
        counters.metadata_removing = self.__remove(
            lambda: counters.metadata_size, max_size // 2, counters.metadata_removing, self.__remove_metadata,
        )
        self.__forget()

    def __forget(self: Self) -> None:
        '''Forget the oldest keys if there are more than records.'''
        counters = self.__counters
        excess = min(counters.remembered - counters.records, _STEP_LIMIT)
        if excess > 0:
            counters.remembered -= self.__db.execute(
                'DELETE FROM removed WHERE id IN (SELECT id FROM removed ORDER BY id LIMIT ?)', (excess,),
            ).rowcount

    def needs_cleanup(self: Self, max_size: int | None) -> bool:
        '''Return whether a cleanup is running or was interrupted. If a limit is given and is exceeded by 5%, one is started.'''
        if max_size is not None and _oversized(_used_size(self.__db), max_size):
            self.__counters.cleaning = 1
        return bool(self.__counters.cleaning)

    def start_cleanup(self: Self, max_size: int) -> None:
        '''Start a cleanup if remove() would remove anything.'''
        counters = self.__counters
        if (
            _over(_used_size(self.__db), max_size, bool(counters.removing))
            or _over(counters.metadata_size, max_size // 2, bool(counters.metadata_removing))
        ):
            counters.cleaning = 1

    def clean(self: Self, cleanup: _Cleanup, max_size: int) -> None:
        '''Go on with a cleanup until it is done, or the time for one transaction is over.'''
        counters = self.__counters
        deadline = time.monotonic() + _CLEANUP_COMMIT

        def over() -> bool:
            return _over(_used_size(self.__db), max_size, True)

        def metadata_over() -> bool:
            return _over(counters.metadata_size, max_size // 2, True)

        while cleanup.records.idle < 2 and over():
            before = counters.records
            # Only CLOCK goes through the table in rounds.
            clock = not self.__too_many_new()
            looked_at = self.__remove_records(_SCAN_ROWS)
            cleanup.records.removed |= counters.records < before
            if clock and looked_at == 0:
                cleanup.records.end()
            self.__forget()
            if time.monotonic() >= deadline:
                return
        while cleanup.metadata.idle < 2 and metadata_over():
            before = self.__removed['metadata']
            looked_at = self.__remove_metadata(_SCAN_ROWS)
            cleanup.metadata.removed |= self.__removed['metadata'] > before
            if looked_at == 0:
                cleanup.metadata.end()
            if time.monotonic() >= deadline:
                return

        counters.cleaning = 0
        counters.removing, counters.metadata_removing = over(), metadata_over()
        cleanup.done = True
        cleanup.reached = not _oversized(_used_size(self.__db), max_size)

    @staticmethod
    def __remove(size: Callable[[], int], limit: int, removing: int, step: Callable[[int], int]) -> bool:
        '''Call `step` until the size is below the limit or enough rows were looked at. Return whether more must be removed.'''
        active = _over(size(), limit, bool(removing))
        looked_at = 0
        empty = 0
        while active and looked_at < _STEP_LIMIT:
            count = step(min(_SCAN_ROWS, _STEP_LIMIT - looked_at))
            if count > 0:
                empty = 0
                looked_at += count
                active = _over(size(), limit, True)
                continue
            # Either a new round began, or there are no new records left. If neither leads to a row, the table is empty.
            empty += 1
            if empty > 2:
                break
        return active

    def __too_many_new(self: Self) -> bool:
        return self.__counters.new_records * 10 > self.__counters.records

    def __remove_records(self: Self, limit: int) -> int:
        '''Look at up to `limit` records, and remove those that are due. Return how many were looked at.'''
        counters = self.__counters
        if not self.__too_many_new():
            scan = clock_scan(self.__db, 'record', position=counters.clock_position, end=counters.clock_end, limit=limit)
            counters.clock_position, counters.clock_end = scan.position, scan.end
            for record in scan.remove:
                self.__delete_record(record)
            return scan.looked_at

        looked_at = 0
        # New records have higher ids than all others, so those before the position are all used.
        for record, key, mark in self.__db.execute(
            'SELECT id, key, mark FROM record WHERE id > ? ORDER BY id LIMIT ?', (counters.new_position, limit),
        ).fetchall():
            if not self.__too_many_new():
                break
            looked_at += 1
            counters.new_position = record
            if mark == 0:
                self.__delete_record(record)
                self.__remember(key[:_REMEMBERED_BYTES])
        if looked_at == 0:
            # There are no new records, so their number is wrong.
            counters.new_records = 0
        return looked_at

    def __remember(self: Self, key: bytes) -> None:
        '''Remember a key as the newest one.'''
        self.__counters.remembered -= self.__db.execute('DELETE FROM removed WHERE key = ?', (key,)).rowcount
        self.__db.execute('INSERT INTO removed (key) VALUES (?)', (key,)).close()
        self.__counters.remembered += 1

    def __remove_metadata(self: Self, limit: int) -> int:
        '''Look at up to `limit` rows of metadata, and remove those that are due. Return how many were looked at.'''
        counters = self.__counters
        scan = clock_scan(self.__db, 'metadata', position=counters.metadata_position, end=counters.metadata_end, limit=limit)
        counters.metadata_position, counters.metadata_end = scan.position, scan.end
        for metadata in scan.remove:
            self.__delete_metadata('id', metadata)
        return scan.looked_at


class ROMDiskCache:
    '''A disk cache for the formats, hashes, and metadata of ROMs, in the SQLite database at `path`.

       `max_size` is the size in bytes at which entries are removed, half of
       which metadata may use. Hashes of fewer than `min_hash_size` bytes are
       not stored, other than checksums of containers and the identifiers
       of playlists. `compression` applies to metadata that is stored, and
       metadata is read whichever way it was stored.

       `check_environment` is called with the environment of a record, its
       kind, and its format, and returns what is still valid of it in the
       current environment. For a selection, REFRESH_METADATA counts as
       KEEP. It may be called while the cache is locked for writing, so it
       MUST NOT use the cache.

       If the database reaches 105% of `max_size`, it is cleaned up before
       anything else is stored. This can take several seconds, so
       `on_cleanup` is called with True when this cache starts to do so, and
       with False when it ends, in the thread that called the method of the
       cache. It MUST NOT use the cache either. While something else cleans
       up the database, results are kept in memory. If the size cannot be
       brought below 105%, this is logged as a warning once, and nothing more
       is stored, but the entries in the cache are still used.

       Results and marks are kept in memory, and written once there are
       enough of them, so flush() MUST be called when a command ends.
       lookup(), store(), flush(), and close() do not raise errors of SQLite
       or the filesystem, but stat() and prune() do. A damaged database is
       replaced if nothing else uses it. After other errors, the cache is
       turned off, which means that nothing is found or stored. Each of
       these is logged as a warning.

       Instances are safe for concurrent use by several threads, which each
       use their own connection. The child process after a fork opens its
       own connections as well, and does not keep the unsaved results of
       its parent.'''
    __slots__ = (
        '__active', '__check', '__compression', '__damaged', '__full', '__generation', '__held', '__idle', '__journal_mode', '__marks',
        '__max_size', '__min_hash_size', '__new_marks', '__new_results', '__off', '__on_cleanup', '__path', '__ready', '__results',
        '__state', '__suspect', '__users', '__warned', '__weakref__',
    )

    def __init__(
        self: Self, path: Path, /, *, max_size: int, min_hash_size: int, compression: ROMInfoCompression,
        check_environment: EnvironmentCheck, on_cleanup: Callable[[bool], None] | None = None,
    ) -> None:
        self.__path = path.absolute()
        self.__max_size = max_size
        self.__min_hash_size = min_hash_size
        self.__compression: ROMInfoCompression = compression
        self.__check = check_environment
        self.__on_cleanup = on_cleanup
        # Protects everything below. It is not held while waiting for the lock file or running statements for a caller.
        self.__state = Condition()
        # Connections that no thread is using, and how many threads are using or opening one.
        self.__idle: list[sqlite3.Connection] = []
        self.__active = 0
        # Whether this process has checked the tables and set the journal mode, and which one is in use since then.
        self.__ready = False
        self.__journal_mode: str | None = None
        self.__off = False
        # Whether a cleanup could not reach the limit, so that nothing more is stored.
        self.__full = False
        # The shared lock that shows others that this process has connections, and the locks held for writing and cleaning up.
        self.__users: FileLock | None = None
        self.__held: set[FileLock] = set()
        # Counts how often the database was found to be damaged, so that several threads handle this only once.
        self.__generation = 0
        # Whether the database was not damaged when it was last checked for this.
        self.__suspect = False
        self.__results: deque[_Prepared] = deque()
        self.__marks: dict[_RowID, None] = {}
        self.__damaged: dict[_RowID, None] = {}
        # How many results and marks were added since the last attempt to write.
        self.__new_results = 0
        self.__new_marks = 0
        self.__warned = False
        with _CACHES_LOCK:
            _CACHES.add(self)

    # Locks and connections

    @contextmanager
    def __lock(self: Self, suffix: Literal['.cleanup', '.lock'], timeout: float) -> Iterator[None]:
        '''Hold a lock file. Raises _Busy if this takes too long. The one for cleanups MUST be acquired before the one for writing.'''
        self.__path.parent.mkdir(parents=True, exist_ok=True)
        lock = FileLock(self.__path.with_suffix(suffix))
        if not lock.acquire(timeout=timeout):
            raise _Busy
        with self.__state:
            self.__held.add(lock)
        try:
            yield
        finally:
            with self.__state:
                self.__held.discard(lock)
            lock.release()

    def __write_lock(self: Self) -> AbstractContextManager[None]:
        '''Hold the lock file for writing. Raises _Busy if this takes too long.'''
        return self.__lock('.lock', _LOCK_TIMEOUT)

    def __join(self: Self) -> None:
        '''Show others that this process has connections. The caller MUST hold the state lock.'''
        if self.__users is None:
            users = FileLock(self.__path.with_suffix('.users'), shared=True)
            if not users.acquire(timeout=_LOCK_TIMEOUT):
                raise _Busy
            self.__users = users

    def __leave(self: Self) -> None:
        '''Give up the shared lock if this process has no connections. The caller MUST hold the state lock.'''
        if self.__users is not None and self.__active == 0 and not self.__idle:
            self.__users.release()
            self.__users = None

    def __connect(self: Self, *, set_mode: bool = True) -> sqlite3.Connection:
        '''Open a connection. The caller MUST hold the state lock, and if `set_mode`, also the lock file.

           Unless `set_mode`, a database that uses WAL keeps it, and others do
           not start to. The other modes are not stored in the database, so
           the connection uses the one that was chosen when this process
           prepared the database.'''
        db = connect(
            self.__path, isolation_level=None, check_same_thread=False, default_journal_mode='WAL', optimize=False,
            read_only=not set_mode,
        )
        try:
            db.text_factory = _text_factory
            mode, = db.execute('PRAGMA journal_mode').fetchone()
            if set_mode:
                self.__journal_mode = mode
            elif 'wal' not in (mode, self.__journal_mode) and self.__journal_mode not in (None, mode):
                db.execute(f'PRAGMA journal_mode = {self.__journal_mode}').close()
            if mode == 'wal':
                # The last commits can be lost with the power, but the database stays intact. This is not so in other modes.
                db.execute('PRAGMA synchronous = NORMAL').close()
        except BaseException:
            db.close()
            raise
        return db

    def __create(self: Self) -> None:
        '''Create the tables if the database is empty. Raises _Damaged if it has others.'''
        with closing(self.__connect(set_mode=False)) as db:
            # This has no effect on a database that is not empty. The size cannot be changed any more after switching to WAL.
            db.execute(f'PRAGMA page_size = {_PAGE_SIZE:d}').close()
            db.execute('BEGIN IMMEDIATE').close()
            version, = db.execute('PRAGMA user_version').fetchone()
            if version == 0 and not db.execute('SELECT count(*) FROM sqlite_master').fetchone()[0]:
                for statement in _SCHEMA:
                    db.execute(statement).close()
                db.execute(f'PRAGMA user_version = {_SCHEMA_VERSION:d}').close()
                version = _SCHEMA_VERSION
            db.execute('COMMIT').close()
        if version != _SCHEMA_VERSION:
            raise _Damaged(f'Unsupported schema version {version}')

    def __initialize(self: Self) -> None:
        '''Prepare the database for use by this process. The caller MUST hold the lock file.'''
        with self.__state:
            if not self.__ready:
                self.__join()
                try:
                    self.__create()
                    self.__idle.append(self.__connect())
                    self.__ready = True
                finally:
                    self.__leave()

    def __initialize_for_reading(self: Self, *, readonly: bool = False) -> bool:
        '''Prepare the database for use by this process, or return False if there is none.'''
        with self.__state:
            if self.__ready:
                return True
        if not self.__path.is_file():
            return False
        if self.__attach(any_mode=readonly):
            return True
        if readonly:
            return False
        try:
            with self.__write_lock():
                self.__initialize()
        except _Busy:
            # Another process is writing, so the database is probably ready for use. The journal mode is left as it is.
            if not self.__attach(any_mode=True):
                raise
        return True

    def __attach(self: Self, *, any_mode: bool = False) -> bool:
        '''Use a database that another process has prepared, without the lock file. Return False if it has to be prepared first.

           Unless `any_mode`, this includes a database that does not use WAL
           although it should, or the reverse.'''
        with self.__state:
            if self.__ready:
                return True
            self.__join()
            try:
                # The shared lock keeps the database from being deleted after this, so that connecting never creates it.
                if not self.__path.is_file():
                    return False
                chosen = get_journal_mode('WAL').lower()
                self.__journal_mode = chosen
                db = self.__connect(set_mode=False)
                try:
                    mode, = db.execute('PRAGMA journal_mode').fetchone()
                    version, = db.execute('PRAGMA user_version').fetchone()
                    self.__ready = version == _SCHEMA_VERSION and (any_mode or (mode == 'wal') == (chosen == 'wal'))
                finally:
                    if self.__ready:
                        self.__idle.append(db)
                    else:
                        db.close()
            except sqlite3.Error as error:
                if not _is_busy(error):
                    raise
            finally:
                self.__leave()
            return self.__ready

    @contextmanager
    def __connection(self: Self) -> Iterator[sqlite3.Connection]:
        '''Use a connection that no other thread is using. An open transaction is rolled back at the end.'''
        with self.__state:
            db = self.__idle.pop() if self.__idle else None
            self.__active += 1
            if db is None:
                try:
                    self.__join()
                    db = self.__connect(set_mode=False)
                except BaseException:
                    self.__release(None)
                    raise
        usable = True
        try:
            yield db
        except sqlite3.Error as error:
            usable = _is_busy(error)
            raise
        finally:
            try:
                if db.in_transaction:
                    db.execute('ROLLBACK').close()
            except sqlite3.Error:
                usable = False
            with self.__state:
                if usable and not self.__off:
                    self.__release(db)
                else:
                    with suppress(sqlite3.Error):
                        db.close()
                    self.__release(None)

    def __release(self: Self, db: sqlite3.Connection | None) -> None:
        '''Note that a thread no longer uses a connection, and keep the connection if one is given.'''
        if db is not None:
            self.__idle.append(db)
        self.__active -= 1
        self.__leave()
        self.__state.notify_all()

    def __close_idle(self: Self) -> None:
        for db in self.__idle:
            with suppress(sqlite3.Error):
                db.close()
        self.__idle.clear()

    def __disconnect(self: Self) -> bool:
        '''Close all connections once no thread uses them. The caller MUST hold the state lock. Return whether this worked.'''
        if not self.__state.wait_for(lambda: self.__active == 0, _LOCK_TIMEOUT):
            return False
        self.__close_idle()
        self.__ready = False
        self.__leave()
        return True

    # Errors

    def __turn_off(self: Self, reason: str) -> None:
        '''Stop using the cache, and log the reason once.'''
        with self.__state:
            if self.__off:
                return
            self.__off = True
            self.__results.clear()
            self.__marks.clear()
            self.__damaged.clear()
            self.__close_idle()
            self.__leave()
        _LOGGER.warning(f'{self.__path}: Continuing without the ROM cache: {reason}')

    def __handle(self: Self, error: Exception, generation: int) -> None:
        '''Handle an error other than a busy database, by replacing the database or turning the cache off.'''
        if not _is_damage(error):
            self.__turn_off(str(error) or type(error).__name__)
            return
        _LOGGER.debug(f'{self.__path}: The ROM cache seems to be damaged: {error}')
        try:
            self.__replace(generation)
        except (_Busy, _InUse):
            self.__turn_off('it is damaged, and cannot be replaced while something else is using it')
        except (OSError, sqlite3.Error, _Damaged) as failure:
            self.__turn_off(f'it is damaged, and cannot be replaced: {failure}')

    def __replace(self: Self, generation: int) -> None:
        '''Replace a damaged database with an empty one, unless this was done since the error in the given generation.'''
        with self.__write_lock(), self.__state:
            if generation != self.__generation:
                return
            if not self.__disconnect():
                raise _InUse
            users = FileLock(self.__path.with_suffix('.users'))
            if not users.acquire(blocking=False):
                raise _InUse
            try:
                # Another process may have replaced the database already. If an error occurs again after a check found nothing,
                # the check does not notice the damage.
                damaged = self.__suspect or _check_database(self.__path)
                if damaged:
                    # The database is deleted last, as SQLite could otherwise apply an old log to a new database.
                    for suffix in ('-wal', '-shm', '-journal', ''):
                        self.__path.with_name(f'{self.__path.name}{suffix}').unlink(missing_ok=True)
            finally:
                users.release()
            self.__suspect = not damaged
            self.__generation += 1
            # These refer to rows of the old database.
            self.__marks.clear()
            self.__damaged.clear()
            self.__initialize()
        if damaged:
            _LOGGER.warning(f'{self.__path}: The ROM cache was damaged, and has been replaced with an empty one')

    # Reading

    def lookup(self: Self, request: LookupRequest, /, *, readonly: bool = False) -> LookupResult:
        '''Look up the records of a ROM. Results that were stored but not written yet are not found.'''
        return self.lookup_many((request,), readonly=readonly)[0]

    def lookup_many(self: Self, requests: Iterable[LookupRequest], /, *, readonly: bool = False) -> tuple[LookupResult, ...]:
        '''Look up the records of several ROMs, and return the results in the same order.

           Each file is only checked for changes once. The records of a ROM
           are read together, so that they fit each other.'''
        requests = tuple(requests)
        if any(request.selection_key is None and callable(request.content_key) for request in requests):
            raise ValueError('A function for the content key requires a selection key')
        results: list[LookupResult] = []
        known: _States = {}
        for batch in batched(requests, _BATCH):
            read = self.__read(batch, readonly=readonly)
            if read is None:
                results.extend(LookupResult() for _ in batch)
            else:
                found, generation = read
                results.extend(
                    self.__evaluate(request, records, generation, known, readonly=readonly)
                    for request, records in zip(batch, found, strict=True)
                )
        with self.__state:
            due = self.__new_marks >= _BATCH
        if due and not readonly:
            self.__save(_BATCH)
        return tuple(results)

    def __read(self: Self, requests: Sequence[LookupRequest], *, readonly: bool) -> tuple[list[_Found], int] | None:
        '''Read the records for requests in one transaction, or return None if this is not possible.

           The second value is the generation of the database that the records are from.'''
        with self.__state:
            if self.__off:
                return None
            generation = self.__generation
        damaged: list[_RowID] = []
        try:
            if not self.__initialize_for_reading(readonly=readonly):
                return None
            with self.__connection() as db:
                db.execute('BEGIN').close()
                found = [self.__fetch(db, request, damaged) for request in requests]
        except (OSError, sqlite3.Error, _Busy, _Damaged) as error:
            if _is_busy(error):
                _LOGGER.debug(f'{self.__path}: The ROM cache is busy')
            elif not readonly:
                self.__handle(error, generation)
            return None
        if damaged and not readonly:
            with self.__state:
                if generation == self.__generation:
                    self.__damaged.update(dict.fromkeys(damaged))
        return found, generation

    def __fetch(self: Self, db: sqlite3.Connection, request: LookupRequest, damaged: list[_RowID]) -> _Found:
        '''Read the records for a request, adding those that are damaged to `damaged`.'''
        selection = None
        if request.selection_key is not None:
            row = db.execute(_SELECT_RECORD, (request.selection_key,)).fetchone()
            if row is not None:
                try:
                    selection = _decode_record(row, _SELECTION)
                except _INVALID as error:
                    self.__log_damaged(request, 'selection', error)
                    damaged.append(('record', row[0]))

        if not callable(request.content_key):
            key = request.content_key
        elif selection is not None and selection.selection is not None:
            key = request.content_key(selection.selection)
        else:
            return _Found()

        row = db.execute(_SELECT_RECORD, (key,)).fetchone()
        if row is None:
            return _Found(selection=selection)
        try:
            content, hashes = _read_content(db, row)
        except _INVALID as error:
            self.__log_damaged(request, 'content', error)
            damaged.append(('record', row[0]))
            return _Found(selection=selection)

        metadata = None
        if request.variant is not None:
            row = db.execute(_SELECT_METADATA, (content.id, request.variant)).fetchone()
            if row is not None:
                try:
                    metadata = _decode_metadata(row)
                except _INVALID as error:
                    self.__log_damaged(request, 'metadata', error)
                    damaged.append(('metadata', row[0]))
        return _Found(selection=selection, content=content, hashes=hashes, metadata=metadata)

    def __log_damaged(self: Self, request: LookupRequest, kind: RecordKind, error: BaseException) -> None:
        _LOGGER.debug(f'{self.__path}: Ignoring a damaged {kind} entry for {request.path}: {error}')

    def __evaluate(self: Self, request: LookupRequest, found: _Found, generation: int, known: _States, *, readonly: bool) -> LookupResult:
        '''Leave out the records that are out of date, and mark the others as used.'''
        path = _encode_text(str(request.path.absolute()))
        used: list[_RowID] = []

        def current(record: _Record | None, kind: RecordKind) -> bool:
            if record is None:
                return False
            if (
                record.path != path or not _unchanged(record.states, known)
                or self.__check(record.environment, kind, record.format_id) is ROMInfoCacheAction.REFRESH_ALL
            ):
                _LOGGER.debug(f'{self.__path}: The {kind} entry for {request.path} is out of date')
                return False
            if record.mark != 2:
                used.append(('record', record.id))
            return True

        selection = found.selection if current(found.selection, 'selection') else None
        hashes: tuple[HashValue, ...] = ()
        report = None
        # A content record that was found through a selection only belongs to the ROM if the selection can be used.
        if (selection is not None or not callable(request.content_key)) and current(found.content, 'content'):
            hashes = found.hashes
            metadata = found.metadata
            if found.content is not None and metadata is not None and _unchanged(metadata.states, known):
                if self.__check(metadata.environment, 'metadata', found.content.format_id) is ROMInfoCacheAction.KEEP:
                    report = metadata.report
                    if metadata.mark != 2:
                        used.append(('metadata', metadata.id))
        if used and not readonly:
            with self.__state:
                # The ids belong to other records if the database was replaced since they were read.
                if not self.__off and generation == self.__generation:
                    before = len(self.__marks)
                    self.__marks.update(dict.fromkeys(used))
                    self.__new_marks += len(self.__marks) - before
        return LookupResult(selection=None if selection is None else selection.selection, hashes=hashes, report=report)

    # Writing

    def store(self: Self, results: Iterable[ROMResult], /) -> None:
        '''Store results, which are kept in memory until there are enough of them, or until flush() is called.

           A result is not stored if one of its files has changed since it
           was read. Hashes are added to those that are already stored for
           the same data. If the database stays busy or is being cleaned up,
           the results of the last 10,000 ROMs are kept.'''
        for result in results:
            if not self.__is_storing():
                return
            prepared = self.__prepare(result)
            if prepared is None:
                continue
            with self.__state:
                # This may have changed in the meantime.
                if self.__off or self.__full:
                    return
                self.__results.append(prepared)
                self.__new_results += 1
                if len(self.__results) > _MAX_HELD:
                    self.__results.popleft()
                due = self.__new_results >= _BATCH
            if due:
                self.__save(_BATCH)

    def __is_storing(self: Self) -> bool:
        '''Return whether results are of any use, or neither the cache nor storing has been turned off.'''
        with self.__state:
            return not (self.__off or self.__full)

    def __prepare(self: Self, result: ROMResult) -> _Prepared | None:
        '''Encode a result, or return None if it must not be stored or there is nothing to store.'''
        definite = result.selection_key is not None and result.selection is not None
        reported = result.variant is not None and result.report is not None
        states = _recorded_states(result.dependencies)
        selection_states = _recorded_states(result.selection_dependencies) if definite else {}
        report_states = _recorded_states(result.report_dependencies) if reported else {}
        known: _States = {}
        if states is None or selection_states is None or report_states is None or not (
            _unchanged(states, known) and _unchanged(selection_states, known) and _unchanged(report_states, known)
        ):
            _LOGGER.debug(f'{self.__path}: Not storing results for {result.path}, as a file has changed')
            return None

        hashes = []
        playlist = None
        for value in result.hashes:
            if value.size is not None and value.size < self.__min_hash_size and not _is_container_view(value.view):
                if value.algorithm not in IDENTIFIER_HASHES:
                    continue
                if playlist is None:
                    playlist = is_playlist(result.format_id)
                if not playlist:
                    continue
            hashes.append((value.view, value.algorithm, _encode_hash(value.value), value.valid))
        try:
            for view, *_ in hashes:
                view.encode()
        except UnicodeEncodeError:
            _LOGGER.debug(f'{self.__path}: Not storing results for {result.path}, as the name of a component cannot be stored')
            return None

        metadata = None
        if result.variant is not None and result.report is not None:
            metadata = (result.variant, _pack_states(report_states), *_encode_report(result.report, self.__compression))
        selection = None
        if definite and result.selection is not None:
            chosen = result.selection
            selection = Selection(
                format_id=chosen.format_id, member=chosen.member, match_level=chosen.match_level,
                patches=tuple((path.absolute(), patch_format) for path, patch_format in chosen.patches),
            )
        if selection is None and not hashes and metadata is None:
            return None
        environment = result.environment
        return _Prepared(
            environment=(
                environment.selection_signature, environment.content_signature, _dump(dict(sorted(environment.plugins.items()))),
                environment.version,
            ),
            path=_encode_text(str(result.path.absolute())),
            selection_key=result.selection_key, selection=selection, selection_dependencies=_pack_states(selection_states),
            content_key=result.content_key if hashes or metadata is not None else None, format_id=result.format_id, states=states,
            hashes=tuple(hashes), metadata=metadata,
        )

    def commit(self: Self, results: Iterable[ROMResult], /, *, warn: bool = True) -> tuple[int, bool]:
        '''Commit accepted results immediately without adding them to the pending queue.'''
        if not self.__is_storing():
            return 0, False
        prepared = [item for result in results if (item := self.__prepare(result)) is not None]
        committed = 0
        for offset in range(0, len(prepared), _BATCH):
            items = prepared[offset:offset + _BATCH]
            failed = False
            while True:
                with self.__state:
                    if self.__off or self.__full:
                        return committed, False
                    batch = _Batch(generation=self.__generation, results=items)
                try:
                    with self.__transaction() as transaction:
                        cleaning = self.__write(transaction, batch)
                    if not cleaning:
                        committed += len(batch.results)
                        break
                    if not self.__clean(_LOCK_TIMEOUT, Counter()):
                        self.__stop_storing()
                except (OSError, sqlite3.Error, _Busy, _Damaged) as error:
                    if _is_busy(error):
                        if warn:
                            self.__warn_busy()
                        return committed, False
                    if failed:
                        self.__turn_off(str(error) or type(error).__name__)
                        return committed, False
                    failed = True
                    self.__handle(error, batch.generation)
        return committed, self.__is_storing()

    def flush(self: Self) -> None:
        '''Write everything that is kept in memory. If the database is busy, it is kept, and this is logged as a warning once.'''
        if not self.__save(1):
            self.__warn_busy()

    def __warn_busy(self: Self) -> None:
        with self.__state:
            if self.__warned:
                return
            self.__warned = True
        _LOGGER.warning(f'{self.__path}: Not all results could be saved in the ROM cache, as another process is using it')

    def __take(self: Self, minimum: int) -> _Batch | None:
        '''Take what one transaction can write out of memory, or return None if there is less than `minimum`.'''
        with self.__state:
            if self.__off or max(len(self.__results), len(self.__marks), len(self.__damaged) if minimum == 1 else 0) < minimum:
                return None
            batch = _Batch(generation=self.__generation, damaged=list(self.__damaged))
            self.__damaged.clear()
            while self.__results and len(batch.results) < _BATCH:
                batch.results.append(self.__results.popleft())
            batch.marks.extend(list(self.__marks)[:_MARK_BATCH])
            for mark in batch.marks:
                del self.__marks[mark]
            self.__new_results = 0
            self.__new_marks = 0
            return batch

    def __put_back(self: Self, batch: _Batch) -> None:
        '''Keep what could not be written, dropping the oldest results if there are too many.'''
        with self.__state:
            if self.__off:
                return
            if not self.__full:
                self.__results.extendleft(reversed(batch.results))
            while len(self.__results) > _MAX_HELD:
                self.__results.popleft()
            if batch.generation == self.__generation:
                self.__marks = dict.fromkeys(batch.marks) | self.__marks
                self.__damaged = dict.fromkeys(batch.damaged) | self.__damaged

    @property
    def __log(self: Self) -> Path:
        return self.__path.with_name(f'{self.__path.name}-wal')

    @contextmanager
    def __transaction(self: Self, removed: Counter[RecordKind] | None = None) -> Iterator[_Transaction]:
        '''Hold the lock file, and commit the changes at the end.

           A cleanup and pruning give `removed`, in which the entries that are
           deleted are counted. The write-ahead log is only emptied for them,
           as it seldom grows large otherwise.'''
        with self.__write_lock():
            self.__initialize()
            with self.__connection() as db:
                db.execute('BEGIN IMMEDIATE').close()
                transaction = _Transaction(db, self.__check, Counter() if removed is None else removed)
                yield transaction
                transaction.finish()
                db.execute('COMMIT').close()
                if removed is not None and _file_size(self.__log) > _MAX_LOG_SIZE:
                    # This does nothing if something else keeps reading from the log.
                    db.execute('PRAGMA wal_checkpoint(TRUNCATE)').close()

    def __save(self: Self, minimum: int) -> bool:
        '''Write to the database until less than `minimum` is kept in memory. Return False if results are left as it is busy.'''
        failed = False
        while (batch := self.__take(minimum)) is not None:
            storing = bool(batch.results)
            saved = False
            try:
                with self.__transaction() as transaction:
                    cleaning = self.__write(transaction, batch)
                if cleaning:
                    # Everything else was written.
                    saved = not storing
                    self.__put_back(replace(batch, marks=[], damaged=[]))
                    batch = _Batch(generation=batch.generation)
                    # Only wait for the cleanup of another process if the results may not get another chance.
                    if not self.__clean(_LOCK_TIMEOUT if storing and minimum == 1 else 0, Counter()):
                        self.__stop_storing()
                failed = False
            except (OSError, sqlite3.Error, _Busy, _Damaged) as error:
                if _is_busy(error):
                    if saved:
                        # Only the cleanup has to wait.
                        continue
                    self.__put_back(batch)
                    _LOGGER.debug(f'{self.__path}: The ROM cache is busy, so results are kept in memory')
                    return False
                if failed:
                    self.__turn_off(str(error) or type(error).__name__)
                    return True
                failed = True
                self.__handle(error, batch.generation)
                self.__put_back(batch)
        return True

    def __write(self: Self, transaction: _Transaction, batch: _Batch) -> bool:
        '''Write a batch, or everything but its results if the database has to be cleaned up first. Return whether this is the case.'''
        for table, row in batch.damaged:
            transaction.drop_damaged(table, row)
        transaction.mark(batch.marks)
        if transaction.needs_cleanup(self.__max_size if batch.results else None):
            return True
        for result in batch.results:
            transaction.store(result)
        if batch.results:
            transaction.remove(self.__max_size)
        return False

    # Cleaning up

    def __clean(self: Self, timeout: float, removed: Counter[RecordKind], *, prune: bool = False) -> bool:
        '''Clean up the database, unless this has been finished since it was found to be needed.

           With `prune`, this also starts a cleanup if there is anything to
           remove, instead of only from 105% of the limit on. This is decided
           while holding the lock, as others can have a larger limit.

           Raises _Busy if something else is still cleaning up after
           `timeout` seconds. Returns False if the limit cannot be reached.'''
        with self.__lock('.cleanup', timeout):
            if prune:
                with self.__transaction(removed) as transaction:
                    transaction.start_cleanup(self.__max_size)
            with self.__connection() as db:
                row = db.execute("SELECT value FROM state WHERE name = 'cleaning'").fetchone()
            if row is None or not row[0]:
                return True
            cleanup = _Cleanup()
            _LOGGER.debug(f'{self.__path}: Cleaning up the ROM cache')
            if self.__on_cleanup is not None:
                self.__on_cleanup(True)
            try:
                while True:
                    with self.__transaction(removed) as transaction:
                        transaction.clean(cleanup, self.__max_size)
                    if cleanup.done:
                        return cleanup.reached
                    time.sleep(_CLEANUP_PAUSE)
            finally:
                if self.__on_cleanup is not None:
                    self.__on_cleanup(False)

    def __stop_storing(self: Self) -> None:
        '''Drop the results that are kept in memory and all later ones, and log this once.'''
        with self.__state:
            if self.__full:
                return
            self.__full = True
            self.__results.clear()
        _LOGGER.warning(
            f'{self.__path}: Storing nothing more in the ROM cache, as its size cannot be brought below the limit of {self.__max_size} bytes',
        )

    # Maintenance

    def __file_size(self: Self) -> int:
        return _file_size(self.__path) + _file_size(self.__log)

    def stat(self: Self) -> ROMCacheStats:
        '''Count the entries, and return the size of the cache.

           Results that were not written yet are not counted. Raises OSError
           or sqlite3.Error if the database cannot be read, which includes
           TimeoutError if another process keeps it locked.'''
        try:
            if not self.__initialize_for_reading():
                return ROMCacheStats(selection=0, content=0, metadata=0, size=0, file_size=0, max_size=self.__max_size)
            with self.__connection() as db:
                db.execute('BEGIN').close()
                kinds = dict(db.execute('SELECT kind, count(*) FROM record GROUP BY kind'))
                metadata, = db.execute('SELECT count(*) FROM metadata').fetchone()
                size = _used_size(db)
        except _Busy as error:
            raise TimeoutError(f'{self.__path}: The ROM cache is in use by another process') from error
        except _Damaged as error:
            raise sqlite3.DatabaseError(f'{self.__path}: The ROM cache is damaged: {error}') from error
        return ROMCacheStats(
            selection=kinds.get(_SELECTION, 0), content=kinds.get(_CONTENT, 0), metadata=metadata, size=size, file_size=self.__file_size(),
            max_size=self.__max_size,
        )

    def prune(self: Self, *, check: bool = False) -> ROMCachePruneResult:
        '''Remove entries that are of no use any more, bring the cache below its limit, and compact the database.

           An entry is removed if one of its files has changed or was
           deleted, or if a file exists now that did not when the entry was
           made. If the directory of a missing file is missing or empty, the
           entry is kept, as the file may be on a drive that is not
           connected. Entries for which this cannot be told, as they are
           damaged, are removed as well.

           With `check`, all of each entry is decoded to find other damaged
           ones, and SQLite checks the database. A damaged database is
           replaced with an empty one, which is logged as a warning, and its
           entries are not counted as removed.

           Other threads and processes can use the cache in the meantime.
           Raises OSError or sqlite3.Error if the cache cannot be pruned,
           which includes TimeoutError if another process keeps it locked.'''
        if not self.__path.is_file():
            return ROMCachePruneResult(selection=0, content=0, metadata=0, freed=0, compacted=True)
        before = self.__file_size()
        # Damage that the check before replacing the database does not notice only leads to this at the second attempt.
        for _ in range(3):
            removed: Counter[RecordKind] = Counter()
            with self.__state:
                generation = self.__generation
            try:
                compacted = self.__prune(check, removed)
                return ROMCachePruneResult(
                    selection=removed['selection'], content=removed['content'], metadata=removed['metadata'],
                    freed=max(0, before - self.__file_size()), compacted=compacted,
                )
            except _Busy as error:
                raise TimeoutError(f'{self.__path}: The ROM cache is in use by another process') from error
            except (sqlite3.Error, _Damaged) as error:
                if not _is_damage(error):
                    raise
                damage = str(error)
            try:
                self.__replace(generation)
            except (_Busy, _InUse) as error:
                raise sqlite3.DatabaseError(
                    f'{self.__path}: The ROM cache is damaged, and cannot be replaced while something else is using it: {damage}',
                ) from error
        raise sqlite3.DatabaseError(f'{self.__path}: The ROM cache is still damaged after replacing it: {damage}')

    def __prune(self: Self, check: bool, removed: Counter[RecordKind]) -> bool:
        '''Prune the cache, counting the entries in `removed`. Return whether the database was compacted.'''
        with self.__write_lock():
            self.__initialize()
        if check:
            with self.__connection() as db:
                result, = db.execute('PRAGMA integrity_check(1)').fetchone()
            if result != 'ok':
                raise _Damaged(result)

        position: int | None = 0
        while position is not None:
            position = self.__prune_batch(position, check, removed)
        try:
            self.__clean(_LOCK_TIMEOUT, removed, prune=True)
        except _Busy:
            # Another process is still doing this. Compacting the database only makes sense afterwards.
            return False
        with self.__transaction(removed) as transaction:
            transaction.drop_unused_environments()
        return self.__compact()

    def __prune_batch(self: Self, position: int, check: bool, removed: Counter[RecordKind]) -> int | None:
        '''Prune the next records with ids above `position`. Return the id of the last one, or None if there are no more.

           The lock is not held while the files are checked, as this can take
           long.'''
        damaged: list[_RowID] = []
        found: list[tuple[_RowID, object, _States]] = []
        with self.__connection() as db:
            db.execute('BEGIN').close()
            rows = db.execute(_SELECT_RECORD_BATCH, (position, _PRUNE_BATCH)).fetchall()
            for row in rows:
                record, kind = row[:2]
                try:
                    if kind == _SELECTION:
                        decoded = _decode_record(row, _SELECTION)
                    else:
                        decoded = _read_content(db, row)[0] if check else _decode_record(row, _CONTENT)
                except _INVALID:
                    damaged.append(('record', record))
                    continue
                found.append((('record', record), row[4], decoded.states))
                if kind == _SELECTION:
                    continue
                for metadata in db.execute(_SELECT_METADATA_OF_RECORD, (record,)):
                    try:
                        states = _decode_metadata(metadata).states if check else _unpack_states(metadata[2])
                    except _INVALID:
                        damaged.append(('metadata', metadata[0]))
                    else:
                        found.append((('metadata', metadata[0]), metadata[2], states))

        known: _States = {}
        occupied: dict[str, bool] = {}
        outdated = [(row_id, dependencies) for row_id, dependencies, states in found if _is_outdated(states, known, occupied)]
        if damaged or outdated:
            with self.__transaction(removed) as transaction:
                for table, row_id in damaged:
                    transaction.drop_damaged(table, row_id)
                for (table, row_id), dependencies in outdated:
                    transaction.drop_outdated(table, row_id, dependencies)
        return rows[-1][0] if rows else None

    def __compact(self: Self) -> bool:
        '''Make the database as small as possible. Return False if something else that uses it prevents this.'''
        try:
            with self.__write_lock(), self.__connection() as db:
                db.execute('VACUUM').close()
                # In WAL mode, the new contents are only in the log until now. The first value is 1 if not all could be moved.
                return not db.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone()[0]
        except (_Busy, sqlite3.OperationalError) as error:
            if not _is_busy(error):
                raise
            return False

    def close(self: Self) -> None:
        '''Write everything that is kept in memory, and close all connections. The cache can still be used afterwards.'''
        self.flush()
        with self.__state:
            self.__disconnect()

    # Forks

    def _before_fork(self: Self) -> None:
        '''Close the connections, and keep other threads from opening one during the fork.

           SQLite keeps track of the locks of a process on each file, so a
           connection that the child opens to the same database would share
           this information with an inherited one, and miss locks.'''
        self.__state.acquire()
        self.__state.wait_for(lambda: self.__active == 0, _LOCK_TIMEOUT)
        self.__close_idle()

    def _after_fork_in_parent(self: Self) -> None:
        self.__state.release()

    def _after_fork_in_child(self: Self) -> None:
        '''Forget the state of the parent, leaving its locks in place.'''
        # The parent writes what it has collected.
        self.__results.clear()
        self.__marks.clear()
        self.__damaged.clear()
        self.__new_results = self.__new_marks = 0
        for lock in self.__held:
            lock.abandon()
        self.__held.clear()
        if self.__users is not None:
            self.__users.abandon()
            self.__users = None
        self.__ready = False
        # A connection that was in use during the fork makes it unsafe to open another one.
        self.__off = self.__off or self.__active > 0
        self.__active = 0
        self.__state = Condition()


_CACHES: Final[WeakSet[ROMDiskCache]] = WeakSet()
_CACHES_LOCK: Final = Lock()
_FORKING: Final[list[ROMDiskCache]] = []


def _before_fork() -> None:
    _CACHES_LOCK.acquire()
    for cache in tuple(_CACHES):
        cache._before_fork()
        _FORKING.append(cache)


def _after_fork_in_parent() -> None:
    while _FORKING:
        _FORKING.pop()._after_fork_in_parent()
    _CACHES_LOCK.release()


def _after_fork_in_child() -> None:
    while _FORKING:
        _FORKING.pop()._after_fork_in_child()
    _CACHES_LOCK.release()


if hasattr(os, 'register_at_fork'):
    os.register_at_fork(before=_before_fork, after_in_parent=_after_fork_in_parent, after_in_child=_after_fork_in_child)


__all__: Final = (
    'EnvironmentCheck',
    'HashValue',
    'is_playlist',
    'LookupRequest',
    'LookupResult',
    'RecordEnvironment',
    'RecordKind',
    'ROMCachePruneResult',
    'ROMCacheStats',
    'ROMDiskCache',
    'ROMInfoCompression',
    'ROMResult',
    'Selection',
)
