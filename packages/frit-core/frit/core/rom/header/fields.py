# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Code for handling of header fields.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'collections.abc',
    'dataclasses',
    'frit.core.struct',
    'frit.core.types.frozen',
    'frit.core.types.info',
    'typing',
)

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Final, Self, cast

from ...struct import CompoundData, CompoundField, CompoundFieldType, Data, Field, FieldType
from ...types.frozen import deepfreeze, frozendict
from ...types.info import InfoDict, ObjectInfo

type HeaderFieldValue = int | float | bytes | CompoundData
type HeaderFieldSequence = list[Data | dict[str, HeaderFieldValue | dict[str, int | bool]]]
type ImmutableHeaderFieldSequence = tuple[Data | Mapping[str, HeaderFieldValue | Mapping[str, int | bool]], ...]
type ImmutableHeaderFieldEntry = HeaderFieldValue | Mapping[str, int | bool] | CompoundData | ImmutableHeaderFieldSequence
type HeaderFieldMap = dict[str, HeaderFieldValue | HeaderFieldSequence]
type ImmutableHeaderFieldMap = Mapping[str, ImmutableHeaderFieldEntry]
type HeaderFieldSubMap = dict[str, HeaderFieldValue]
type HeaderFieldMapAny = HeaderFieldMap | HeaderFieldSubMap


class HeaderFields(Mapping[str, ImmutableHeaderFieldEntry]):
    '''Class for access to parsed header fields.

       Provides basic mapping access, as well as convenience functions
       for retrieving type-validated values of specific fields.'''
    __slots__ = (
        '__data',
    )

    def __init__(self: Self, data: HeaderFieldMap | ImmutableHeaderFieldMap | Data) -> None:
        if isinstance(data, Data):
            self.__data: Data | ImmutableHeaderFieldMap = data
        else:
            self.__data = cast(ImmutableHeaderFieldMap, deepfreeze(data))

    def __len__(self: Self) -> int:
        return len(self.__data)

    def __getitem__(self: Self, key: str) -> ImmutableHeaderFieldEntry:
        return self.__data[key]

    def __iter__(self: Self) -> Iterator[str]:
        return cast(Iterator[str], iter(self.__data))

    def get_value[T](self: Self, t: type[T], field: str, subfield: str | None = None) -> T:
        '''Get a value of the specified type from the specified field and subfield.

           Raises KeyError if the field and/or subfield do not exist.

           Raises RuntimeError if the value in the field is not the requested type.'''
        f = self[field]

        if subfield is not None:
            if not (isinstance(f, frozendict) or isinstance(f, CompoundData)):
                raise RuntimeError

            f = f[subfield]

        if not isinstance(f, t):
            raise RuntimeError

        return f

    def get_sequence(self: Self, field: str) -> tuple[HeaderFields, ...]:
        '''Get a sequence of values of the specified type from the specified field.

           Raises KeyError if the field and/or subfield do not exist.

           Raises RuntimeError if the value in the field is not a sequence.'''
        if isinstance(self.__data, Data):
            raise RuntimeError

        f = self[field]

        if not isinstance(f, tuple):
            raise RuntimeError

        if not f:
            return tuple()

        if not all(tuple(map(lambda x: isinstance(x, (frozendict, Data)), f))):
            raise RuntimeError

        return tuple([
            HeaderFields(x) for x in f
        ])


@dataclass(kw_only=True, frozen=True, slots=True)
class HeaderFieldMeta(Field, ObjectInfo):
    '''Dataclass for describing the properties of a fixed-size field in a ROM header.

       Follows the format of frit.core.struct.Field objects, except that the name is required.'''
    @property
    def info(self: Self) -> InfoDict:
        ret: InfoDict = {
            'name': self.name,
            'type': self.type.name,
        }

        if self.type in {
            FieldType.INTEGER,
            FieldType.SIGNED_INTEGER,
            FieldType.FLOAT,
            FieldType.FIXED_STRING,
            FieldType.PASCAL_STRING,
            FieldType.COMPOUND,
        }:
            ret |= {
                'size': self.size,
            }

        if self.type in {
            FieldType.INTEGER,
            FieldType.SIGNED_INTEGER,
            FieldType.FLOAT,
            FieldType.PASCAL_STRING,
        }:
            ret |= {
                'byte_order': 'little endian' if self.little_endian else 'big endian',
            }

        if self.type is FieldType.PACKED_BCD:
            ret |= {
                'digits': self.extra,
            }

        if self.type is FieldType.VARIABLE_STRING:
            ret |= {
                'terminator': self.extra,
            }

        if self.type is FieldType.COMPOUND:
            ret |= {
                'subfields': tuple(map(lambda x: x.info, self.extra)),
            }

        return ret

    def __post_init__(self: Self) -> None:
        Field.__post_init__(self)

        if self.name is None:
            raise ValueError('Must specify name for header field.')


@dataclass(kw_only=True, frozen=True, slots=True)
class CompoundFieldMeta(CompoundField, ObjectInfo):
    '''Dataclass describing a subfield of a COMPOUND header field.

       Follows the format of frit.core.struct.CompoundField objects, except that the name is required.'''
    @property
    def info(self: Self) -> InfoDict:
        return {
            'name': self.name,
            'type': self.type.name,
            'bit_width': self.size,
        }

    def __post_init__(self: Self) -> None:
        CompoundField.__post_init__(self)

        if self.name is None:
            raise ValueError('Must specify name for header field.')


@dataclass(kw_only=True, frozen=True, slots=True)
class HeaderFieldSequenceMeta(ObjectInfo):
    '''Dataclass describing a sequence of header fields repeated a variable number of times.

       `name` is the name of the field.

       `min_count` is the minimum number of times the fields are repeated.

       `max_count` is the maximum number of times the fields are
       repeated. A value of None indicates that the fields are repeated
       until parsing the set of fields fails.

       `fields` is a sequence of fields to be repeated.'''
    name: str
    min_count: int = 1
    max_count: int | None
    fields: Sequence[HeaderFieldMeta]

    @property
    def info(self: Self) -> InfoDict:
        return {
            'name': self.name,
            'min_count': self.min_count,
            'max_count': self.max_count,
            'fields': [
                x.info for x in self.fields
            ],
        }


__all__: Final = (
    'CompoundFieldMeta',
    'CompoundFieldType',
    'FieldType',
    'HeaderFieldMeta',
    'HeaderFields',
    'HeaderFieldSequenceMeta',
)
