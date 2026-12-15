# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the descriptions of options shown by the configuration editor.'''

from dataclasses import dataclass, field
from typing import TYPE_CHECKING
lazy import collections.abc
lazy import inspect
lazy import typing

from pydantic import BaseModel, Field

lazy from frit.config import Config
lazy from frit.core.dat.databases.retroachievements import RetroAchievementsDatabaseConfig
lazy from frit.core.formats.nintendo._wii_plugin import WiiPluginConfig
lazy from frit.frontend.cli.config.setup import _document as document

if TYPE_CHECKING:
    import pytest


def test_summary() -> None:
    '''Summaries MUST be the first paragraph on a single line.'''
    assert document.summary('  First\n  line.\n\nSecond paragraph.') == 'First line.'
    assert document.summary('') == ''


@dataclass(kw_only=True, frozen=True, slots=True)
class _Options:
    '''Options of a plugin.'''
    size: int = field(default=1, doc='Size of things.')
    attribute: int = 0
    '''Attribute docstrings are only available from the source, so they are not used.'''
    names: collections.abc.Sequence[str] = ('a',)
    table: collections.abc.Mapping[str, int] = field(default_factory=lambda: frozendict({'a': 1}))
    explained: str = field(default='x', doc='Documented with field().')
    required: bool
    key: str | None = field(default=None, repr=False)
    level: typing.Literal['low', 'high'] = 'low'
    model: _Model | None = None
    derived: int = field(init=False, default=0)


class _Model(BaseModel):
    '''A model.'''
    __slots__ = ()

    value: int = Field(default=1, description='Documented with a description.')


def test_dataclass_options() -> None:
    '''The options of configuration dataclasses MUST be described from their fields and their documentation.'''
    by_key = {x.key: x for x in document.dataclass_options(_Options)}
    assert list(by_key) == ['size', 'attribute', 'names', 'table', 'explained', 'required', 'key', 'level', 'model']
    assert by_key['attribute'].description == ''
    assert by_key['size'] == document.Option(key='size', kind=document.Kind.VALUE, nullable=False, default=1,
                                             description='Size of things.')
    assert by_key['names'].kind is document.Kind.LIST
    assert by_key['table'].kind is document.Kind.MAPPING
    assert by_key['table'].default == {'a': 1}
    assert by_key['explained'].description == 'Documented with field().'
    assert by_key['explained'].kind is document.Kind.TEXT
    assert by_key['required'].default is document.UNSET
    assert by_key['required'].kind is document.Kind.BOOL
    assert by_key['key'].secret
    assert by_key['key'].nullable
    assert by_key['level'].choices == ('low', 'high')
    assert by_key['model'].kind is document.Kind.VALUE


def test_dataclass_options_unresolved(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Options whose annotations cannot be resolved MUST be treated as values.'''
    def fail(cls: type) -> dict[str, object]:
        raise NameError('unresolved')

    monkeypatch.setattr(typing, 'get_type_hints', fail)
    assert {x.kind for x in document.dataclass_options(_Options)} == {document.Kind.VALUE}


def test_model_option_docs() -> None:
    '''Options of configuration models, including sections, MUST be described by the descriptions of their fields.'''
    by_key = {x.key: x for x in document.options(Config)}
    assert by_key['dats'].description.startswith('DAT file or directory of DAT files to match against')
    assert by_key['logging'].description == 'Where log messages are written, and which are shown.'
    assert by_key['plugins'].description.startswith('Plugin modules to load')
    assert {x.key: x for x in document.options(_Model)}['value'].description == 'Documented with a description.'
    assert {x.key: x for x in document.dataclass_options(RetroAchievementsDatabaseConfig)}['api_key'].secret


def test_builtin_plugin_docs() -> None:
    '''The options of built-in plugins MUST be documented.'''
    plugin_options = document.dataclass_options(WiiPluginConfig)
    assert all(x.description for x in plugin_options)
    assert {x.key for x in plugin_options if x.secret} == {'wii_common_key', 'wii_korean_common_key', 'vwii_common_key'}


def test_mapping_annotations() -> None:
    '''Abstract mapping and sequence annotations MUST be classified as mappings and lists.'''
    assert document._classify(collections.abc.Mapping[str, int])[0] is document.Kind.MAPPING
    assert document._classify(collections.abc.Sequence[str])[0] is document.Kind.LIST


def test_descriptions_without_source(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Descriptions MUST be available when the source of the configuration models and plugins is not.'''
    def fail(value: object) -> str:
        raise OSError('no source')

    monkeypatch.setattr(inspect, 'getsource', fail)
    assert all(x.description for x in document.options(Config))
    assert all(x.description for x in document.dataclass_options(WiiPluginConfig))


def test_optional_section_default_is_unset() -> None:
    '''A nullable section option with a default of None MUST report UNSET as its default.'''
    class _Outer(BaseModel):
        __slots__ = ()
        sub: _Model | None = None

    option = document.options(_Outer)[0]
    assert option.kind is document.Kind.SECTION
    assert option.default is document.UNSET
