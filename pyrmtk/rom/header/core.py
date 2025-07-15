# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Core header handling code for ROM formats'''

from __future__ import annotations

import logging
import os

from abc import ABC, abstractmethod
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from functools import cached_property
from typing import TYPE_CHECKING, Any, ClassVar, Final, Self, cast

from .data import HeaderData, HeaderDataMeta
from .exceptions import BadHeader
from .fields import HeaderFieldMap, HeaderFieldMeta, HeaderFields, HeaderFieldSequenceMeta
from ...struct import Data, Structure
from ...types.info import ObjectInfo, infodict
from ...util import file_size

if TYPE_CHECKING:
    import re

    from ...types.file import ROBinary

_logger: Final = logging.getLogger(__name__)


class BaseHeader(ObjectInfo, Mapping[str, HeaderData], ABC):
    '''Base class used to represent a header for a ROM.

       Provides a mapping from data names to data values.'''
    @property
    @abstractmethod
    def fields(self: Self) -> HeaderFields: ...

    @property
    @abstractmethod
    def name(self: Self) -> str: ...

    @property
    def info(self: Self) -> infodict:
        return {
            'name': self.name,
            'fields': cast(infodict, dict(self.fields)),
            'data': {
                k: v.info for k, v in self.items()
            },
        }


@dataclass(kw_only=True, frozen=True, slots=True)
class _HeaderMetaBase(ObjectInfo):
    '''Base class for header metadata.'''
    name: str
    regex: re.Pattern
    required: bool = True
    data: Sequence[HeaderDataMeta]


@dataclass(kw_only=True, frozen=True, slots=True)
class FixedHeaderMeta(_HeaderMetaBase):
    '''Dataclass for describing the general properties of a fixed-size ROM header.

       `name` is a descriptive name of what the header is.

       `regex` is an re.Pattern instance that matches the header
       data. This is used internally as a way to quickly reject obviously
       invalid headers, which helps speed up format matching. The raw
       header data will be passed to the fullmatch() method of this
       object.

       `offset` is the offset within the file where the header is
       found. If specified as a sequence of integers, each of those
       locations will be tried in turn, and the first one that validates
       successfully will be used.

       `size` is the size of the header data.

       `transform` is an optional byte order transformation matrix
       as would be used with pyrmtk.struct.byte_order_transform(). If
       specified, it will be applied to the header data prior to parsing.

       `required` indicates whether the header is required.

       `fields` is a sequence of HeaderFieldMeta objects describing the
       fields of the header.

       `data` is a sequence of HeaderDataMeta objects describing the
       actual data encoded by the header.'''
    offset: int | Sequence[int] = 0
    fields: Sequence[HeaderFieldMeta]
    transform: Sequence[int] | None = None

    @property
    def size(self: Self) -> int:
        assert self.structure.size is not None

        return self.structure.size

    @cached_property
    def structure(self: Self) -> Structure:
        return Structure(
            self.fields,
            transform=self.transform,
        )

    @property
    def info(self: Self) -> infodict:
        return {
            'name': self.name,
            'regex': repr(self.regex.pattern),
            'offset': self.offset if isinstance(self.offset, int) else list(self.offset),  # type: ignore
            'size': self.size,
            'required': self.required,
            'transform': list(self.transform) if self.transform is not None else None,
            'fields': [
                x.info for x in self.fields
            ],
            'data': [
                x.info for x in self.data
            ],
        }

    def __post_init__(self: Self) -> None:
        if any([x.variable for x in self.fields]):
            raise ValueError('Variable length fields must use VariableHeaderMeta, not FixedHeaderMeta')


@dataclass(kw_only=True, frozen=True, slots=True)
class VariableHeaderMeta(_HeaderMetaBase):
    '''Dataclass for describing the general properties of a variable-size ROM header.

       `name` is a descriptive name of what the header is.

       `regex` is a re.Pattern object used for matching the header. The
       search() method of this object will be called on the expected
       header data (the contents of the file from `min_offset` to
       `min_offset` + `max_size`), and if the data contains a header
       should return a re.Match object with a single capture group
       containing th3e header data.

       `min_offset` is the earliest offset in the file where the header
       might be found.

       `min_size` is the smallest expected size of the header.

       `max_size is the largest expected size of the header.

       `fields` is a sequence of HeaderFieldMeta objects describing the
       fields of the header.

       `data` is a sequence of HeaderDataMeta objects describing the
       actual data encoded by the header.'''
    min_offset: int
    min_size: int
    max_size: int
    fields: Sequence[HeaderFieldMeta | HeaderFieldSequenceMeta]

    @property
    def info(self: Self) -> infodict:
        return {
            'name': self.name,
            'regex': repr(self.regex.pattern),
            'min_offset': self.min_offset,
            'min_size': self.min_size,
            'max_size': self.max_size,
            'required': self.required,
            'fields': [
                x.info for x in self.fields
            ],
            'data': [
                x.info for x in self.data
            ],
        }


