# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Base classes for parsed filename information.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'collections.abc',
    'frit.core.types.frozen',
    'frit.core.types.info',
    'logging',
    'typing',
    'warnings',
)

import logging
import warnings

from collections.abc import Iterator, Mapping
from typing import TYPE_CHECKING, Any, ClassVar, Final, Self, cast

from ...types.frozen import frozendict
from ...types.info import InfoDict, ObjectInfo

if TYPE_CHECKING:
    import re


_LOGGER: Final = logging.getLogger(__name__)
NameInfoValue = str | int | bool | tuple[str, ...]


class NameInfoRegistry:
    '''Name format registry.

       This is a custom class distinct from the regular format registry
       classes used by frit because it’s not dealing with file formats,
       and the required logic is much simpler.'''
    __slots__ = (
        '__formats',
    )

    def __init__(self: Self) -> None:
        self.__formats: dict[str, type[NameInfo]] = {}

    def __len__(self: Self) -> int:
        return len(self.__formats)

    def __iter__(self: Self) -> Iterator[str]:
        return iter(self.__formats)

    def __getitem__(self: Self, key: str) -> type[NameInfo]:
        return self.__formats[key]

    def register(self: Self, fmt: type[NameInfo]) -> None:
        '''Register a name format.'''
        if fmt.ID not in self.__formats:
            _LOGGER.debug(f'Registering name format {fmt.ID}.')
            self.__formats[fmt.ID] = fmt
        else:
            _LOGGER.warning(f'Registering format with duplicate ID {fmt.ID}')
            warnings.warn(
                f'Duplicate format ID {fmt.ID}: {fmt.__class__.__name__} and {self.__formats[fmt.ID].__class__.__name__}',
                RuntimeWarning,
            )

    def parse_name(self: Self, name: str, fmt: str | None = None) -> NameInfo | None:
        '''Parse a name, possibly auto detecting the format.

           If fmt is specified, then it indicates what format to use for parsing.

           If fmt is None, then all formats will be tried, and the one that
           results in the largest number of matched fields will be used.

           If an invalid format is specified, or the name doesn’t match any format, None will be returned.'''
        if fmt is None:
            best_match = None

            for f in sorted(self.__formats.values(), key=lambda x: x._PRIO):
                try:
                    match = f(name)
                except ValueError:
                    continue

                if best_match is None:
                    best_match = match
                elif len(match.fields) > len(best_match.fields):
                    best_match = match

            return best_match
        else:
            try:
                return self[fmt](name)
            except (ValueError, KeyError):
                return None


_REGISTRY: Final = NameInfoRegistry()


class NameInfo(Mapping[str, NameInfoValue], ObjectInfo):
    '''Base class for parsed filename info.'''
    __slots__ = (
        '__name',
        '__fields',
        '__data',
    )
    ID: ClassVar[str]
    _PRIO: ClassVar[int]
    _REGEX: ClassVar[re.Pattern]

    def __init__(self: Self, name: str) -> None:
        match = self._REGEX.match(name)

        if match is None:
            raise ValueError('Name does not match required format')

        self.__name = name
        # Parser hooks convert these values in place, so this mapping MUST remain mutable.
        parsed_fields = {k: v for k, v in match.groupdict().items() if v is not None}
        self.__fields = frozenset({x for x in parsed_fields.keys()})
        self.__data = frozendict(self._process_fields(parsed_fields))

    def __init_subclass__(
        cls: type[NameInfo],
        /, *,
        id: str,
        priority: int = 50,
        regex: re.Pattern,
    ) -> None:
        cls.ID = id
        cls._PRIO = priority
        cls._REGEX = regex

        _REGISTRY.register(cls)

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

    def _process_fields(self: Self, fields: dict[str, str]) -> dict[str, NameInfoValue]:
        '''Hook to convert fields from strings to other types as appropriate.

           By default this simply passes through the fields as-is.'''
        return cast(dict[str, NameInfoValue], fields)
