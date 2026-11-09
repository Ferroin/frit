# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Regression tests for runtime availability of declared public exports.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.rom.header.fields',
    'frit.struct',
    'frit.types.frozen',
    'typing',
)

from typing import TYPE_CHECKING

import frit.rom.header.fields as export_module

from frit.rom.header.fields import HeaderFields
from frit.struct import Field, FieldType, Structure
from frit.types.frozen import frozendict

if TYPE_CHECKING:
    from typing import Final


def test_declared_exports() -> None:
    '''Every declared public export MUST be available at runtime.'''
    for name in export_module.__all__:
        assert hasattr(export_module, name), name


def test_variable_header_sequence() -> None:
    '''Sequence access MUST accept Data records produced by variable-header parsing.'''
    record = Structure((Field(type=FieldType.INTEGER, size=1, name='value'),)).unpack(b'\x07')
    fields = HeaderFields(frozendict({'records': (record,)}))
    assert fields.get_sequence('records')[0].get_value(int, 'value') == 7
