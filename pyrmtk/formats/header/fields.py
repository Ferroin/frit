# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Code for handling of header fields.'''

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final, Self, cast

import frozendict

from ...types.info import ObjectInfo, infoprop

if TYPE_CHECKING:
    import re

type HeaderFieldValue = int | bool | float | bytes
type HeaderFieldSequence = list[dict[str, HeaderFieldValue | dict[str, int | bool]]]
type ImmutableHeaderFieldSequence = tuple[frozendict.frozendict[str, HeaderFieldValue | frozendict.frozendict[str, int | bool]], ...]
type ImmutableHeaderFieldEntry = HeaderFieldValue | frozendict.frozendict[str, int | bool] | ImmutableHeaderFieldSequence
type HeaderFieldMap = dict[str, HeaderFieldValue | dict[str, int | bool] | HeaderFieldSequence]
type ImmutableHeaderFieldMap = frozendict.frozendict[str, ImmutableHeaderFieldEntry]
type HeaderFieldSubMap = dict[str, HeaderFieldValue | dict[str, int | bool]]
type HeaderFieldMapAny = HeaderFieldMap | HeaderFieldSubMap


class HeaderFields(Mapping[str, ImmutableHeaderFieldEntry]):
    '''Class for access to parsed header fields.

       Provides basic mapping access, as well as convenience functions
       for retrieving type-validated values of specific fields.'''
    __slots__ = (
        '__data',
    )

    def __init__(self: Self, data: HeaderFieldMap | ImmutableHeaderFieldMap) -> None:
        self.__data = cast(ImmutableHeaderFieldMap, frozendict.deepfreeze(data))

    def __len__(self: Self) -> int:
        return len(self.__data)

    def __getitem__(self: Self, key: Any) -> ImmutableHeaderFieldEntry:
        return self.__data[key]

    def __iter__(self: Self) -> Iterator[str]:
        return iter(self.__data)

    def get_value[T](self: Self, t: type[T], field: str, subfield: str | None = None) -> T:
        '''Get a value of the specified type from the specified field and subfield.

           Raises KeyError if the field and/or subfield do not exist.

           Raises RuntimeError if the value in the field is not the requested type.'''
        f = self[field]

        if subfield is not None:
            if not isinstance(f, frozendict.frozendict):
                raise RuntimeError

            f = f[subfield]

        if not isinstance(f, t):
            raise RuntimeError

        return f

    def get_sequence(self: Self, field: str) -> tuple[HeaderFields, ...]:
        '''Get a sequence of values of the specified type from the specified field.

           Raises KeyError if the field and/or subfield do not exist.

           Raises RuntimeError if the value in the field is not a sequence
           of the requested type.'''
        f = self[field]

        if not isinstance(f, tuple):
            raise RuntimeError

        if not f:
            return tuple()

        if not all([isinstance(x, frozendict.frozendict) for x in f]):
            raise RuntimeError

        return tuple([
            HeaderFields(x) for x in f
        ])


@dataclass(kw_only=True, frozen=True, slots=True)
class HeaderSubFieldMeta(ObjectInfo):
    '''Dataclass for describing the properties of a subfield in a ROM header.

       This is used to represent sub-byte bitfields in ROM headers.

       `name` is the name of the field.

       `size` is the size in bits of the subfield.'''
    name: str
    size: int

    @property
    def info(self: Self) -> dict[str, infoprop]:
        return {
            'name': self.name,
            'size': self.size,
        }


@dataclass(kw_only=True, frozen=True, slots=True)
class _HeaderFieldMetaBase(ObjectInfo):
    '''Base class for other HeaderField metadata objects.'''
    name: str


@dataclass(kw_only=True, frozen=True, slots=True)
class FixedHeaderFieldMeta(_HeaderFieldMetaBase):
    '''Dataclass for describing the properties of a fixed-size field in a ROM header.

       `name` is the name of the field.

       `fmt` is a struct.Struct style format character for unpacking the field.

       `subfields` is a sequence of HeaderSubFieldMeta objects describing
       the sub-fields within the field.'''
    fmt: str
    subfields: Sequence[HeaderSubFieldMeta] = tuple()

    @property
    def info(self: Self) -> dict[str, infoprop]:
        return {
            'name': self.name,
            'fmt': self.fmt,
            'subfields': {
                x.name: x.size for x in self.subfields
            }
        }


@dataclass(kw_only=True, frozen=True, slots=True)
class VariableHeaderFieldMeta(_HeaderFieldMetaBase):
    '''Dataclass for describing the properties of a variable length field in a ROM header.

       `name` is the name of the field.

       `regex` is a re.Pattern object that matches the field at the
       start of a byte string. The match() method of this object will
       be called on the data and should return a re.Match object with
       exactly one capture group (which must contain the header data
       without any framing such as string terminators).

       `parse` is an optional function that can be used to convert the
       matched header data into an integer, boolean, or float if needed.'''
    regex: re.Pattern
    parse: Callable[[bytes], HeaderFieldValue] = lambda x: x

    @property
    def info(self: Self) -> dict[str, infoprop]:
        return {
            'name': self.name,
            'regex': repr(self.regex),
        }


@dataclass(kw_only=True, frozen=True, slots=True)
class HeaderFieldSequenceMeta(_HeaderFieldMetaBase):
    '''Dataclass describing a sequence of header fields repeated a variable number of times.

       `name` is the name of the field.

       `min_count` is the minimum number of times the fields are repeated.

       `max_count` is the maximum number of times the fields are
       repeated. A value of None indicates that the fields are repeated
       until parsing the set of fields fails.

       `fields` is a sequence of fields to be repeated.'''
    min_count: int = 1
    max_count: int | None
    fields: Sequence[FixedHeaderFieldMeta | VariableHeaderFieldMeta]

    @property
    def info(self: Self) -> dict[str, infoprop]:
        return {
            'name': self.name,
            'min_count': self.min_count,
            'max_count': self.max_count,
            'fields': [
                x.info for x in self.fields
            ],
        }


__all__: Final = (
    'FixedHeaderFieldMeta',
    'HeaderFields',
    'HeaderFieldSequenceMeta',
    'HeaderSubFieldMeta',
    'VariableHeaderFieldMeta',
)
