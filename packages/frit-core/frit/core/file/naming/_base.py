# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Base classes for parsed filename information.'''

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, ClassVar, Final, Self, cast
lazy from threading import RLock

from ...plugin import PLUGIN_MANAGER, PluginKind
from ...types.info import InfoDict, ObjectInfo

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
       The global REGISTRY loads naming plugins on reads. Lower numeric
       priorities win, then the most matched fields, then registration order.
       Registrations sharing an ID must have distinct priorities; the lowest
       priority is active, and removing it restores the next registration.'''
    __slots__ = ('__registrations', '__lock', '_plugin_manager', '__weakref__')

    def __init__(self: Self, *, plugin_manager: PluginManager | None = None) -> None:
        self.__registrations: list[_Registration] = []
        self.__lock = RLock()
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

    def _formats(self: Self) -> dict[str, _Registration]:
        '''Return a stable snapshot without holding a lock while loading plugins.'''
        manager = self.plugin_manager

        if manager is not None and not manager.closed:
            manager.load_plugins(PluginKind.NAMING)

        with self.__lock:
            formats: dict[str, _Registration] = {}

            for registration in sorted(self.__registrations, key=lambda x: x.priority):
                formats.setdefault(registration.fmt.ID, registration)

            return formats

    def __len__(self: Self) -> int:
        return len(self._formats())

    def __iter__(self: Self) -> Iterator[str]:
        return iter(self._formats())

    def __getitem__(self: Self, key: str) -> type[NameInfo]:
        return self._formats()[key].fmt

    def register(self: Self, fmt: type[NameInfo], /, *, owner: object = None, priority: int | None = None) -> None:
        '''Register a parser, optionally overriding its priority for this registry.

           Equal priorities for the same ID raise ValueError without changing
           the registry. Parser definitions and imports never register parsers.'''
        priority = fmt._PRIO if priority is None else priority

        if isinstance(priority, bool) or not isinstance(priority, int):
            raise TypeError('Name format priorities must be integers')

        with self.__lock:
            if any(x.fmt.ID == fmt.ID and x.priority == priority for x in self.__registrations):
                raise ValueError(f'Duplicate name format ID {fmt.ID} with priority {priority}')

            self.__registrations.append(_Registration(fmt=fmt, owner=owner, priority=priority))

    def unregister_owner(self: Self, owner: object, /) -> tuple[str, ...]:
        '''Remove all registrations owned by owner, comparing owners by identity.'''
        with self.__lock:
            removed = tuple(x.fmt.ID for x in reversed(self.__registrations) if x.owner is owner)
            self.__registrations = [x for x in self.__registrations if x.owner is not owner]
            return removed

    def parse_name(self: Self, name: str, fmt: str | None = None) -> NameInfo | None:
        '''Parse a name using an explicit format or automatic detection.

           Lower numeric priorities are tried first. Only parsers at the best
           matching priority compete on matched field count; registration order
           breaks remaining ties. An unknown ID or no match returns None.
           Parsers signal non-matches with ValueError; other errors propagate.'''
        formats = self._formats()

        if fmt is not None:
            if fmt not in formats:
                return None

            try:
                return formats[fmt].fmt(name)
            except ValueError:
                return None

        best_match = None
        best_priority = None

        for registration in formats.values():
            if best_priority is not None and registration.priority != best_priority:
                break

            try:
                match = registration.fmt(name)
            except ValueError:
                continue

            if best_match is None or len(match.fields) > len(best_match.fields):
                best_match = match
                best_priority = registration.priority

        return best_match


_REGISTRY: Final = NameInfoRegistry(plugin_manager=PLUGIN_MANAGER)


class NameInfo(Mapping[str, NameInfoValue], ObjectInfo):
    '''Parsed filename information and extensible parser base.

       Subclasses declare id, priority (default 50), and optionally regex.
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
        priority: int = 50,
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
           The returned keys are counted for automatic detection before
           _process_fields() converts values or supplies defaults.'''
        if self._REGEX is None:
            raise NotImplementedError('Name parsers without a regex must implement _parse_fields')

        match = self._REGEX.match(name)

        if match is None:
            raise ValueError('Name does not match required format')

        return {k: v for k, v in match.groupdict().items() if v is not None}

    def _process_fields(self: Self, fields: dict[str, str]) -> dict[str, NameInfoValue]:
        '''Hook to convert fields from strings to other types as appropriate.

           By default this simply passes through the fields as-is.'''
        return cast(dict[str, NameInfoValue], fields)
