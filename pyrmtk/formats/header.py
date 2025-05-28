# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Header handling code for ROM formats'''

from __future__ import annotations

import logging
import os
import re
import struct

from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from functools import cached_property
from typing import TYPE_CHECKING, Any, ClassVar, Final, Self, TypeVar, cast, overload

import frozendict

from ..types.format import InvalidFormat
from ..types.info import ObjectInfo, infoprop
from ..util import file_size

if TYPE_CHECKING:
    from ..types.file import ROBinaryFile

_logger: Final = logging.getLogger(__name__)

type HeaderFieldValue = int | bool | float | bytes
type HeaderFieldSequence = list[dict[str, HeaderFieldValue | dict[str, int | bool]]]
type ImmutableHeaderFieldSequence = tuple[frozendict.frozendict[str, HeaderFieldValue | frozendict.frozendict[str, int | bool]], ...]
type ImmutableHeaderFieldEntry = HeaderFieldValue | frozendict.frozendict[str, int | bool] | ImmutableHeaderFieldSequence
type HeaderFieldMap = dict[str, HeaderFieldValue | dict[str, int | bool] | HeaderFieldSequence]
type ImmutableHeaderFieldMap = frozendict.frozendict[str, ImmutableHeaderFieldEntry]
type HeaderFieldSubMap = dict[str, HeaderFieldValue | dict[str, int | bool]]
type HeaderFieldMapAny = HeaderFieldMap | HeaderFieldSubMap
type HeaderDataBaseValue = int | bool | float | str | bytes
type HeaderDataValue = None | HeaderDataBaseValue | list[HeaderDataBaseValue]

T = TypeVar('T')


class BadHeader(InvalidFormat):
    '''Raised to indicate that an invalid ROM header was encountered.'''
    pass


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

    def get_value(self: Self, t: type[T], field: str, subfield: str | None = None) -> T:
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


def simple_parser(func: Callable[[HeaderFields], T]) -> Callable[[HeaderFields, bytes, int, ROBinaryFile], T]:
    '''Decorator to wrap a parsing function that only cares about the header fields.

       Most parsing functions don’t care about the full header data,
       file offset, or other file contents. Those functions can thus
       just be defined in terms of the header fields and then wrapped
       with this decorator to make a valid parsing function.'''
    def f(headers: HeaderFields, _d: bytes, _o: int, _f: ROBinaryFile) -> T:
        return func(headers)

    return f


def simple_validator(func: Callable[[T], tuple[bool, str]]) -> Callable[[T, bytes, int, ROBinaryFile], tuple[bool, str]]:
    '''Decorator to wrap a validation function that only cares about the data value.

       Some validators only need to check that a value has specific
       inherent properties independent of the other header data, header
       offset, or file contents. Those functions can thus just be defined
       in terms of the value to be validated and then wrapped with this
       decorator to make a valid validator function.'''
    def f(value: T, _data: bytes, _offset: int, _file: ROBinaryFile) -> tuple[bool, str]:
        return func(value)

    return f


def validate_magic_number(v: HeaderFieldValue | set[HeaderFieldValue]) -> Callable[[HeaderFieldValue, bytes, int, ROBinaryFile], tuple[bool, str]]:
    '''Factory function for creating valdiation functions that check magic numbers.'''
    if isinstance(v, set):
        def f(b: HeaderFieldValue, _data: bytes, _offset: int, _file: ROBinaryFile) -> tuple[bool, str]:
            if b in v:
                return (True, '')

            return (False, f'Invalid magic number (got {b!r}, expected one of {v})')

        return f
    else:
        def f(b: HeaderFieldValue, _data: bytes, _offset: int, _file: ROBinaryFile) -> tuple[bool, str]:
            if b == v:
                return (True, '')

            return (False, f'Invalid magic number (got {b!r}, expected {v!r})')

        return f

    raise RuntimeError


