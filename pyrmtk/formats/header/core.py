# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Core header handling code for ROM formats'''

from __future__ import annotations

import logging
import os
import struct

from dataclasses import dataclass
from functools import cached_property
from typing import TYPE_CHECKING, ClassVar, Final, Self, cast, overload

from .data import HeaderData, HeaderDataMeta
from .exceptions import BadHeader
from .fields import (FixedHeaderFieldMeta, HeaderFieldMap, HeaderFieldMapAny, HeaderFields,
                     HeaderFieldSequenceMeta, HeaderFieldSubMap, HeaderFieldValue, VariableHeaderFieldMeta)
from ...types.info import ObjectInfo, infoprop
from ...util import file_size

if TYPE_CHECKING:
    import re

    from collections.abc import Sequence

    from ...types.file import ROBinaryFile

_logger: Final = logging.getLogger(__name__)


@dataclass(kw_only=True, frozen=True, slots=True)
class _HeaderMetaBase(ObjectInfo):
    '''Base class for header metadata.'''
    name: str
    regex: re.Pattern
    required: bool = True
    little_endian: bool = False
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

       `little_endian` indicates if the header is little endian or big endian.

       `required` indicates whether the header is required.

       `fields` is a sequence of HeaderFieldMeta objects describing the
       fields of the header.

       `data` is a sequence of HeaderDataMeta objects describing the
       actual data encoded by the header.'''
    offset: int | Sequence[int] = 0
    fields: Sequence[FixedHeaderFieldMeta]

    @property
    def size(self: Self) -> int:
        return self.structure.size

    @cached_property
    def structure(self: Self) -> struct.Struct:
        return struct.Struct(
            ('<' if self.little_endian else '>') +
            ''.join([
                x.fmt for x in self.fields
            ])
        )

    @property
    def info(self: Self) -> dict[str, infoprop]:
        return {
            'name': self.name,
            'regex': repr(self.regex.pattern),
            'offset': self.offset if isinstance(self.offset, int) else list(self.offset),  # type: ignore
            'size': self.size,
            'little_endian': self.little_endian,
            'required': self.required,
            'fields': [
                x.info for x in self.fields
            ],
            'data': [
                x.info for x in self.data
            ],
        }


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

       `start_range` is a range describing the file offsets where the header may start.

       `end_range` is a range describing the file offsets where the header may end.

       `little_endian` indicates if the header is little endian or big endian.

       `required` indicates whether the header is required.

       `fields` is a sequence of HeaderFieldMeta objects describing the
       fields of the header.

       `data` is a sequence of HeaderDataMeta objects describing the
       actual data encoded by the header.'''
    min_offset: int
    min_size: int
    max_size: int
    fields: Sequence[FixedHeaderFieldMeta | VariableHeaderFieldMeta | HeaderFieldSequenceMeta]

    @property
    def info(self: Self) -> dict[str, infoprop]:
        return {
            'name': self.name,
            'regex': repr(self.regex.pattern),
            'min_offset': self.min_offset,
            'min_size': self.min_size,
            'max_size': self.max_size,
            'little_endian': self.little_endian,
            'required': self.required,
            'fields': [
                x.info for x in self.fields
            ],
            'data': [
                x.info for x in self.data
            ],
        }


