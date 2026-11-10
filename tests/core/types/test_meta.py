# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for required class metadata.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'dataclasses',
    'frit.core.types.meta',
    'pytest',
    'typing',
)

from dataclasses import dataclass
from typing import TYPE_CHECKING

import pytest

from frit.core.types.meta import MetaBase, _BaseMetaInfo

if TYPE_CHECKING:
    from typing import Final


@dataclass(frozen=True, slots=True, kw_only=True)
class _Required(_BaseMetaInfo):
    value: str | None


@pytest.mark.parametrize('value', (None, ''))
def test_missing_required_metadata(value: str | None) -> None:
    '''Concrete classes MUST reject absent and empty required metadata.'''
    with pytest.raises(ValueError, match='value must be defined'):
        class Sample(MetaBase, base=False, meta=_Required, name='sample', value=value):
            __slots__ = ()


def test_missing_name() -> None:
    '''Concrete classes MUST provide a display name.'''
    with pytest.raises(ValueError, match='name must be defined'):
        class Sample(MetaBase, base=False, meta=_BaseMetaInfo):
            __slots__ = ()


def test_metadata() -> None:
    '''A concrete class MUST retain its supplied metadata.'''
    class Sample(MetaBase, base=False, meta=_Required, name='sample', value='present'):
        __slots__ = ()

    assert Sample.META.info == {'name': 'sample'}
    assert isinstance(Sample.META, _Required)
    assert Sample.META.value == 'present'
