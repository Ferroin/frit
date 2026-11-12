# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for recursive metadata serialization.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'dataclasses',
    'enum',
    'frit.core.struct',
    'frit.core.types.frozen',
    'frit.core.types.info',
    'json',
    'pathlib',
    'pytest',
    'typing',
    'yaml',
)

import json

from dataclasses import dataclass
from enum import Enum, IntEnum, IntFlag
from pathlib import Path
from typing import Final, Self, cast

import pytest
import yaml

from frit.core.struct import CompoundField, CompoundFieldType, Data, Field, FieldType, Structure
from frit.core.types.frozen import frozendict
from frit.core.types.info import InfoDict, InfoProp, ObjectInfo, SafeInfoProp, _prep_serialize


class _Label(Enum):
    __slots__ = ()
    SAMPLE = 'sample'


class _Number(IntEnum):
    __slots__ = ()
    SAMPLE = 3


class _Bits(IntFlag):
    __slots__ = ()
    SAMPLE = 1


@dataclass(frozen=True, slots=True, kw_only=True)
class _Record:
    value: bytes


class _Info(ObjectInfo):
    __slots__ = ()

    @property
    def info(self: Self) -> InfoDict:
        return {'label': 'example', 'nested': (b'abc', None)}


@pytest.mark.parametrize('value, expected', (
    (None, None), ('', ''), (True, True), (7, 7), (1.5, 1.5), ('text', 'text'),
    (b'\x00\xff', '0x00ff'), (Path('relative'), 'relative'),
    ([None, b'a'], [None, '0x61']), ((None, b'a'), [None, '0x61']),
    ({3}, [3]), (frozenset({3}), [3]),
    ({'value': b'a'}, {'value': '0x61'}), (frozendict({'value': b'a'}), {'value': '0x61'}),
    (_Label.SAMPLE, '_Label.SAMPLE'), (_Number.SAMPLE, 3), (_Bits.SAMPLE, 1),
    (_Record(value=b'a'), {'value': '0x61'}),
    (
        Data(b'\x07ab\x80', Structure((
            Field(type=FieldType.INTEGER, size=1, name='count'),
            Field(type=FieldType.FIXED_STRING, size=2, name='text'),
            Field(type=FieldType.COMPOUND, extra=(
                CompoundField(type=CompoundFieldType.BOOLEAN, name='flag'),
                CompoundField(type=CompoundFieldType.INTEGER, size=7, name='rest'),
            ), name='bits'),
        ))),
        {'count': 7, 'text': '0x6162', 'bits': {'flag': True, 'rest': 0}},
    ),
))
def test_prepare_serialization(value: InfoProp, expected: SafeInfoProp) -> None:
    '''Serialization MUST recursively produce portable scalar and container values.'''
    result = _prep_serialize(value)
    assert result == expected
    assert type(result) is type(expected)


def test_unsupported_serialization() -> None:
    '''Unsupported metadata MUST fail rather than silently lose information.'''
    with pytest.raises(RuntimeError):
        _prep_serialize(cast('InfoProp', object()))


def test_info_formats() -> None:
    '''YAML and JSON MUST describe the same recursively normalized metadata.'''
    info = _Info()
    expected = {'label': 'example', 'nested': ['0x616263', None]}
    assert info.serializable_info == expected
    assert json.loads(info.json) == expected
    assert yaml.safe_load(info.yaml) == {'label': 'example', 'nested': ['0x616263', 'None']}


def test_json_formatting() -> None:
    '''to_json() MUST apply the requested formatting, and json MUST use the defaults.'''
    info = _Info()
    assert info.json == info.to_json() == '{"label": "example", "nested": ["0x616263", null]}'
    assert info.to_json(separators=(',', ':')) == '{"label":"example","nested":["0x616263",null]}'
    assert info.to_json(indent=2).splitlines()[1] == '  "label": "example",'


def test_humanize_nested() -> None:
    '''Human-friendly YAML MUST show missing values as 'None' at any depth, while keeping their keys.'''
    class _Nested(ObjectInfo):
        __slots__ = ()

        @property
        def info(self: Self) -> InfoDict:
            return {'missing': None, 'outer': {'inner': [None, 1]}, 'text': 'None'}

    info = _Nested()
    assert info.serializable_info == {'missing': None, 'outer': {'inner': [None, 1]}, 'text': 'None'}
    assert info.yaml == 'missing: None\nouter:\n  inner:\n  - None\n  - 1\ntext: None\n'
