# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Snapshots of the RetroAchievements games for a console, and preparing them from the web API.

   A snapshot is a directory named after the numerical ID of the console,
   holding an `index.json` file and one or more chunk files.

   Each hash of each game is a snapshot entry. Entries are sorted by their
   hash, treated as a 128-bit unsigned integer, and then by game ID, and
   split in that order into chunks of at most ENTRIES_PER_FILE entries.
   Entries with the same hash are kept in the same chunk unless there are
   more of them than fit in one. Each chunk is stored as zstd-compressed
   minified JSON in a file named after the lowest hash in it and a token
   identifying the write that created it, separated by a dot, with the
   extension `.json.zst`, holding an object with an `entries` field listing
   the entries, as objects with the `md5` of the hash, its `name`,
   `labels`, and `patch_url` if known, and the `game`, as an object with
   the `id`, `title`, `achievements`, `leaderboards`, and `points` of the
   game, and its `modified` timestamp as reported by RetroAchievements if
   known.

   The index is a minified JSON object with the following fields:

   - `format`: always `frit-ra-json`, and always the first field.
   - `version`: the version of the layout, currently 1.
   - `created`: when the snapshot was created, as an ISO 8601 UTC timestamp.
   - `console`: an object with the `id` and `name` of the console.
   - `files`: a list of objects describing the chunks in order, with the
     `name` of the chunk file, the `first` and `last` hashes in it, and the
     `count` of entries in it.

   Optional fields that are not known are left out. Games without hashes
   have no entries, and so are not included in snapshots.

   Readers MUST only use the names of chunk files listed by the index.
   Snapshots written by earlier versions name their chunks after their
   lowest hash alone. Writing a snapshot keeps the chunks listed by the
   index it replaces, so that readers that loaded that index can still
   read its chunks, until the snapshot is written again. The directory
   also holds a `.lock` file, which writers lock exclusively and readers
   of whole snapshots lock shared, as described for write_snapshot(). Snapshots are
   loaded as ROM databases by frit.core.dat.formats.ra_json.'''

import logging
import re

from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING
lazy import json
lazy import uuid

lazy from bisect import bisect_left, bisect_right
lazy from compression import zstd
lazy from datetime import UTC, datetime
lazy from hashlib import sha256
lazy from pathlib import Path
lazy from tempfile import TemporaryDirectory
lazy from threading import Lock

from frit.core.types.format import InvalidFormat
lazy from frit.core.filelock import FileLock

from .api import DEFAULT_CONCURRENCY, DEFAULT_REQUEST_RATE
lazy from .api import Console, Game, GameHash
lazy from ...util import read_shared_bytes, replace_file

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
    from typing import Final, Protocol, Self

    from .api import RetroAchievementsClient

    class DumpProgressObserver(Protocol):
        '''Receive progress updates from the thread that called prepare_dump().'''

        __slots__ = ()

        def consoles(self: Self, handled: int, total: int, finished: Console | None = None) -> None:
            '''Report the overall count and the console just published, if any.'''
            ...

        def games(self: Self, console: Console, handled: int, total: int | None) -> None:
            '''Report an active console. The total is None while its game list is loading.'''
            ...

FORMAT: Final = 'frit-ra-json'
VERSION: Final = 1
ACTIVE_CONSOLES: Final = '.consoles.json'
'''The managed snapshot root's list of console IDs published by its last full or configured fetch.'''

INDEX: Final = 'index.json'
LOCK: Final = '.lock'
CHUNK_EXTENSION: Final = '.json.zst'
ENTRIES_PER_FILE: Final = 100
DUMP_RATE: Final = DEFAULT_REQUEST_RATE
'''The default request rate for prepare_dump(), in requests per second.'''

_LOGGER: Final = logging.getLogger(__name__)
_MD5: Final = re.compile(r'[0-9a-f]{32}')
_ZSTD_MAGIC: Final = b'\x28\xb5\x2f\xfd'
_DUMP_PROGRESS: Final = '.dump-progress'


