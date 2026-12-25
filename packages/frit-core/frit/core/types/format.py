# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Base classes for object types that represent files with specific formats.'''

import logging

from abc import ABC, abstractmethod
from collections.abc import Generator, Iterable, Iterator, Mapping, Sequence, Set
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from enum import IntEnum, auto, unique
from typing import TYPE_CHECKING, Any, ClassVar, Final, Generic, Self, TypeVar, cast
lazy from itertools import chain
lazy from pathlib import Path
lazy from threading import Lock, RLock

from .exceptions import FRITException
from .info import InfoDict, ObjectInfo
from .meta import MetaBase, _BaseMetaInfo
from ..plugin import PLUGIN_MANAGER, PluginKind, PluginManager
lazy from .cache import Cache
lazy from .frozen import deepfreeze
lazy from ..util import (
    PathFingerprint,
    has_extension,
    path_dependencies_unchanged,
    path_fingerprint,
    record_path_dependency,
    track_path_dependencies,
    track_read_errors,
)

if TYPE_CHECKING:
    from ..file import FileObjectInfo
    from ..util import PathDependency

_LOGGER: Final = logging.getLogger(__name__)

PRIORITY_DIRECTORY: Final = 300
'''Default priority of formats that inherently consist of a directory or archive.'''
PRIORITY_MULTI_FILE: Final = 400
'''Default priority of multi-file formats.'''
PRIORITY_DEFAULT: Final = 500
'''Default priority of formats that no other default priority applies to.'''
PRIORITY_MEDIA: Final = 700
'''Default priority of media formats.'''
PRIORITY_HEURISTIC: Final = 800
'''Default priority of formats that never match better than FormatMatch.HEURISTIC_MATCH.'''
PRIORITY_EXTENSION: Final = 900
'''Default priority of formats that never match better than FormatMatch.EXTENSION_MATCH.'''
PRIORITY_FALLBACK: Final = 1000
'''Default priority of fallback formats.'''
PRIORITY_LAST_RESORT: Final = 9999
'''Highest allowed priority and the opt-in final tier of format autodetection.'''
PRIORITY_STEP: Final = 10
'''Difference between the priorities of formats that share a default priority but have to be told apart.'''


class InvalidFormat(FRITException):
    '''Raised when trying to create a FormatBase instance from a file that does not match the format.'''
    __slots__ = ()


class FormatConflict(FRITException, ValueError):
    '''Raised when a format cannot be registered with or unregistered from a registry without breaking its guarantees.'''
    __slots__ = ()


@unique
class FormatMatch(IntEnum):
    '''Indicates the degree to which a file matches a given format.

       UNDETECTABLE means that the format of the file cannot be
       determined from the specified path by the format alone. For
       example, the path refers to an archive and the format only checks
       individual files, so a specific member of the archive has to be
       checked instead.

       BAD_STRUCTURE means that the file does not match the format due
       to required internal structures not existing. For example, if a
       format requires a header and the file does not include the
       required header.

       INVALID means that the file does not match the format due to
       non-internal properties of the file being invalid for the
       format. For example, a file format that has a hard upper limit on
       file size, and the file is larger than that limit.

       NO_MATCH means that the file does not meet any positive
       requirements for a match (for example, a specific file extension),
       but also does not fail any negative requirements (for example,
       it’s the right size). This should generally not be returned
       for formats that have a strict internal structure requirement.

       POSSIBLE_MATCH means that the file may match, but it’s not
       reasonably possible to determine for certain. The canonical
       example of this code is the special case of a `.bin` extension
       for a flat ROM file that cannot match on internal structure.

       EXTENSION_MATCH means that the file extension matches, but no
       other checks can be done to further clarify the match.

       HEURISTIC_MATCH means that the file has no internal structure that
       can be checked strictly, but heuristic inspection of its contents
       indicates that it is likely to be of the format. Both false
       positives and false negatives are possible.

       PARTIAL_STRUCTURE_MATCH means that the file structure matches,
       but some parts appear to be incorrect. For example, the file has
       a header that matches the expected format, but the checksum in
       the header is wrong.

       SIZE_MISMATCH means that the file structure matches, and the only
       problem found is that the ROM size reported by a header does not
       agree with the size of the file. This is less problematic than
       other validation failures, because the size of a ROM image is
       commonly changed by patches and trimming without the header being
       updated.

       STRUCTURE_MATCH means that the file structure matches (whether
       the extension matches or not).

       FULL_MATCH means that the file extension and structure match.'''
    __slots__ = ()
    UNDETECTABLE = auto()
    BAD_STRUCTURE = auto()
    INVALID = auto()
    NO_MATCH = auto()
    POSSIBLE_MATCH = auto()
    EXTENSION_MATCH = auto()
    HEURISTIC_MATCH = auto()
    PARTIAL_STRUCTURE_MATCH = auto()
    SIZE_MISMATCH = auto()
    STRUCTURE_MATCH = auto()
    FULL_MATCH = auto()


@dataclass(kw_only=True, frozen=True, slots=True)
class _FormatMeta(_BaseMetaInfo):
    '''Meta information about a format.'''
    id: str
    aliases: frozenset[str] = frozenset()
    file_extensions: frozenset[str] = frozenset()
    priority: int = PRIORITY_DEFAULT
    fallback: bool = False
    output_extensions: frozenset[str] = frozenset()
    preferred_extension: str | None = None

    @property
    def info(self: Self) -> InfoDict:
        return super().info | {
            'id': self.id,
            'aliases': self.aliases,
            'file_extensions': self.file_extensions,
            'priority': self.priority,
            'fallback': self.fallback,
            'output_extensions': self.output_extensions,
            'preferred_extension': self.preferred_extension,
        }


