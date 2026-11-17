# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests using Python 3.14 native deferred annotations, without future stringization.'''

from typing import TYPE_CHECKING, cast

lazy from io import BytesIO
lazy from types import SimpleNamespace

import pytest

lazy from frit.core.rom.header.data import (HeaderData, HeaderDataMeta, HeaderDataValue, ValidationStatus, parse_ascii, parse_bool,
                                            parse_direct, validate_magic_number, validate_not_unknown, validate_via_header_regex)
lazy from frit.core.rom.header.fields import HeaderFields, HeaderFieldValue

if TYPE_CHECKING:
    from frit.core.rom.header.core import BaseHeader
    from frit.core.types.info import InfoDict


def test_parser_type_inference() -> None:
    '''Parser return annotations MUST retain their runtime type for inference.'''
    def parser(header: object) -> int:
        return 1

    assert HeaderDataMeta(name='value', parser=parser).type is int


def test_validator_type_inference() -> None:
    '''Validator input annotations MUST retain their runtime type for inference.'''
    def validator(value: int) -> ValidationStatus:
        return (True, '')

    assert HeaderDataMeta(name='value', validator=validator).type is int


def test_type_inference_with_type_checking_annotations() -> None:
    '''Type inference MUST succeed when non-inferred annotations are TYPE_CHECKING-only.'''
    def parser(header: BaseHeader) -> int:
        return 1

    def validator(value: int, header: BaseHeader, file: object) -> ValidationStatus:
        return (True, '')

    assert HeaderDataMeta(name='value', parser=parser).type is int
    assert HeaderDataMeta(name='value', validator=validator).type is int


def test_explicit_type_skips_inference() -> None:
    '''An explicit type MUST be retained without type inference.'''
    assert HeaderDataMeta(name='value', type=int).type is int


def test_missing_type_inference_inputs() -> None:
    '''Metadata MUST continue rejecting absent type-inference inputs.'''
    with pytest.raises(ValueError, match='At least one of type, parser, or validator'):
        HeaderDataMeta(name='value')


@pytest.mark.parametrize('valid, expected', (
    (None, {'value': 7}),
    (True, {'value': 7, 'valid': True}),
    (False, {'value': 7, 'valid': False, 'validation_status': 'invalid'}),
))
def test_header_data_info(valid: bool | None, expected: InfoDict) -> None:
    '''Only failed validation MUST include its explanatory status.'''
    assert HeaderData(value=7, valid=valid, validation_status='invalid').info == expected


@pytest.mark.parametrize('value, expected', (
    (None, (None, '')),
    ('Unknown code', (False, 'Unknown value for field')),
    ('Known', (True, '')),
    (7, (True, '')),
))
def test_validate_not_unknown(value: HeaderDataValue, expected: ValidationStatus) -> None:
    '''Unknown values MUST be distinguished from absent and known values.'''
    header = cast('BaseHeader', object())
    assert validate_not_unknown(value, header, BytesIO()) == expected
    assert validate_via_header_regex(value, header, BytesIO()) == (True, '')


@pytest.mark.parametrize('magic', (b'MAGIC', {b'MAGIC', b'OTHER'}))
@pytest.mark.parametrize('value', (b'MAGIC', b'wrong'))
def test_magic_validation(magic: HeaderFieldValue | set[HeaderFieldValue], value: bytes) -> None:
    '''Magic validation MUST accept known values and explain mismatches.'''
    validator = validate_magic_number(magic, bytes)
    valid, message = validator(value, cast('BaseHeader', object()), BytesIO())
    assert valid is (value == b'MAGIC')
    assert bool(message) is (value != b'MAGIC')


def test_metadata_info_and_no_validator() -> None:
    '''Unvalidated metadata MUST report its policy and return an unknown status.'''
    meta = HeaderDataMeta(name='value', type=int)
    assert meta.info == {'name': 'value', 'validated': False, 'must_validate': False, 'size_check': False}
    assert meta.validate(7, cast('BaseHeader', object()), BytesIO()) == (None, '')


@pytest.mark.parametrize('raw, section, expected', (
    (b'hello\0 ', None, 'hello'),
    (b'hello\0 ', slice(1, 4), 'ell'),
    (b'\xff', None, "Unknown (b'\\xff')"),
))
def test_ascii_decoding(raw: bytes, section: slice | None, expected: str) -> None:
    '''Text parsing MUST apply slices, remove padding, and report invalid characters.'''
    header = cast('BaseHeader', SimpleNamespace(fields=HeaderFields(frozendict({'text': raw}))))
    assert parse_ascii('text', section=section)(header, BytesIO()) == expected
    assert parse_direct(bytes, 'text')(header, BytesIO()) == raw


@pytest.mark.parametrize('value, expected', ((True, 'yes'), (False, 'no')))
def test_boolean_parsing(value: bool, expected: str) -> None:
    '''Boolean parsing MUST select the matching display label.'''
    header = cast('BaseHeader', SimpleNamespace(fields=HeaderFields(frozendict({'flag': value}))))
    assert parse_bool(('yes', 'no'), 'flag')(header, BytesIO()) == expected
