# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Base classes for user-facing information about frit objects.

   These are used to provide useful, user-friendly, dumps of information
   about internal objects, as well as providing JSON dumps of metadata.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'abc',
    'dataclasses',
    'enum',
    'frit.core.struct',
    'frit.core.types.frozen',
    'json',
    'pathlib',
    'typing',
    'yaml',
)

import json

from abc import ABC, abstractmethod
from dataclasses import asdict, is_dataclass
from enum import Enum, IntEnum, IntFlag
from pathlib import Path
from typing import TYPE_CHECKING, Final, Self, Union, cast, overload

import yaml

from .frozen import frozendict
from ..struct import CompoundData, Data

if TYPE_CHECKING:
    from .dataclass import Dataclass

type InfoProp = Union[
    None,
    int,
    bool,
    float,
    str,
    bytes,
    Path,
    list[InfoProp],
    tuple[InfoProp, ...],
    set[InfoProp],
    frozenset[InfoProp],
    InfoDict,
    frozendict[str | int, InfoProp],
    IntEnum,
    IntFlag,
    Enum,
    CompoundData,
    Data,
    Dataclass,
]

type SafeInfoProp = Union[
    None,
    int,
    bool,
    float,
    str,
    list[SafeInfoProp],
    dict[str | int, SafeInfoProp],
]

type InfoDict = dict[str | int, InfoProp]


@overload
def _prep_serialize(value: None) -> None: ...


@overload
def _prep_serialize(value: str | bytes | Path) -> str: ...


@overload
def _prep_serialize(value: bool) -> bool: ...


@overload
def _prep_serialize(value: int) -> int: ...


@overload
def _prep_serialize(value: float) -> float: ...


@overload
def _prep_serialize(value: list[InfoProp] | tuple[InfoProp, ...] | set[InfoProp] | frozenset[InfoProp]) -> list[SafeInfoProp] | str: ...


@overload
def _prep_serialize(value: InfoDict | frozendict[str | int, InfoProp] | CompoundData | Data) -> dict[str | int, SafeInfoProp] | str: ...


@overload
def _prep_serialize(value: Dataclass) -> dict[str | int, SafeInfoProp] | str: ...


@overload
def _prep_serialize(value: Enum) -> str: ...


def _prep_serialize(value: InfoProp) -> SafeInfoProp:
    '''Prepare a value for serialization.

       This recurses into dictionaries, lists, tuples, and sets and
       ensures all values are YAML and JSON safe. Missing values are
       preserved as None, so that they serialize as null.'''
    match value:
        case None:
            return None
        case list() | tuple() | set() | frozenset():
            return [_prep_serialize(x) for x in value]
        case dict() | frozendict() | CompoundData() | Data():
            return {
                k: _prep_serialize(v) for k, v in value.items()
            }
        case IntEnum() | IntFlag():
            return int(value)
        case Enum():
            return str(value)
        case int() | bool() | float() | str():
            return value
        case bytes():
            return f'0x{value.hex()}'
        case Path():
            return str(value)
        case _:
            if is_dataclass(value):
                return _prep_serialize(cast(dict[str | int, InfoProp], asdict(value)))

            raise RuntimeError


def _humanize(value: SafeInfoProp) -> SafeInfoProp:
    '''Replace missing values in serializable data with the string 'None' for human-friendly output.'''
    match value:
        case None:
            return 'None'
        case list():
            return [_humanize(x) for x in value]
        case dict():
            return {k: _humanize(v) for k, v in value.items()}
        case _:
            return value


class ObjectInfo(ABC):
    '''Class representing an object with attached metadata.'''
    # Subclasses use cached_property, which requires an instance dictionary.
    __slots__ = ('__dict__',)

    @property
    @abstractmethod
    def info(self: Self) -> InfoDict:
        '''Return a dictionary representation of the object metadata.'''

    @property
    def serializable_info(self: Self) -> SafeInfoProp:
        '''Return the info converted to values that can be serialized as YAML or JSON.

           Missing values are represented as None.'''
        return _prep_serialize(self.info)

    @property
    def yaml(self: Self) -> str:
        '''Return a human-friendly YAML dump of the info.

           Missing values are shown as the string 'None' rather than
           as null, so this is not suitable for machine consumption.
           Use serializable_info or json for that.'''
        return yaml.dump(
            _humanize(self.serializable_info),
            default_flow_style=False,
            sort_keys=False,
            width=float('inf'),
        )

    @property
    def json(self: Self) -> str:
        '''Return a JSON string of the info, using the default json.dumps() formatting.

           Use to_json() to control the formatting.'''
        return self.to_json()

    def to_json(
        self: Self,
        /, *,
        indent: int | str | None = None,
        separators: tuple[str, str] | None = None,
    ) -> str:
        '''Return a JSON string of the info, formatted as for json.dumps().

           Missing values are represented as null.'''
        return json.dumps(
            self.serializable_info,
            indent=indent,
            separators=separators,
            sort_keys=False,
        )