class InvalidSnapshot(InvalidFormat):
    '''Raised when a snapshot does not follow the snapshot layout.'''
    __slots__ = ()


@dataclass(kw_only=True, frozen=True, slots=True)
class SnapshotEntry:
    '''One hash of a game in a snapshot. `game` holds only that hash.'''
    game: Game
    hash: GameHash

    @property
    def key(self: Self) -> tuple[int, int]:
        '''The sort key of the entry: its hash as an integer, and then its game ID.'''
        return int(self.hash.md5, 16), self.game.id


@dataclass(kw_only=True, frozen=True, slots=True)
class IndexFile:
    '''A chunk file listed in a snapshot index.'''
    name: str
    first: str
    last: str
    count: int

    def covers(self: Self, md5: str) -> bool:
        '''Return True if a hash is within the range of hashes in the chunk.'''
        return int(self.first, 16) <= int(md5, 16) <= int(self.last, 16)


@dataclass(kw_only=True, frozen=True, slots=True)
class SnapshotIndex:
    '''The index of a snapshot.'''
    console: Console
    created: str
    files: tuple[IndexFile, ...]
    _ordered_ranges: bool = field(init=False, repr=False, compare=False)

    def __post_init__(self: Self) -> None:
        ordered = all(
            _MD5.fullmatch(file.first) and _MD5.fullmatch(file.last) and file.first <= file.last
            for file in self.files
        ) and all(
            before.first <= after.first and before.last <= after.last
            for before, after in zip(self.files, self.files[1:])
        )
        object.__setattr__(self, '_ordered_ranges', ordered)

    @property
    def count(self: Self) -> int:
        '''The total number of entries in the snapshot.'''
        return sum(file.count for file in self.files)

    def files_for(self: Self, md5: str) -> tuple[int, ...]:
        '''Return the indexes of the chunk files that may hold entries for a hash.'''
        if not _MD5.fullmatch(md5):
            return ()

        if not self._ordered_ranges:
            return tuple(i for i, file in enumerate(self.files) if file.covers(md5))

        first = bisect_left(self.files, md5, key=lambda file: file.last)
        stop = bisect_right(self.files, md5, lo=first, key=lambda file: file.first)
        return tuple(range(first, stop))

    def to_json(self: Self) -> bytes:
        return _dump({
            'format': FORMAT,
            'version': VERSION,
            'created': self.created,
            'console': {'id': self.console.id, 'name': self.console.name},
            'files': [{'name': f.name, 'first': f.first, 'last': f.last, 'count': f.count} for f in self.files],
        })

    @classmethod
    def from_json(cls: type[SnapshotIndex], data: bytes) -> SnapshotIndex:
        '''Decode an index, raising InvalidSnapshot if it does not follow the layout.'''
        value = _object(_load(data), 'index')

        if value.get('format') != FORMAT:
            raise InvalidSnapshot(f'Not a {FORMAT} snapshot index')

        if value.get('version') != VERSION:
            raise InvalidSnapshot(f'Unsupported snapshot version {value.get("version")!r}')

        console = _object(value.get('console'), 'console')
        files = tuple(_index_file(_object(item, 'file')) for item in _list(value.get('files'), 'files'))

        return cls(
            console=Console(id=_typed(console, 'id', int), name=_typed(console, 'name', str)),
            created=_typed(value, 'created', str),
            files=files,
        )


@dataclass(kw_only=True, frozen=True, slots=True)
class Snapshot:
    '''The RetroAchievements games for a console at the time `created`.'''
    console: Console
    created: str
    games: tuple[Game, ...]

    def entries(self: Self) -> tuple[SnapshotEntry, ...]:
        '''The entries of the snapshot, in sorted order.

           Hashes that are not valid MD5 hashes are left out with a warning.'''
        entries = []

        for game in self.games:
            for game_hash in game.hashes:
                if _MD5.fullmatch(game_hash.md5):
                    entries.append(SnapshotEntry(game=replace(game, hashes=(game_hash,)), hash=game_hash))
                else:
                    _LOGGER.warning(f'Leaving invalid hash {game_hash.md5!r} of game {game.id} out of the snapshot')

        return tuple(sorted(entries, key=lambda entry: entry.key))