class FlatHeader(BaseHeader):
    '''Base class used to represent a flat header in a ROM file.

       Subclasses should override the META class variable with a valid
       FixedHeaderMeta or VariableHeaderMeta instance describing the
       header.'''
    __slots__ = (
        '__data',
        '__fields',
        '__file',
        '__offset',
        '__raw',
        '__rcheck_keys',
    )
    META: ClassVar[_HeaderMetaBase]

    def __init__(self: Self, file: ROBinary) -> None:
        _logger.debug(f'Parsing {self.META.name}')
        self.__data: dict[str, HeaderData] = dict()
        self.__fields: HeaderFields = HeaderFields(dict())
        self.__file = file
        self.__offset = 0
        self.__raw = b''
        self.__rcheck_keys: set[str] = set()

        match self.META:
            case FixedHeaderMeta():
                self.__init_fixed_header(file)
            case VariableHeaderMeta():
                self.__init_variable_header(file)
            case _:
                raise RuntimeError

        for item in self.META.data:
            if item.must_validate:
                self.__populate_data_item(item.name)

    @classmethod
    def __init_subclass__(cls: type[FlatHeader]) -> None:
        if hasattr(cls, 'META'):
            if not (isinstance(cls.META, FixedHeaderMeta) or isinstance(cls.META, VariableHeaderMeta)):
                raise ValueError('META property of FlatHeader subclass must be a FixedHeaderMeta or VariableHeaderMeta instance.')

    def __init_fixed_header(self: Self, file: ROBinary) -> None:
        assert isinstance(self.META, FixedHeaderMeta)
        assert self.META.size >= 0

        if isinstance(self.META.offset, int):
            file.seek(self.META.offset, os.SEEK_SET)
            self.__init_fixed_header_from_data(file.read(self.META.size))
            self.__offset = self.META.offset
        else:
            for offset in self.META.offset:
                if offset + self.META.size > file_size(file):
                    continue

                file.seek(offset, os.SEEK_SET)

                try:
                    self.__init_fixed_header_from_data(file.read(self.META.size))
                    self.__offset = offset
                    break
                except BadHeader:
                    pass

            if not self.__raw:
                raise BadHeader('Failed to parse header')

    def __init_fixed_header_from_data(self: Self, data: bytes) -> None:
        assert isinstance(self.META, FixedHeaderMeta)

        if len(data) != self.META.size:
            raise BadHeader(f'Got {len(data)} bytes of data but expected {self.META.size} bytes instead.')

        if self.META.regex.fullmatch(data) is None:
            raise BadHeader('Header data does not match the required format')

        field_data = self.META.structure.unpack(data)
        self.__fields = HeaderFields(field_data)
        self.__raw = data

    def __init_variable_header(self: Self, file: ROBinary) -> None:
        assert isinstance(self.META, VariableHeaderMeta)

        file.seek(self.META.min_offset, os.SEEK_SET)
        data = file.read(self.META.max_size)

        if (header := self.META.regex.search(data)) is None:
            raise BadHeader('No valid header data found matching required format')

        data = header[1]
        fields: HeaderFieldMap = dict()
        self.__offset = header.start() + self.META.min_offset
        self.__raw = data

        for f in self.META.fields:
            if f.name is None:
                raise RuntimeError

            match f:
                case HeaderFieldMeta():
                    s = Structure((f,))
                    v = s.unpack(data)
                    data = data[v.size:]
                    fields[f.name] = v[f.name]
                case HeaderFieldSequenceMeta():
                    max_fields = f.max_count
                    items: list[Data] = []

                    if max_fields is None:
                        max_fields = 65536

                    while len(items) < max_fields:
                        s = Structure(f.fields)

                        try:
                            v = s.unpack(data)
                        except ValueError:
                            break

                        data = data[v.size:]
                        items.append(v)

                    if len(items) < f.min_count:
                        raise BadHeader(f'Insufficient copies of field {f.name}')

                    fields[f.name] = items  # type: ignore
                case _:
                    raise RuntimeError

        self.__fields = HeaderFields(fields)

    def __len__(self: Self) -> int:
        return len(self.META.data)

    def __iter__(self: Self) -> Iterator[str]:
        return iter([x.name for x in self.META.data])

    def __getitem__(self: Self, key: str) -> HeaderData:
        if key in self.__rcheck_keys:
            raise RuntimeError(f'Recursion detected when processing header data item {key} for {self.META.name}')

        self.__rcheck_keys.add(key)

        try:
            self.__populate_data_item(key)
        finally:
            self.__rcheck_keys.remove(key)

        return self.__data[key]

    def __contains__(self: Self, key: Any) -> bool:
        return key in {x.name for x in self.META.data}

    @property
    def name(self: Self) -> str:
        return self.META.name

    @property
    def raw(self: Self) -> bytes:
        '''The raw header data for the ROM header.'''
        return self.__raw

    @property
    def fields(self: Self) -> HeaderFields:
        '''The raw header fields from the ROM header.'''
        return self.__fields

    @property
    def offset(self: Self) -> int:
        '''The offset in the ROM file that the header was loaded from.'''
        return self.__offset

    def __populate_data_item(self: Self, key: str) -> None:
        if key in self.__data:
            return

        d: HeaderDataMeta | None = None

        for i in self.META.data:
            if i.name == key:
                d = i
                break

        if d is None:
            raise RuntimeError

        value = d.parse(self, self.__file)
        valid, validation_info = d.validate(value, self, self.__file)

        if not valid and d.must_validate:
            _logger.warning(f'{self.__class__.__name__}: Validation of {d.name} failed: {validation_info}')
            raise BadHeader

        self.__data[d.name] = HeaderData(
            value=value,
            valid=valid,
            validation_status=validation_info,
        )