class FormatBase(
    MetaBase, ABC,
    meta=_FormatMeta,
):
    '''Base class for objects representing files that must match a specific format.

       Subclasses that are base classes must specify the class parameter
       `base` as True.

       The following class parameters apply to a subclass that does not
       indicate that it is a base class. `name`, `id`, and
       `file_extensions` must be defined:

       - `name`: Defines the name of the format. Any valid string is
         acceptable.
       - `id`: Specifies an id for the format. The ID may only contain
         lowercase ASCII characters, the ASCII digits 0-9, '-', '_', or
         '.', and the first character must be a letter or digit.
       - `file_extensions`: Specifies a frozen set of file extensions
         for the format. Set `any_extension` to True and leave this set
         empty for a format that can use any extension.
       - `output_extensions`: Specifies the frozen set of those file
         extensions that files FRIT writes in the format may be named
         with. Defaults to all of `file_extensions`, which it MUST be a
         nonempty subset of.
       - `preferred_extension`: Specifies which of the output extensions
         is used when FRIT chooses the name of a file written in the
         format. Formats that can be written and have more than one
         output extension SHOULD specify it, as a warning is logged when
         one has to be chosen for them, as described for the
         output_extension() method of registries.
       - `priority`: Specifies the priority of the format for
         autodetection. When several formats match a file equally well,
         autodetection reports all of those with the lowest priority
         among them. Defaults to PRIORITY_DEFAULT; the priorities that
         built-in formats use are described by the PRIORITY_* constants
         of this module.

       Such subclasses may also define a frozen set of aliases for the ID
       using the `aliases` class parameter. Aliases must conform to the
       same restrictions as IDs. The `fallback` class parameter, which
       defaults to False, marks a generic format that autodetection only
       checks after all other formats, as described for detect_format().'''
    __slots__ = ()
    META: ClassVar[_FormatMeta]
    _MATCH_CACHE: ClassVar[Cache[
        tuple[Path, Sequence[Any], Mapping[str, Any], tuple[PathFingerprint, ...]],
        tuple[FormatMatch, frozenset[PathDependency]],
    ]]

    @abstractmethod
    def __init__(self: Self, path: Path, *args: Any, **kwargs: Any) -> None: ...

    @classmethod
    def __init_subclass__(
        cls: type[FormatBase],
        /, *,
        base: bool = False,
        meta: type[_FormatMeta],
        name: str | None = None,
        id: str | None = None,
        aliases: frozenset[str] = frozenset(),
        file_extensions: frozenset[str] = frozenset(),
        priority: int = PRIORITY_DEFAULT,
        any_extension: bool = False,
        output_extensions: frozenset[str] | None = None,
        preferred_extension: str | None = None,
        **kwargs: Any,
    ) -> None:
        if output_extensions is None:
            output_extensions = file_extensions
        elif not base and (not output_extensions or not output_extensions <= file_extensions):
            raise ValueError(f'output_extensions must be a nonempty subset of file_extensions for class {cls.__name__}')

        if not base and preferred_extension is not None and preferred_extension not in output_extensions:
            raise ValueError(f'preferred_extension must be one of the output extensions of class {cls.__name__}, not {preferred_extension!r}')

        super().__init_subclass__(
            base=base,
            meta=meta,
            name=name,
            id=id,
            aliases=aliases,
            file_extensions=file_extensions,
            priority=priority,
            output_extensions=output_extensions,
            preferred_extension=preferred_extension,
            **kwargs,
        )

        if not base:
            if any_extension and file_extensions:
                raise ValueError(f'file_extensions must be empty for class {cls.__name__} with any_extension')
            if not any_extension and not file_extensions:
                raise ValueError(f'file_extensions must be defined for class {cls.__name__}')

            cls._MATCH_CACHE = Cache(maxsize=256)

    @classmethod
    def file_match(cls: type[FormatBase], file: Path | FileObjectInfo, *args: Any, **kwargs: Any) -> FormatMatch:
        '''Check a given file against the format.

           Results for paths are cached for as long as the on-disk state
           they depend on appears unchanged, as described for
           frit.core.util.path_fingerprint(). That state covers the file, any
           paths among the arguments, such as patch files, and, when
           softpatching is requested with `autopatch`, the directory
           softpatch files are found in and every softpatch file found. It
           also covers every path looked up while checking the file, as
           recorded by frit.core.util.track_path_dependencies(), such as the
           other files of multi-file formats, including those that were
           looked for but did not exist. Those paths are also recorded for
           any enclosing check, including when the result is cached.

           Within a call of the detect_format() method of a registry, the
           on-disk state of the file and arguments is worked out the first
           time they are checked, and is reused for every other format
           checked against them in that call, as described for
           detect_format().

           Results for FileObjectInfo instances are not cached, because
           their contents need not match the file at their path, and neither
           are those found in spite of an error, as described for
           frit.core.util.track_read_errors().'''
        _LOGGER.debug(f'Checking {file} against format {cls.META.id}')

        if not isinstance(file, Path):
            return cls._match_format(file, *args, **kwargs)

        states = _MATCH_STATES.get()
        arguments = cast(Sequence[Any], deepfreeze(args))
        keywords = cast(Mapping[str, Any], deepfreeze(kwargs))

        key = (
            file,
            arguments,
            keywords,
            _match_state(file, arguments, keywords) if states is None else states.get(file, arguments, keywords),
        )

        cached = cls._MATCH_CACHE.get(key, None)

        if cached is not None and path_dependencies_unchanged(cached[1]):
            for path, fingerprint in cached[1]:
                record_path_dependency(path, fingerprint)

            return cached[0]

        with track_path_dependencies() as dependencies, track_read_errors() as errors:
            ret = cls._match_format(file, *args, **kwargs)

        if not errors.found:
            cls._MATCH_CACHE[key] = (ret, frozenset(dependencies))
        return ret

    @classmethod
    @abstractmethod
    def _match_format(cls: type[FormatBase], file: Path | FileObjectInfo, *args: Any, **kwargs: Any) -> FormatMatch:
        '''Check a given file against the required format constraints.'''


def _argument_paths(value: Any, strings: bool = False) -> Iterator[Path]:
    '''Yield the paths among a format check argument, including inside containers.'''
    match value:
        case Path():
            yield value
        case str() if strings:
            yield Path(value)
        case Mapping():
            for v in value.values():
                yield from _argument_paths(v, strings)
        case list() | tuple() | set() | frozenset():
            for v in value:
                yield from _argument_paths(v, strings)


def _match_state(file: Path, args: Sequence[Any], kwargs: Mapping[str, Any]) -> tuple[PathFingerprint, ...]:
    '''Fingerprint the on-disk state a format check of a path depends on.'''
    paths = [
        file,
        *_argument_paths(args),
        *chain.from_iterable(_argument_paths(v, k == 'patches') for k, v in kwargs.items()),
    ]

    if kwargs.get('autopatch'):
        # Imported here because frit.core.file depends on this module.
        from ..file.node import ArchiveMemberBase, get_node
        from ..file.patch import autopatch_candidates

        node = get_node(file, skip_container_formats=kwargs.get('skip_container_formats', ()))

        # Softpatch files are found next to the file, or next to the
        # archive for archive members, so creating or removing one
        # changes the modification time of that directory.
        paths.append(node.archive.path.parent if isinstance(node, ArchiveMemberBase) else file.parent)

        paths.extend(candidate for slot in autopatch_candidates(node) for candidate, _ in slot)

    return tuple(map(path_fingerprint, paths))