def _dump(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode('utf-8')


def _load(data: bytes) -> object:
    try:
        return json.loads(data)
    except ValueError as exc:
        raise InvalidSnapshot(f'Invalid JSON: {exc}') from exc


def _object(value: object, what: str) -> Mapping[str, object]:
    if not isinstance(value, dict):
        raise InvalidSnapshot(f'Invalid {what} in snapshot')

    return value


def _list(value: object, what: str) -> list[object]:
    if not isinstance(value, list):
        raise InvalidSnapshot(f'Invalid {what} in snapshot')

    return value


def _typed[T](data: Mapping[str, object], key: str, kind: type[T]) -> T:
    value = data.get(key)

    if not isinstance(value, kind) or (kind is int and isinstance(value, bool)):
        raise InvalidSnapshot(f'Invalid {key} in snapshot: {value!r}')

    return value


def _optional_str(data: Mapping[str, object], key: str) -> str | None:
    value = data.get(key)

    if value is not None and not isinstance(value, str):
        raise InvalidSnapshot(f'Invalid {key} in snapshot: {value!r}')

    return value


def _md5(data: Mapping[str, object], key: str) -> str:
    value = _typed(data, key, str).lower()

    if not _MD5.fullmatch(value):
        raise InvalidSnapshot(f'Invalid {key} in snapshot: {value!r}')

    return value


def _index_file(data: Mapping[str, object]) -> IndexFile:
    file = IndexFile(name=_typed(data, 'name', str), first=_md5(data, 'first'), last=_md5(data, 'last'), count=_typed(data, 'count', int))

    if '/' in file.name or '\\' in file.name or file.name in ('', '.', '..'):
        raise InvalidSnapshot(f'Invalid chunk file name {file.name!r} in snapshot')

    return file


def _encode_entry(entry: SnapshotEntry) -> dict[str, object]:
    ret: dict[str, object] = {'md5': entry.hash.md5}

    if entry.hash.name is not None:
        ret['name'] = entry.hash.name

    if entry.hash.labels:
        ret['labels'] = list(entry.hash.labels)

    if entry.hash.patch_url is not None:
        ret['patch_url'] = entry.hash.patch_url

    game: dict[str, object] = {
        'id': entry.game.id,
        'title': entry.game.title,
        'achievements': entry.game.achievements,
        'leaderboards': entry.game.leaderboards,
        'points': entry.game.points,
    }

    if entry.game.modified is not None:
        game['modified'] = entry.game.modified

    ret['game'] = game
    return ret


def _decode_hash(data: Mapping[str, object], *, validate_md5: bool) -> GameHash:
    labels = _list(data.get('labels', []), 'labels')

    if not all(isinstance(label, str) for label in labels):
        raise InvalidSnapshot('Invalid labels in snapshot')

    return GameHash(
        md5=_md5(data, 'md5') if validate_md5 else _typed(data, 'md5', str),
        name=_optional_str(data, 'name'),
        labels=tuple(str(label) for label in labels),
        patch_url=_optional_str(data, 'patch_url'),
    )


def _decode_game(game: Mapping[str, object], console_id: int, hashes: tuple[GameHash, ...]) -> Game:
    return Game(
        id=_typed(game, 'id', int),
        title=_typed(game, 'title', str),
        console_id=console_id,
        achievements=_typed(game, 'achievements', int),
        leaderboards=_typed(game, 'leaderboards', int),
        points=_typed(game, 'points', int),
        modified=_optional_str(game, 'modified'),
        hashes=hashes,
    )


def _decode_entry(data: Mapping[str, object], console_id: int) -> SnapshotEntry:
    game_hash = _decode_hash(data, validate_md5=True)

    return SnapshotEntry(
        game=_decode_game(_object(data.get('game'), 'game'), console_id, (game_hash,)),
        hash=game_hash,
    )


def encode_chunk(entries: Sequence[SnapshotEntry]) -> bytes:
    '''Encode the entries of a chunk as zstd-compressed minified JSON.'''
    return zstd.compress(_dump({'entries': [_encode_entry(entry) for entry in entries]}))


def decode_chunk(data: bytes, console_id: int) -> tuple[SnapshotEntry, ...]:
    '''Decode the entries of a chunk for a console, compressed or not, raising InvalidSnapshot if it does not follow the layout.'''
    if data.startswith(_ZSTD_MAGIC):
        try:
            data = zstd.decompress(data)
        except zstd.ZstdError as exc:
            raise InvalidSnapshot(f'Invalid zstd data: {exc}') from exc

    value = _object(_load(data), 'chunk')

    return tuple(_decode_entry(_object(item, 'entry'), console_id) for item in _list(value.get('entries'), 'entries'))


def chunk_entries(entries: Sequence[SnapshotEntry]) -> tuple[tuple[SnapshotEntry, ...], ...]:
    '''Split sorted entries into chunks, as described for the module.'''
    chunks: list[list[SnapshotEntry]] = [[]]
    position = 0

    while position < len(entries):
        md5 = entries[position].hash.md5
        end = position

        while end < len(entries) and entries[end].hash.md5 == md5:
            end += 1

        group = list(entries[position:end])

        if chunks[-1] and len(chunks[-1]) + len(group) > ENTRIES_PER_FILE:
            chunks.append([])

        while len(group) > ENTRIES_PER_FILE - len(chunks[-1]):
            space = ENTRIES_PER_FILE - len(chunks[-1])
            chunks[-1].extend(group[:space])
            group = group[space:]
            chunks.append([])

        chunks[-1].extend(group)
        position = end

    return tuple(tuple(chunk) for chunk in chunks if chunk)


def _index_names(directory: Path) -> frozenset[str]:
    '''Return the names of the chunk files listed by the index in a snapshot directory, or none if it has no valid index.'''
    try:
        return frozenset(file.name for file in SnapshotIndex.from_json(read_shared_bytes(directory / INDEX)).files)
    except (OSError, InvalidSnapshot):
        return frozenset()


def write_snapshot(snapshot: Snapshot, root: Path) -> Path:
    '''Write a snapshot to its directory under `root`, replacing any existing snapshot for the console.

       The chunks are written under names not used by any earlier write,
       and the index then replaces the existing one in a single step, so
       that an existing snapshot is never left partially written. Chunks
       listed by neither the new index nor the one it replaced are then
       deleted, so that snapshots opened before the previous write can
       still be read. Writers hold an exclusive lock on the `.lock` file in
       the directory, so that they cannot delete the chunks of each other.
       Returns the path of the snapshot directory.'''
    return _write_snapshot(snapshot, root)[0]


def _write_snapshot(snapshot: Snapshot, root: Path) -> tuple[Path, bytes]:
    '''Publish a snapshot and return its path and the exact index bytes published.'''
    target = root / str(snapshot.console.id)
    target.mkdir(exist_ok=True)
    token = uuid.uuid4().hex

    with FileLock(target / LOCK):
        previous = _index_names(target)
        written: list[Path] = []

        try:
            files = []

            for chunk in chunk_entries(snapshot.entries()):
                path = target / f'{chunk[0].hash.md5}.{token}{CHUNK_EXTENSION}'
                written.append(path)
                path.write_bytes(encode_chunk(chunk))
                files.append(IndexFile(name=path.name, first=chunk[0].hash.md5, last=chunk[-1].hash.md5, count=len(chunk)))

            index = SnapshotIndex(console=snapshot.console, created=snapshot.created, files=tuple(files))
            staging = target / f'.{INDEX}.{token}'
            written.append(staging)
            index_data = index.to_json()
            staging.write_bytes(index_data)
            replace_file(staging, target / INDEX)
        except BaseException:
            published = _index_names(target)
            for path in written:
                if path.name not in published:
                    path.unlink(missing_ok=True)

            raise

        keep = previous | {file.name for file in files}

        for path in target.iterdir():
            if path.name.endswith(CHUNK_EXTENSION) and path.name not in keep:
                try:
                    path.unlink()
                except OSError as exc:
                    _LOGGER.warning(f'Could not delete unused snapshot chunk {path}: {exc}')

    return target, index_data


def read_snapshot(directory: Path) -> Snapshot:
    '''Read a whole snapshot from its directory.

       Games are listed in the order their first entries appear, with
       their hashes in the order of their entries. A shared lock on the
       `.lock` file in the directory is held while reading, so that the
       snapshot cannot be replaced in the meantime. Snapshots whose lock
       file cannot be opened, such as on read-only storage, where they
       cannot be replaced either, are read without it.'''
    lock = FileLock(directory / LOCK, shared=True)

    try:
        lock.acquire()
    except OSError as exc:
        _LOGGER.debug(f'Reading snapshot {directory} without locking it: {exc}')

    try:
        index = SnapshotIndex.from_json(read_shared_bytes(directory / INDEX))
        games: dict[int, Game] = {}

        for file in index.files:
            for entry in decode_chunk(read_shared_bytes(directory / file.name), index.console.id):
                existing = games.get(entry.game.id)
                games[entry.game.id] = entry.game if existing is None else replace(existing, hashes=existing.hashes + entry.game.hashes)

        return Snapshot(console=index.console, created=index.created, games=tuple(games.values()))
    finally:
        lock.release()


def _merge_hashes(supported: tuple[GameHash, ...], details: tuple[GameHash, ...]) -> tuple[GameHash, ...]:
    '''Merge the supported hashes of a game with the details of the hashes linked to it.

       Hashes are kept in the order they are listed as supported, followed
       by any linked hashes that are not listed as supported.'''
    by_md5 = {game_hash.md5: game_hash for game_hash in details}
    merged = tuple(by_md5.pop(game_hash.md5, game_hash) for game_hash in supported)
    return merged + tuple(by_md5.values())


def _checkpoint_console(data: Mapping[str, object]) -> Console:
    return Console(id=_typed(data, 'id', int), name=_typed(data, 'name', str),
                   active=_typed(data, 'active', bool), game_system=_typed(data, 'game_system', bool))


def _checkpoint_hash(data: Mapping[str, object]) -> GameHash:
    return _decode_hash(data, validate_md5=False)


def _checkpoint_game(data: Mapping[str, object]) -> Game:
    hashes = tuple(_checkpoint_hash(_object(item, 'hash')) for item in _list(data.get('hashes'), 'hashes'))
    return _decode_game(data, _typed(data, 'console_id', int), hashes)


class _DumpProgress:
    '''Responses and published indexes saved during one dump, under the database root's dump lock.

       Individual responses may be read or published in parallel. Files
       are named using fixed names or numerical IDs, and the active
       checkpoint is detached atomically once all snapshots are published.
    '''
    __slots__ = ('directory', 'timestamp', '__publish_lock')

    def __init__(self: Self, root: Path, selection: tuple[int, ...] | None, flags: tuple[bool, bool], created: datetime | None) -> None:
        explicit_timestamp = created.astimezone(UTC).isoformat(timespec='seconds') if created is not None else None
        key = sha256(_dump((1, selection, flags, explicit_timestamp))).hexdigest()
        self.directory = root / _DUMP_PROGRESS / key
        self.directory.mkdir(parents=True, exist_ok=True)
        self.__publish_lock = Lock()
        try:
            self.timestamp = _typed(_object(_load(read_shared_bytes(self.directory / 'run.json')), 'run'), 'created', str)
        except (FileNotFoundError, InvalidSnapshot):
            self.timestamp = explicit_timestamp or datetime.now(UTC).isoformat(timespec='seconds')
            self.record('run.json', _dump({'created': self.timestamp}))

    def record(self: Self, name: str, data: bytes) -> None:
        '''Atomically save one complete response or completion marker.'''
        staging = self.directory / f'.{uuid.uuid4().hex}.tmp'
        try:
            staging.write_bytes(data)
            with self.__publish_lock:
                replace_file(staging, self.directory / name)
        finally:
            staging.unlink(missing_ok=True)

    def load[T: Console | Game | GameHash](self: Self, name: str, decode: Callable[[Mapping[str, object]], T]) -> tuple[T, ...] | None:
        '''Return a saved response, or None when it is missing or invalid.'''
        try:
            items = _list(_load(read_shared_bytes(self.directory / name)), 'saved response')
            return tuple(decode(_object(item, 'saved item')) for item in items)
        except FileNotFoundError:
            pass
        except InvalidSnapshot as exc:
            _LOGGER.warning(f'Ignoring invalid RetroAchievements dump progress for {name}: {exc}')

        return None

    def save(self: Self, name: str, items: tuple[Console | Game | GameHash, ...]) -> None:
        '''Save a response.'''
        self.record(name, _dump([item.info for item in items]))

    def fetch[T: Console | Game | GameHash](
        self: Self, name: str, request: Callable[[], tuple[T, ...]], decode: Callable[[Mapping[str, object]], T],
    ) -> tuple[T, ...]:
        '''Return a saved response, or fetch and immediately save it when missing or invalid.'''
        items = self.load(name, decode)
        if items is None:
            items = request()
            self.save(name, items)
        return items

    def published(self: Self, console: Console, root: Path) -> bool:
        '''Check that the snapshot published by this dump is still present.'''
        try:
            digest = read_shared_bytes(self.directory / f'{console.id}.published')
            target = root / str(console.id)
            with FileLock(target / LOCK, shared=True):
                index_data = read_shared_bytes(target / INDEX)
                if sha256(index_data).digest() != digest:
                    return False
                return all(Path(file.name).name == file.name and (target / file.name).is_file()
                           for file in SnapshotIndex.from_json(index_data).files)
        except (FileNotFoundError, InvalidSnapshot):
            return False

    def finish(self: Self) -> None:
        '''Detach the completed checkpoint before removing its files.'''
        with TemporaryDirectory(dir=self.directory.parent, prefix='.complete-', ignore_cleanup_errors=True) as staging:
            replace_file(self.directory, Path(staging) / 'data')


def active_consoles(root: Path, /) -> tuple[int, ...] | None:
    '''Return the active console IDs or None for a snapshot root without a published selection.'''
    try:
        data = read_shared_bytes(root / ACTIVE_CONSOLES)
    except FileNotFoundError:
        return None

    try:
        consoles = json.loads(data)
    except (UnicodeError, ValueError) as exc:
        raise InvalidSnapshot('Invalid RetroAchievements console selection') from exc

    if not isinstance(consoles, list) or any(type(console) is not int or console < 0 for console in consoles):
        raise InvalidSnapshot('Invalid RetroAchievements console selection')

    return tuple(sorted(set(consoles)))


def prepare_dump(
    client: RetroAchievementsClient,
    root: Path,
    /, *,
    consoles: Iterable[int] | None = None,
    achievements_only: bool = False,
    hash_details: bool = False,
    created: datetime | None = None,
    rate: float = DUMP_RATE,
    concurrency: int = DEFAULT_CONCURRENCY,
    observer: DumpProgressObserver | None = None,
) -> tuple[Path, ...]:
    '''Prepare a dump of RetroAchievements game data from the web API, as one snapshot directory per console.

       Snapshots are written under `root`, which is created if needed, for
       the consoles with the IDs in `consoles`, or for every game system if
       `consoles` is None. Only games with achievements are included if
       `achievements_only` is True.

       If `hash_details` is True, the details of the hashes of every game
       with hashes, including whether they require a patch, are also
       requested. This makes one additional request per game, so it is
       much slower.

       `rate` limits request starts per second, and `concurrency` limits
       outstanding requests. Both apply in addition to any limits of
       `client`. Consoles are processed one at a time, in order, and the
       requests for the hash details of the games of a console are
       pipelined by the calling thread when the transport of `client`
       supports it, so no additional threads are used.
       An interrupted dump resumes from the saved API responses and
       published consoles when retried with the same scope.
       `created` is recorded as the time the snapshots were created, and
       defaults to the time the dump began.
       If supplied, `observer` receives console and game counts, including
       work reused from the checkpoint, on the calling thread only.
       Returns the paths of the snapshot directories written, in the order
       of the consoles.'''
    client = client.limited(rate, concurrency)
    selection = None if consoles is None else tuple(consoles)
    root.mkdir(parents=True, exist_ok=True)

    with FileLock(root / '.dump.lock'):
        progress = _DumpProgress(root, selection, (achievements_only, hash_details), created)
        paths = _prepare_dump(client, root, progress, selection, achievements_only, hash_details, concurrency, observer)
        progress.finish()
        return paths


def _prepare_dump(
    client: RetroAchievementsClient, root: Path, progress: _DumpProgress, selection: tuple[int, ...] | None,
    achievements_only: bool, hash_details: bool, concurrency: int, observer: DumpProgressObserver | None,
) -> tuple[Path, ...]:
    consoles = progress.fetch('consoles.json', lambda: client.consoles(game_systems_only=selection is None), _checkpoint_console)
    known = {console.id: console for console in consoles}
    selected = tuple(known.values()) if selection is None else tuple(known.get(i) or Console(id=i, name=f'Console {i}') for i in selection)
    unique = dict.fromkeys(selected)
    remaining = tuple(console for console in unique if not progress.published(console, root))
    total = len(unique)
    handled = total - len(remaining)
    if observer is not None:
        observer.consoles(handled, total)

    def fetch_games(console: Console) -> tuple[Game, ...]:
        _LOGGER.info(f'Preparing RetroAchievements snapshot for {console.name}')
        if observer is not None:
            observer.games(console, 0, None)
        games = progress.fetch(f'{console.id}.games.json', lambda: client.games(console.id, achievements_only=achievements_only),
                               _checkpoint_game)
        if observer is not None:
            observer.games(console, 0 if hash_details else len(games), len(games))
        return games

    def fetch_details(games: tuple[Game, ...]) -> Iterator[Game]:
        '''Yield the games with the details of their hashes, requesting the details that are not saved yet.'''
        saved = {game.id: progress.load(f'{game.id}.hashes.json', _checkpoint_hash) for game in games if game.hashes}
        missing = tuple(game_id for game_id, details in saved.items() if details is None)
        fetched = client.game_hashes_many(missing, window=concurrency)
        try:
            for game in games:
                if not game.hashes:
                    yield game
                    continue
                details = saved[game.id]
                if details is None:
                    details = next(fetched)
                    progress.save(f'{game.id}.hashes.json', details)
                yield replace(game, hashes=_merge_hashes(game.hashes, details))
        finally:
            fetched.close()

    for console in remaining:
        games = fetch_games(console)
        if hash_details:
            if observer is None:
                games = tuple(fetch_details(games))
            else:
                updated = []
                for game_count, game in enumerate(fetch_details(games), 1):
                    updated.append(game)
                    observer.games(console, game_count, len(games))
                games = tuple(updated)

        _, index_data = _write_snapshot(Snapshot(console=console, created=progress.timestamp, games=games), root)
        progress.record(f'{console.id}.published', sha256(index_data).digest())
        if observer is not None:
            handled += 1
            observer.consoles(handled, total, console)

    return tuple(root / str(console.id) for console in selected)


__all__: Final = (
    'ACTIVE_CONSOLES',
    'CHUNK_EXTENSION',
    'DUMP_RATE',
    'ENTRIES_PER_FILE',
    'FORMAT',
    'INDEX',
    'VERSION',
    'IndexFile',
    'InvalidSnapshot',
    'Snapshot',
    'SnapshotEntry',
    'SnapshotIndex',
    'active_consoles',
    'chunk_entries',
    'decode_chunk',
    'encode_chunk',
    'prepare_dump',
    'read_snapshot',
    'write_snapshot',
    'LOCK',
)
