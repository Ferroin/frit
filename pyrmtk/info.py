# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Base classes for metainformation about PyRMTK objects.

   These are used to provide useful, user-friendly, dumps of information
   about internal objects, as well as providing JSON dumps of metadata.'''

from __future__ import annotations

import json

from abc import ABC, abstractmethod
from dataclasses import asdict
from io import StringIO
from pathlib import Path
from typing import TYPE_CHECKING, Self, Union, overload

import yaml

from frozendict import frozendict

from .types import Dataclass

if TYPE_CHECKING:
    from _typeshed import SupportsWrite

type infoprop = Union[
    None,
    int,
    bool,
    float,
    str,
    bytes,
    Path,
    list[infoprop],
    tuple[infoprop, ...],
    set[infoprop],
    frozenset[infoprop],
    dict[str, infoprop],
    frozendict[str, infoprop],
    Dataclass,
]

type safe_infoprop = Union[
    int,
    bool,
    float,
    str,
    list[safe_infoprop],
    dict[str, safe_infoprop],
]


@overload
def _prep_serialize(value: None | str | bytes | Path) -> str: ...


@overload
def _prep_serialize(value: bool) -> bool: ...


@overload
def _prep_serialize(value: int) -> int: ...


@overload
def _prep_serialize(value: float) -> float: ...


@overload
def _prep_serialize(value: list[infoprop] | tuple[infoprop, ...] | set[infoprop] | frozenset[infoprop]) -> list[safe_infoprop] | str: ...


@overload
def _prep_serialize(value: dict[str, infoprop] | frozendict[str, infoprop]) -> dict[str, safe_infoprop] | str: ...


@overload
def _prep_serialize(value: Dataclass) -> dict[str, safe_infoprop] | str: ...


def _prep_serialize(value: infoprop) -> safe_infoprop:
    '''Prepare a value for serialization.

       This recurses into dictionaries, lists, tuples, and sets and
       ensures all values are YAML and JSON safe.'''
    match value:
        case None | '':
            return 'None'
        case list() | tuple() | set() | frozenset():
            if not value:
                return 'None'

            return list([_prep_serialize(x) for x in value])
        case dict() | frozendict():
            if not value:
                return 'None'

            return {
                k: _prep_serialize(v) for k, v in value.items()
            }
        case int() | bool() | float() | str():
            return value
        case bytes():
            return f'0x{value.hex()}'
        case Path():
            return str(value)
        case _:
            if isinstance(value, Dataclass):
                return _prep_serialize(asdict(value))

            raise RuntimeError


class ObjectInfo(ABC):
    '''Class representing an object with attached metadata.'''
    @property
    @abstractmethod
    def info(self: Self) -> dict[str, infoprop]:
        '''Return a dictionary representation of the object metadata.'''

    @property
    def yaml(self: Self) -> str:
        '''Return a YAML dump of the info.'''
        return yaml.dump(
            _prep_serialize(self.info),
            default_flow_style=False,
            sort_keys=False,
        )

    @property
    def json(
        self: Self,
        /, *,
        indent: int | str | None = None,
        separators: tuple[str, str] | None = None,
    ) -> str:
        '''Return a JSON string of the info.'''
        return json.dumps(
            _prep_serialize(self.info),
            indent=indent,
            separators=separators,
            sort_keys=False,
        )
