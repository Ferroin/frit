# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Code for handling of header data items.'''

from __future__ import annotations

from annotationlib import Format
from dataclasses import dataclass
from typing import TYPE_CHECKING, Self, TypeVar, cast

from ...types.info import InfoDict, InfoProp, ObjectInfo
from ...util import get_sig, is_1_adic, is_2_adic, is_3_adic

if TYPE_CHECKING:
    from collections.abc import Callable

    from .core import BaseHeader
    from .fields import HeaderFieldValue
    from ...types.file import ROBinary

type HeaderDataBaseValue = int | bool | float | str | bytes
type HeaderDataValue = None | HeaderDataBaseValue | list[HeaderDataBaseValue]
type ValidationStatus = tuple[bool | None, str]

HD = TypeVar('HD', bound=HeaderDataValue)


@dataclass(kw_only=True, frozen=True, slots=True)
class HeaderData(ObjectInfo):
    '''ObjectInfo representing the value of a ROM header field.

       `value` is the parsed value of the field.

       `valid` indicates whether the field is valid or not. A value of
       None means that the field is not validated.

       `validation_status` is a string describing why the field is
       invalid or not validated.'''
    value: InfoProp
    valid: bool | None
    validation_status: str = ''

    @property
    def info(self: Self) -> InfoDict:
        ret: InfoDict = {
            'value': self.value,
        }

        if self.valid is not None:
            ret['valid'] = self.valid

            if not self.valid:
                ret['validation_status'] = self.validation_status

        return ret


@dataclass(kw_only=True, frozen=True, slots=True)
class HeaderDataMeta[HD](ObjectInfo):
    '''Dataclass for describing data encoded in a ROM header.

       `name` is the name of the data.

       `type` is a type annotation for the header data entry. If not
       specified, it will be inferred from the function signatures of the
       `parser` and `validator` functions.

       `parser` is a function that extracts the data from the split
       header fields. It must take either exactly one argument or
       exactly four arguments. If `parser` takes one argument, it will
       be passed a HeaderFields instance representing the unpacked
       header fields. If `parser` takes four arguments, it will be a
       HeaderFields instance representing the unpacked header fields,
       a bytes instance containing the raw header data, an int indicating
       the starting offset of the header data in the file, and a read-only
       binary file object representing the underlying file. Alternatively,
       `parse` may be `None`, in which case the data will be parsed out
       of the fields by directly copying the value from the header field
       with the same name.

       `validator` is a function that validates the value of the
       data. It must take exactly one or exactly four arguments. The
       calling behavior is the same as for the parser function, except
       that instead of a HeaderFields object the first argument will
       be the value returned by the parser function. The validator
       function must return a 2-tuple of the validation status and a
       validation message. The status should be a boolean indicating if
       the header is valid or not or None if it shouldn’t (or can’t)
       be validated. The validation message is a string indicating why
       the header is invalid or can’t be validated.

       `must_validate` is a boolean that indicates whether validation
       of the data failing should be treated as failing to parse the
       header.

       At least one of `type`, `parser`, or `validator` must be provided.'''
    name: str
    type: type[HD] | None = None
    parser: Callable[[BaseHeader], HD] | Callable[[BaseHeader, ROBinary], HD] | None = None
    validator: Callable[[HD], ValidationStatus] | Callable[[HD, BaseHeader, ROBinary], ValidationStatus] | None = None
    must_validate: bool = False

    def __post_init__(self: Self) -> None:
        if self.type is None:
            if self.parser is not None:
                sig = get_sig(self.parser, annotation_format=Format.VALUE)
                t = sig.return_annotation
            elif self.validator is not None:
                sig = get_sig(self.validator, annotation_format=Format.VALUE)
                n = next(iter(sig.parameters))
                t = sig.parameters[n].annotation
            else:
                raise ValueError('At least one of type, parser, or validator must be provided')

            object.__setattr__(self, 'type', t)

    def parse(self: Self, header: BaseHeader, file: ROBinary) -> HD:
        if self.parser is None:
            raw = header.fields[self.name]

            return cast(HD, raw)
        else:
            if is_1_adic(self.parser):
                return self.parser(header)
            elif is_2_adic(self.parser):
                return self.parser(header, file)
            else:
                raise RuntimeError

    def validate(self: Self, value: HD, header: BaseHeader, file: ROBinary) -> ValidationStatus:
        if self.validator is None:
            return (None, '')
        else:
            if is_1_adic(self.validator):
                return self.validator(value)
            elif is_3_adic(self.validator):
                return self.validator(value, header, file)
            else:
                raise RuntimeError

    @property
    def info(self: Self) -> InfoDict:
        return {
            'name': self.name,
            'validated': self.validator is not None,
            'must_validate': self.must_validate,
        }