class _MatchStates:
    '''The on-disk states worked out by _match_state() during one autodetection pass.

       Every format checked in a pass is checked against the same file
       with the same arguments, so their state is only worked out once
       per pass instead of once per format. That took longer than most
       format checks, as it looks up the node of the file and, with
       `autopatch`, every softpatch file that could apply to it.

       Instances are shared by every thread that runs checks for the
       pass, so access to them is synchronized.'''
    __slots__ = ('__lock', '__states')

    def __init__(self: Self) -> None:
        self.__lock = Lock()
        self.__states: dict[object, tuple[PathFingerprint, ...]] = {}

    def get(self: Self, file: Path, args: Sequence[Any], kwargs: Mapping[str, Any]) -> tuple[PathFingerprint, ...]:
        '''Return the state for the given file and arguments, working it out if this pass has not yet done so.'''
        key = (file, args, kwargs)

        with self.__lock:
            state = self.__states.get(key)

        if state is None:
            # Worked out without holding the lock, as it may take a while and may check other formats. If another
            # thread stores a state first, that one is used, so that all checks in the pass agree.
            state = _match_state(file, args, kwargs)

            with self.__lock:
                state = self.__states.setdefault(key, state)

        return state


_MATCH_STATES: Final[ContextVar[_MatchStates | None]] = ContextVar('_MATCH_STATES', default=None)


@contextmanager
def _shared_match_states() -> Generator[None, None, None]:
    '''Share the on-disk states of the files checked within the block, as described for _MatchStates.

       Within an enclosing block, the states of the enclosing block are used.'''
    if _MATCH_STATES.get() is not None:
        yield
        return

    token = _MATCH_STATES.set(_MatchStates())

    try:
        yield
    finally:
        _MATCH_STATES.reset(token)


T = TypeVar('T', bound=FormatBase)
M = TypeVar('M', bound=_FormatMeta)


class CompoundFormat(ObjectInfo, Generic[T, M]):
    '''Class associating a format ID with a group of formats.

       Compound formats are used to provide generic IDs that match
       what a normal user would expect in terms of format names, and
       can be thought of as functioning like aliases for autodetection.

       A CompoundFormat instance provides essentially the same API as
       a FormatBase class.

       Calling a CompoundFormat instance will produce an instance
       of one of the formats that were specified when creating the
       CompoundFormat, selected by determining what format indicates
       the best match. The formats are tried in order, and if multiple
       formats return the same match level from _format_match() the
       first one tested will be used. If no format indicates
       a better match than FormatMatch.NO_MATCH, then an InvalidFormat
       exception will be raised.

       The file_match() method for a CompoundFormat will return the
       highest FormatMatch value returned by _format_match() for any of
       the formats specified when creating the CompoundFormat instance.'''
    __slots__ = ('__formats', '__meta')

    def __init__(
        self: Self,
        /, *,
        meta: type[M],
        name: str,
        id: str,
        aliases: frozenset[str] = frozenset(),
        formats: Sequence[type[T]],
        **kwargs: Any,
    ) -> None:
        if not formats:
            raise RuntimeError

        for fmt in formats:
            assert fmt.META.id != id
            assert fmt.META.id not in aliases
            assert fmt.META.aliases.isdisjoint(aliases)
            assert id not in fmt.META.aliases

        self.__formats = tuple(formats)
        self.__meta = meta(
            name=name,
            id=id,
            aliases=aliases,
            file_extensions=frozenset.union(*tuple(map(lambda x: x.META.file_extensions, self.formats))),
            **kwargs,
        )

    def __call__(self: Self, file: Path, *args: Any, **kwargs: Any) -> T:
        return self.select_format(file)(file, *args, **kwargs)

    def select_format(self: Self, file: Path | FileObjectInfo) -> type[T]:
        '''Return the first member with the best match, or raise InvalidFormat.'''
        best_fmt = None
        best_match = FormatMatch.NO_MATCH

        for fmt in self.__formats:
            match = self._format_match(fmt, file)

            if match > best_match:
                best_fmt = fmt
                best_match = match

        if best_fmt is None:
            raise InvalidFormat

        return best_fmt

    @property
    def META(self: Self) -> M:
        return self.__meta

    @property
    def formats(self: Self) -> Sequence[type[T]]:
        return tuple(self.__formats)

    def _format_match(self: Self, fmt: type[T], file: Path | FileObjectInfo, *args: Any, **kwargs: Any) -> FormatMatch:
        '''Check a file against one of the formats.

           The default implementation returns the result of the
           file_match() method of the format.'''
        return fmt.file_match(file, *args, **kwargs)

    def file_match(self: Self, file: Path | FileObjectInfo, *args: Any, **kwargs: Any) -> FormatMatch:
        return max([self._format_match(x, file, *args, **kwargs) for x in self.__formats])

    @property
    def info(self: Self) -> InfoDict:
        return {
            'name': self.META.name,
            'id': self.META.id,
            'aliases': self.META.aliases,
            'file_extensions': self.META.file_extensions,
        }


def _format_name(fmt: type[FormatBase] | CompoundFormat[Any, Any]) -> str:
    '''Describe a registered format for diagnostics.'''
    if isinstance(fmt, CompoundFormat):
        return f'compound format {fmt.META.name!r}'

    return f'{fmt.__module__}.{fmt.__qualname__}'


@dataclass(kw_only=True, slots=True)
class _Registration:
    '''A format registered with a registry, together with the owners that registered it.'''
    fmt: type[FormatBase] | CompoundFormat[Any, Any]
    owners: list[object]
    '''The owners that registered the format, in the order they registered it. None stands for direct registration.'''
    required: bool
    priority: int
    '''The priority the format is registered under, which is `META.priority` unless another priority was given when registering it.'''
    preferred_extension: str | None
    '''The extension preferred for files written in the format, which is `META.preferred_extension` unless another was given.'''
    guessed_extension: bool = False
    '''Whether a warning was already logged because output_extension() had to choose an extension for the format.'''


@dataclass(kw_only=True, frozen=True, slots=True)
class _RegistryView(Generic[T, M]):
    '''The active formats of a registry, and everything the registry derives from them.

       A registry works all of these out together the first time any of
       them is needed after formats were registered or unregistered, and
       keeps them until the registered formats change again.'''
    active: frozendict[str, _Registration]
    '''The registration that is active for each ID and alias.'''
    formats: frozendict[str, type[T]]
    compound: frozendict[str, CompoundFormat[T, M]]
    aliases: frozendict[str, str]
    keys: tuple[str, ...]
    '''The IDs of the active formats, followed by those of the active compound formats.'''
    priorities: frozendict[type[T] | CompoundFormat[T, M], int]
    '''The registered priority of each active format and compound format.'''
    extensions: frozendict[str, tuple[type[T], ...]]
    extension_set: frozenset[str]
    detection_order: tuple[type[T], ...]
    lookup: frozendict[str, str]
    '''The IDs of the active formats and compound formats, and the aliases of either, keyed by their lowercased form.'''


