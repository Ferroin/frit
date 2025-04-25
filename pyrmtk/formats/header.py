# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Header handling code for ROM formats'''

from __future__ import annotations

import logging

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from struct import Struct
from typing import TYPE_CHECKING, Any, ClassVar, Final, Self, cast

from ..types.format import InvalidFormat
from ..types.info import ObjectInfo, infoprop

if TYPE_CHECKING:
    from ..types.file import ROBinaryFile

_logger: Final = logging.getLogger(__name__)
HeaderFieldValue = int | bool | float | bytes
HeaderFieldMap = dict[str, HeaderFieldValue | dict[str, int | bool]]


class BadHeader(InvalidFormat):
    '''Raised to indicate that an invalid ROM header was encountered.'''
    pass


@dataclass(kw_only=True, frozen=True, slots=True)
class HeaderData(ObjectInfo):
    '''ObjectInfo representing the value of a ROM header field.

       `name` is the name of the field.

       `value` is the parsed value of the field.

       `valid` indicates whether the field is valid or not. A value of
       None means that the field is not validated.

       `validation_status` is a string describing why the field is
       invalid or not validated.'''
    name: str
    value: Any
    valid: bool | None
    validation_status: str = ''

    @property
    def info(self: Self) -> dict[str, infoprop]:
        ret = {
            'value': self.value,
        }

        if self.valid is not None:
            ret['valid'] = self.valid

            if not self.valid:
                ret['validation_status'] = self.validation_status

        return ret


def validate_magic_number(v: bytes | set[bytes]) -> Callable[[bytes, bytes, ROBinaryFile], tuple[bool, str]]:
    '''Factory function for creating valdiation functions that check magic numbers.'''
    if isinstance(v, bytes):
        def f(b: bytes, _data: bytes, _file: ROBinaryFile) -> tuple[bool, str]:
            if b == v:
                return (True, '')

            return (False, 'Invalid magic number')

        return f
    elif isinstance(v, set):
        def f(b: bytes, _data: bytes, _file: ROBinaryFile) -> tuple[bool, str]:
            if b in v:
                return (True, '')

            return (False, 'Invalid magic number')

        return f

    raise RuntimeError


def parse_direct(
    field: str,
    subfield: str | None = None,
) -> Callable[[HeaderFieldMap, bytes, ROBinaryFile], infoprop]:
    '''Facotry function for creating parsing functions that just extract a specific field’s value.'''
    def f(v: HeaderFieldMap, _data: bytes, _file: ROBinaryFile) -> HeaderFieldValue:
        raw = v[field]

        if subfield is not None:
            assert isinstance(raw, dict)
            raw = raw[subfield]

        assert not isinstance(raw, dict)
        return raw

    return f


def parse_decode(
    encoding: str,
    field: str,
    subfield: str | None = None,
) -> Callable[[HeaderFieldMap, bytes, ROBinaryFile], str]:
    '''Factory function for creating text decoding parsing functions.'''
    def f(v: HeaderFieldMap, _data: bytes, _file: ROBinaryFile) -> str:
        raw = v[field]

        if subfield is not None:
            assert isinstance(raw, dict)
            raw = raw[subfield]

        assert isinstance(raw, bytes)
        return raw.decode(encoding).rstrip('\0 ')

    return f


