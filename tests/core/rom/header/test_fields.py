# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Regression tests for runtime availability of declared public exports.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.rom.header.fields',
    'frit.core.struct',
    'frit.core.types.frozen',
    'typing',
)

from typing import TYPE_CHECKING

import frit.core.rom.header.fields as export_module

from frit.core.rom.header.fields import HeaderFields
from frit.core.struct import Field, FieldType, Structure
from frit.core.types.frozen import frozendict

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


def test_header_fields_length() -> None:
    assert len(HeaderFields(frozendict({'value': 7}))) == 1


def test_field_metadata() -> None:
    from frit.core.rom.header.fields import HeaderFieldMeta, HeaderFieldSequenceMeta
    bcd = HeaderFieldMeta(name='bcd', type=FieldType.PACKED_BCD, extra=4)
    string = HeaderFieldMeta(name='text', type=FieldType.VARIABLE_STRING, extra=b'\0')
    assert bcd.info == {'name': 'bcd', 'type': 'PACKED_BCD', 'digits': 4}
    assert string.info == {'name': 'text', 'type': 'VARIABLE_STRING', 'terminator': b'\0'}
    sequence = HeaderFieldSequenceMeta(name='items', min_count=0, max_count=None, fields=(bcd,))
    assert sequence.info == {'name': 'items', 'min_count': 0, 'max_count': None, 'fields': [bcd.info]}


def test_unnamed_header_fields() -> None:
    import pytest

    from frit.core.rom.header.fields import CompoundFieldMeta, CompoundFieldType, HeaderFieldMeta
    with pytest.raises(ValueError, match='Must specify name'):
        HeaderFieldMeta(type=FieldType.INTEGER, size=1)
    with pytest.raises(ValueError, match='Must specify name'):
        CompoundFieldMeta(type=CompoundFieldType.INTEGER, size=1)