class _RegistryBase(Generic[T, M]):
    '''Base class for autodetection registries.

       A registry created with a `plugin_kind` loads the plugins of that
       kind from its `plugin_manager` whenever it is read, so that formats
       provided by plugins are registered before they are needed. Reads
       include lookups, membership tests, iteration, the properties
       listing formats, and autodetection. Registering formats does not
       load plugins. No plugins are loaded if `plugin_kind` or
       `plugin_manager` is None, or once the plugin manager has been shut
       down. `plugin_manager` may be replaced at any time. The plugin
       manager tracks the registry, so that formats registered by plugins
       it unloads are unregistered.

       Every registration records its owner, which is the plugin that
       registered the format, or None for formats registered directly. A
       format registered by several owners is kept until each of them has
       unregistered it.

       Each format is registered under a priority, which defaults to its
       `META.priority` value but may be overridden when registering it,
       for example from the configuration of the plugin providing it. The
       registered priority is used in place of `META.priority` for
       everything the registry does with priorities.

       In the same way, each format is registered with the extension
       preferred for files written in it, which defaults to its
       `META.preferred_extension` value. output_extension() returns the
       extension to use when choosing the name of such a file.

       More than one format may claim the same ID or alias, as long as
       they have different priorities. The one with the highest priority,
       which is the lowest registered priority value, is active for that name;
       the others are shadowed, and become active again when the formats
       shadowing them are unregistered. A format whose ID is shadowed is not
       available at all, including through its aliases. When the active
       formats are next worked out after a format is registered, as
       described below, a message is logged at INFO level if it shadows a
       format that was active when they were last worked out, or if it is
       itself shadowed.

       The first time plugins are loaded for a registry, a warning is
       logged if it holds no formats other than required ones, which are
       those registered with `required` set and cannot be disabled. The
       warning is logged again if the registry later holds only required
       formats once more.

       Registering and unregistering formats only records the change.
       Which formats are active, and everything derived from them, such
       as the properties listing formats and the order formats are
       checked in by autodetection, are worked out the first time any of
       them is needed afterwards, and are then kept until formats are
       registered or unregistered again, which normally only happens
       when plugins are loaded or unloaded. init() loads the plugins and
       works all of this out at once, so that later reads do not have to.
       As what is worked out is derived from the `META` of the registered
       formats, `META` MUST NOT change while a format is registered.

       Registering and unregistering formats is thread-safe.'''
    __slots__ = (
        '_checked_empty',
        '_dirty',
        '_generation',
        '_lock',
        '_pending',
        '_plugin_kind',
        '_plugin_manager',
        '_registrations',
        '_removed',
        '_required',
        '_view',
        # Plugin managers track registries through weak references.
        '__weakref__',
    )

    def __init__(
        self: Self,
        *,
        plugin_kind: PluginKind | None = None,
        plugin_manager: PluginManager | None = PLUGIN_MANAGER,
    ) -> None:
        self._checked_empty = False
        self._dirty = True
        self._generation = 0
        self._lock = RLock()
        self._pending: list[_Registration] = list()
        self._plugin_kind = plugin_kind
        self._registrations: list[_Registration] = list()
        self._removed = False
        self._required: set[str] = set()
        self._view: _RegistryView[T, M] | None = None
        self._plugin_manager: PluginManager | None = None
        self.plugin_manager = plugin_manager

    @property
    def plugin_manager(self: Self) -> PluginManager | None:
        '''The plugin manager plugins are loaded from, which also tracks the registry with `PluginManager.track_registry()`.'''
        with self._lock:
            return self._plugin_manager

    @plugin_manager.setter
    def plugin_manager(self: Self, manager: PluginManager | None) -> None:
        with self._lock:
            old = self._plugin_manager
            self._plugin_manager = manager

        if old is not None and old is not manager:
            old.untrack_registry(self)

        if manager is not None and manager is not old:
            manager.track_registry(self)

    @property
    def plugin_kind(self: Self) -> PluginKind | None:
        '''The kind of plugins loaded when the registry is read, or None if the registry does not load plugins.'''
        return self._plugin_kind

    @property
    def generation(self: Self) -> int:
        '''A counter that increases whenever the set of active formats, or the names they are active for, changes.'''
        with self._lock:
            self._current()
            return self._generation

    def _load_plugins(self: Self) -> None:
        '''Load the plugins providing formats for this registry, if a plugin kind and plugin manager are set.'''
        manager = self.plugin_manager

        if self._plugin_kind is not None and manager is not None and not manager.closed:
            manager.load_plugins(self._plugin_kind)
            warn = False

            with self._lock:
                view = self._current()

                if not self._checked_empty:
                    self._checked_empty = True
                    warn = not (view.formats.keys() | view.compound.keys()) - self._required

            if warn:
                _LOGGER.warning(f'No {self._plugin_kind.value} formats are available, as no plugins providing them were loaded.')

    def init(self: Self) -> None:
        '''Load the plugins providing formats for this registry, and work out the active formats and everything derived from them.

           Reads of the registry otherwise do this the first time they need
           to, so calling this method is never required. It lets the work be
           done up front instead, such as before the registry is used from
           several threads. What it works out is kept until formats are
           registered or unregistered again.'''
        self._load_plugins()
        self._current()

    def _resolve(self: Self) -> dict[str, _Registration]:
        '''Work out which registration is active for each ID and alias.

           Registrations are considered by their registered priority,
           lowest value first. Formats claiming the same name cannot have
           the same priority, so the order of registrations sharing a
           priority does not affect which of them are active.

           A registration is active if no registration considered before it
           claimed its ID, in which case it claims its ID and those of its
           aliases that are not claimed yet.'''
        claims: dict[str, _Registration] = dict()

        for reg in sorted(self._registrations, key=lambda x: x.priority):
            meta = reg.fmt.META

            if meta.id in claims:
                continue

            claims[meta.id] = reg

            for alias in sorted(meta.aliases):
                claims.setdefault(alias, reg)

        return claims

    def _current(self: Self) -> _RegistryView[T, M]:
        '''Return the view of the active formats, working it out first if formats were registered or unregistered since it last was.'''
        with self._lock:
            view = self._view

            if view is None or self._dirty:
                view = self._view = self._build()
                self._dirty = False

            return view

    def _build(self: Self) -> _RegistryView[T, M]:
        '''Work out the view of the active formats, which MUST be done with the lock held.

           The shadowing caused by formats registered since the previous
           view was worked out is logged, and the generation is increased
           if the claims differ from those of the previous view.'''
        before = self._view.active if self._view is not None else frozendict()
        claims = self._resolve()
        formats: dict[str, type[T]] = dict()
        compound: dict[str, CompoundFormat[T, M]] = dict()
        aliases: dict[str, str] = dict()
        priorities: dict[type[T] | CompoundFormat[T, M], int] = dict()
        extensions: dict[str, tuple[type[T], ...]] = dict()

        for reg in self._registrations:
            meta = reg.fmt.META

            if claims.get(meta.id) is not reg:
                continue

            if isinstance(reg.fmt, CompoundFormat):
                compound[meta.id] = reg.fmt
                priorities[reg.fmt] = reg.priority
            else:
                fmt = cast(type[T], reg.fmt)
                formats[meta.id] = fmt
                priorities[fmt] = reg.priority

                for ext in meta.file_extensions:
                    extensions[ext] = extensions.get(ext, ()) + (fmt,)

            for alias in meta.aliases:
                if claims.get(alias) is reg:
                    aliases[alias] = meta.id

        view = _RegistryView[T, M](
            active=frozendict(claims),
            formats=frozendict(formats),
            compound=frozendict(compound),
            aliases=frozendict(aliases),
            keys=(*formats, *compound),
            priorities=frozendict(priorities),
            extensions=frozendict(extensions),
            extension_set=frozenset(extensions),
            detection_order=tuple(sorted(formats.values(), key=lambda x: priorities[x])),
            lookup=frozendict({x.lower(): x for x in chain(formats, compound, aliases)}),
        )

        if before.keys() != claims.keys() or any(before[k] is not v for k, v in claims.items()):
            self._generation += 1

        registered = {id(x) for x in self._registrations}

        for reg in self._pending:
            if id(reg) in registered:
                self._log_shadowing(reg, before, view.active, registered)

        self._pending.clear()

        if self._removed and not (formats.keys() | compound.keys()) - self._required:
            self._checked_empty = False

        self._removed = False
        return view

    def _find(self: Self, fmt: type[T] | CompoundFormat[T, M] | str) -> _Registration | None:
        '''Return the registration of a format, or of the active format with an ID, or None if there is none.'''
        with self._lock:
            if isinstance(fmt, str):
                reg = self._current().active.get(fmt)
                return reg if reg is not None and reg.fmt.META.id == fmt else None

            return next((reg for reg in self._registrations if reg.fmt is fmt), None)

    def detection_signature(self: Self) -> tuple[tuple[str, int, tuple[str, ...], tuple[tuple[str, str], ...]], ...]:
        '''Identify active formats and their dispatch priorities for persistent caches.'''
        self._load_plugins()
        with self._lock:
            view = self._current()
            signature = []
            for name in view.keys:
                registration = view.active[name]
                fmt = registration.fmt
                members = fmt.formats if isinstance(fmt, CompoundFormat) else (fmt,)
                signature.append((
                    name, registration.priority, tuple(sorted(fmt.META.aliases)),
                    tuple((member.__module__, member.__qualname__) for member in members),
                ))
            return tuple(sorted(signature))

    def priority(self: Self, fmt: type[T] | CompoundFormat[T, M], /) -> int:
        '''Return the priority a registered format is registered under.

           Formats that are not registered fall back to their `META.priority` value.'''
        with self._lock:
            priority = self._current().priorities.get(fmt)

            if priority is not None:
                return priority

            reg = self._find(fmt)
            return reg.priority if reg is not None else fmt.META.priority

    def preferred_extension(self: Self, fmt: type[T] | CompoundFormat[T, M], /) -> str | None:
        '''Return the extension preferred for files written in a format, or None if none was chosen.

           This is the one the format was registered with. Formats that are
           not registered fall back to their `META.preferred_extension`
           value.'''
        with self._lock:
            reg = self._find(fmt)
            return reg.preferred_extension if reg is not None else fmt.META.preferred_extension

    def output_extension(self: Self, fmt: type[T], /) -> str:
        '''Return the extension to use when choosing the name of a file written in a format.

           This is the first of the following that applies:

           - The extension returned by preferred_extension().
           - The only output extension of the format.
           - An empty string, if the format has no file extensions.
           - The shortest output extension of the format, or the first
             one by name if several are equally short. A warning is logged
             the first time this happens for each registration of a
             format, and every time for formats that are not registered.'''
        extensions = fmt.META.output_extensions

        with self._lock:
            reg = self._find(fmt)
            preferred = reg.preferred_extension if reg is not None else fmt.META.preferred_extension

            if preferred is not None:
                return preferred

            extension = min(extensions, key=lambda x: (len(x), x), default='')

            if len(extensions) < 2:
                return extension

            warn = reg is None or not reg.guessed_extension

            if reg is not None:
                reg.guessed_extension = True

        if warn:
            _LOGGER.warning(
                f'Format {fmt.META.id} ({_format_name(fmt)}) has several extensions but no preferred one, so {extension} is used. '
                'Set `preferred_extensions` in the configuration of its plugin to choose one.',
            )

        return extension

    def _check_conflicts(self: Self, fmt: type[T] | CompoundFormat[T, M], required: bool, priority: int) -> None:
        '''Raise FormatConflict if registering a format would break the guarantees given for register().'''
        meta = fmt.META
        names = {meta.id} | meta.aliases

        for other in self._registrations:
            if other.fmt is fmt:
                continue

            other_meta = other.fmt.META
            shared = names & ({other_meta.id} | other_meta.aliases)

            if not shared:
                continue

            if (required and meta.id in shared) or (other.required and other_meta.id in shared):
                raise FormatConflict(
                    f'Format {meta.id} ({_format_name(fmt)}) conflicts with format {other_meta.id} ({_format_name(other.fmt)}) '
                    f'over {", ".join(sorted(shared))}, and required formats cannot be shadowed.',
                )

            if other.priority == priority:
                raise FormatConflict(
                    f'Format {meta.id} ({_format_name(fmt)}) and format {other_meta.id} ({_format_name(other.fmt)}) both claim '
                    f'{", ".join(sorted(shared))} with priority {priority}.',
                )

    def _log_shadowing(
        self: Self,
        reg: _Registration,
        before: Mapping[str, _Registration],
        after: Mapping[str, _Registration],
        registered: Set[int],
    ) -> None:
        '''Log the shadowing caused by registering `reg`, given the claims of the previous and the new view.

           `registered` holds the identities of the registrations that are
           still registered, so that formats that were unregistered in the
           meantime are not reported as shadowed.'''
        meta = reg.fmt.META

        def describe(name: str, shadowed: _Registration) -> str:
            shadowed_meta = shadowed.fmt.META
            fmt = f'{shadowed_meta.id} ({_format_name(shadowed.fmt)})'
            return f'Format {fmt}' if name == shadowed_meta.id else f'Format alias {name} of {fmt}'

        for name in sorted(before.keys() & after.keys()):
            if after[name] is reg and before[name] is not reg and id(before[name]) in registered:
                _LOGGER.info(f'{describe(name, before[name])} is now shadowed by higher-priority format {meta.id} ({_format_name(reg.fmt)})')

        for name in (meta.id, *sorted(meta.aliases)):
            winner = after.get(name)

            if winner is not None and winner is not reg:
                _LOGGER.info(
                    f'{describe(name, reg)} is shadowed by higher-priority format {winner.fmt.META.id} ({_format_name(winner.fmt)})',
                )

            if name == meta.id and winner is not reg:
                # The aliases of a format whose ID is shadowed are not available, so they are not reported separately.
                break

    def _register(
        self: Self,
        fmt: type[T] | CompoundFormat[T, M],
        required: bool,
        owner: object,
        priority: int | None,
        preferred_extension: str | None,
    ) -> None:
        '''Register a format, as described for register().'''
        if priority is not None and (isinstance(priority, bool) or not isinstance(priority, int)):
            raise TypeError(f'Format priorities must be integers, not {priority!r}.')
        priority = fmt.META.priority if priority is None else priority
        if priority > PRIORITY_LAST_RESORT:
            raise ValueError(f'Format priorities must be at most {PRIORITY_LAST_RESORT}, not {priority}.')
        if preferred_extension is None:
            preferred_extension = fmt.META.preferred_extension
        elif preferred_extension not in fmt.META.output_extensions:
            raise ValueError(f'{preferred_extension!r} is not an output extension of format {fmt.META.id}.')

        with self._lock:
            reg = self._find(fmt)

            if reg is not None:
                if reg.priority != priority:
                    raise FormatConflict(
                        f'Format {fmt.META.id} ({_format_name(fmt)}) is already registered with priority {reg.priority}, '
                        f'and cannot also be registered with priority {priority}.',
                    )

                if reg.preferred_extension != preferred_extension:
                    raise FormatConflict(
                        f'Format {fmt.META.id} ({_format_name(fmt)}) is already registered with the preferred extension '
                        f'{reg.preferred_extension}, and cannot also be registered with {preferred_extension}.',
                    )

                if required and not reg.required:
                    self._check_conflicts(fmt, required, priority)
                    reg.required = True

                if not any(x is owner for x in reg.owners):
                    reg.owners.append(owner)
            else:
                self._check_conflicts(fmt, required, priority)
                _LOGGER.debug(f'Registering format {fmt.META.id} for autodetection with priority {priority}')
                reg = _Registration(
                    fmt=fmt, owners=[owner], required=required, priority=priority, preferred_extension=preferred_extension,
                )
                self._registrations.append(reg)
                self._pending.append(reg)
                self._dirty = True

            if required:
                self._required.add(fmt.META.id)

    def _unregister(self: Self, reg: _Registration, owner: object) -> None:
        '''Remove `owner` from a registration, removing the format once it has no owners left.'''
        owners = [x for x in reg.owners if x is not owner]

        if owners:
            reg.owners = owners
            return

        if reg.required:
            raise FormatConflict(f'Format {reg.fmt.META.id} is required and cannot be unregistered.')

        compounds = [
            other for other in self._registrations
            if isinstance(other.fmt, CompoundFormat) and other is not reg and any(x is reg.fmt for x in other.fmt.formats)
        ]

        # The active formats are only worked out when they matter, so that unloading plugins does not work them out
        # again for every format removed.
        if compounds:
            active = self._current().active

            for other in compounds:
                if active.get(other.fmt.META.id) is other:
                    raise FormatConflict(
                        f'Format {reg.fmt.META.id} is part of compound format {other.fmt.META.id}, and cannot be unregistered while it is.',
                    )

        _LOGGER.debug(f'Unregistering format {reg.fmt.META.id}')
        self._registrations.remove(reg)
        self._removed = True
        self._dirty = True

    def unregister(self: Self, fmt: type[T] | CompoundFormat[T, M] | str, /, *, owner: object = None) -> None:
        '''Remove the registration of a format made by `owner`.

           The format is given either as the format itself, or as the ID of
           the active format with that ID. It stays registered while other
           owners have registered it too. Once it has no owners left, it is
           removed, and any formats it was shadowing become active again.

           Raises KeyError if `owner` has not registered the format, and
           FormatConflict if removing it would remove a required format or
           a member of an active compound format.'''
        with self._lock:
            reg = self._find(fmt)

            if reg is None or not any(x is owner for x in reg.owners):
                raise KeyError(fmt if isinstance(fmt, str) else fmt.META.id)

            self._unregister(reg, owner)

    def unregister_owner(self: Self, owner: object, /) -> tuple[str, ...]:
        '''Remove every registration made by `owner`, in the reverse of the order they were made.

           Registrations of compound formats are removed before all others,
           as their members cannot be removed while they are active, even
           when the compound formats were registered before their members.

           Returns the IDs of the formats whose registrations were removed,
           in the order they were removed. If any of them cannot be removed,
           the others are still removed, and the first FormatConflict
           encountered is raised afterwards.'''
        with self._lock:
            removed = []
            error: FormatConflict | None = None
            regs = [reg for reg in reversed(self._registrations) if any(x is owner for x in reg.owners)]

            for reg in sorted(regs, key=lambda x: not isinstance(x.fmt, CompoundFormat)):
                try:
                    self._unregister(reg, owner)
                except FormatConflict as e:
                    error = error if error is not None else e
                else:
                    removed.append(reg.fmt.META.id)

            if error is not None:
                raise error

            return tuple(removed)

    def registrations(self: Self, owner: object, /) -> tuple[str, ...]:
        '''Return the IDs of the formats registered by `owner`, in the order they were registered.'''
        with self._lock:
            return tuple(reg.fmt.META.id for reg in self._registrations if any(x is owner for x in reg.owners))

    def __len__(self: Self) -> int:
        self._load_plugins()
        return len(self._current().keys)

    def __iter__(self: Self) -> Iterator[str]:
        self._load_plugins()
        return iter(self._current().keys)

    def __contains__(self: Self, key: Any) -> bool:
        self._load_plugins()
        return self._contains(key)

    def _contains(self: Self, key: Any) -> bool:
        '''Check membership as `in` does, without loading plugins.'''
        view = self._current()
        return key in view.formats or key in view.compound or key in view.aliases

    @property
    def extensions(self: Self) -> frozendict[str, tuple[type[T], ...]]:
        '''A frozendict mapping file extensions to tuples of registered formats for those extensions.'''
        self._load_plugins()
        return self._current().extensions

    @property
    def formats(self: Self) -> frozendict[str, type[T]]:
        '''A frozendict mapping format IDs to registered formats, ignoring compound formats.'''
        self._load_plugins()
        return self._current().formats

    @property
    def compound(self: Self) -> frozendict[str, CompoundFormat[T, M]]:
        '''A frozendict mapping format IDs to registered compound formats.'''
        self._load_plugins()
        return self._current().compound

    @property
    def aliases(self: Self) -> frozendict[str, str]:
        '''A frozendict mapping aliases for registered formats to format IDs.'''
        self._load_plugins()
        return self._current().aliases

    def resolve(self: Self, fmt: str) -> str:
        '''Resolve a format ID to its canonical form.

           If the format ID does not correspond to a format in the registry, raise KeyError.

           If the format ID is an alias, returns the ID of the class
           that defines it as an alias.

           Otherwise, returns the format ID unmodified.'''
        self._load_plugins()
        view = self._current()

        if fmt not in view.formats and fmt not in view.compound and fmt not in view.aliases:
            raise KeyError

        return view.aliases.get(fmt, fmt)

    def normalize_excluded(self: Self, ids: Iterable[str]) -> tuple[str, ...]:
        '''Normalize a collection of format IDs to exclude from use.

           Each ID is matched ignoring case against the IDs and aliases of
           the registered formats, and replaced with the matching ID or
           alias as it was registered. IDs that do not match are logged as
           a warning and dropped. The result keeps the order of `ids`.'''
        self._load_plugins()
        lookup = self._current().lookup
        ids = tuple(ids)

        if unknown := [x for x in ids if x.lower() not in lookup]:
            kind = '' if self._plugin_kind is None else f'{self._plugin_kind.value} '
            _LOGGER.warning(f'Ignoring unknown excluded {kind}format IDs: {", ".join(unknown)}')

        return tuple(lookup[x.lower()] for x in ids if x.lower() in lookup)

    def extension_match(self: Self, name: str) -> bool:
        '''Return True if the specified filename has an extension that matches a registered format.'''
        self._load_plugins()
        return has_extension(Path(name).name, self._current().extension_set)

    def _detection_order(self: Self) -> list[type[T]]:
        '''Return the registered formats in the order they are checked by detect_format().

           Formats are ordered by their registered priority. The relative
           order of formats with the same priority may vary.'''
        return list(self._current().detection_order)

    def match(
        self: Self,
        fmt: type[T],
        file: Path | FileObjectInfo,
        *args: Any,
        ignore_extensions: bool = False,
        **kwargs: Any,
    ) -> FormatMatch:
        '''Check a file against one format, as done for each format by detect_format().

           The default implementation returns the result of the
           file_match() method of the format.'''
        if ignore_extensions:
            kwargs['ignore_extensions'] = True

        return fmt.file_match(file, *args, **kwargs)

    def detect_format(
        self: Self,
        /,
        file: Path | FileObjectInfo,
        *args: Any,
        formats: Sequence[str] = (),
        skip_formats: Sequence[str] | Set[str] = (),
        return_all: bool = False,
        last_resort: bool = False,
        ignore_extensions: bool = False,
        **kwargs: Any,
    ) -> list[tuple[type[T], FormatMatch]]:
        '''Run autodetection on a given path.

           This will check the registered format classes against it
           with match(), in the order given by _detection_order(),
           returning a list of tuples consisting of a format class and
           the FormatMatch value returned by match(). Unless
           `return_all` is True, a FormatMatch.FULL_MATCH lets detection
           skip formats of higher registered priority in the same group.
           _detection_order() MUST therefore order formats by registered
           priority, lowest value first. Explicit final-tier requests
           still run as described below.

           Only formats with their ID or an alias listed in `formats`
           will be checked. If `formats` is empty (the default), then all
           registered formats will be checked.

           Formats whose ID or an alias is listed in `skip_formats`
           will not be checked, even if also listed in `formats`.
           Unknown IDs in `skip_formats` are ignored.

           If `return_all` is False (the default), then only the
           best matches will be returned. When several formats share the
           best match, only those with the lowest registered priority among them
           are returned. Otherwise, results from all checked formats
           will be returned. With the same loaded plugins and
           configuration, the set of results is independent of plugin
           load order. The relative order of results at the same priority
           may vary.

           If `ignore_extensions` is True, file extensions are ignored
           during format detection.

           If no format matches better than FormatMatch.POSSIBLE_MATCH
           and any format reports FormatMatch.UNDETECTABLE, then the
           UNDETECTABLE results are returned instead of an empty list.

           Formats whose metadata has `fallback` set are only checked
           after all other formats, and only if `return_all` is True or no
           other format matched at least as well as
           FormatMatch.POSSIBLE_MATCH. When fallbacks are checked, they
           all compete on match quality and priority.

           Formats registered at PRIORITY_LAST_RESORT are checked after
           both groups. With automatic selection, the tier requires
           `last_resort` to be True, neither earlier group to have
           returned POSSIBLE_MATCH or better, and archives to contain
           exactly one file. Explicitly selecting these formats in
           `formats` bypasses those checks. Matches from earlier
           groups still take precedence unless `return_all` is True.

           Compound IDs and aliases in `formats` or `skip_formats`
           select their member formats. Autodetection results contain
           only concrete formats.

           The on-disk state that cached match results depend on, as
           described for FormatBase.file_match(), is worked out once for
           each file and set of arguments checked during the call, and
           shared by every format checked against them, including in
           nested calls. A file changed while the call runs may therefore
           be matched using results cached before the change, until the
           next call.

           Files opened by open_file() during the call are kept open until
           it returns, as described for frit.core.file.hold_open_files(), so
           that checking many formats against more files than fit in its
           cache, such as the members of a large archive, does not open
           each file again for every format.'''
        # Imported here because frit.core.file depends on this module.
        from ..file import hold_open_files
        from ..file.node import Archive, get_node

        self._load_plugins()
        ret: list[tuple[type[T], FormatMatch]] = []
        undetectable: list[tuple[type[T], FormatMatch]] = []
        best_match = FormatMatch.POSSIBLE_MATCH
        match_formats = {x for x in formats}
        skipped_formats = {x for x in skip_formats}

        if isinstance(file, Path):
            path = file
        else:
            path = file.path

        _LOGGER.info(f'Running format autodetection for {path}')

        with self._lock:
            view = self._current()
            for selected in (match_formats, skipped_formats):
                for format_id in tuple(selected):
                    if (compound := view.compound.get(view.aliases.get(format_id, format_id))) is not None:
                        selected.update(member.META.id for member in compound.formats if view.formats.get(member.META.id) is member)

            candidates = [
                (f, self.priority(f)) for f in self._detection_order()
                if (not match_formats or f.META.id in match_formats or not f.META.aliases.isdisjoint(match_formats))
                and f.META.id not in skipped_formats and f.META.aliases.isdisjoint(skipped_formats)
            ]

        primary = [c for c in candidates if c[1] < PRIORITY_LAST_RESORT and not c[0].META.fallback]
        fallbacks = [c for c in candidates if c[1] < PRIORITY_LAST_RESORT and c[0].META.fallback]
        final = [c for c in candidates if c[1] == PRIORITY_LAST_RESORT] if last_resort or match_formats else []
        matched = False
        best_priority: int | None = None
        priorities: dict[type[T], int] = {}

        match_kwargs = dict(kwargs)
        if ignore_extensions:
            match_kwargs['ignore_extensions'] = True

        with _shared_match_states(), hold_open_files():
            for group in (primary, fallbacks, final):
                if group is final:
                    if not final:
                        break
                    if not match_formats:
                        if matched:
                            break
                        node = (
                            get_node(file, skip_container_formats=kwargs.get('skip_container_formats', ()))
                            if isinstance(file, Path) else file.node
                        )
                        if isinstance(node, Archive) and sum(not member.endswith('/') for member in node.members) != 1:
                            break
                elif ret and not return_all:
                    continue

                prefer_earlier = group is final and matched
                for f, priority in group:
                    # Formats are checked in priority order, so once a format fully matches, formats with a higher
                    # priority value can neither match better nor be kept by the priority filter below.
                    if group is not final and best_priority is not None and priority > best_priority:
                        break

                    r = self.match(f, file, *args, **match_kwargs)

                    matched |= r >= FormatMatch.POSSIBLE_MATCH

                    if return_all:
                        ret.append((f, r))
                    elif prefer_earlier:
                        continue
                    elif r == FormatMatch.UNDETECTABLE:
                        undetectable.append((f, r))
                    else:
                        if r > best_match:
                            best_match = r
                            ret.clear()

                        if r == best_match:
                            ret.append((f, r))
                            priorities[f] = priority

                            if r == FormatMatch.FULL_MATCH and best_priority is None:
                                best_priority = priority

        if ret and not return_all:
            top = min(priorities[f] for f, _ in ret)
            ret = [x for x in ret if priorities[x[0]] == top]

        return ret if ret or return_all else undetectable


