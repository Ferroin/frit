# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the extraction of attribute documentation used by the configuration editor.'''

from dataclasses import dataclass, field
from typing import TYPE_CHECKING
lazy import collections.abc
lazy import typing

from pydantic import BaseModel, Field

lazy from frit.config import Config, RetroAchievementsConfig
lazy from frit.core._wii_plugin import WiiPluginConfig
lazy from frit.frontend.cli.config.edit import _document as document
lazy from frit.frontend.cli.config.edit._docs import attribute_docs, summary

if TYPE_CHECKING:
    import pytest


class _Base:
    '''A class with documented attributes.'''
    __slots__ = ()

    #: Documented with a comment.
    #: Over two lines.
    commented: int = 1
    docstring: int = 2
    '''Documented with a docstring.

    Over two paragraphs.'''
    overridden: int = 3
    '''Documented in the base class.'''
    first = second = 4
    '''Documented together.'''
    undocumented: int = 5
    # An ordinary comment.
    ordinary: int = 6
    last: int = 7


class _Derived(_Base):
    '''A subclass overriding the documentation of an attribute.'''
    __slots__ = ()

    overridden: int = 8
    '''Documented in the subclass.'''

    def method(self: _Derived) -> None:
        '''Methods are not attributes.'''


def test_attribute_docs() -> None:
    '''Attribute docstrings and `#:` comments MUST be found, with documentation in subclasses taking precedence.'''
    assert attribute_docs(_Derived) == {
        'commented': 'Documented with a comment.\nOver two lines.',
        'docstring': 'Documented with a docstring.\n\nOver two paragraphs.',
        'overridden': 'Documented in the subclass.',
        'first': 'Documented together.',
        'second': 'Documented together.',
    }


def test_attribute_docs_without_source() -> None:
    '''Classes without source MUST have no documentation.'''
    assert attribute_docs(type('Dynamic', (), {'__slots__': (), 'x': 1})) == {}


def test_summary() -> None:
    '''Summaries MUST be the first paragraph on a single line.'''
    assert summary('  First\n  line.\n\nSecond paragraph.') == 'First line.'
    assert summary('') == ''


@dataclass(kw_only=True, frozen=True, slots=True)
class _Options:
    '''Options of a plugin.'''
    size: int = 1
    '''Size of things.'''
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
    value: int = Field(default=1, description='Documented with a description.')


def test_dataclass_options() -> None:
    '''The options of configuration dataclasses MUST be described from their fields and their documentation.'''
    by_key = {x.key: x for x in document.dataclass_options(_Options)}
    assert list(by_key) == ['size', 'names', 'table', 'explained', 'required', 'key', 'level', 'model']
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
    '''Options of configuration models MUST be described, with the model of sections describing them if they are not.'''
    by_key = {x.key: x for x in document.options(Config)}
    assert by_key['dats'].description.startswith('Default location to load DAT files from')
    assert by_key['logging'].description == 'Logging configuration, corresponding to the `--log-file` and `--log-level` CLI options.'
    assert {x.key: x for x in document.options(_Model)}['value'].description == 'Documented with a description.'
    assert {x.key: x for x in document.options(RetroAchievementsConfig)}['api-key'].secret


def test_builtin_plugin_docs() -> None:
    '''The options of built-in plugins MUST be documented.'''
    plugin_options = document.dataclass_options(WiiPluginConfig)
    assert all(x.description for x in plugin_options)
    assert {x.key for x in plugin_options if x.secret} == {'wii_common_key', 'wii_korean_common_key', 'vwii_common_key'}


def test_mapping_annotations() -> None:
    '''Abstract mapping and sequence annotations MUST be classified as mappings and lists.'''
    assert document._classify(collections.abc.Mapping[str, int])[0] is document.Kind.MAPPING
    assert document._classify(collections.abc.Sequence[str])[0] is document.Kind.LIST