def validate_magic_number[T](v: HeaderFieldValue | set[HeaderFieldValue], t: type[T]) -> Callable[[T, BaseHeader, ROBinary], ValidationStatus]:
    '''Factory function for creating valdiation functions that check magic numbers.'''
    if isinstance(v, set):
        if not all(tuple(map(lambda x: isinstance(x, t), v))):
            raise RuntimeError

        def f(b: T, _header: BaseHeader, _file: ROBinary) -> ValidationStatus:
            if b in v:
                return (True, '')

            return (False, f'Invalid magic number (got {b!r}, expected one of {v})')

        return f
    else:
        if not isinstance(v, t):
            raise RuntimeError

        def f(b: T, _header: BaseHeader, _file: ROBinary) -> ValidationStatus:
            if b == v:
                return (True, '')

            return (False, f'Invalid magic number (got {b!r}, expected {v!r})')

        return f

    raise RuntimeError


def validate_via_header_regex(_value: HeaderDataValue, _header: BaseHeader, _file: ROBinary) -> ValidationStatus:
    '''Validation function for fields validated by the header regex.

       This always returns (True, '').

       In effect, this is intended to mark that a field _is_ being
       validated, but the validation is implicit in the fact that the
       regex object used to match the header returned a match.'''
    return (True, '')


def validate_not_unknown(value: HeaderDataValue, _header: BaseHeader, _file: ROBinary) -> ValidationStatus:
    '''Validation function that ensures a field is not a string containing ‘Unknown’.

       This is used to mark unknown values for fields as invalid.'''
    if value is None:
        return (None, '')

    if isinstance(value, str):
        if 'Unknown' in value:
            return (False, 'Unknown value for field')

    return (True, '')


def parse_direct[HD](
    t: type[HD],
    field: str,
    subfield: str | None = None,
) -> Callable[[BaseHeader, ROBinary], HD]:
    '''Facotry function for creating parsing functions that just extract a specific field’s value.'''
    def f(header: BaseHeader, _file: ROBinary) -> HD:
        return header.fields.get_value(t, field, subfield)

    return f


def parse_decode(
    encoding: str,
    field: str,
    subfield: str | None = None,
    section: slice | None = None,
) -> Callable[[BaseHeader, ROBinary], str]:
    '''Factory function for creating text decoding parsing functions.'''
    def f(header: BaseHeader, _file: ROBinary) -> str:
        raw = header.fields.get_value(bytes, field, subfield)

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
) -> Callable[[BaseHeader, ROBinary], str]:
    '''Convenience function for the common case of parse_decode('ascii', ...)'''
    return parse_decode('ascii', field, subfield, section)


def parse_bool(
    values: tuple[str, str],
    field: str,
    subfield: str | None = None,
) -> Callable[[BaseHeader, ROBinary], str]:
    '''Factory function for creating parsing functions that convert a bool to a string.

       The `values` tuple should contain the string values to return
       for raw values of True and False respectively.'''
    def f(header: BaseHeader, _file: ROBinary) -> str:
        raw = header.fields.get_value(bool, field, subfield)

        return values[0] if raw else values[1]

    return f