class AutodetectionRegistry(_RegistryBase[T, M], Mapping[str, type[T] | CompoundFormat[T, M]]):
    '''Class for managing format autodetection.

       Most users will not need to instantiate this class themselves and
       can instead use the global registries managed by the various
       frit modules.

       Mapping access to an AutodetectionRegistry instance allows lookup
       of the registered formats by format ID with the following behavior:

       - Lookups will first search registered formats, and then aliases
         of registered formats.
       - Checking membership will return True if any registered format
         ID or alias of a registered format ID matches.
       - Length computation and iteration ignore aliases.'''
    __slots__ = ()

    def __getitem__(self: Self, key: str) -> type[T] | CompoundFormat[T, M]:
        self._load_plugins()
        return self._get(key)

    def _get(self: Self, key: str) -> type[T] | CompoundFormat[T, M]:
        '''Look up a format as indexing does, without loading plugins.'''
        view = self._current()

        if key in view.formats:
            return view.formats[key]
        elif key in view.compound:
            return view.compound[key]
        elif key in view.aliases:
            target = view.aliases[key]

            if target in view.formats:
                return view.formats[target]
            elif target in view.compound:
                return view.compound[target]

            raise RuntimeError

        raise KeyError

    def register(
        self: Self,
        fmt: type[T] | CompoundFormat[T, M],
        /, *,
        required: bool = False,
        owner: object = None,
        priority: int | None = None,
        preferred_extension: str | None = None,
    ) -> None:
        '''Register a format for autodetection on behalf of `owner`.

           This method is idempotent for each owner. `required` marks
           formats that are always registered, and cannot be disabled or
           unregistered.

           `priority` overrides the priority the format is registered
           under, which defaults to its `META.priority` value. TypeError is
           raised if it is not an integer, ValueError if it is above
           PRIORITY_LAST_RESORT, and FormatConflict if the format is
           already registered under a different priority.

           `preferred_extension` overrides the extension preferred for
           files written in the format, which defaults to its
           `META.preferred_extension` value. ValueError is raised if it is
           not one of the output extensions of the format, and
           FormatConflict if the format is already registered with a
           different one.

           A format may claim the same ID or alias as another registered
           format. The one with the higher priority (the lower registered
           priority value) is active for that name, and shadows the
           other, as described for the class. FormatConflict is raised if
           both have the same priority, or if either is required and the
           shared name is its ID.'''
        self._register(fmt, required, owner, priority, preferred_extension)


