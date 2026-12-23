# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Base classes for parsed filename information.'''

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, ClassVar, Final, Self, cast
lazy from threading import RLock

from ...plugin import PLUGIN_MANAGER, PluginKind
from ...types.format import PRIORITY_DEFAULT
from ...types.info import InfoDict, ObjectInfo
lazy from ...types.format import PRIORITY_LAST_RESORT

if TYPE_CHECKING:
    import re

    from ...plugin import PluginManager


NameInfoValue = str | int | bool | tuple[str, ...]


@dataclass(kw_only=True, frozen=True, slots=True)
class _Registration:
    fmt: type[NameInfo]
    owner: object
    priority: int


class NameInfoRegistry:
    '''Name format registry with explicit, plugin-owned registrations.

       Isolated registries do not load plugins unless a manager is supplied.
       The global REGISTRY loads naming plugins on reads. parse_names()
       returns the results of every parser that matches a name, ordered by
       priority, lowest value first. Registrations sharing an ID must have
       distinct priorities; the lowest priority is active, and removing it
       restores the next registration.

       The active parsers are worked out the first time they are needed
       after parsers were registered or unregistered, and are kept until
       that happens again. init() loads the plugins and works them out at
       once, so that later reads do not have to.'''
    __slots__ = ('__registrations', '__lock', '__active', '__ordered', '__generation', '_plugin_manager', '__weakref__')

    def __init__(self: Self, *, plugin_manager: PluginManager | None = None) -> None:
        self.__registrations: list[_Registration] = []
        self.__lock = RLock()
        self.__active: frozendict[str, _Registration] | None = None
        self.__ordered: tuple[_Registration, ...] = ()
        self.__generation = 0
        self._plugin_manager: PluginManager | None = None
        self.plugin_manager = plugin_manager

    @property
    def plugin_manager(self: Self) -> PluginManager | None:
        '''The manager used for lazy loading and automatic ownership cleanup.'''
        with self.__lock:
            return self._plugin_manager

    @plugin_manager.setter
    def plugin_manager(self: Self, manager: PluginManager | None) -> None:
        with self.__lock:
            previous = self._plugin_manager
            self._plugin_manager = manager

        if previous is not None:
            previous.untrack_registry(self)

        if manager is not None:
            manager.track_registry(self)

    @property
    def generation(self: Self) -> int:
        '''A counter that increases whenever parsers are registered or unregistered. Reading it does not load plugins.'''
        with self.__lock:
            return self.__generation

    def init(self: Self) -> None:
        '''Load the naming plugins, if a plugin manager is set, and work out the active parsers.

           Reads of the registry otherwise do this the first time they need
           to, so calling this method is never required.'''
        self._formats()

    def _formats(self: Self) -> frozendict[str, _Registration]:
        '''Return a stable snapshot of the active parsers without holding a lock while loading plugins.'''
        return self._snapshot()[0]

    def _snapshot(self: Self) -> tuple[frozendict[str, _Registration], tuple[_Registration, ...]]:
        '''Return the active parsers by ID, and the same parsers in the order parse_names() uses them.'''
        manager = self.plugin_manager

        if manager is not None and not manager.closed:
            manager.load_plugins(PluginKind.NAMING)

        with self.__lock:
            if self.__active is None:
                formats: dict[str, _Registration] = {}

                for registration in sorted(self.__registrations, key=lambda x: x.priority):
                    formats.setdefault(registration.fmt.ID, registration)

                self.__active = frozendict(formats)
                self.__ordered = tuple(sorted(formats.values(), key=lambda x: (x.priority, x.fmt.ID)))

            return self.__active, self.__ordered

    def __len__(self: Self) -> int:
        return len(self._formats())

    def __iter__(self: Self) -> Iterator[str]:
        return iter(self._formats())

    def __getitem__(self: Self, key: str) -> type[NameInfo]:
        return self._formats()[key].fmt

    def registrations(self: Self, owner: object, /) -> tuple[str, ...]:
        '''Return the IDs of the parsers registered by this owner.'''
        with self.__lock:
            return tuple(registration.fmt.ID for registration in self.__registrations if registration.owner is owner)

    def detection_signature(self: Self) -> tuple[tuple[str, str, str, int], ...]:
        '''Identify the active parsers and the order in which they parse names.'''
        return tuple((reg.fmt.ID, reg.fmt.__module__, reg.fmt.__qualname__, reg.priority) for reg in self._snapshot()[1])

    def register(self: Self, fmt: type[NameInfo], /, *, owner: object = None, priority: int | None = None) -> None:
        '''Register a parser, optionally overriding its priority for this registry.

           Priorities above PRIORITY_LAST_RESORT and equal priorities
           for the same ID raise ValueError without changing the registry.
           Parser definitions and imports never register parsers.'''
        priority = fmt._PRIO if priority is None else priority

        if isinstance(priority, bool) or not isinstance(priority, int):
            raise TypeError('Name format priorities must be integers')
        if priority > PRIORITY_LAST_RESORT:
            raise ValueError(f'Name format priorities must be at most {PRIORITY_LAST_RESORT}, not {priority}.')

        with self.__lock:
            if any(x.fmt.ID == fmt.ID and x.priority == priority for x in self.__registrations):
                raise ValueError(f'Duplicate name format ID {fmt.ID} with priority {priority}')

            self.__registrations.append(_Registration(fmt=fmt, owner=owner, priority=priority))
            self.__active = None
            self.__generation += 1

    def unregister_owner(self: Self, owner: object, /) -> tuple[str, ...]:
        '''Remove all registrations owned by owner, comparing owners by identity.'''
        with self.__lock:
            removed = tuple(x.fmt.ID for x in reversed(self.__registrations) if x.owner is owner)
            self.__registrations = [x for x in self.__registrations if x.owner is not owner]

            if removed:
                self.__active = None
                self.__generation += 1

            return removed

    def parse_name(self: Self, name: str, fmt: str) -> NameInfo | None:
        '''Parse a name with the parser whose ID is `fmt`.

           None is returned if no parser has that ID or the name does not
           match it. Parsers signal non-matches with ValueError; other
           errors propagate.'''
        registration = self._formats().get(fmt)

        if registration is None:
            return None

        try:
            return registration.fmt(name)
        except ValueError:
            return None

    def parse_names(self: Self, name: str) -> tuple[NameInfo, ...]:
        '''Parse a name with every registered parser, returning the result of each parser that matches.

           The results are ordered by registered priority, lowest value
           first, and then by parser ID, and are empty if no parser
           matches. Parsers signal non-matches with ValueError; other
           errors propagate.'''
        ret = []

        for registration in self._snapshot()[1]:
            try:
                ret.append(registration.fmt(name))
            except ValueError:
                continue

        return tuple(ret)


