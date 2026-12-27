# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Database plugins, which manage a local copy of a ROM database so that users do not need to supply their own DAT files.

   A database plugin is a subclass of DatabasePlugin. It fetches the files
   of its database with `fetch()`, or finds a local copy of them with
   `_discover()`, and parses them into frit DAT caches with `populate()`,
   which `collection` then matches against.

   The data of a database is kept in a directory named after its ID under
   the state directory given by the `state_dir` option of the plugin,
   which frontends set to their own state directory:

   - `<db_id>/dats/`: the files written by `fetch()`.
   - `<db_id>/parsed/`: the parsed data written by `populate()`. It holds
     `current.json`, which names the generation directory holding the
     current parsed data and records the state of the source files it was
     made from, and one generation directory for each version of the
     parsed data, each holding one frit DAT cache per database, as
     described for frit.core.dat.formats.frit_cache. A generation is only
     deleted once no collection is reading it.

   Plugins declared with `fetchable=False` cannot fetch their database,
   and only use the local copies that `_discover()` finds.

   The files a database is parsed from can be copied out of frit with
   `DatabasePlugin.export()`, unless the plugin was declared with
   `exportable=False`.

   The loaded database plugins of a plugin manager are returned by
   `database_plugins()`, keyed by database ID.'''

import logging
import re

from collections.abc import Callable
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, field
from enum import Enum
from typing import TYPE_CHECKING, Protocol, cast
lazy import json
lazy import os
lazy import shutil
lazy import uuid
lazy import warnings
lazy import weakref

lazy from pathlib import Path
lazy from threading import Lock

from frit.core.plugin import PATH_OPTION, FritPlugin, PluginException, _PluginMeta
from frit.core.types.cache import KeyedLock
from frit.core.types.exceptions import FRITException
lazy from frit.core.file.node import get_node
lazy from frit.core.filelock import FileLock
lazy from frit.core.plugin import PluginKind, PluginState, active_plugin_manager
lazy from frit.core.util import path_dependencies_unchanged

from .collection import DatabaseCollection
lazy from .collection import ScanError
lazy from .formats.frit_cache import HEADER, DATCache, write_cache
lazy from ..types.warnings import PluginWarning
lazy from ..util import CORE_PREFIX, read_shared_bytes, rename_path, replace_file

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence
    from typing import Any, ClassVar, Final, Self

    from frit.core.plugin import PluginManager, PluginRef
    from frit.core.util import PathDependency

    from .base import ROMDatabase

_LOGGER: Final = logging.getLogger(__name__)

_DB_ID: Final = re.compile(r'[a-z0-9][a-z0-9_-]*')
_GENERATION: Final = re.compile(r'[0-9a-f]{32}')

MANIFEST: Final = 'current.json'
'''The name of the file in the parsed data directory that names the current generation.'''

_MANIFEST_VERSION: Final = 0
_FETCH_LOCK: Final = 'fetch.lock'

_FETCH_LAYOUT_VERSION: Final = 1
'''The version of the layout of the files fetched by plugins that give `staged_fetch=True`.

   Version 1 keeps each fetch in a generation directory under `fetch_path`, named by the manifest there. Version 0,
   which has no manifest, kept the files in the `dats` directory of the state directory, swapped with `dats.new` and
   `dats.old` directories next to it, which cannot be renamed on Windows while a file in them is open. Version 0
   files are converted when the fetch lock is next held exclusively, and are read until then.'''
_LEGACY_FETCH_DIRS: Final = ('dats', 'dats.old', 'dats.new')
_POPULATE_LOCK: Final = 'populate.lock'
_MANIFEST_LOCK: Final = 'manifest.lock'

# Serializes fetching and populating within the process, in addition to the file locks that serialize them between processes.
_PATH_LOCKS: Final[KeyedLock[Path]] = KeyedLock()


class DatabaseError(FRITException):
    '''Raised when a database cannot be fetched, populated, or accessed.'''
    __slots__ = ()


class DatabaseConfigError(DatabaseError):
    '''Raised when configuration needed to fetch or access a database is missing or invalid.'''
    __slots__ = ()


class DatabaseParseError(DatabaseError):
    '''Raised by `DatabasePlugin.populate()` when none of the databases found in the sources could be parsed.

       `errors` holds the source files that could not be parsed, as
       for `PopulateResult.errors`.'''
    __slots__ = ('errors',)

    def __init__(self: Self, message: str, errors: Sequence[ScanError], /) -> None:
        super().__init__(message)
        self.errors = tuple(errors)

    def __reduce__(self: Self) -> tuple[type[Self], tuple[str, Sequence[ScanError]], dict[str, object] | None]:
        return type(self), (str(self), self.errors), self.__dict__ or None


class ProgressUnit(Enum):
    '''What the counts of a progress step measure.'''
    ITEMS = 'items'
    '''Items such as files or requests.'''
    BYTES = 'bytes'
    '''Bytes downloaded or written.'''


class ProgressStep(Protocol):
    '''One step of the progress of a fetch, as yielded by a FetchProgress context.

       Steps may be updated from any thread.'''

    def advance(self: Self, count: int = 1, /) -> None:
        '''Record that `count` more units of the step are done.'''

    def update(self: Self, completed: int, total: int | None, /) -> None:
        '''Set the units done and the total units of the step, which is None when unknown.'''


type FetchProgress = Callable[[str, int | None, ProgressUnit], AbstractContextManager[ProgressStep]]
'''Callback reporting the progress of `DatabasePlugin.fetch()`.

   It is called with a user-facing label, the total number of units of the
   step, which is None when unknown, and the unit, and returns a context
   manager that is entered for the duration of the step and yields the
   ProgressStep to update. A fetch may have any number of steps, and steps
   may overlap, such as one step per item being downloaded in parallel.'''

type PopulateProgress = Callable[[int, int], None]
'''Callback reporting the progress of `DatabasePlugin.populate()` with the number of databases processed and the total.'''


@dataclass(kw_only=True, frozen=True, slots=True)
class FetchOptions:
    '''Options adjusting how `DatabasePlugin.fetch()` fetches data.

       Plugins MAY accept subclasses with options of their own.'''
    force: bool = False
    '''Fetch every file again, even those that are believed to be up to date.'''
    connection_retries: int = 0
    '''How many times a failed connection or interrupted download may be retried.'''


@dataclass(kw_only=True, frozen=True, slots=True)
class PopulateResult:
    '''The result of `DatabasePlugin.populate()`.'''
    updated: bool
    '''Whether the parsed data was written again. It is False if it was already up to date.'''
    databases: int
    '''The number of databases in the parsed data, or 0 if it was not written again.'''
    errors: tuple[ScanError, ...] = ()
    '''The source files that were detected as databases but could not be parsed.'''
    incomplete: bool = False
    '''Whether the parsed data was written without the databases of `errors`, as for `DatabasePlugin.incomplete`.'''


def _paths(value: object, name: str) -> tuple[Path, ...] | None:
    '''Convert an option holding a list of paths, raising TypeError if it holds anything else.'''
    if value is None:
        return None

    if isinstance(value, (str, os.PathLike)) or not isinstance(value, (list, tuple)):
        raise TypeError(f'{name} must be a list of paths, not {value!r}')

    for item in value:
        if not isinstance(item, (str, os.PathLike)):
            raise TypeError(f'{name} must be a list of paths, not {value!r}')

    return tuple(Path(item) for item in value)


@dataclass(kw_only=True, frozen=True, slots=True)
class DatabasePluginConfig:
    '''Configuration accepted by every database plugin.

       Plugins that need options of their own SHOULD subclass this.'''
    state_dir: Path | None = field(default=None, metadata=PATH_OPTION, doc=(
        'Directory holding the fetched and parsed data of the database, in a subdirectory named after its ID. '
        'Defaults to the `state-dir` option of the configuration.'
    ))
    source_url: str | None = field(default=None, doc=(
        'URL the database is fetched from, replacing the default URL of the database, or `null` for the default.'
    ))
    discover_paths: tuple[Path, ...] | None = field(default=None, metadata=PATH_OPTION, doc=(
        'Paths searched for a local copy of the database files when none have been fetched, replacing the default '
        'locations, or `null` for the default locations.'
    ))
    mem_entries: int | None = field(default=None, doc=(
        'Largest number of chunks of entries that each DAT in the parsed data of the database keeps in memory while '
        'matching, or `null` for the default of frit DAT caches. Defaults to the `cache.dat.mem-entries` option of the '
        'configuration.'
    ))

    def __post_init__(self: Self) -> None:
        if self.state_dir is not None:
            if not isinstance(self.state_dir, (str, os.PathLike)):
                raise TypeError(f'state_dir must be a path, not {self.state_dir!r}')

            object.__setattr__(self, 'state_dir', Path(self.state_dir))

        if self.source_url is not None and not isinstance(self.source_url, str):
            raise TypeError(f'source_url must be a string, not {self.source_url!r}')

        object.__setattr__(self, 'discover_paths', _paths(self.discover_paths, 'discover_paths'))

        if self.mem_entries is not None:
            if type(self.mem_entries) is not int:
                raise TypeError(f'mem_entries must be an integer, not {self.mem_entries!r}')

            if self.mem_entries < 1:
                raise ValueError(f'mem_entries must be at least 1, not {self.mem_entries}')


@dataclass(kw_only=True, frozen=True, slots=True)
class _DatabasePluginMeta(_PluginMeta):
    '''Metadata for a database plugin, given as class parameters of DatabasePlugin.'''
    staged_fetch: bool = False
    '''Whether `DatabasePlugin.fetch()` runs `_fetch()` on a staging copy of `fetch_path`, published only if it succeeds.'''


@dataclass(kw_only=True, frozen=True, slots=True)
class DatabaseInfo:
    '''Metadata of the database managed by a database plugin, given as class parameters of DatabasePlugin.'''
    db_id: str
    '''ID of the database, used to select it and to name its directory in the state directory. The ID `all` is reserved.'''
    description: str
    '''User-friendly description of the database.'''
    dat_format: str
    '''ID of the DAT format of the files the database is fetched as, as registered with frit.core.dat.registry.DATABASE_REGISTRY.'''
    homepage: str
    '''URL of the primary web page of the database.'''
    remote: bool
    '''Whether the database can be accessed remotely, with `DatabasePlugin.remote_collection`.'''
    exportable: bool = True
    '''Whether the files of the database may be exported with `DatabasePlugin.export()`.'''
    fetchable: bool = True
    '''Whether the database can be fetched with `DatabasePlugin.fetch()`, rather than only found locally with `_discover()`.'''


@dataclass(kw_only=True, frozen=True, slots=True)
class _Manifest:
    '''The contents of the manifest of the parsed data of a database.'''
    generation: str
    sources: frozendict[str, tuple[int, int]]
    source_key: str | None = None
    incomplete: bool = False
    errors: tuple[tuple[str, str], ...] = ()
    dependencies: tuple[PathDependency, ...] | None = None
    '''Files outside the sources that the databases were read from, or None if the manifest predates recording them.'''
    file_names: bool = False
    '''Whether the parsed data has the names of the files that the databases were read from, which older data lacks.'''

    def current(self: Self, sources: frozendict[str, tuple[int, int]], source_key: str | None, /) -> bool:
        '''Whether the parsed data was made from sources in the state `sources`, with `source_key`, and other files as they are now.'''
        return (
            self.sources == sources and self.source_key == source_key and self.dependencies is not None and self.file_names
            and path_dependencies_unchanged(self.dependencies)
        )


class _ParsedCollection(DatabaseCollection):
    '''A collection of the parsed data of a database, which keeps its generation from being deleted while it exists.'''
    __slots__ = ('__weakref__',)


class _SharedRelease:
    '''Call a release function once every holder of a share has released it.

       Each call of share() adds a holder and returns the function that
       holder calls to release its share. Calling a returned function
       more than once releases only one share. Instances are thread safe.'''
    __slots__ = (
        '__holders',
        '__lock',
        '__release',
    )

    def __init__(self: Self, release: Callable[[], None], /) -> None:
        self.__release: Callable[[], None] | None = release
        self.__holders = 0
        self.__lock = Lock()

    def share(self: Self) -> Callable[[], None]:
        '''Add a holder, and return the function that releases its share.'''
        with self.__lock:
            if self.__release is None:
                raise RuntimeError('Every share has already been released')

            self.__holders += 1

        released = False
        guard = Lock()

        def release() -> None:
            nonlocal released

            with guard:
                if released:
                    return

                released = True

            with self.__lock:
                self.__holders -= 1
                last = self.__release if self.__holders == 0 else None

                if last is not None:
                    self.__release = None

            if last is not None:
                last()

        return release


def _source_state(roots: Sequence[Path]) -> frozendict[str, tuple[int, int]]:
    '''Return the size and modification time of every file under the given roots, keyed by path.'''
    state: dict[str, tuple[int, int]] = {}

    for root in roots:
        files = (root,) if not root.is_dir() else sorted(p for p in root.rglob('*') if not p.name.startswith('.') and p.is_file())

        for file in files:
            stat = file.stat()
            state[str(file)] = (stat.st_size, stat.st_mtime_ns)

    return frozendict(state)


def _source_files(sources: Sequence[Path]) -> dict[Path, Path]:
    '''Map the relative path that each file under the given sources is exported as to the file.

       A source that is a file is exported under its own name, and the
       files in a source directory under their path relative to it. Files
       whose names start with `.`, such as temporary files, are left out.
       Raises DatabaseError if two files would be exported under the same
       relative path.'''
    files: dict[Path, Path] = {}

    for root in sources:
        found = sorted(file for file in root.rglob('*') if not file.name.startswith('.') and file.is_file()) if root.is_dir() else [root]

        for file in found:
            relative = file.relative_to(root) if file is not root else Path(root.name)

            if relative in files:
                raise DatabaseError(f'Both {files[relative]} and {file} would be exported as {relative}.')

            files[relative] = file

    return files


def copy_sources(sources: Sequence[Path], target: Path, /, *, link: bool = False) -> int:
    '''Copy the files under `sources` into the new directory `target`, and return how many were copied.

       The files are laid out as described for `DatabasePlugin.export()`.
       The parent of `target` is created if needed, but `target` itself
       MUST NOT exist. With `link`, files are hard linked instead of copied
       where possible, which MUST only be used when the copies will not be
       modified. Raises DatabaseError if two files would be exported under
       the same path, and FileExistsError if `target` exists.'''
    files = _source_files(sources)
    target.mkdir(parents=True)

    for relative, file in files.items():
        destination = target / relative
        destination.parent.mkdir(parents=True, exist_ok=True)

        if link:
            try:
                os.link(file, destination)
                continue
            except OSError:
                pass

        shutil.copy2(file, destination)

    return len(files)


def _link_or_copy(source: str, destination: str, /) -> None:
    '''Hard link `source` to `destination`, or copy it if it cannot be linked, as the `copy_function` of shutil.copytree().'''
    try:
        os.link(source, destination)
    except OSError:
        shutil.copy2(source, destination)


def _write_atomic(path: Path, data: bytes, /) -> None:
    '''Write a file under a temporary name and move it into place.'''
    tmp = path.with_name(f'.{path.name}.{uuid.uuid4().hex}.tmp')

    try:
        tmp.write_bytes(data)
        replace_file(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


class DatabasePlugin[ConfigT: DatabasePluginConfig = DatabasePluginConfig](FritPlugin[ConfigT]):
    '''Base class for plugins that manage a ROM database.

       Subclasses that are loaded as plugins MUST give the `db_id`,
       `description`, `dat_format`, and `homepage` class parameters
       together with `name`, and MAY give `remote`, which defaults to
       False, and the other class parameters of FritPlugin:

       `class MyDatabase(DatabasePlugin, name='My database', db_id='mydb', description='My database', dat_format='logiqx-xml',
       homepage='https://example.com/'):`

       They MAY also give `exportable=False` for databases whose files
       MUST NOT be copied out of frit with `export()`, such as databases
       whose terms do not allow the data to be redistributed.

       They MAY also give `fetchable=False` for databases that cannot be
       fetched, and are only available from the local copies that
       `_discover()` finds, such as databases generated by a locally
       installed program.

       They are recorded in `DB_INFO`, as described for DatabaseInfo.

       Plugins that fetch a set of files that MUST be used together, such
       as files that include each other, SHOULD give `staged_fetch=True`,
       which MUST NOT be combined with `fetchable=False`. `fetch()` then
       runs `_fetch()` on a new generation directory under `fetch_path`,
       holding a copy of the current files, and publishes it only if
       `_fetch()` succeeds, so that readers never see the files of a
       fetch that failed part way. Plugins that
       rely on files kept from a failed fetch, such as to resume it, MUST
       NOT give it. It is recorded in `META`, as described for
       _DatabasePluginMeta, and like the other class parameters is not
       inherited by subclasses.
       Database IDs MUST consist of lowercase ASCII letters, digits, `-`,
       and `_`, starting with a letter or digit. A plugin that does not
       declare its own configuration uses DatabasePluginConfig, and one
       that does MUST use a subclass of it.

       Subclasses MUST implement `_fetch()` unless they give
       `fetchable=False`, in which case they MUST NOT implement it and
       MUST override `_discover()`. They MAY override `_discover()`,
       `_default_discover_paths()`, `_remote_collection()`,
       `_parse_paths()`, `_parse_sources()`, `_parse_options()`,
       `_source_key()`, `_export_sources()`, and `_match_options()`. `plugin_load()` does
       nothing by default.

       Fetching and populating are serialized across threads and
       processes, and readers of the parsed data are never affected by a
       later `populate()`. Instances are otherwise safe to use from
       several threads at once.'''
    __slots__ = (
        '__collection',
        '__lock',
    )

    META: ClassVar[_DatabasePluginMeta]
    DB_INFO: ClassVar[DatabaseInfo]

    def __init_subclass__(
        cls: type[Self],
        /, *,
        name: str | None = None,
        config: type[object] | None = None,
        db_id: str | None = None,
        description: str | None = None,
        dat_format: str | None = None,
        homepage: str | None = None,
        remote: bool = False,
        exportable: bool = True,
        fetchable: bool = True,
        staged_fetch: bool = False,
        requires: Sequence[PluginRef] = (),
        config_requirements: Mapping[str, str] = frozendict(),
        meta: type[_DatabasePluginMeta] = _DatabasePluginMeta,
        **kwargs: Any,
    ) -> None:
        if name is not None and config is None:
            config = DatabasePluginConfig

        if config is not None and not (isinstance(config, type) and issubclass(config, DatabasePluginConfig)):
            raise PluginException('The configuration of database plugins must subclass DatabasePluginConfig.')

        if staged_fetch and not fetchable:
            raise PluginException('Database plugins that give fetchable=False must not give staged_fetch=True.')

        super().__init_subclass__(
            name=name, config=config, requires=requires, config_requirements=config_requirements, meta=meta,
            staged_fetch=bool(staged_fetch), **kwargs,
        )
        params = (db_id, description, dat_format, homepage)

        if all(param is None for param in params) and not remote and exportable and fetchable:
            if name is not None and not hasattr(cls, 'DB_INFO'):
                raise PluginException('Database plugins must specify the db_id, description, dat_format, and homepage class parameters.')

            return

        if any(not isinstance(param, str) or not param for param in params):
            raise PluginException('The db_id, description, dat_format, and homepage class parameters of database plugins must be '
                                  'non-empty strings given together.')

        if db_id == 'all':
            raise PluginException("The database ID 'all' is reserved.")

        if _DB_ID.fullmatch(db_id or '') is None:
            raise PluginException(f'Invalid database ID: {db_id!r}')

        implements_fetch = cls._fetch is not DatabasePlugin._fetch

        if fetchable != implements_fetch:
            raise PluginException(
                'Database plugins must implement _fetch() unless they give fetchable=False, and must not implement it if they do.',
            )

        if not fetchable and cls._discover is DatabasePlugin._discover:
            raise PluginException('Database plugins that give fetchable=False must implement _discover().')

        cls.DB_INFO = DatabaseInfo(
            db_id=str(db_id), description=str(description), dat_format=str(dat_format), homepage=str(homepage), remote=bool(remote),
            exportable=bool(exportable), fetchable=bool(fetchable),
        )

    def __init__(self: Self, config: ConfigT) -> None:
        super().__init__(config)
        # The generation the collection reads, and the collection.
        self.__collection: tuple[str, DatabaseCollection] | None = None
        self.__lock = Lock()

    @property
    def plugin_provides_databases(self: Self) -> bool:
        return True

    @classmethod
    def match_options(cls: type[Self], values: Sequence[str], /) -> frozendict[str, object]:
        '''Return the configuration options that select the parts of the database matched by `values`.

           What the values match depends on the database, as described for
           `_match_options()`, which is only called when there are values.
           Frontends use this to let users select part of a database for one
           update. Raises DatabaseConfigError if the database does not
           support match values, or if they are invalid for it.'''
        return cls._match_options(tuple(values)) if values else frozendict()

    @classmethod
    def _match_options(cls: type[Self], values: tuple[str, ...], /) -> frozendict[str, object]:
        '''Return the configuration options that select the parts of the database matched by the non-empty `values`.

           Overrides SHOULD map the values to the options that filter the
           database, such as a filename pattern. The default implementation
           raises DatabaseConfigError, as the database does not support
           match values.'''
        raise DatabaseConfigError(f'The {cls.DB_INFO.db_id} database does not support match values.')

    def plugin_load(self: Self) -> None:
        '''Do nothing. Database plugins do their work when they are used.'''

    def plugin_unload(self: Self) -> None:
        '''Drop the collection, so that the parsed data it reads can be deleted by a later `populate()` once nothing uses it.'''
        with self.__lock:
            self.__collection = None

    @property
    def state_path(self: Self) -> Path:
        '''The directory holding the data of the database, which is named after its ID in the configured state directory.

           Raises DatabaseConfigError if no state directory is configured.'''
        state_dir = self.config.state_dir

        if state_dir is None:
            raise DatabaseConfigError(f'No state directory is configured for the {self.DB_INFO.db_id} database.')

        return state_dir / self.DB_INFO.db_id

    @property
    def fetch_path(self: Self) -> Path:
        '''The directory that `fetch()` stores the files of the database in.

           For plugins that give `staged_fetch=True`, this holds a
           generation directory for each fetch, of which the one named by
           the manifest in it is published, as given by
           `_published_fetch_path()`.'''
        return self.state_path / ('fetched' if type(self).META.staged_fetch else 'dats')

    @property
    def parsed_path(self: Self) -> Path:
        '''The directory that `populate()` stores the parsed data in.'''
        return self.state_path / 'parsed'

    @property
    def source_url(self: Self) -> str | None:
        '''The URL configured with the `source_url` option, or None to use the default URL of the database.'''
        return self.config.source_url

    @property
    def discover_paths(self: Self) -> tuple[Path, ...]:
        '''The paths that `_discover()` searches, which are the `discover_paths` option if given, or `_default_discover_paths()`.'''
        paths = self.config.discover_paths
        return self._default_discover_paths() if paths is None else paths

    def _default_discover_paths(self: Self) -> tuple[Path, ...]:
        '''Return the default paths searched for a local copy of the database. The default implementation returns no paths.'''
        return ()

    @contextmanager
    def __exclusive(self: Self, name: str, /) -> Iterator[None]:
        '''Hold the process and file locks named `name` in the state directory of the database.'''
        state = self.state_path

        with _PATH_LOCKS.hold(state.resolve() / name):
            state.mkdir(parents=True, exist_ok=True)

            with FileLock(state / name):
                yield

    @contextmanager
    def _hold_fetch_files(self: Self) -> Iterator[None]:
        '''Keep the fetched files stable for readers that access them directly.'''
        state = self.state_path
        state.mkdir(parents=True, exist_ok=True)
        with FileLock(state / _FETCH_LOCK, shared=True):
            yield

    def clean(self: Self, *, parsed: bool = False) -> None:
        '''Remove the managed DAT files and optionally discard the parsed data.

           Discovered sources are left in place. Parsed generations still in
           use are kept until a later clean or populate can remove them.'''
        if self.state_path.is_symlink():
            raise DatabaseError(f'Cannot clean a symlinked database state directory: {self.state_path}')

        with self.__exclusive(_FETCH_LOCK):
            if type(self).META.staged_fetch:
                # The fetched files are unpublished first, so that they are not read if removing them fails part way.
                (self.fetch_path / MANIFEST).unlink(missing_ok=True)
                self.__remove_legacy_fetch()

            try:
                shutil.rmtree(self.fetch_path)
            except FileNotFoundError:
                pass

            if parsed:
                with self.__exclusive(_POPULATE_LOCK), self.__lock:
                    directory = self.parsed_path
                    if directory.is_symlink():
                        raise DatabaseError(f'Cannot clean a symlinked parsed directory: {directory}')
                    if directory.is_dir():
                        with FileLock(directory / _MANIFEST_LOCK):
                            (directory / MANIFEST).unlink(missing_ok=True)
                            self.__collection = None
                            self.__cleanup(None)

    def fetch(self: Self, progress: FetchProgress | None = None, options: FetchOptions | None = None) -> None:
        '''Fetch the files of the database into `fetch_path`, with `_fetch()`.

           `progress` is passed on to `_fetch()` to report its progress, as
           described for FetchProgress. Concurrent fetches of the same
           database are serialized. Raises DatabaseError if the database is
           not fetchable, as given by `DB_INFO.fetchable`.'''
        if not self.DB_INFO.fetchable:
            raise DatabaseError(f'The {self.DB_INFO.db_id} database cannot be fetched; it only uses local copies found on this system.')

        options = FetchOptions() if options is None else options

        with self.__exclusive(_FETCH_LOCK):
            target = self.fetch_path

            if not type(self).META.staged_fetch:
                target.mkdir(parents=True, exist_ok=True)
                self._fetch(target, progress, options)
                return

            current = self.__convert_legacy_fetch()
            target.mkdir(parents=True, exist_ok=True)
            generation = uuid.uuid4().hex
            staging = target / generation

            try:
                if current is not None:
                    # Fetches only replace files, so unchanged files can be shared with the published ones.
                    shutil.copytree(target / current, staging, symlinks=True, copy_function=_link_or_copy)
                else:
                    staging.mkdir()

                self._fetch(staging, progress, options)
                self.__publish_fetch(generation)
            except BaseException:
                shutil.rmtree(staging, ignore_errors=True)
                raise

            self.__remove_unused_fetches(generation)

    def __fetch_generation(self: Self) -> str | None:
        '''Return the generation of fetched files named by the manifest in `fetch_path`, or None if there is none.

           Unreadable or invalid manifests are ignored, so that the next fetch
           replaces them, but DatabaseError is raised for manifests of later
           layout versions, so that their files are left alone.'''
        try:
            data = json.loads(read_shared_bytes(self.fetch_path / MANIFEST))
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as exc:
            _LOGGER.warning(f'Ignoring unreadable fetch manifest of the {self.DB_INFO.db_id} database: {exc}')
            return None

        version = data.get('version') if isinstance(data, dict) else None
        generation = data.get('generation') if isinstance(data, dict) else None

        if isinstance(version, int) and not isinstance(version, bool) and version > _FETCH_LAYOUT_VERSION:
            raise DatabaseError(
                f'The fetched files of the {self.DB_INFO.db_id} database use layout version {version}, '
                f'but this version of frit only supports version {_FETCH_LAYOUT_VERSION}.',
            )

        if (
            type(version) is not int or version != _FETCH_LAYOUT_VERSION or not isinstance(generation, str)
            or _GENERATION.fullmatch(generation) is None
        ):
            _LOGGER.warning(f'Ignoring invalid fetch manifest of the {self.DB_INFO.db_id} database.')
            return None

        return generation

    def __publish_fetch(self: Self, generation: str, /) -> None:
        '''Make `generation` the published generation of fetched files by replacing the manifest naming it.'''
        _write_atomic(
            self.fetch_path / MANIFEST, json.dumps({'version': _FETCH_LAYOUT_VERSION, 'generation': generation}).encode('utf-8'),
        )

    def __legacy_fetch_path(self: Self) -> Path | None:
        '''Return the directory holding files fetched with layout version 0 that readers used, or None if there is none.

           This is `dats` in the state directory, or `dats.old` if a fetch
           was interrupted after moving `dats` aside.'''
        state = self.state_path

        for name in _LEGACY_FETCH_DIRS[:2]:
            path = state / name
            if path.is_dir() and not path.is_symlink():
                return path

        return None

    def __remove_legacy_fetch(self: Self) -> None:
        '''Remove the directories of layout version 0 from the state directory, as far as possible.'''
        state = self.state_path

        for name in _LEGACY_FETCH_DIRS:
            path = state / name

            if path.is_symlink():
                path.unlink()
            else:
                shutil.rmtree(path, ignore_errors=True)

    def __convert_legacy_fetch(self: Self) -> str | None:
        '''Convert files fetched with layout version 0 to the current layout, returning the published generation.

           The fetch lock MUST be held exclusively. The files are linked or
           copied into a new generation, so that this works while they are
           open, and the directories of version 0 are then removed. Those
           that cannot be removed, such as because their files are open, are
           removed by a later call.'''
        current = self.__fetch_generation()

        if current is None and (legacy := self.__legacy_fetch_path()) is not None:
            generation = uuid.uuid4().hex
            target = self.fetch_path / generation
            target.parent.mkdir(parents=True, exist_ok=True)

            try:
                shutil.copytree(legacy, target, symlinks=True, copy_function=_link_or_copy)
                self.__publish_fetch(generation)
            except BaseException:
                shutil.rmtree(target, ignore_errors=True)
                raise

            _LOGGER.info(f'Converted the fetched files of the {self.DB_INFO.db_id} database to layout version {_FETCH_LAYOUT_VERSION}.')
            current = generation

        self.__remove_legacy_fetch()
        return current

    def __remove_unused_fetches(self: Self, current: str | None, /) -> None:
        '''Remove the generations of fetched files other than `current`, as far as possible.

           The fetch lock MUST be held exclusively, so that no reader uses
           them. Files that frit or other programs still hold open on
           Windows can keep a generation from being removed completely, in
           which case a later fetch removes the rest.'''
        try:
            entries = tuple(self.fetch_path.iterdir())
        except FileNotFoundError:
            return

        for entry in entries:
            if entry.name != current and _GENERATION.fullmatch(entry.name) is not None and not entry.is_symlink() and entry.is_dir():
                shutil.rmtree(entry, ignore_errors=True)

    def _published_fetch_path(self: Self) -> Path | None:
        '''Return the directory holding the fetched files that readers use, or None if there is none.

           This is `fetch_path` for plugins that do not give
           `staged_fetch=True`. For those that do, it is the generation
           named by the manifest in `fetch_path`, or the files fetched with
           layout version 0 if they have not been converted yet.'''
        if not type(self).META.staged_fetch:
            return self.fetch_path

        generation = self.__fetch_generation()
        return self.fetch_path / generation if generation is not None else self.__legacy_fetch_path()

    def __prepare_fetched_files(self: Self) -> None:
        '''Convert files fetched with an earlier layout and remove unused ones. The fetch lock MUST be held exclusively.'''
        if type(self).META.staged_fetch:
            self.__remove_unused_fetches(self.__convert_legacy_fetch())

    def _fetch(self: Self, target: Path, progress: FetchProgress | None, options: FetchOptions, /) -> None:
        '''Fetch the files of the database into `target`.

           `target` is `fetch_path`, or a new generation directory holding a
           copy of the current files if the plugin gives `staged_fetch=True`,
           so implementations MUST only write beneath `target`, and MUST NOT
           access `fetch_path` directly.

           The files MUST be in a format that frit can load, normally the
           format given by `DB_INFO.dat_format`, and each MUST be written
           under a temporary name and moved into place. Files that are up to
           date SHOULD NOT be fetched or written again unless
           `options.force` is set. If configuration needed to fetch the
           database is missing, this MUST raise DatabaseConfigError, and
           other failures SHOULD raise DatabaseError.

           Plugins that give `fetchable=False` do not implement this, and
           the default implementation, which is never called for them,
           raises NotImplementedError.'''
        raise NotImplementedError(f'The {self.DB_INFO.db_id} database does not implement fetching.')

    def _discover(self: Self) -> tuple[Path, ...]:
        '''Return the files or directories of a local copy of the database found outside of the state directory.

           This is only used when nothing has been fetched. Overrides SHOULD
           search `discover_paths`, and SHOULD only be provided for
           databases whose local copies can be found reliably. The default
           implementation finds nothing.'''
        return ()

    def _fetched_files(self: Self) -> bool:
        target = self._published_fetch_path()
        return target is not None and target.is_dir() and any(not p.name.startswith('.') and p.is_file() for p in target.rglob('*'))

    def sources(self: Self) -> tuple[Path, ...]:
        '''Return the files or directories that `populate()` parses.

           These are `fetch_path` if it holds any files, as given by
           `_published_fetch_path()`, and otherwise the
           paths returned by `_discover()`.'''
        target = self._published_fetch_path()
        return (target,) if target is not None and self._fetched_files() else self._discover()

    @contextmanager
    def _export_sources(self: Self, sources: Sequence[Path], /) -> Iterator[tuple[Path, ...]]:
        '''Yield the files or directories that are exported, given the paths returned by `sources()`.

           Overrides MAY yield files that they generate from the sources,
           such as the output of a program, and remove them on exit, in
           the same way as for `_parse_sources()`. The default
           implementation yields the sources unchanged.'''
        yield tuple(sources)

    @contextmanager
    def export_sources(self: Self) -> Iterator[tuple[Path, ...]]:
        '''Yield the paths that are exported, which are not changed by `fetch()` until the context is exited.

           These are the paths yielded by `_export_sources()` for the
           paths returned by `sources()`.

           Raises DatabaseError if the database is not exportable, as given
           by `DB_INFO.exportable`, or if no files of it have been fetched
           or found.'''
        db_id = self.DB_INFO.db_id

        if not self.DB_INFO.exportable:
            raise DatabaseError(f'The {db_id} database does not support exporting its files.')

        with self.__exclusive(_FETCH_LOCK):
            self.__prepare_fetched_files()
            sources = self.sources()

            if not sources:
                raise DatabaseError(f'No files of the {db_id} database have been fetched or found.')

            with self._export_sources(sources) as exported:
                yield exported

    def export(self: Self, target: Path, /) -> int:
        '''Copy the files of the database into the new directory `target`, and return how many were copied.

           The files are those yielded by `export_sources()`, in their own
           DAT format. The files in a source directory keep their path relative
           to it, and a source that is a file is copied under its own name.
           Files whose names start with `.` are left out. `target` MUST NOT
           exist; its parent is created if needed. The files are copied into
           a temporary directory next to `target`, which is then renamed to
           it, so that `target` only appears once every file is copied.

           Raises DatabaseError as described for `export_sources()`, or if
           two files would be exported under the same path, and
           FileExistsError if `target` exists.'''
        if target.exists() or target.is_symlink():
            raise FileExistsError(f'{target} already exists')

        with self.export_sources() as sources:
            target.parent.mkdir(parents=True, exist_ok=True)
            staging = target.with_name(f'.{target.name}.{uuid.uuid4().hex}.tmp')

            try:
                count = copy_sources(sources, staging)

                # A directory can only be renamed over an empty one on some platforms, so an existing target is checked for again.
                if target.exists() or target.is_symlink():
                    raise FileExistsError(f'{target} already exists')

                rename_path(staging, target)
            except BaseException:
                shutil.rmtree(staging, ignore_errors=True)
                raise

        return count

    @property
    def fetched(self: Self) -> bool:
        '''Whether a local copy of the database files is available, either fetched by `fetch()` or found by `_discover()`.'''
        return bool(self.sources())

    def __manifest(self: Self) -> _Manifest | None:
        '''Read the manifest of the parsed data, returning None if it is missing or invalid.'''
        try:
            data = json.loads(read_shared_bytes(self.parsed_path / MANIFEST))
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as exc:
            _LOGGER.warning(f'Ignoring unreadable manifest of the {self.DB_INFO.db_id} database: {exc}')
            return None

        try:
            if data['version'] != _MANIFEST_VERSION or _GENERATION.fullmatch(data['generation']) is None:
                raise ValueError('unknown version or invalid generation')

            sources = frozendict({str(path): (int(size), int(mtime)) for path, (size, mtime) in data['sources'].items()})
            source_key = data.get('source_key')

            if source_key is not None and not isinstance(source_key, str):
                raise TypeError('invalid source key')

            # Manifests written before these were recorded describe complete parsed data.
            incomplete = data.get('incomplete', False)

            if not isinstance(incomplete, bool):
                raise TypeError('invalid incomplete flag')

            file_names = data.get('file_names', False)

            if not isinstance(file_names, bool):
                raise TypeError('invalid file name flag')

            errors = tuple((str(error['path']), str(error['error'])) for error in data.get('errors', ()))
            # Manifests written before dependencies were recorded may be out of date, so None makes them so.
            dependencies = None if (recorded := data.get('dependencies')) is None else tuple(
                (Path(path), None if state is None else (Path(state[0]), *(int(value) for value in state[1:])))
                for path, state in recorded
            )

            if dependencies is not None and any(state is not None and len(state) != 6 for _, state in dependencies):
                raise ValueError('invalid dependency fingerprint')
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            _LOGGER.warning(f'Ignoring invalid manifest of the {self.DB_INFO.db_id} database: {exc}')
            return None

        if not (self.parsed_path / data['generation']).is_dir():
            return None

        return _Manifest(
            generation=data['generation'], sources=sources, source_key=source_key, incomplete=incomplete, errors=errors,
            dependencies=cast('tuple[PathDependency, ...] | None', dependencies), file_names=file_names,
        )

    @property
    def populated(self: Self) -> bool:
        '''Whether `parsed_path` holds parsed data.'''
        return self.__manifest() is not None

    @property
    def incomplete(self: Self) -> bool:
        '''Whether the parsed data was written without some of the databases found in the sources, because they could not be parsed.

           Such data is still used, but `populate()` parses the sources
           again even if `needs_update` is False, until it succeeds for
           every database. `parse_errors` lists the files that failed.'''
        manifest = self.__manifest()
        return manifest is not None and manifest.incomplete

    @property
    def parse_errors(self: Self) -> tuple[ScanError, ...]:
        '''The source files that could not be parsed when the parsed data was written, if it is `incomplete`.

           The errors are recorded as their messages, and are given as
           DatabaseError instances holding them.'''
        manifest = self.__manifest()

        if manifest is None:
            return ()

        return tuple(ScanError(path=Path(path), error=DatabaseError(message)) for path, message in manifest.errors)

    @property
    def needs_update(self: Self) -> bool:
        '''Whether the source files differ from those the parsed data was made from.

           This is True if any source file was added, removed, or changed
           since the parsed data was written, if any file outside the
           sources that a database was read from, such as a file it
           includes, changed or appeared, or if the parsed data was written
           before such files or the names of the source files were recorded,
           if the key returned by `_source_key()` changed, or if there is no
           parsed data but there are source files. Returns False when no sources are available,
           so existing parsed data can still be used.'''
        manifest = self.__manifest()
        sources = self.sources()

        if not sources:
            return False

        return manifest is None or not manifest.current(_source_state(sources), self._source_key(sources))

    def _source_key(self: Self, sources: Sequence[Path], /) -> str | None:
        '''Return a key describing the state of the sources that the size and modification time of their files do not reflect.

           The parsed data is made again whenever the key changes, as
           described for `needs_update`. Overrides MAY include options that
           change what is parsed, or the version of a program that the
           parsed files are generated by. The default implementation
           returns None.'''
        return None

    def _parse_options(self: Self) -> Mapping[str, Any]:
        '''Return extra keyword arguments for frit.core.dat.collection.DatabaseCollection.scan() when parsing the sources.

           The default implementation returns none.'''
        return frozendict()

    def _parse_paths(self: Self, sources: Sequence[Path], /) -> tuple[Path, ...]:
        '''Return the files or directories that `populate()` scans for databases, given the paths returned by `sources()`.

           Overrides MAY return paths inside the sources, such as the file
           that a database is read from when it includes the other files of
           its source directory. Every file under the sources is still
           tracked by `needs_update` and copied by `export()`. The default
           implementation returns the sources unchanged.'''
        return tuple(sources)

    @contextmanager
    def _parse_sources(self: Self, sources: Sequence[Path], /) -> Iterator[tuple[Path, ...]]:
        '''Yield the files or directories that `populate()` scans for databases, given the paths returned by `sources()`.

           The paths are used until the parsed data has been written, and
           the context is exited afterwards, so overrides MAY yield files
           that they generate from the sources, such as the output of a
           program, and remove them on exit. Generated files MUST have
           names that are not used by any other `populate()` running at
           the same time. Every file under the sources is still tracked by
           `needs_update` and copied by `export()`. The default
           implementation yields the paths returned by `_parse_paths()`.'''
        yield self._parse_paths(sources)

    def populate(self: Self, progress: PopulateProgress | None = None, *, force: bool = False) -> PopulateResult:
        '''Parse the source files returned by `sources()` into `parsed_path`.

           The paths yielded by `_parse_sources()` for the sources are
           loaded with the format given by
           `DB_INFO.dat_format`, and each database found is written as a
           frit DAT cache in a new generation, which then replaces the
           current one. Nothing is done if the parsed data is up to date,
           as described for `needs_update`, and is not `incomplete`, unless
           `force` is set. If some databases cannot be parsed, the others
           are still written, and the parsed data is marked `incomplete`,
           with the errors recorded for `parse_errors`.

           If given, `progress` receives the number of databases written
           and the total. Concurrent populates of the same database are
           serialized. Raises DatabaseError if there are no source files,
           and DatabaseParseError if databases were found in them but none
           could be parsed, in which case the previous parsed data, if any,
           is kept and is still used.'''
        # Keep source files stable between scanning and writing the parsed generation.
        with self.__exclusive(_FETCH_LOCK), self.__exclusive(_POPULATE_LOCK):
            self.__prepare_fetched_files()
            sources = self.sources()

            if not sources:
                raise DatabaseError(f'No files of the {self.DB_INFO.db_id} database have been fetched or found.')

            state = _source_state(sources)
            source_key = self._source_key(sources)
            manifest = self.__manifest()

            if not force and manifest is not None and not manifest.incomplete and manifest.current(state, source_key):
                return PopulateResult(updated=False, databases=0)

            with self._parse_sources(sources) as paths:
                databases: list[ROMDatabase] = []
                errors: list[ScanError] = []

                for source in paths:
                    collection = DatabaseCollection.scan(source, formats=(self.DB_INFO.dat_format,), **self._parse_options())
                    databases.extend(collection)
                    errors.extend(collection.errors)

                parsed = self.parsed_path
                parsed.mkdir(parents=True, exist_ok=True)
                generation = uuid.uuid4().hex
                directory = parsed / generation
                # The lock is held while the generation is written, so that it is not deleted by a concurrent cleanup.
                lock = FileLock(parsed / f'{generation}.lock')
                lock.acquire()
                # Once the manifest names the new generation it is published, and MUST NOT be removed on failure.
                published = False

                try:
                    directory.mkdir()

                    if progress is not None:
                        progress(0, len(databases))

                    written = 0
                    roots = tuple(source.absolute() for source in sources)
                    dependencies: dict[PathDependency, None] = {}

                    for number, database in enumerate(databases):
                        # Entries are loaded when the cache is written, so errors in them are only found here.
                        try:
                            path = getattr(database, 'path', None)
                            write_cache(database, directory / f'{written:05d}', source={
                                'name': database.name, 'file_name': None if path is None else get_node(path).file_name,
                            })
                            written += 1

                            # Files under the sources are already tracked by their state.
                            for dependency in getattr(database, 'dependencies', ()):
                                absolute = dependency[0].absolute()

                                if not any(absolute == root or absolute.is_relative_to(root) for root in roots):
                                    dependencies[dependency] = None
                        except (FRITException, ValueError) as exc:
                            shutil.rmtree(directory / f'{written:05d}', ignore_errors=True)
                            failed = getattr(database, 'path', Path(database.name))
                            _LOGGER.warning(f'Could not parse {failed} for the {self.DB_INFO.db_id} database: {exc}')
                            errors.append(ScanError(path=failed, error=exc))

                        if progress is not None:
                            progress(number + 1, len(databases))

                    if not written and errors:
                        # Publishing nothing would replace the previous parsed data, which stays in use until a parse succeeds.
                        raise DatabaseParseError(
                            f'None of the files of the {self.DB_INFO.db_id} database could be parsed, the first error being for '
                            f'{errors[0].path}: {errors[0].error}',
                            errors,
                        )

                    with FileLock(parsed / _MANIFEST_LOCK):
                        _write_atomic(parsed / MANIFEST, json.dumps({
                            'version': _MANIFEST_VERSION,
                            'generation': generation,
                            'sources': {path: list(value) for path, value in state.items()},
                            'source_key': source_key,
                            'incomplete': bool(errors),
                            'file_names': True,
                            'errors': [{'path': str(error.path), 'error': str(error.error)} for error in errors],
                            'dependencies': sorted(
                                ([str(path), None if state is None else [str(state[0]), *state[1:]]] for path, state in dependencies),
                                key=json.dumps,
                            ),
                        }, separators=(',', ':')).encode())
                        published = True

                        # Generations left behind by a failure here are deleted by a later populate() or clean().
                        try:
                            self.__cleanup(generation)
                        except OSError as exc:
                            _LOGGER.warning(f'Could not delete old parsed data of the {self.DB_INFO.db_id} database: {exc}')
                except BaseException:
                    if not published:
                        shutil.rmtree(directory, ignore_errors=True)

                    raise
                finally:
                    lock.release()

        with self.__lock:
            self.__collection = None

        return PopulateResult(updated=True, databases=written, errors=tuple(errors), incomplete=bool(errors))

    def __cleanup(self: Self, current: str | None, /) -> None:
        '''Delete the generations other than `current` that no collection is reading, and their lock files.

           Lock files left without a generation, such as by an earlier
           cleanup that failed, are deleted as well. If `current` is given, a
           generation that cannot be deleted is logged and skipped, so that
           the others are still deleted, and it is tried again by the next
           cleanup. Otherwise the error is raised.

           The caller MUST hold the manifest lock, so that no reader can start
           reading a generation once this has, and the populate lock, so that
           no generation is being created.'''
        parsed = self.parsed_path
        names = {entry.name.removesuffix('.lock') for entry in parsed.iterdir()}

        for name in sorted(names):
            if name == current or _GENERATION.fullmatch(name) is None:
                continue

            entry = parsed / name
            lock = FileLock(parsed / f'{name}.lock')

            try:
                if not lock.acquire(blocking=False):
                    continue

                try:
                    if entry.exists():
                        shutil.rmtree(entry, ignore_errors=current is not None)
                finally:
                    lock.release()

                if not entry.exists():
                    (parsed / f'{name}.lock').unlink(missing_ok=True)
            except OSError as exc:
                # The other generations are still deleted, and this one is tried again by the next cleanup.
                if current is None:
                    raise

                _LOGGER.warning(f'Could not delete the parsed data in {entry}: {exc}')

    @property
    def collection(self: Self) -> DatabaseCollection | None:
        '''The databases in the parsed data written by `populate()`, or None if it has not been populated.

           The collection is created the first time this is read, and the
           same collection is returned until the plugin is unloaded or the
           parsed data is written again by `populate()` of this or any other
           plugin instance or process sharing `parsed_path`, after which the
           next read returns a collection of the new parsed data. The parsed
           data that a collection reads is kept while the collection, or any
           database in it, exists, even after it has been replaced, so that
           collections returned earlier stay usable and the databases can
           keep connections to their match indexes open between matches.'''
        with self.__lock:
            parsed = self.parsed_path

            if not parsed.is_dir():
                self.__collection = None
                return None

            # The manifest lock keeps the generation from being deleted between reading the manifest and locking the generation.
            with FileLock(parsed / _MANIFEST_LOCK, shared=True):
                manifest = self.__manifest()

                if manifest is None:
                    self.__collection = None
                    return None

                if self.__collection is not None and self.__collection[0] == manifest.generation:
                    return self.__collection[1]

                reader = FileLock(self.parsed_path / f'{manifest.generation}.lock', shared=True)
                reader.acquire()

            # The generation is kept until the collection and every cache in it are gone, so that the caches can keep
            # idle connections to their match indexes open between matches.
            shared = _SharedRelease(reader.release)
            hold = shared.share()

            try:
                directory = self.parsed_path / manifest.generation
                caches = sorted(p for p in directory.iterdir() if p.is_dir() and p.name.isdecimal())
                memory = {} if self.config.mem_entries is None else {'mem_entries': self.config.mem_entries}
                dats = tuple(DATCache(cache / HEADER, **memory) for cache in caches)

                for dat in dats:
                    dat._retain_index(shared.share())

                collection = _ParsedCollection(dats)
            except BaseException:
                hold()
                raise

            weakref.finalize(collection, hold)
            self.__collection = (manifest.generation, collection)
            return collection

    def status(self: Self, *, paths: bool = False) -> dict[str, object]:
        '''Describe the database and the state of its local copy, for reporting to users.

           The description holds the `description`, `format`, `homepage`,
           `remote`, `exportable`, and `fetchable` of `DB_INFO`, and whether the database is `fetched`,
           `populated`, `incomplete`, and `needs_update`. If `paths` is True, it also holds
           the `fetch_path`, the `parsed_path`, and the `sources` that are
           parsed, as strings, and the `parse_errors` of incomplete parsed
           data, as `path` and `error` strings. If the state cannot be determined, such as
           because no state directory is configured, it holds the `error`
           instead.'''
        info = self.DB_INFO
        report: dict[str, object] = {
            'description': info.description,
            'format': info.dat_format,
            'homepage': info.homepage,
            'remote': info.remote,
            'exportable': info.exportable,
            'fetchable': info.fetchable,
        }

        try:
            report |= {
                'fetched': self.fetched, 'populated': self.populated, 'incomplete': self.incomplete, 'needs_update': self.needs_update,
            }

            if paths:
                report |= {
                    'fetch_path': str(published if (published := self._published_fetch_path()) is not None else self.fetch_path),
                    'parsed_path': str(self.parsed_path),
                    'sources': [str(source) for source in self.sources()],
                    'parse_errors': [{'path': str(error.path), 'error': str(error.error)} for error in self.parse_errors],
                }
        except (FRITException, OSError) as exc:
            static = ('description', 'format', 'homepage', 'remote', 'exportable', 'fetchable')
            report = {key: value for key, value in report.items() if key in static}
            report['error'] = str(exc)

        return report

    @property
    def remote_collection(self: Self) -> DatabaseCollection | None:
        '''Databases giving remote access to the database, or None if the database does not support remote access.

           Raises DatabaseConfigError if configuration needed for remote access is missing.'''
        return self._remote_collection() if self.DB_INFO.remote else None

    def _remote_collection(self: Self) -> DatabaseCollection:
        '''Return databases giving remote access to the database. Plugins with `remote` set MUST override this.'''
        raise NotImplementedError(f'The {self.DB_INFO.db_id} database does not implement remote access.')


def database_plugins(manager: PluginManager | None = None) -> frozendict[str, DatabasePlugin[Any]]:
    '''Load the database plugins of a plugin manager, and return those that are loaded, keyed by database ID.

       `manager` defaults to the active plugin manager. If more than one
       plugin manages a database with the same ID, the first one in the
       order of `PluginManager.plugins()` is used, and a warning is logged.'''
    manager = active_plugin_manager() if manager is None else manager
    manager.load_plugins(PluginKind.DATABASE)
    plugins: dict[str, DatabasePlugin[Any]] = {}

    for info in manager.plugins():
        if info.state is not PluginState.LOADED:
            continue

        plugin = manager.loaded_plugin(info.module, info.plugin_id)

        if not isinstance(plugin, DatabasePlugin):
            continue

        db_id = plugin.DB_INFO.db_id

        if db_id in plugins:
            warnings.warn(
                f'Ignoring plugin {info.plugin_id} from {info.module}, which manages the already provided database {db_id}.',
                PluginWarning,
                skip_file_prefixes=(CORE_PREFIX,),
            )
            continue

        plugins[db_id] = plugin

    return frozendict(plugins)


def database_plugin(db_id: str, /, manager: PluginManager | None = None) -> DatabasePlugin[Any]:
    '''Return the loaded database plugin managing the database with the given ID, raising DatabaseError if there is none.'''
    plugins = database_plugins(manager)

    try:
        return plugins[db_id]
    except KeyError:
        known = ', '.join(sorted(plugins)) or 'none'
        raise DatabaseError(f'Unknown database {db_id!r}; available databases: {known}') from None


__all__: Final = (
    'MANIFEST',
    'DatabaseConfigError',
    'DatabaseError',
    'DatabaseParseError',
    'DatabaseInfo',
    'DatabasePlugin',
    'DatabasePluginConfig',
    'FetchOptions',
    'FetchProgress',
    'PopulateProgress',
    'PopulateResult',
    'ProgressStep',
    'ProgressUnit',
    'copy_sources',
    'database_plugin',
    'database_plugins',
)