class LiteAutodetectionRegistry(_RegistryBase[T, _FormatMeta], Mapping[str, type[T]]):
    '''Class for managing format autodetection without compound formats.

       This is functionally identical to the regular AutodetectionRegistry
       class, but without support for registering CompoundFormat
       instances.'''
    __slots__ = ()

    def __getitem__(self: Self, key: str) -> type[T]:
        self._load_plugins()
        return self._get(key)

    def _get(self: Self, key: str) -> type[T]:
        '''Look up a format as indexing does, without loading plugins.'''
        view = self._current()

        try:
            return view.formats[key]
        except KeyError:
            return view.formats[view.aliases[key]]

    def register(
        self: Self,
        fmt: type[T],
        /, *,
        required: bool = False,
        owner: object = None,
        priority: int | None = None,
        preferred_extension: str | None = None,
    ) -> None:
        '''Register a format for autodetection on behalf of `owner`.

           This method is idempotent for each owner. `required` marks
           formats that are always registered, and cannot be disabled or
           unregistered.

           `priority` overrides the priority the format is registered
           under, which defaults to its `META.priority` value. TypeError is
           raised if it is not an integer, ValueError if it is above
           PRIORITY_LAST_RESORT, and FormatConflict if the format is
           already registered under a different priority.

           `preferred_extension` overrides the extension preferred for
           files written in the format, which defaults to its
           `META.preferred_extension` value. ValueError is raised if it is
           not one of the output extensions of the format, and
           FormatConflict if the format is already registered with a
           different one.

           A format may claim the same ID or alias as another registered
           format. The one with the higher priority (the lower registered
           priority value) is active for that name, and shadows the
           other, as described for the class. FormatConflict is raised if
           both have the same priority, or if either is required and the
           shared name is its ID.'''
        self._register(fmt, required, owner, priority, preferred_extension)