class ROMHeader(ObjectInfo):
    '''Base class used to represent the header for a ROM.

       Subclasses should override the META class variable with a valid
       FixedHeaderMeta or VariableHeaderMeta instance describing the
       header.'''
    META: ClassVar[_HeaderMetaBase]

    def __init__(self: Self, file: ROBinaryFile) -> None:
        _logger.debug(f'Parsing {self.META.name}')
        self._data = b''
        self._fields: HeaderFields = HeaderFields(dict())
        self._entries: dict[str, HeaderData] = dict()
        self._offset = 0

        match self.META:
            case FixedHeaderMeta():
                self.__init_fixed_header(file)
            case VariableHeaderMeta():
                self.__init_variable_header(file)
            case _:
                raise RuntimeError

        for d in self.META.data:
            value = d.parse(self._fields, self._data, self._offset, file)

            valid, validation_info = d.validate(value, self._data, self._offset, file)

            if not valid and d.must_validate:
                _logger.warning(f'{self.__class__.__name__}: Validation of {d.name} failed: {validation_info}')
                raise BadHeader

            self._entries[d.name] = HeaderData(
                name=d.name,
                value=value,
                valid=valid,
                validation_status=validation_info,
            )

    def __init_fixed_header(self: Self, file: ROBinaryFile) -> None:
        assert isinstance(self.META, FixedHeaderMeta)
        assert self.META.size >= 0

        sz = file_size(file)

        if isinstance(self.META.offset, int):
            file.seek(self.META.offset, os.SEEK_SET)
            self.__init_fixed_header_from_data(file.read(self.META.size))
            self._offset = self.META.offset
        else:
            for offset in self.META.offset:
                if offset + self.META.size > sz:
                    continue

                file.seek(offset, os.SEEK_SET)

                try:
                    self.__init_fixed_header_from_data(file.read(self.META.size))
                    self._offset = offset
                    break
                except BadHeader:
                    pass

            if not self._data:
                raise BadHeader('Failed to parse header')

    def __init_fixed_header_from_data(self: Self, data: bytes) -> None:
        assert isinstance(self.META, FixedHeaderMeta)

        fields: HeaderFieldMap = dict()

        if len(data) != self.META.size:
            raise BadHeader(f'Got {len(data)} bytes of data but expected {self.META.size} bytes instead.')

        if self.META.regex.fullmatch(data) is None:
            raise BadHeader('Header data does not match the required format')

        for f, v in zip(
            self.META.fields,
            self.META.structure.unpack(data),
        ):
            fields = self._store_field(v, f, fields)

        self._fields = HeaderFields(fields)
        self._data = data

    def __init_variable_header(self: Self, file: ROBinaryFile) -> None:
        assert isinstance(self.META, VariableHeaderMeta)

        file.seek(self.META.min_offset, os.SEEK_SET)
        data = file.read(self.META.max_size)

        if (header := self.META.regex.search(data)) is None:
            raise BadHeader('No valid header data found matching required format')

        data = header[1]
        fields: HeaderFieldMap = dict()
        self._offset = header.start() + self.META.min_offset
        self._data = data

        for f in self.META.fields:
            match f:
                case FixedHeaderFieldMeta():
                    data, fields = self._extract_single_fixed_field(data, f, fields)
                case VariableHeaderFieldMeta():
                    data, fields = self._extract_variable_field(data, f, fields)
                case HeaderFieldSequenceMeta():
                    max_fields = f.max_count
                    items: list[HeaderFieldSubMap] = []

                    if max_fields is None:
                        max_fields = 65536

                    while len(items) < max_fields:
                        new_fields: HeaderFieldSubMap = dict()
                        tdata = data

                        try:
                            for g in f.fields:
                                match g:
                                    case FixedHeaderFieldMeta():
                                        tdata, new_fields = self._extract_single_fixed_field(tdata, g, new_fields)
                                    case VariableHeaderFieldMeta():
                                        tdata, new_fields = self._extract_variable_field(tdata, g, new_fields)
                                    case _:
                                        raise RuntimeError

                            data = tdata
                            items.append(new_fields)
                        except (BadHeader, struct.error):
                            break

                    if len(items) < f.min_count:
                        raise BadHeader(f'Insufficient copies of field {f.name}')

                    fields[f.name] = items
                case _:
                    raise RuntimeError

        self._fields = HeaderFields(fields)

    @property
    def info(self: Self) -> dict[str, infoprop]:
        return {
            'name': self.META.name,
            'fields': cast(dict[str, infoprop], dict(self._fields)),
            'data': {
                x.name: x.info for x in self._entries.values()
            },
        }

    def __getitem__(self: Self, key: str) -> HeaderData:
        return self._entries[key]

    @property
    def data(self: Self) -> bytes:
        '''The raw header data for the ROM header.'''
        return self._data

    @property
    def fields(self: Self) -> HeaderFields:
        '''The raw header fields from the ROM header.'''
        return self._fields

    @overload
    def _extract_single_fixed_field(
        self: Self,
        data: bytes,
        field: FixedHeaderFieldMeta,
        fields: HeaderFieldMap,
    ) -> tuple[bytes, HeaderFieldMap]: ...

    @overload
    def _extract_single_fixed_field(
        self: Self,
        data: bytes,
        field: FixedHeaderFieldMeta,
        fields: HeaderFieldSubMap,
    ) -> tuple[bytes, HeaderFieldSubMap]: ...

    def _extract_single_fixed_field(
        self: Self,
        data: bytes,
        field: FixedHeaderFieldMeta,
        fields: HeaderFieldMapAny,
    ) -> tuple[bytes, HeaderFieldMapAny]:
        fmt = f'{"<" if self.META.little_endian else ">"}{field.fmt}'
        sz = struct.calcsize(fmt)
        v = struct.unpack(fmt, data[:sz])
        return data[sz:], self._store_field(v[0], field, fields)

    @overload
    @staticmethod
    def _extract_variable_field(data: bytes, field: VariableHeaderFieldMeta, fields: HeaderFieldMap) -> tuple[bytes, HeaderFieldMap]: ...

    @overload
    @staticmethod
    def _extract_variable_field(data: bytes, field: VariableHeaderFieldMeta, fields: HeaderFieldSubMap) -> tuple[bytes, HeaderFieldSubMap]: ...

    @staticmethod
    def _extract_variable_field(data: bytes, field: VariableHeaderFieldMeta, fields: HeaderFieldMapAny) -> tuple[bytes, HeaderFieldMapAny]:
        values = field.regex.match(data)

        if values is None:
            raise BadHeader(f'Could not parse field {field.name}')

        fields[field.name] = field.parse(values[1])
        data = data[len(values[0]):]

        return data, fields

    @overload
    @staticmethod
    def _store_field(value: HeaderFieldValue, field: FixedHeaderFieldMeta, fields: HeaderFieldMap) -> HeaderFieldMap: ...

    @overload
    @staticmethod
    def _store_field(value: HeaderFieldValue, field: FixedHeaderFieldMeta, fields: HeaderFieldSubMap) -> HeaderFieldSubMap: ...

    @staticmethod
    def _store_field(value: HeaderFieldValue, field: FixedHeaderFieldMeta, fields: HeaderFieldMapAny) -> HeaderFieldMapAny:
        if field.subfields:
            if not isinstance(value, int):
                raise RuntimeError

            f = dict()
            v = value

            for subfield in reversed(field.subfields):
                mask = int('1' * subfield.size, base=2)
                f[subfield.name] = v & mask

                if subfield.size == 1:
                    f[subfield.name] = bool(f[subfield.name])

                v = v >> subfield.size

            fields[field.name] = f
        else:
            fields[field.name] = value

        return fields


__all__: Final = (
    'FixedHeaderMeta',
    'ROMHeader',
    'VariableHeaderMeta',
)
