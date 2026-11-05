# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests using Python 3.14 native deferred annotations, without future stringization.'''

from annotationlib import Format
from typing import TYPE_CHECKING

import pytest

from frit.rom.header.data import HeaderDataMeta, ValidationStatus
from frit.util import get_sig, is_1_adic, is_2_adic, is_3_adic, is_n_adic

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


def _deferred_callbacks() -> tuple[Callable[..., int], ...]:
    def one(value: Path) -> int:
        return 1

    def two(value: Path, other: Path) -> int:
        return 2

    def three(value: Path, other: Path, last: Path) -> int:
        return 3

    return (one, two, three)


@pytest.mark.parametrize('arity', (1, 2, 3))
def test_deferred_arity(arity: int) -> None:
    '''Arity inspection MUST work when annotated names are unavailable at runtime.'''
    callback = _deferred_callbacks()[arity - 1]

    with pytest.raises(NameError, match='Path'):
        get_sig(callback)

    assert is_n_adic(callback, arity)

    assert is_1_adic(callback) is (arity == 1)
    assert is_2_adic(callback) is (arity == 2)
    assert is_3_adic(callback) is (arity == 3)


def test_signature_formats_and_cache() -> None:
    '''Signature formats MUST remain distinct and repeated requests MUST be cached.'''
    def callback(value: int) -> int:
        return value

    value_signature = get_sig(callback)
    string_signature = get_sig(callback, annotation_format=Format.STRING)

    assert value_signature.return_annotation is int
    assert value_signature.parameters['value'].annotation is int
    assert string_signature.return_annotation == 'int'
    assert string_signature.parameters['value'].annotation == 'int'
    assert get_sig(callback) is value_signature
    assert get_sig(callback, annotation_format=Format.STRING) is string_signature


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


def test_explicit_type_skips_inference() -> None:
    '''An explicit type MUST be retained without type inference.'''
    assert HeaderDataMeta(name='value', type=int).type is int


def test_missing_type_inference_inputs() -> None:
    '''Metadata MUST continue rejecting absent type-inference inputs.'''
    with pytest.raises(ValueError, match='At least one of type, parser, or validator'):
        HeaderDataMeta(name='value')