@dataclass(kw_only=True, frozen=True, slots=True)
class HeaderSubFieldMeta(ObjectInfo):
    '''Dataclass for describint the properties of a subfield in a ROM header.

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
class HeaderFieldMeta(ObjectInfo):
    '''Dataclass for describint the properties of a field in a ROM header.

       `name` is the name of the field.

       `fmt` is a struct.Struct style format character for unpacking the field.

       `subfields` is a sequence of HeaderSubFieldMeta objects describing
       the sub-fields within the field.'''
    name: str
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
class HeaderDataMeta(ObjectInfo):
    '''Dataclass for describing data encoded in a ROM header.

       `name` is the name of the data.

       `parse` is a function that extracts the data from the split header
       fields. It will be passed a sequence of split header fields. It
       should return the parsed data value. Alternatively, `parse`
       may be `None`, in which case the data will be parsed out of the
       fields by directly copying the value from the header field with
       the same name.

       `validate` is a function that validates the value of the data. It
       will be passed the output of the `parse` function for the data,
       and the raw data of the header.  It must return a 2-tuple of the
       validation status and a validation message. The status should be
       a boolean indicating if the header is valid or not or None if it
       shouldn’t (or can’t) be validated. The validation message
       is a string indicating why the header is invalid or can’t
       be validated.

       `must_validate` is a boolean that indicates whether validation
       of the data failing should be treated as failing to parse the
       header.'''
    name: str
    parse: Callable[[HeaderFieldMap, bytes, ROBinaryFile], infoprop] | None = None
    validate: Callable[[Any, bytes, ROBinaryFile], tuple[bool | None, str]] | None = None
    must_validate: bool = False

    def parse_value(self: Self, fields: HeaderFieldMap, data: bytes, file: ROBinaryFile) -> Any:
        if self.parse is None:
            raw = fields[self.name]

            assert not isinstance(raw, dict)
            return raw
        else:
            return self.parse(fields, data, file)

    @property
    def info(self: Self) -> dict[str, infoprop]:
        return {
            'name': self.name,
            'validated': self.validate is not None,
            'must_validate': self.must_validate,
        }


@dataclass(kw_only=True, frozen=True, slots=True)
class HeaderMeta(ObjectInfo):
    '''Dataclass for describing the general properties of a ROM header.

       `name` is a descriptive name of what the header is.

       `offset` is the offset within the file where the header is found.

       `size` is the size of the header data.

       `little_endian` indicates if the header is little endian or big endian.

       `required` indicates whether the header is required.

       `fields` is a sequence of HeaderFieldMeta objects describing the
       fields of the header.

       `data` is a sequence of HeaderDataMeta objects describing the
       actual data encoded by the header.'''
    name: str
    offset: int = 0
    size: int
    little_endian: bool = False
    required: bool = True
    fields: Sequence[HeaderFieldMeta]
    data: Sequence[HeaderDataMeta]

    @property
    def info(self: Self) -> dict[str, infoprop]:
        return {
            'name': self.name,
            'offset': self.offset,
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


class ROMHeader(ObjectInfo):
    '''Base class used to represent the header for a ROM.

       Subclasses should override the META class variable with a valid
       HeaderMeta instance describing the header.

       Each property has a corresponding internal instance variable with
       the same name prefixed by _. Subclasses should prefer populating
       those instance variables in their __init__() method over redefining
       the properties themselves.'''
    META: ClassVar[HeaderMeta]

    def __init__(self: Self, file: ROBinaryFile) -> None:
        file.seek(self.META.offset)
        self._data = file.read(self.META.size)

        self._fields: HeaderFieldMap = dict()
        self._entries: dict[str, HeaderData] = dict()
        self._header_version: None | str | int = None
        self._title: None | str = None
        self._data_size: None | int = None

        if len(self._data) != self.META.size:
            raise BadHeader(f'Got {len(self._data)} bytes of data but expected {self.META.size} bytes instead.')

        structure = Struct(
            '<' if self.META.little_endian else '>' +
            ''.join([
                x.fmt for x in self.META.fields
            ])
        )

        for f, v in zip(
            [x for x in self.META.fields],
            structure.unpack(self._data),
        ):
            if f.subfields:
                if not isinstance(v, int):
                    raise RuntimeError

                field = dict()
                val = v

                for subfield in f.subfields:
                    mask = int('1' * subfield.size, base=2)
                    field[subfield.name] = val & mask

                    if subfield.size == 1:
                        field[subfield.name] = bool(field[subfield.name])

                    val >> subfield.size

                self._fields[f.name] = field
            else:
                self._fields[f.name] = v

        for d in self.META.data:
            value = d.parse_value(self._fields, self._data, file)

            if d.validate is not None:
                valid, validation_info = d.validate(value, self._data, file)
            else:
                valid, validation_info = None, ''

            if not valid and d.must_validate:
                raise BadHeader

            self._entries[d.name] = HeaderData(
                name=d.name,
                value=value,
                valid=valid,
                validation_status=validation_info,
            )

    @property
    def info(self: Self) -> dict[str, infoprop]:
        return {
            'name': self.META.name,
            'fields': cast(dict[str, infoprop], self._fields),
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
    def fields(self: Self) -> HeaderFieldMap:
        '''The raw header fields from the ROM header.'''
        return self._fields
