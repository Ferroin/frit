# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Snapshots of the RetroAchievements games for a console, and preparing them from the web API.

   A snapshot is a zstd-compressed file holding a single minified JSON
   object with the following fields:

   - `format`: always `frit-ra-json`, and always the first field.
   - `version`: the version of the layout, currently 1.
   - `created`: when the snapshot was created, as an ISO 8601 UTC timestamp.
   - `console`: an object with the `id` and `name` of the console.
   - `games`: a list of objects with the `id`, `title`, `achievements`,
     `leaderboards`, and `points` of each game, its `modified` timestamp
     as reported by RetroAchievements if known, and its `hashes`, as a
     list of objects with the `md5` of each hash and, if known, its `name`,
     `labels`, and `patch_url`.

   Optional fields that are not known are left out. Snapshots are loaded as
   ROM databases by frit.dat.formats.ra_json.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'compression.zstd',
    'dataclasses',
    'datetime',
    'frit.core.types.format',
    'frit.dat.retroachievements.api',
    'json',
    'logging',
    'os',
    'pathlib',
    're',
    'tempfile',
    'typing',
)

import json
import logging
import os
import re

from compression import zstd
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING

from frit.core.types.format import InvalidFormat

from .api import Console, Game, GameHash

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping
    from pathlib import Path
    from typing import Final, Self

    from .api import RetroAchievementsClient

FORMAT: Final = 'frit-ra-json'
VERSION: Final = 1
EXTENSION: Final = '.json.zst'

_LOGGER: Final = logging.getLogger(__name__)
_UNSAFE: Final = re.compile(r'[\x00-\x1f/\\:*?"<>|]')


class InvalidSnapshot(InvalidFormat):
    '''Raised when a snapshot does not follow the snapshot layout.'''
    __slots__ = ()


@dataclass(kw_only=True, frozen=True, slots=True)
class Snapshot:
    '''The RetroAchievements games for a console at the time `created`.'''
    console: Console
    created: str
    games: tuple[Game, ...]

    def to_json(self: Self) -> bytes:
        '''Encode the snapshot as minified JSON.'''
        return json.dumps({
            'format': FORMAT,
            'version': VERSION,
            'created': self.created,
            'console': {'id': self.console.id, 'name': self.console.name},
            'games': [_encode_game(game) for game in self.games],
        }, ensure_ascii=False, separators=(',', ':')).encode('utf-8')

    def to_bytes(self: Self) -> bytes:
        '''Encode the snapshot as zstd-compressed minified JSON, as stored in snapshot files.'''
        return zstd.compress(self.to_json())

    @classmethod
    def from_json(cls: type[Snapshot], data: bytes) -> Snapshot:
        '''Decode a snapshot from uncompressed JSON, raising InvalidSnapshot if it does not follow the layout.'''
        try:
            value = json.loads(data)
        except ValueError as exc:
            raise InvalidSnapshot(f'Invalid JSON: {exc}') from exc

        if not isinstance(value, dict) or value.get('format') != FORMAT:
            raise InvalidSnapshot(f'Not a {FORMAT} snapshot')

        if value.get('version') != VERSION:
            raise InvalidSnapshot(f'Unsupported snapshot version {value.get("version")!r}')

        console = _object(value.get('console'), 'console')
        console_id = _typed(console, 'id', int)

        return cls(
            console=Console(id=console_id, name=_typed(console, 'name', str)),
            created=_typed(value, 'created', str),
            games=tuple(_decode_game(_object(game, 'game'), console_id) for game in _list(value.get('games'), 'games')),
        )

    @classmethod
    def from_bytes(cls: type[Snapshot], data: bytes) -> Snapshot:
        '''Decode a snapshot from zstd-compressed JSON, raising InvalidSnapshot if it is not valid.'''
        try:
            return cls.from_json(zstd.decompress(data))
        except zstd.ZstdError as exc:
            raise InvalidSnapshot(f'Invalid zstd data: {exc}') from exc


def _encode_game(game: Game) -> dict[str, object]:
    ret: dict[str, object] = {
        'id': game.id,
        'title': game.title,
        'achievements': game.achievements,
        'leaderboards': game.leaderboards,
        'points': game.points,
    }

    if game.modified is not None:
        ret['modified'] = game.modified

    ret['hashes'] = [_encode_hash(game_hash) for game_hash in game.hashes]
    return ret


def _encode_hash(game_hash: GameHash) -> dict[str, object]:
    ret: dict[str, object] = {'md5': game_hash.md5}

    if game_hash.name is not None:
        ret['name'] = game_hash.name

    if game_hash.labels:
        ret['labels'] = list(game_hash.labels)

    if game_hash.patch_url is not None:
        ret['patch_url'] = game_hash.patch_url

    return ret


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


