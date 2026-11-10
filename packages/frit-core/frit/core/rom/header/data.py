# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Code for handling of header data items.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'annotationlib',
    'dataclasses',
    'frit.core.types.info',
    'frit.core.util',
    'typing',
)

from annotationlib import Format
from dataclasses import dataclass, field as dataclass_field
from typing import TYPE_CHECKING, Final, Self, TypeVar, cast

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
    '''Describe data encoded in a ROM header.

       At least one of type, parser, or validator must be provided.'''
    name: str = dataclass_field(doc='The name of the data entry.')
    type: type[HD] | None = dataclass_field(
        default=None,
        doc='Expected value type, inferred from the parser return or the first validator parameter when omitted.',
    )
    parser: Callable[[BaseHeader], HD] | Callable[[BaseHeader, ROBinary], HD] | None = dataclass_field(
        default=None,
        doc=(
            'Parse the value from a BaseHeader, optionally receiving the binary stream as a second argument. '
            'If omitted, copy the header field with the same name.'
        ),
    )
    validator: Callable[[HD], ValidationStatus] | Callable[[HD, BaseHeader, ROBinary], ValidationStatus] | None = dataclass_field(
        default=None,
        doc=(
            'Accept the value alone or the value, BaseHeader, and binary stream. '
            'Return (valid, message), where valid is True, False, or None if validation cannot be performed. '
            'If omitted, leave the value unvalidated.'
        ),
    )
    must_validate: bool = dataclass_field(default=False, doc='Treat a failed validation as a failure to parse the header.')
    size_check: bool = dataclass_field(
        default=False,
        doc=(
            'The validator checks the ROM size reported by the header against the file. '
            'A failure of only such checks results in a SIZE_MISMATCH format match instead of a partial match.'
        ),
    )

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
            'size_check': self.size_check,
        }


def validate_magic_number[T](v: HeaderFieldValue | set[HeaderFieldValue], t: type[T]) -> Callable[[T, BaseHeader, ROBinary], ValidationStatus]:
    '''Factory function for creating validation functions that check magic numbers.'''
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
    '''Factory function for creating parsing functions that just extract a specific field’s value.'''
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