def validate_via_header_regex(_value: bytes, _data: bytes, _offset: int, _file: ROBinaryFile) -> tuple[bool, str]:
    '''Validation function for fields validated by the header regex.

       This always returns (True, '').

       In effect, this is intended to mark that a field _is_ being
       validated, but the validation is implicit in the fact that the
       regex object used to match the header returned a match.'''
    return (True, '')


def validate_not_unknown(value: str, _data: bytes, _offset: int, _file: ROBinaryFile) -> tuple[bool, str]:
    '''Validation function that ensures a field is a string that does not contain 'Unknown'.

       This is used to mark unknown values for fields as invalid.'''
    if 'Unknown' in value:
        return (False, 'Unknown value for field')

    return (True, '')


def parse_direct(
    t: type[T],
    field: str,
    subfield: str | None = None,
) -> Callable[[HeaderFields, bytes, int, ROBinaryFile], T]:
    '''Facotry function for creating parsing functions that just extract a specific field’s value.'''
    @simple_parser
    def f(v: HeaderFields) -> T:
        return v.get_value(t, field, subfield)

    return f


def parse_decode(
    encoding: str,
    field: str,
    subfield: str | None = None,
    section: slice | None = None,
) -> Callable[[HeaderFields, bytes, int, ROBinaryFile], str]:
    '''Factory function for creating text decoding parsing functions.'''
    @simple_parser
    def f(v: HeaderFields) -> str:
        raw = v.get_value(bytes, field, subfield)

        if section is not None:
            raw = raw[section]

        try:
            return raw.decode(encoding).rstrip('\0 ')
        except UnicodeDecodeError:
            return f'Unknown ({raw!r})'

    return f


def parse_ascii(
    field: str,
    subfield: str | None = None,
    section: slice | None = None,
) -> Callable[[HeaderFields, bytes, int, ROBinaryFile], str]:
    '''Convenience function for the common case of parse_decode('ascii', ...)'''
    return parse_decode('ascii', field, subfield, section)


def parse_bool(
    values: tuple[str, str],
    field: str,
    subfield: str | None = None,
) -> Callable[[HeaderFields, bytes, int, ROBinaryFile], str]:
    '''Factory function for creating parsing functions that convert a bool to a string.

       The `values` tuple should contain the string values to return
       for raw values of True and False respectively.'''
    @simple_parser
    def f(v: HeaderFields) -> str:
        raw = v.get_value(bool, field, subfield)

        return values[0] if raw else values[1]

    return f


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
            'regex': repr(re.Pattern.pattern),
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
    parse: Callable[[HeaderFields, bytes, int, ROBinaryFile], HeaderDataValue] | None = None
    validate: Callable[[Any, bytes, int, ROBinaryFile], tuple[bool | None, str]] | None = None
    must_validate: bool = False

    def parse_value(self: Self, fields: HeaderFields, data: bytes, offset: int, file: ROBinaryFile) -> HeaderDataValue:
        if self.parse is None:
            raw = fields[self.name]

            assert not isinstance(raw, frozendict.frozendict)
            assert not isinstance(raw, tuple)
            return raw
        else:
            return self.parse(fields, data, offset, file)

    @property
    def info(self: Self) -> dict[str, infoprop]:
        return {
            'name': self.name,
            'validated': self.validate is not None,
            'must_validate': self.must_validate,
        }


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
            value = d.parse_value(self._fields, self._data, self._offset, file)

            if d.validate is not None:
                valid, validation_info = d.validate(value, self._data, self._offset, file)
            else:
                valid, validation_info = None, ''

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
                except BadHeader:
                    continue

                self._offset = offset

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

            for subfield in field.subfields:
                mask = int('1' * subfield.size, base=2)
                f[subfield.name] = v & mask

                if subfield.size == 1:
                    f[subfield.name] = bool(f[subfield.name])

                v >> subfield.size

            fields[field.name] = f
        else:
            fields[field.name] = value

        return fields