def _decode_game(data: Mapping[str, object], console_id: int) -> Game:
    return Game(
        id=_typed(data, 'id', int),
        title=_typed(data, 'title', str),
        console_id=console_id,
        achievements=_typed(data, 'achievements', int),
        leaderboards=_typed(data, 'leaderboards', int),
        points=_typed(data, 'points', int),
        modified=_optional_str(data, 'modified'),
        hashes=tuple(_decode_hash(_object(item, 'hash')) for item in _list(data.get('hashes'), 'hashes')),
    )


def _decode_hash(data: Mapping[str, object]) -> GameHash:
    labels = _list(data.get('labels', []), 'labels')

    if not all(isinstance(label, str) for label in labels):
        raise InvalidSnapshot('Invalid labels in snapshot')

    return GameHash(
        md5=_typed(data, 'md5', str).lower(),
        name=_optional_str(data, 'name'),
        labels=tuple(str(label) for label in labels),
        patch_url=_optional_str(data, 'patch_url'),
    )


def snapshot_name(console: Console) -> str:
    '''Return the file name of the snapshot for a console: its zero-padded ID and its name, with characters unsafe for file names replaced.'''
    return f'{console.id:03} - {_UNSAFE.sub("_", console.name)}{EXTENSION}'


def _merge_hashes(supported: tuple[GameHash, ...], details: tuple[GameHash, ...]) -> tuple[GameHash, ...]:
    '''Merge the supported hashes of a game with the details of the hashes linked to it.

       Hashes are kept in the order they are listed as supported, followed
       by any linked hashes that are not listed as supported.'''
    by_md5 = {game_hash.md5: game_hash for game_hash in details}
    merged = tuple(by_md5.pop(game_hash.md5, game_hash) for game_hash in supported)
    return merged + tuple(by_md5.values())


def write_snapshot(snapshot: Snapshot, directory: Path) -> Path:
    '''Write a snapshot to its file in a directory, replacing any existing snapshot for the console.

       The file is written to a temporary file in the directory first, and
       then moved into place, so that an existing snapshot is never left
       partially written.'''
    path = directory / snapshot_name(snapshot.console)

    with NamedTemporaryFile(dir=directory, prefix='.', suffix=EXTENSION, delete=False) as output:
        try:
            output.write(snapshot.to_bytes())
        except BaseException:
            os.unlink(output.name)
            raise

    os.replace(output.name, path)
    return path


def prepare_dump(
    client: RetroAchievementsClient,
    directory: Path,
    /, *,
    consoles: Iterable[int] | None = None,
    achievements_only: bool = False,
    hash_details: bool = False,
    created: datetime | None = None,
) -> tuple[Path, ...]:
    '''Prepare a dump of RetroAchievements game data from the web API, as one snapshot file per console.

       Snapshots are written to `directory`, which is created if needed, for
       the consoles with the IDs in `consoles`, or for every game system if
       `consoles` is None. Only games with achievements are included if
       `achievements_only` is True.

       If `hash_details` is True, the details of the hashes of every game
       with hashes, including whether they require a patch, are also
       requested. This makes one additional request per game, so it is
       much slower and should be used sparingly.

       `created` is recorded as the time the snapshots were created, and
       defaults to the current time. Returns the paths of the snapshots
       written, in the order of the consoles.'''
    timestamp = (created or datetime.now(UTC)).astimezone(UTC).isoformat(timespec='seconds')
    known = {console.id: console for console in client.consoles(game_systems_only=consoles is None)}
    selected = tuple(known.values()) if consoles is None else tuple(known.get(i) or Console(id=i, name=f'Console {i}') for i in consoles)
    directory.mkdir(parents=True, exist_ok=True)
    paths = []

    for console in selected:
        _LOGGER.info(f'Preparing RetroAchievements snapshot for {console.name}')
        games = client.games(console.id, achievements_only=achievements_only)

        if hash_details:
            games = tuple(
                replace(game, hashes=_merge_hashes(game.hashes, client.game_hashes(game.id))) if game.hashes else game
                for game in games
            )

        paths.append(write_snapshot(Snapshot(console=console, created=timestamp, games=games), directory))

    return tuple(paths)


__all__: Final = (
    'EXTENSION',
    'FORMAT',
    'VERSION',
    'InvalidSnapshot',
    'Snapshot',
    'prepare_dump',
    'snapshot_name',
    'write_snapshot',
)