_REGISTRY: Final = NameInfoRegistry(plugin_manager=PLUGIN_MANAGER)


class NameInfo(Mapping[str, NameInfoValue], ObjectInfo):
    '''Parsed filename information and extensible parser base.

       Subclasses declare id, priority (default PRIORITY_DEFAULT from
       frit.core.types.format), and optionally regex (matched against the
       entire name with re.Pattern.fullmatch()).
       Without a regex they MUST override _parse_fields(). Parsing hooks raise
       ValueError for a non-match. Classes are registered explicitly by plugins,
       and can be listed in a module's FORMATS tuple for FormatPlugin.
       '''
    __slots__ = (
        '__name',
        '__fields',
        '__data',
    )
    ID: ClassVar[str]
    _PRIO: ClassVar[int]
    _REGEX: ClassVar[re.Pattern | None]

    def __init__(self: Self, name: str) -> None:
        self.__name = name
        # Parser hooks convert these values in place, so this mapping MUST remain mutable.
        parsed_fields = self._parse_fields(name)
        self.__fields = frozenset({x for x in parsed_fields.keys()})
        self.__data = frozendict(self._process_fields(parsed_fields))

    def __init_subclass__(
        cls: type[NameInfo],
        /, *,
        id: str,
        priority: int = PRIORITY_DEFAULT,
        regex: re.Pattern | None = None,
    ) -> None:
        cls.ID = id
        cls._PRIO = priority
        cls._REGEX = regex

    def __repr__(self: Self) -> str:
        return f'<{self.__class__.__name__}: {repr(dict(self.__data))}>'

    def __len__(self: Self) -> int:
        return len(self.__data)

    def __iter__(self: Self) -> Iterator[str]:
        return iter(self.__data)

    def __contains__(self: Self, key: Any) -> bool:
        return key in self.__data

    def __getitem__(self: Self, key: str) -> NameInfoValue:
        return self.__data[key]

    @property
    def info(self: Self) -> InfoDict:
        '''The parsed fields, plus the ID of the matched name format under the `filename_format` key.'''
        return cast(InfoDict, dict(self)) | {'filename_format': self.ID}

    @property
    def name(self: Self) -> str:
        '''The unparsed name.'''
        return self.__name

    @property
    def fields(self: Self) -> frozenset[str]:
        '''A frozenset of the field names that were parsed out of the name.'''
        return self.__fields

    def _parse_fields(self: Self, name: str) -> dict[str, str]:
        '''Extract raw fields, using regex by default.

           Override this hook to implement a parser without a regular expression.
           _process_fields() then converts values or supplies defaults.'''
        if self._REGEX is None:
            raise NotImplementedError('Name parsers without a regex must implement _parse_fields')

        match = self._REGEX.fullmatch(name)

        if match is None:
            raise ValueError('Name does not match required format')

        return {k: v for k, v in match.groupdict().items() if v is not None}

    def _process_fields(self: Self, fields: dict[str, str]) -> dict[str, NameInfoValue]:
        '''Hook to convert fields from strings to other types as appropriate.

           By default this simply passes through the fields as-is.'''
        return cast(dict[str, NameInfoValue], fields)
