# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for format selection and autodetection.'''

import logging

from typing import TYPE_CHECKING, Any, ClassVar, Final, Self
lazy import errno
lazy import os
lazy import sys

lazy from concurrent.futures import ThreadPoolExecutor
lazy from types import ModuleType
lazy from zipfile import ZipFile

import pytest

from frit.core.plugin import FritPlugin, PluginManager
from frit.core.types.format import (
    AutodetectionRegistry,
    CompoundFormat,
    FormatBase,
    FormatConflict,
    FormatMatch,
    InvalidFormat,
    LiteAutodetectionRegistry,
    _FormatMeta,
    _match_state,
    _MatchStates,
    _shared_match_states,
)
lazy from frit.core.file import FileObjectInfo, open_file
lazy from frit.core.plugin import PLUGIN_API_VERSION, PLUGIN_MANAGER, PluginKind, PluginState, format_plugin
lazy from frit.core.registry import CONTAINER_REGISTRY, FORMAT_REGISTRY, PATCH_REGISTRY
lazy from frit.core.types.exceptions import InvalidPath
lazy from frit.core.util import note_read_errors
lazy from tests.helpers import wait_for_new_timestamp, wait_for_stable_fingerprint

if TYPE_CHECKING:
    from collections.abc import Sequence, Set
    from pathlib import Path


class _FirstFormat(
    FormatBase, meta=_FormatMeta, name='First', id='compound-test-first', file_extensions=frozenset({'.test'}),
):
    __slots__ = ('path', 'marker')
    MATCH: ClassVar[FormatMatch] = FormatMatch.NO_MATCH

    def __init__(self: Self, path: Path, marker: str = 'default') -> None:
        self.path = path
        self.marker = marker

    @classmethod
    def _match_format(cls: type[_FirstFormat], file: Path | FileObjectInfo) -> FormatMatch:
        return cls.MATCH


class _SecondFormat(
    _FirstFormat, meta=_FormatMeta, name='Second', id='compound-test-second', file_extensions=frozenset({'.test'}),
):
    __slots__ = ()


@pytest.mark.parametrize('first, second, expected', (
    (FormatMatch.FULL_MATCH, FormatMatch.NO_MATCH, _FirstFormat),
    (FormatMatch.NO_MATCH, FormatMatch.FULL_MATCH, _SecondFormat),
    (FormatMatch.FULL_MATCH, FormatMatch.FULL_MATCH, _FirstFormat),
))
def test_compound_selection(
    first: FormatMatch, second: FormatMatch, expected: type[_FirstFormat], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''Compound formats MUST select the best match, retaining the first on ties.'''
    monkeypatch.setattr(_FirstFormat, 'MATCH', first)
    monkeypatch.setattr(_SecondFormat, 'MATCH', second)
    compound = CompoundFormat(
        meta=_FormatMeta, name='Compound', id='compound-test', formats=(_FirstFormat, _SecondFormat),
    )
    path = tmp_path / 'source.test'

    result = compound(path, marker='forwarded')

    assert type(result) is expected
    assert result.path == path
    assert result.marker == 'forwarded'


def test_compound_no_match(tmp_path: Path) -> None:
    '''Compound formats MUST reject a file when no candidate matches.'''
    compound = CompoundFormat(
        meta=_FormatMeta, name='Compound', id='compound-test', formats=(_FirstFormat, _SecondFormat),
    )

    with pytest.raises(InvalidFormat):
        compound(tmp_path / 'source.test')


@pytest.mark.parametrize('first, second, return_all, expected', (
    (
        FormatMatch.UNDETECTABLE, FormatMatch.UNDETECTABLE, False,
        ((_FirstFormat, FormatMatch.UNDETECTABLE), (_SecondFormat, FormatMatch.UNDETECTABLE)),
    ),
    (FormatMatch.UNDETECTABLE, FormatMatch.NO_MATCH, False, ((_FirstFormat, FormatMatch.UNDETECTABLE),)),
    (FormatMatch.UNDETECTABLE, FormatMatch.POSSIBLE_MATCH, False, ((_SecondFormat, FormatMatch.POSSIBLE_MATCH),)),
    (FormatMatch.NO_MATCH, FormatMatch.NO_MATCH, False, ()),
    (FormatMatch.UNDETECTABLE, FormatMatch.FULL_MATCH, True, ((_FirstFormat, FormatMatch.UNDETECTABLE), (_SecondFormat, FormatMatch.FULL_MATCH))),
))
def test_detect_format_undetectable(
    first: FormatMatch, second: FormatMatch, return_all: bool, expected: tuple[tuple[type[_FirstFormat], FormatMatch], ...],
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''UNDETECTABLE results MUST be returned only when no format matches at least as well as POSSIBLE_MATCH.'''
    monkeypatch.setattr(_FirstFormat, 'MATCH', first)
    monkeypatch.setattr(_SecondFormat, 'MATCH', second)
    registry: AutodetectionRegistry[_FirstFormat, _FormatMeta] = AutodetectionRegistry()
    registry.register(_FirstFormat)
    registry.register(_SecondFormat)

    assert set(registry.detect_format(tmp_path / 'source.test', return_all=return_all)) == set(expected)


class _PreferredFormat(
    _FirstFormat, meta=_FormatMeta, name='Preferred', id='compound-test-preferred', file_extensions=frozenset({'.test'}),
    priority=90,
):
    __slots__ = ()


def test_priority_default() -> None:
    '''Formats MUST default to a priority of PRIORITY_DEFAULT (500) and retain an explicitly specified priority.'''
    assert _FirstFormat.META.priority == 500
    assert _PreferredFormat.META.priority == 90


@pytest.mark.parametrize('first, preferred, return_all, expected', (
    (FormatMatch.FULL_MATCH, FormatMatch.FULL_MATCH, False, ((_PreferredFormat, FormatMatch.FULL_MATCH),)),
    (
        FormatMatch.FULL_MATCH, FormatMatch.PARTIAL_STRUCTURE_MATCH, False,
        ((_FirstFormat, FormatMatch.FULL_MATCH), (_SecondFormat, FormatMatch.FULL_MATCH)),
    ),
    (
        FormatMatch.FULL_MATCH, FormatMatch.FULL_MATCH, True,
        ((_PreferredFormat, FormatMatch.FULL_MATCH), (_FirstFormat, FormatMatch.FULL_MATCH), (_SecondFormat, FormatMatch.FULL_MATCH)),
    ),
))
def test_detect_format_priority_tiebreak(
    first: FormatMatch, preferred: FormatMatch, return_all: bool, expected: tuple[tuple[type[_FirstFormat], FormatMatch], ...],
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''Equally good matches MUST be narrowed to the lowest priority, but a worse match MUST NOT win on priority.'''
    monkeypatch.setattr(_FirstFormat, 'MATCH', first)
    monkeypatch.setattr(_SecondFormat, 'MATCH', first)
    monkeypatch.setattr(_PreferredFormat, 'MATCH', preferred)
    registry: AutodetectionRegistry[_FirstFormat, _FormatMeta] = AutodetectionRegistry()
    registry.register(_FirstFormat)
    registry.register(_SecondFormat)
    registry.register(_PreferredFormat)

    assert set(registry.detect_format(tmp_path / 'source.test', return_all=return_all)) == set(expected)


_ALL_TEST_FORMATS: Final = frozenset({'compound-test-preferred', 'compound-test-first', 'compound-test-second'})


@pytest.mark.parametrize('preferred, return_all, checked, expected', (
    (FormatMatch.FULL_MATCH, False, frozenset({'compound-test-preferred'}), frozenset({'compound-test-preferred'})),
    (FormatMatch.FULL_MATCH, True, _ALL_TEST_FORMATS, _ALL_TEST_FORMATS),
    (FormatMatch.STRUCTURE_MATCH, False, _ALL_TEST_FORMATS, frozenset({'compound-test-first', 'compound-test-second'})),
))
def test_detect_format_full_match_stops(
    preferred: FormatMatch, return_all: bool, checked: frozenset[str], expected: frozenset[str],
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''Formats with a higher priority value than a full match MUST NOT be checked unless return_all is set.'''
    seen: list[str] = []

    def _match_format(cls: type[_FirstFormat], file: Path | FileObjectInfo) -> FormatMatch:
        seen.append(cls.META.id)
        return cls.MATCH

    monkeypatch.setattr(_FirstFormat, '_match_format', classmethod(_match_format))
    monkeypatch.setattr(_FirstFormat, 'MATCH', FormatMatch.FULL_MATCH)
    monkeypatch.setattr(_SecondFormat, 'MATCH', FormatMatch.FULL_MATCH)
    monkeypatch.setattr(_PreferredFormat, 'MATCH', preferred)
    registry: AutodetectionRegistry[_FirstFormat, _FormatMeta] = AutodetectionRegistry()
    registry.register(_FirstFormat)
    registry.register(_SecondFormat)
    registry.register(_PreferredFormat)

    results = registry.detect_format(tmp_path / 'source.test', return_all=return_all)

    assert sorted(seen) == sorted(checked)
    assert {f.META.id for f, _ in results} == expected


class _FallbackFormat(
    _FirstFormat, meta=_FormatMeta, name='Fallback', id='compound-test-fallback', file_extensions=frozenset({'.test'}),
    priority=10, fallback=True,
):
    __slots__ = ()


def test_fallback_default() -> None:
    '''Formats MUST default to not being fallbacks and retain an explicitly specified fallback flag.'''
    assert _FirstFormat.META.fallback is False
    assert _FallbackFormat.META.fallback is True
    assert _FallbackFormat.META.info['fallback'] is True


@pytest.mark.parametrize('first, fallback, return_all, formats, expected', (
    (FormatMatch.POSSIBLE_MATCH, FormatMatch.FULL_MATCH, False, (), ((_FirstFormat, FormatMatch.POSSIBLE_MATCH),)),
    (FormatMatch.NO_MATCH, FormatMatch.POSSIBLE_MATCH, False, (), ((_FallbackFormat, FormatMatch.POSSIBLE_MATCH),)),
    (FormatMatch.UNDETECTABLE, FormatMatch.EXTENSION_MATCH, False, (), ((_FallbackFormat, FormatMatch.EXTENSION_MATCH),)),
    (FormatMatch.UNDETECTABLE, FormatMatch.UNDETECTABLE, False, (),
     ((_FirstFormat, FormatMatch.UNDETECTABLE), (_FallbackFormat, FormatMatch.UNDETECTABLE))),
    (FormatMatch.FULL_MATCH, FormatMatch.FULL_MATCH, True, (),
     ((_FirstFormat, FormatMatch.FULL_MATCH), (_FallbackFormat, FormatMatch.FULL_MATCH))),
    (FormatMatch.FULL_MATCH, FormatMatch.POSSIBLE_MATCH, False, ('compound-test-fallback',),
     ((_FallbackFormat, FormatMatch.POSSIBLE_MATCH),)),
))
def test_detect_format_fallback(
    first: FormatMatch, fallback: FormatMatch, return_all: bool, formats: tuple[str, ...],
    expected: tuple[tuple[type[_FirstFormat], FormatMatch], ...], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''A primary match of POSSIBLE_MATCH or better MUST exclude fallbacks unless return_all is set.'''
    monkeypatch.setattr(_FirstFormat, 'MATCH', first)
    monkeypatch.setattr(_FallbackFormat, 'MATCH', fallback)
    registry: AutodetectionRegistry[_FirstFormat, _FormatMeta] = AutodetectionRegistry()
    registry.register(_FallbackFormat)
    registry.register(_FirstFormat)

    assert set(registry.detect_format(tmp_path / 'source.test', formats=formats, return_all=return_all)) == set(expected)


class _SecondFallbackFormat(
    _FallbackFormat, meta=_FormatMeta, name='Second Fallback', id='compound-test-fallback-second',
    file_extensions=frozenset({'.test'}), priority=10, fallback=True,
):
    __slots__ = ()


@pytest.mark.parametrize('reverse', (False, True))
@pytest.mark.parametrize('fallback', (False, True))
@pytest.mark.parametrize('first_match', (FormatMatch.FULL_MATCH, FormatMatch.POSSIBLE_MATCH))
def test_detect_format_plugin_load_order(
    reverse: bool, fallback: bool, first_match: FormatMatch, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''The matching set MUST be the same across plugin load orders, including equal-priority ties and fallbacks.'''
    first, second = (_FallbackFormat, _SecondFallbackFormat) if fallback else (_FirstFormat, _SecondFormat)
    monkeypatch.setattr(first, 'MATCH', first_match)
    monkeypatch.setattr(second, 'MATCH', FormatMatch.FULL_MATCH)
    manager = PluginManager()
    registry: AutodetectionRegistry[_FirstFormat, _FormatMeta] = AutodetectionRegistry(
        plugin_kind=PluginKind.ROM, plugin_manager=manager,
    )
    module = ModuleType('_frit_test_detection_plugins')
    plugins = {}
    for fmt in (first, second):
        formats_module = ModuleType(f'{module.__name__}_{fmt.__name__}')
        vars(formats_module).update(FORMATS=(fmt,))
        monkeypatch.setitem(sys.modules, formats_module.__name__, formats_module)
        plugins[fmt.META.id] = format_plugin(
            fmt.META.id, module=module.__name__, name=fmt.META.name,
            kind=PluginKind.ROM, registry=lambda: registry, modules=(formats_module.__name__,),
        )
    vars(module).update(
        FRIT_PLUGIN_API_MIN_VERSION=PLUGIN_API_VERSION,
        FRIT_PLUGINS=plugins,
        FRIT_PLUGIN_VERSION='1.0',
        FRIT_PLUGIN_MODULE_NAME='Test Detection Plugins',
    )
    monkeypatch.setitem(sys.modules, module.__name__, module)
    try:
        manager.load_plugin_module(module.__name__)
        for fmt in (second, first) if reverse else (first, second):
            manager.reload_plugin(module.__name__, fmt.META.id)

        path = tmp_path / 'source.test'
        all_results = {(first, first_match), (second, FormatMatch.FULL_MATCH)}
        assert set(registry.detect_format(path)) == {result for result in all_results if result[1] == FormatMatch.FULL_MATCH}
        assert set(registry.detect_format(path, return_all=True)) == all_results
    finally:
        manager.shutdown()


def test_undetectable_is_worst_match() -> None:
    '''UNDETECTABLE MUST order below every other match status.'''
    assert min(FormatMatch) is FormatMatch.UNDETECTABLE


class _DuplicateFormat(
    _FirstFormat, meta=_FormatMeta, name='Duplicate', id='compound-test-first', file_extensions=frozenset({'.test'}), priority=50,
):
    __slots__ = ()


class _LowFormat(
    _FirstFormat, meta=_FormatMeta, name='Low', id='compound-test-first', file_extensions=frozenset({'.test'}), priority=600,
):
    __slots__ = ()


class _SamePriorityFormat(
    _FirstFormat, meta=_FormatMeta, name='Same Priority', id='compound-test-first', file_extensions=frozenset({'.test'}),
):
    __slots__ = ()


def _info(caplog: pytest.LogCaptureFixture) -> list[str]:
    '''Return the INFO messages logged by frit.core.types.format.'''
    return [r.getMessage() for r in caplog.records if r.name == 'frit.core.types.format' and r.levelno == logging.INFO]


_FIRST: Final = f'compound-test-first ({__name__}._FirstFormat)'
_DUPLICATE: Final = f'compound-test-first ({__name__}._DuplicateFormat)'
_LOW: Final = f'compound-test-first ({__name__}._LowFormat)'


@pytest.mark.parametrize('lite', (False, True))
@pytest.mark.parametrize('reverse', (False, True))
def test_shadowing_by_priority(caplog: pytest.LogCaptureFixture, lite: bool, reverse: bool) -> None:
    '''The format with the highest priority MUST be active whatever the registration order, and the shadowing MUST be logged.'''
    caplog.set_level(logging.INFO)
    registry = LiteAutodetectionRegistry[_FirstFormat]() if lite else AutodetectionRegistry[_FirstFormat, _FormatMeta]()
    order = (_DuplicateFormat, _FirstFormat) if reverse else (_FirstFormat, _DuplicateFormat)

    for fmt in order:
        registry.register(fmt)
        registry.init()

    assert registry['compound-test-first'] is _DuplicateFormat
    assert tuple(registry.formats.values()) == (_DuplicateFormat,)
    assert _info(caplog) == [
        f'Format {_FIRST} is shadowed by higher-priority format {_DUPLICATE}' if reverse
        else f'Format {_FIRST} is now shadowed by higher-priority format {_DUPLICATE}',
    ]


def test_shadowing_logged_once(caplog: pytest.LogCaptureFixture) -> None:
    '''A format that is already shadowed MUST NOT be reported again when a third format shadows the active one.'''
    caplog.set_level(logging.INFO)
    registry: LiteAutodetectionRegistry[_FirstFormat] = LiteAutodetectionRegistry()
    registry.register(_LowFormat)
    registry.init()
    registry.register(_FirstFormat)
    registry.init()
    registry.register(_DuplicateFormat)
    registry.init()

    assert _info(caplog) == [
        f'Format {_LOW} is now shadowed by higher-priority format {_FIRST}',
        f'Format {_FIRST} is now shadowed by higher-priority format {_DUPLICATE}',
    ]

    caplog.clear()
    registry.register(_FirstFormat, owner=object())
    registry.unregister(_DuplicateFormat)

    assert _info(caplog) == []
    assert registry['compound-test-first'] is _FirstFormat


def test_shadowing_below_active(caplog: pytest.LogCaptureFixture) -> None:
    '''A format registered below the active one MUST only be reported itself.'''
    caplog.set_level(logging.INFO)
    registry: LiteAutodetectionRegistry[_FirstFormat] = LiteAutodetectionRegistry()
    registry.register(_DuplicateFormat)
    registry.init()
    registry.register(_LowFormat)
    registry.register(_FirstFormat)
    registry.init()

    assert _info(caplog) == [
        f'Format {_LOW} is shadowed by higher-priority format {_DUPLICATE}',
        f'Format {_FIRST} is shadowed by higher-priority format {_DUPLICATE}',
    ]


def test_shadowing_logged_when_worked_out(caplog: pytest.LogCaptureFixture) -> None:
    '''Shadowing MUST be logged when the active formats are next worked out, relative to when they were last worked out.'''
    caplog.set_level(logging.INFO)
    registry: LiteAutodetectionRegistry[_FirstFormat] = LiteAutodetectionRegistry()
    registry.register(_FirstFormat)
    registry.register(_DuplicateFormat)

    assert _info(caplog) == []
    assert registry['compound-test-first'] is _DuplicateFormat
    assert _info(caplog) == [f'Format {_FIRST} is shadowed by higher-priority format {_DUPLICATE}']

    caplog.clear()
    registry.unregister(_DuplicateFormat)
    registry.init()
    registry.register(_LowFormat)
    registry.unregister(_FirstFormat)
    registry.register(_DuplicateFormat)
    registry.init()

    # _FirstFormat was unregistered before the active formats were worked out again, so it is not reported.
    assert _info(caplog) == [f'Format {_LOW} is shadowed by higher-priority format {_DUPLICATE}']


def test_same_priority_conflict() -> None:
    '''Formats claiming the same ID with the same priority MUST conflict, even when the existing one is shadowed.'''
    registry: LiteAutodetectionRegistry[_FirstFormat] = LiteAutodetectionRegistry()
    registry.register(_FirstFormat)

    with pytest.raises(FormatConflict, match='both claim compound-test-first with priority 500'):
        registry.register(_SamePriorityFormat)

    registry.register(_DuplicateFormat)

    with pytest.raises(FormatConflict):
        registry.register(_SamePriorityFormat)

    assert registry.registrations(None) == ('compound-test-first', 'compound-test-first')


@pytest.mark.parametrize('lite', (False, True))
def test_register_priority_override(lite: bool) -> None:
    '''Formats MUST be registered under an explicitly given priority, and otherwise under their own priority.'''
    registry = LiteAutodetectionRegistry[_FirstFormat]() if lite else AutodetectionRegistry[_FirstFormat, _FormatMeta]()

    assert registry.priority(_FirstFormat) == 500

    registry.register(_FirstFormat, priority=10)
    registry.register(_DuplicateFormat)
    registry.register(_SecondFormat)

    assert registry['compound-test-first'] is _FirstFormat
    assert registry.priority(_FirstFormat) == 10
    assert registry.priority(_DuplicateFormat) == _DuplicateFormat.META.priority
    assert registry.priority(_SecondFormat) == 500
    assert _FirstFormat.META.priority == 500


class _ExtensionFormat(
    _FirstFormat, meta=_FormatMeta, name='Extensions', id='extension-test', file_extensions=frozenset({'.b', '.a', '.long', '.a.001'}),
    output_extensions=frozenset({'.b', '.a', '.long'}),
):
    __slots__ = ()


class _PreferredExtensionFormat(
    _FirstFormat, meta=_FormatMeta, name='Preferred extension', id='preferred-extension-test',
    file_extensions=frozenset({'.a', '.long'}), preferred_extension='.long',
):
    __slots__ = ()


class _AnyExtensionFormat(_FirstFormat, meta=_FormatMeta, name='Any extension', id='any-extension-test', any_extension=True):
    __slots__ = ()


@pytest.mark.parametrize(('parameters', 'message'), (
    ({'output_extensions': frozenset({'.c'})}, 'output_extensions must be a nonempty subset'),
    ({'output_extensions': frozenset()}, 'output_extensions must be a nonempty subset'),
    ({'preferred_extension': '.c'}, "preferred_extension must be one of .*, not '.c'"),
    ({'output_extensions': frozenset({'.a'}), 'preferred_extension': '.b'}, "preferred_extension must be one of .*, not '.b'"),
    ({'file_extensions': frozenset(), 'any_extension': True, 'preferred_extension': '.a'}, 'preferred_extension must be one of'),
))
def test_invalid_extension_parameters(parameters: dict[str, Any], message: str) -> None:
    '''Extensions for written files that contradict the other parameters MUST be refused when the class is created.'''
    options = {'meta': _FormatMeta, 'name': 'Bad', 'id': 'bad-test', 'file_extensions': frozenset({'.a', '.b'}), **parameters}

    with pytest.raises(ValueError, match=message):
        type('_Bad', (_FirstFormat,), {'__slots__': ()}, **options)


def test_extension_metadata() -> None:
    '''Output extensions MUST default to all extensions, and both parameters MUST be part of the format information.'''
    assert _FirstFormat.META.output_extensions == _FirstFormat.META.file_extensions
    assert _FirstFormat.META.preferred_extension is None
    info = _PreferredExtensionFormat.META.info
    assert (info['output_extensions'], info['preferred_extension']) == ({'.a', '.long'}, '.long')


@pytest.mark.parametrize(('fmt', 'override', 'expected'), (
    (_FirstFormat, None, '.test'),
    (_AnyExtensionFormat, None, ''),
    (_PreferredExtensionFormat, None, '.long'),
    (_PreferredExtensionFormat, '.a', '.a'),
    (_ExtensionFormat, '.b', '.b'),
))
@pytest.mark.parametrize('lite', (False, True))
def test_output_extension(
    fmt: type[_FirstFormat], override: str | None, expected: str, lite: bool, caplog: pytest.LogCaptureFixture,
) -> None:
    '''The registered extension MUST be used, then that of the class, then the only one, none of which logs a warning.'''
    registry = LiteAutodetectionRegistry[_FirstFormat]() if lite else AutodetectionRegistry[_FirstFormat, _FormatMeta]()
    registry.register(fmt, preferred_extension=override)

    assert registry.output_extension(fmt) == expected
    assert registry.preferred_extension(fmt) == (override or fmt.META.preferred_extension)
    assert caplog.records == []


def test_output_extension_guess(caplog: pytest.LogCaptureFixture) -> None:
    '''Without a preference, the shortest output extension, then the first by name, MUST be used, with one warning per registration.'''
    registry: LiteAutodetectionRegistry[_FirstFormat] = LiteAutodetectionRegistry()

    for count in (1, 2):
        registry.register(_ExtensionFormat)
        assert registry.preferred_extension(_ExtensionFormat) is None
        assert caplog.messages == [m for m in caplog.messages if 'Format extension-test' in m and 'so .a is used' in m]
        assert len(caplog.messages) == count - 1

        with ThreadPoolExecutor(4) as executor:
            assert set(executor.map(lambda _: registry.output_extension(_ExtensionFormat), range(32))) == {'.a'}

        assert len(caplog.messages) == count
        registry.unregister(_ExtensionFormat)


def test_output_extension_unregistered(caplog: pytest.LogCaptureFixture) -> None:
    '''Formats that are not registered MUST use their own metadata.'''
    registry: LiteAutodetectionRegistry[_FirstFormat] = LiteAutodetectionRegistry()

    assert registry.output_extension(_PreferredExtensionFormat) == registry.preferred_extension(_PreferredExtensionFormat) == '.long'
    assert caplog.records == []
    assert registry.output_extension(_ExtensionFormat) == '.a'
    assert len(caplog.records) == 1


def test_register_preferred_extension_errors() -> None:
    '''Extensions that files cannot be written with, and a second registration with another extension, MUST be refused.'''
    registry: LiteAutodetectionRegistry[_FirstFormat] = LiteAutodetectionRegistry()

    with pytest.raises(ValueError, match="'.a.001' is not an output extension of format extension-test"):
        registry.register(_ExtensionFormat, preferred_extension='.a.001')

    registry.register(_ExtensionFormat, preferred_extension='.b')
    registry.register(_ExtensionFormat, owner=object(), preferred_extension='.b')

    with pytest.raises(FormatConflict, match='already registered with the preferred extension .b'):
        registry.register(_ExtensionFormat, owner=object())


def test_register_priority_override_conflicts() -> None:
    '''Registered priorities MUST be used to detect conflicts, and a format MUST NOT be registered under two priorities.'''
    registry: LiteAutodetectionRegistry[_FirstFormat] = LiteAutodetectionRegistry()
    registry.register(_FirstFormat, priority=600)

    with pytest.raises(FormatConflict, match='both claim compound-test-first with priority 600'):
        registry.register(_LowFormat)

    registry.register(_SamePriorityFormat)

    assert registry['compound-test-first'] is _SamePriorityFormat

    with pytest.raises(FormatConflict, match='already registered with priority 600'):
        registry.register(_FirstFormat, owner=object())

    registry.register(_FirstFormat, owner=object(), priority=600)

    assert registry.priority(_FirstFormat) == 600


@pytest.mark.parametrize('priority', ('10', 1.5, True))
def test_register_priority_invalid(priority: Any) -> None:
    '''Registering a format under a priority that is not an integer MUST raise TypeError.'''
    registry: LiteAutodetectionRegistry[_FirstFormat] = LiteAutodetectionRegistry()

    with pytest.raises(TypeError):
        registry.register(_FirstFormat, priority=priority)

    assert len(registry._registrations) == 0


def test_detect_format_registered_priority(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Equally good matches MUST be narrowed by the priority formats were registered under.'''
    monkeypatch.setattr(_FirstFormat, 'MATCH', FormatMatch.FULL_MATCH)
    monkeypatch.setattr(_PreferredFormat, 'MATCH', FormatMatch.FULL_MATCH)
    registry: AutodetectionRegistry[_FirstFormat, _FormatMeta] = AutodetectionRegistry()
    registry.register(_FirstFormat, priority=50)
    registry.register(_PreferredFormat)

    assert registry.detect_format(tmp_path / 'source.test') == [(_FirstFormat, FormatMatch.FULL_MATCH)]


def test_compound_shadowing() -> None:
    '''Compound formats and format classes claiming the same ID MUST be resolved by priority.'''
    registry: AutodetectionRegistry[_FirstFormat, _FormatMeta] = AutodetectionRegistry()
    compound: CompoundFormat[_FirstFormat, _FormatMeta] = CompoundFormat(
        meta=_FormatMeta, name='Compound', id='compound-test-first', formats=(_SecondFormat,), priority=50,
    )
    registry.register(compound)
    registry.register(_FirstFormat)

    assert registry['compound-test-first'] is compound
    assert 'compound-test-first' not in registry.formats

    registry.unregister(compound)

    assert registry['compound-test-first'] is _FirstFormat
    assert 'compound-test-first' not in registry.compound


@pytest.mark.parametrize('first, second, required', (
    pytest.param(_FirstFormat, _DuplicateFormat, (True, False), id='over-required'),
    pytest.param(_FirstFormat, _LowFormat, (True, False), id='under-required'),
    pytest.param(_FirstFormat, _DuplicateFormat, (False, True), id='required-over'),
))
def test_required_cannot_be_shadowed(first: type[_FirstFormat], second: type[_FirstFormat], required: tuple[bool, bool]) -> None:
    '''A required format MUST NOT share its ID with any other format, whatever their priorities.'''
    registry: LiteAutodetectionRegistry[_FirstFormat] = LiteAutodetectionRegistry()
    registry.register(first, required=required[0])

    with pytest.raises(FormatConflict, match='required formats cannot be shadowed'):
        registry.register(second, required=required[1])

    assert registry['compound-test-first'] is first


def test_required_upgrade_conflict() -> None:
    '''Registering a shadowing or shadowed format again as required MUST conflict.'''
    registry: LiteAutodetectionRegistry[_FirstFormat] = LiteAutodetectionRegistry()
    registry.register(_FirstFormat)
    registry.register(_DuplicateFormat)

    with pytest.raises(FormatConflict):
        registry.register(_FirstFormat, required=True)

    assert registry._required == set()

    registry.unregister(_DuplicateFormat)
    registry.register(_FirstFormat, required=True)

    assert registry._required == {'compound-test-first'}

    with pytest.raises(FormatConflict):
        registry.unregister(_FirstFormat)


class _CountingFormat(
    FormatBase, meta=_FormatMeta, name='Counting', id='cache-test-counting', file_extensions=frozenset({'.test'}),
):
    '''Counts how often its match is evaluated.'''
    __slots__ = ()
    calls: ClassVar[int] = 0

    def __init__(self: Self, path: Path) -> None: ...

    @classmethod
    def _match_format(cls: type[_CountingFormat], file: Path | FileObjectInfo, *args: Any, **kwargs: Any) -> FormatMatch:
        _CountingFormat.calls += 1
        return FormatMatch.NO_MATCH


def _calls(file: Path | FileObjectInfo, *args: Any, **kwargs: Any) -> int:
    before = _CountingFormat.calls
    _CountingFormat.file_match(file, *args, **kwargs)
    return _CountingFormat.calls - before


def test_match_cache_read_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Results found in spite of a read error MUST NOT be reused.'''
    path = tmp_path / 'file.test'
    path.write_bytes(b'a')
    match = _CountingFormat._match_format

    def fail(file: Path, *args: Any, **kwargs: Any) -> FormatMatch:
        try:
            with note_read_errors():
                raise OSError(errno.EIO, 'failed')
        except OSError:
            return match(file)

    with monkeypatch.context() as patch:
        patch.setattr(_CountingFormat, '_match_format', fail)
        assert _calls(path) == 1
        assert _calls(path) == 1
    assert _calls(path) == 1
    assert _calls(path) == 0


def test_match_cache_file_changes(tmp_path: Path) -> None:
    '''Cached results MUST be reused only while the file appears unchanged.'''
    path = tmp_path / 'file.test'
    path.write_bytes(b'a')
    assert _calls(path) == 1
    assert _calls(path) == 0
    path.write_bytes(b'ab')
    assert _calls(path) == 1
    os.utime(path, ns=(0, 0))
    assert _calls(path) == 1
    assert _calls(path) == 0


@pytest.mark.parametrize('as_string', (False, True))
def test_match_cache_patch_changes(as_string: bool, tmp_path: Path) -> None:
    '''Cached results MUST be invalidated when a patch file in the arguments changes.'''
    path = tmp_path / 'file.test'
    path.write_bytes(b'a')
    patch = tmp_path / 'fix.ips'
    patch.write_bytes(b'patch')
    patches = (str(patch) if as_string else patch,)
    assert _calls(path, patches=patches) == 1
    assert _calls(path, patches=patches) == 0
    patch.write_bytes(b'longer patch')
    assert _calls(path, patches=patches) == 1


@pytest.mark.parametrize('archived', (False, True))
def test_match_cache_softpatch_changes(archived: bool, tmp_path: Path) -> None:
    '''Creating or changing softpatch files MUST invalidate cached results when softpatching is requested.'''
    if archived:
        archive = tmp_path / 'game.zip'
        with ZipFile(archive, 'w') as zf:
            zf.writestr('game.test', b'a')
        path = archive / 'game.test'
    else:
        path = tmp_path / 'game.test'
        path.write_bytes(b'a')
    softpatch = tmp_path / 'game.ips'
    assert _calls(path, autopatch=True) == 1
    assert _calls(path, autopatch=True) == 0
    assert _calls(path, autopatch=False) == 1
    softpatch.write_bytes(b'PATCHEOF')
    os.utime(tmp_path, ns=(1, 1))
    assert _calls(path, autopatch=True) == 1
    assert _calls(path, autopatch=False) == 0
    softpatch.write_bytes(b'PATCH\x00\x00\x00\x00\x01aEOF')
    assert _calls(path, autopatch=True) == 1
    assert _calls(path, autopatch=True) == 0



def _count_match_states(monkeypatch: pytest.MonkeyPatch) -> list[tuple[Path, dict[str, Any]]]:
    '''Record the file and keyword arguments of every call of _match_state() made by format checks.

       With `autopatch`, working out the state also checks the file against the
       container formats, without `autopatch`, which is recorded as well.'''
    files: list[tuple[Path, dict[str, Any]]] = []

    def counting(file: Path, args: tuple[Any, ...], kwargs: dict[str, Any]) -> tuple[Any, ...]:
        files.append((file, kwargs))
        return _match_state(file, args, kwargs)

    monkeypatch.setattr('frit.core.types.format._match_state', counting)
    return files


class _OtherCountingFormat(
    _CountingFormat, meta=_FormatMeta, name='Other counting', id='cache-test-other-counting', file_extensions=frozenset({'.test'}),
):
    __slots__ = ()


@pytest.mark.parametrize('autopatch', (False, True))
def test_detect_format_shares_match_state(autopatch: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''detect_format() MUST work out the on-disk state of a file once per call, and file_match() once per call outside it.'''
    registry: LiteAutodetectionRegistry[_CountingFormat] = LiteAutodetectionRegistry()
    registry.register(_CountingFormat)
    registry.register(_OtherCountingFormat)
    path = tmp_path / 'file.test'
    path.write_bytes(b'a')
    files = _count_match_states(monkeypatch)

    assert set(registry.detect_format(path, autopatch=autopatch, return_all=True)) == {
        (_CountingFormat, FormatMatch.NO_MATCH), (_OtherCountingFormat, FormatMatch.NO_MATCH),
    }
    checked = (path, {'autopatch': autopatch})
    assert [x for x in files if x == checked] == [checked]
    registry.detect_format(path, autopatch=autopatch, return_all=True)
    assert [x for x in files if x == checked] == [checked] * 2

    _CountingFormat.file_match(path, autopatch=autopatch)
    _OtherCountingFormat.file_match(path, autopatch=autopatch)
    assert [x for x in files if x == checked] == [checked] * 4


def test_detect_format_match_state_per_call(tmp_path: Path) -> None:
    '''A file changed between calls of detect_format() MUST be checked again in the later call.'''
    registry: LiteAutodetectionRegistry[_CountingFormat] = LiteAutodetectionRegistry()
    registry.register(_CountingFormat)
    path = tmp_path / 'file.test'
    path.write_bytes(b'a')
    before = _CountingFormat.calls
    registry.detect_format(path)
    registry.detect_format(path)
    assert _CountingFormat.calls - before == 1
    path.write_bytes(b'ab')
    registry.detect_format(path)
    assert _CountingFormat.calls - before == 2


def test_shared_match_states_nesting(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Nested blocks MUST share the states of the outermost block, and each outermost block MUST start empty.'''
    path = tmp_path / 'file.test'
    path.write_bytes(b'a')
    other = tmp_path / 'other.test'
    other.write_bytes(b'b')
    files = _count_match_states(monkeypatch)

    with _shared_match_states():
        _CountingFormat.file_match(path)

        with _shared_match_states():
            _CountingFormat.file_match(path)
            _CountingFormat.file_match(other)

        _CountingFormat.file_match(other)
        _CountingFormat.file_match(path, autopatch=True)

    # The container check made while working out the state with `autopatch` reuses the state of the first check.
    assert files == [(path, {}), (other, {}), (path, {'autopatch': True})]

    with _shared_match_states():
        _CountingFormat.file_match(path)

    assert files == [(path, {}), (other, {}), (path, {'autopatch': True}), (path, {})]


def test_match_states_concurrent(tmp_path: Path) -> None:
    '''Threads sharing the states of a pass MUST all get the same state for the same file and arguments.'''
    from threading import Barrier, Thread

    path = tmp_path / 'file.test'
    path.write_bytes(b'a')
    states = _MatchStates()
    barrier = Barrier(8)
    results: list[tuple[Any, ...]] = []
    errors: list[BaseException] = []

    def worker() -> None:
        barrier.wait()
        try:
            for _ in range(50):
                results.append(states.get(path, (), frozendict({'patches': (tmp_path / 'fix.ips')})))
        except BaseException as exc:
            errors.append(exc)

    threads = [Thread(target=worker) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert errors == []
    assert len(results) == 400
    assert all(result is results[0] for result in results)

def test_match_cache_ignores_file_objects(tmp_path: Path) -> None:
    '''Results for FileObjectInfo instances MUST NOT be cached.'''
    path = tmp_path / 'file.test'
    path.write_bytes(b'a')
    with open_file(path) as info:
        assert _calls(info) == 1
        assert _calls(info) == 1


def test_match_cache_nested_argument_paths(tmp_path: Path) -> None:
    '''Paths nested in mapping and sequence arguments MUST be part of the cached state.'''
    path = tmp_path / 'file.test'
    path.write_bytes(b'a')
    other = tmp_path / 'other'
    other.write_bytes(b'a')
    options = {'files': [other], 'label': 'not a path'}
    assert _calls(path, options) == 1
    assert _calls(path, options) == 0
    other.write_bytes(b'ab')
    assert _calls(path, options) == 1


class _SiblingFormat(
    FormatBase, meta=_FormatMeta, name='Sibling', id='cache-test-sibling', file_extensions=frozenset({'.test'}),
):
    '''Matches when a `.dat` file next to the file holds `ok`, as multi-file formats depend on other files.'''
    __slots__ = ()
    calls: ClassVar[int] = 0

    def __init__(self: Self, path: Path) -> None: ...

    @classmethod
    def _match_format(cls: type[_SiblingFormat], file: Path | FileObjectInfo, *args: Any, **kwargs: Any) -> FormatMatch:
        _SiblingFormat.calls += 1
        assert not isinstance(file, FileObjectInfo)

        try:
            with open_file(file.with_suffix('.dat')) as sibling:
                return FormatMatch.FULL_MATCH if sibling.file.read() == b'ok' else FormatMatch.BAD_STRUCTURE
        except InvalidPath:
            return FormatMatch.BAD_STRUCTURE


class _OuterFormat(
    FormatBase, meta=_FormatMeta, name='Outer', id='cache-test-outer', file_extensions=frozenset({'.test'}),
):
    '''Matches as _SiblingFormat does, by checking the file against it.'''
    __slots__ = ()
    calls: ClassVar[int] = 0

    def __init__(self: Self, path: Path) -> None: ...

    @classmethod
    def _match_format(cls: type[_OuterFormat], file: Path | FileObjectInfo, *args: Any, **kwargs: Any) -> FormatMatch:
        _OuterFormat.calls += 1
        return _SiblingFormat.file_match(file)


def test_match_cache_other_file_changes(tmp_path: Path) -> None:
    '''Cached results MUST be invalidated when other files looked up during the check are created, changed, or removed.'''
    path = tmp_path / 'game.test'
    path.write_bytes(b'a')
    sibling = tmp_path / 'game.dat'
    results = []

    def check() -> int:
        before = _SiblingFormat.calls
        results.append(_SiblingFormat.file_match(path))
        return _SiblingFormat.calls - before

    assert check() == 1
    assert check() == 0
    sibling.write_bytes(b'ok')
    assert check() == 1
    assert check() == 0
    sibling.write_bytes(b'no')
    os.utime(sibling, ns=(0, 0))
    assert check() == 1
    sibling.unlink()
    wait_for_stable_fingerprint(sibling)
    assert check() == 1
    assert check() == 0
    assert results == [
        FormatMatch.BAD_STRUCTURE, FormatMatch.BAD_STRUCTURE, FormatMatch.FULL_MATCH, FormatMatch.FULL_MATCH,
        FormatMatch.BAD_STRUCTURE, FormatMatch.BAD_STRUCTURE, FormatMatch.BAD_STRUCTURE,
    ]


def test_match_cache_nested_dependencies(tmp_path: Path) -> None:
    '''Paths a nested check depends on MUST be part of the cached state of the enclosing check, even when cached.'''
    path = tmp_path / 'game.test'
    path.write_bytes(b'a')
    sibling = tmp_path / 'game.dat'
    sibling.write_bytes(b'ok')
    # The nested check is cached before the enclosing check first runs, so its dependencies come from the cache.
    assert _SiblingFormat.file_match(path) is FormatMatch.FULL_MATCH
    before = (_OuterFormat.calls, _SiblingFormat.calls)
    assert _OuterFormat.file_match(path) is FormatMatch.FULL_MATCH
    assert (_OuterFormat.calls, _SiblingFormat.calls) == (before[0] + 1, before[1])
    assert _OuterFormat.file_match(path) is FormatMatch.FULL_MATCH
    assert _OuterFormat.calls == before[0] + 1

    # The rewrite keeps the size of the file, so only its modification time changes.
    wait_for_new_timestamp(sibling)
    sibling.write_bytes(b'no')
    assert _OuterFormat.file_match(path) is FormatMatch.BAD_STRUCTURE
    assert (_OuterFormat.calls, _SiblingFormat.calls) == (before[0] + 2, before[1] + 1)


@pytest.mark.parametrize('lite', (False, True))
@pytest.mark.parametrize('return_all', (False, True))
@pytest.mark.parametrize('formats', ((), ('compound-test-first', 'compound-test-fallback')))
@pytest.mark.parametrize('skip_formats, expected', (
    ((), (_FirstFormat, _FallbackFormat)),
    ([], (_FirstFormat, _FallbackFormat)),
    (set(), (_FirstFormat, _FallbackFormat)),
    (('compound-test-first',), (_FallbackFormat,)),
    (['first-alias'], (_FallbackFormat,)),
    ({'compound-test-fallback'}, (_FirstFormat,)),
    (frozenset({'fallback-alias'}), (_FirstFormat,)),
    (('compound-test-first', 'fallback-alias'), ()),
    (('unknown-format',), (_FirstFormat, _FallbackFormat)),
))
def test_detect_format_skip_formats(
    lite: bool, return_all: bool, formats: tuple[str, ...], skip_formats: Sequence[str] | Set[str],
    expected: tuple[type[_FirstFormat], ...], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''Skipped IDs and aliases MUST prevent matching, including for fallbacks and explicitly included formats.'''
    monkeypatch.setattr(_FirstFormat, 'META', _FormatMeta(
        name='First', id='compound-test-first', aliases=frozenset({'first-alias'}), file_extensions=frozenset({'.test'}),
    ))
    monkeypatch.setattr(_FallbackFormat, 'META', _FormatMeta(
        name='Fallback', id='compound-test-fallback', aliases=frozenset({'fallback-alias'}),
        file_extensions=frozenset({'.test'}), fallback=True,
    ))
    checked = []

    def match(cls: type[_FirstFormat], file: Path | FileObjectInfo) -> FormatMatch:
        checked.append(cls)
        return FormatMatch.UNDETECTABLE

    monkeypatch.setattr(_FirstFormat, '_match_format', classmethod(match))
    registry = LiteAutodetectionRegistry[_FirstFormat]() if lite else AutodetectionRegistry[_FirstFormat, _FormatMeta]()
    registry.register(_FirstFormat)
    registry.register(_FallbackFormat)

    results = registry.detect_format(tmp_path / 'source.test', formats=formats, skip_formats=skip_formats, return_all=return_all)

    assert tuple(checked) == expected
    assert tuple(results) == tuple((fmt, FormatMatch.UNDETECTABLE) for fmt in expected)


def test_detect_format_ignore_extensions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''detect_format() MUST forward ignore_extensions=True to match() and file_match().'''
    seen: list[bool] = []

    def match(cls: type[_FirstFormat], file: Path | FileObjectInfo, *, ignore_extensions: bool = False) -> FormatMatch:
        seen.append(ignore_extensions)
        return FormatMatch.STRUCTURE_MATCH if ignore_extensions else FormatMatch.NO_MATCH

    monkeypatch.setattr(_FirstFormat, '_match_format', classmethod(match))
    registry = LiteAutodetectionRegistry[_FirstFormat]()
    registry.register(_FirstFormat)

    assert registry.detect_format(tmp_path / 'source.other') == []
    assert registry.detect_format(tmp_path / 'source.other', ignore_extensions=True) == [(_FirstFormat, FormatMatch.STRUCTURE_MATCH)]
    assert seen == [False, True]


def test_resolve_format_ids() -> None:
    from frit.core.registry import FORMAT_REGISTRY
    assert FORMAT_REGISTRY.resolve('nes') == 'nintendo-entertainment-system'
    assert FORMAT_REGISTRY.resolve('nintendo-entertainment-system') == 'nintendo-entertainment-system'
    with pytest.raises(KeyError):
        FORMAT_REGISTRY.resolve('missing-format')


def test_compound_info() -> None:
    compound = CompoundFormat(
        meta=_FormatMeta, name='Compound', id='compound-test', formats=(_FirstFormat, _SecondFormat),
    )
    assert compound.info == {
        'name': 'Compound', 'id': 'compound-test',
        'aliases': frozenset(), 'file_extensions': frozenset({'.test'}),
    }


class _RecordingManager(PluginManager):
    '''Plugin manager that records the kinds of plugins it was asked to load.'''
    __slots__ = ('requests',)

    def __init__(self: Self) -> None:
        super().__init__()
        self.requests: list[tuple[PluginKind, ...]] = []

    def load_plugins(self: Self, *kinds: PluginKind) -> None:
        self.requests.append(kinds)
        super().load_plugins(*kinds)


_REGISTRY_READS: Final = frozendict({
    'len': lambda r, p: len(r),
    'iter': lambda r, p: list(r),
    'contains': lambda r, p: 'compound-test-first' in r,
    'getitem': lambda r, p: r['compound-test-first'],
    'extensions': lambda r, p: r.extensions,
    'formats': lambda r, p: r.formats,
    'compound': lambda r, p: r.compound,
    'aliases': lambda r, p: r.aliases,
    'resolve': lambda r, p: r.resolve('compound-test-first'),
    'extension_match': lambda r, p: r.extension_match('a.test'),
    'normalize_excluded': lambda r, p: r.normalize_excluded(()),
    'detect_format': lambda r, p: r.detect_format(p / 'source.test'),
})


@pytest.mark.parametrize('registry_type', (AutodetectionRegistry, LiteAutodetectionRegistry))
@pytest.mark.parametrize('read', tuple(_REGISTRY_READS))
def test_registry_reads_load_plugins(
    registry_type: type[AutodetectionRegistry[Any, Any] | LiteAutodetectionRegistry[Any]], read: str, tmp_path: Path,
) -> None:
    '''Every read of a registry with a plugin kind MUST load the plugins of that kind from its plugin manager.'''
    manager = _RecordingManager()
    registry = registry_type(plugin_kind=PluginKind.PATCH, plugin_manager=manager)
    registry.register(_FirstFormat)
    assert manager.requests == []

    _REGISTRY_READS[read](registry, tmp_path)

    assert manager.requests and set(manager.requests) == {(PluginKind.PATCH,)}


@pytest.mark.parametrize('read', tuple(_REGISTRY_READS))
def test_registry_without_plugins(read: str, tmp_path: Path) -> None:
    '''A registry without a plugin kind or plugin manager, or whose manager is shut down, MUST NOT load plugins.'''
    manager = _RecordingManager()
    closed = _RecordingManager()
    closed.shutdown()
    registries: tuple[LiteAutodetectionRegistry[_FirstFormat], ...] = (
        LiteAutodetectionRegistry(plugin_manager=manager),
        LiteAutodetectionRegistry(plugin_kind=PluginKind.ROM, plugin_manager=None),
        LiteAutodetectionRegistry(plugin_kind=PluginKind.ROM, plugin_manager=closed),
    )

    for registry in registries:
        registry.register(_FirstFormat)
        _REGISTRY_READS[read](registry, tmp_path)

    assert manager.requests == []
    assert closed.requests == []


@pytest.mark.parametrize('registry_type', (AutodetectionRegistry, LiteAutodetectionRegistry))
def test_registry_init(registry_type: type[AutodetectionRegistry[Any, Any] | LiteAutodetectionRegistry[Any]]) -> None:
    '''init() MUST load the plugins of the registry and work out its views, which later reads MUST reuse.'''
    manager = _RecordingManager()
    registry = registry_type(plugin_kind=PluginKind.PATCH, plugin_manager=manager)
    registry.register(_FirstFormat)

    registry.init()

    assert set(manager.requests) == {(PluginKind.PATCH,)}
    view = registry._current()
    assert view.formats == {'compound-test-first': _FirstFormat}
    assert registry.formats is view.formats
    assert registry.extensions is view.extensions
    assert registry.aliases is view.aliases
    assert registry.compound is view.compound
    assert registry._current() is view


def test_registry_views_worked_out_on_read(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Registering formats MUST NOT work out the views of a registry, which MUST be kept until the registered formats change.'''
    from frit.core.types.format import _RegistryBase

    builds = 0
    build = _RegistryBase._build

    def counting_build(self: Any) -> Any:
        nonlocal builds
        builds += 1
        return build(self)

    monkeypatch.setattr(_RegistryBase, '_build', counting_build)
    registry: LiteAutodetectionRegistry[_FirstFormat] = LiteAutodetectionRegistry(plugin_manager=None)
    owner = object()
    registry.register(_FirstFormat)
    registry.register(_AliasedFormat)
    registry.register(_FirstFormat, owner=owner)

    assert builds == 0

    formats = registry.formats

    assert formats == {'compound-test-first': _FirstFormat, 'compound-test-aliased': _AliasedFormat}
    assert registry.extensions == {'.test': (_FirstFormat, _AliasedFormat)}
    assert registry.extension_match('a.test')
    assert registry._detection_order() == [_FirstFormat, _AliasedFormat]
    assert builds == 1

    # Changing only the owners of a registration does not change the views.
    registry.unregister(_FirstFormat, owner=owner)

    assert registry.formats is formats
    assert builds == 1

    registry.unregister(_AliasedFormat)
    registry.register(_AliasClashFormat)

    assert builds == 1
    assert registry.formats == {'compound-test-first': _FirstFormat, 'compound-test-clash': _AliasClashFormat}
    assert builds == 2


def test_registry_empty_extension_match() -> None:
    '''extension_match() MUST return False for a registry without formats.'''
    registry: LiteAutodetectionRegistry[_FirstFormat] = LiteAutodetectionRegistry(plugin_manager=None)

    assert not registry.extension_match('a.test')


def test_registry_default_manager() -> None:
    '''Registries MUST default to PLUGIN_MANAGER, and the attached manager MUST be replaceable.'''
    registry: LiteAutodetectionRegistry[_FirstFormat] = LiteAutodetectionRegistry(plugin_kind=PluginKind.ROM)
    assert registry.plugin_manager is PLUGIN_MANAGER
    assert registry.plugin_kind is PluginKind.ROM

    manager = _RecordingManager()
    registry.plugin_manager = manager
    len(registry)

    assert manager.requests == [(PluginKind.ROM,)]


def test_global_registries() -> None:
    '''The global registries MUST load plugins of their respective kinds from PLUGIN_MANAGER by default.'''
    assert FORMAT_REGISTRY.plugin_kind is PluginKind.ROM
    assert PATCH_REGISTRY.plugin_kind is PluginKind.PATCH
    assert CONTAINER_REGISTRY.plugin_kind is PluginKind.CONTAINER

    for registry in (FORMAT_REGISTRY, PATCH_REGISTRY, CONTAINER_REGISTRY):
        assert registry.plugin_manager is PLUGIN_MANAGER


class _PluginFormat(
    FormatBase, meta=_FormatMeta, name='Plugin Format', id='plugin-test', file_extensions=frozenset({'.plug'}),
    aliases=frozenset({'plugin-test-alias'}),
):
    __slots__ = ()

    @classmethod
    def _match_format(cls: type[_PluginFormat], file: Path | FileObjectInfo) -> FormatMatch:
        return FormatMatch.NO_MATCH


class _RegisteringPlugin(FritPlugin, name='Registering Plugin'):
    '''Patch plugin that registers _PluginFormat with the registry in REGISTRY when loaded.'''
    __slots__ = ()

    REGISTRY: ClassVar[LiteAutodetectionRegistry[Any] | None] = None

    @property
    def plugin_provides_patch_formats(self: Self) -> bool:
        return True

    def plugin_load(self: Self) -> None:
        assert self.REGISTRY is not None
        assert 'plugin-test' not in self.REGISTRY
        self.REGISTRY.register(_PluginFormat)


def test_registry_plugin_registration(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Formats registered by a plugin while it loads MUST be available from the read that loaded it.'''
    manager = PluginManager()
    registry: LiteAutodetectionRegistry[Any] = LiteAutodetectionRegistry(plugin_kind=PluginKind.PATCH, plugin_manager=manager)
    monkeypatch.setattr(_RegisteringPlugin, 'REGISTRY', registry)
    module = ModuleType('_frit_test_registry_plugins')
    vars(module).update(
        FRIT_PLUGIN_API_MIN_VERSION=PLUGIN_API_VERSION,
        FRIT_PLUGINS={'registering': _RegisteringPlugin},
        FRIT_PLUGIN_VERSION='1.0',
        FRIT_PLUGIN_MODULE_NAME='Test Plugins',
    )
    monkeypatch.setitem(sys.modules, module.__name__, module)
    manager.load_plugin_module(module.__name__)

    assert registry['plugin-test'] is _PluginFormat
    assert [i.state for i in manager.plugins()] == [PluginState.LOADED]


def test_normalize_excluded(caplog: pytest.LogCaptureFixture) -> None:
    '''Excluded IDs MUST be matched ignoring case against IDs and aliases, keep their order, and unknown IDs MUST be warned about and dropped.'''
    caplog.set_level(logging.WARNING)
    registry: AutodetectionRegistry[Any, Any] = AutodetectionRegistry(plugin_kind=PluginKind.ROM, plugin_manager=None)
    registry.register(_FirstFormat)
    registry.register(_PluginFormat)
    registry.register(CompoundFormat(meta=_FormatMeta, name='Compound', id='compound-test', formats=(_FirstFormat, _SecondFormat)))

    result = registry.normalize_excluded(['PLUGIN-TEST-ALIAS', 'bogus', 'Compound-Test', 'compound-test-FIRST', 'Other'])

    assert result == ('plugin-test-alias', 'compound-test', 'compound-test-first')
    assert [r.getMessage() for r in caplog.records if r.levelname == 'WARNING'] == [
        'Ignoring unknown excluded rom format IDs: bogus, Other',
    ]


def test_normalize_excluded_no_kind(caplog: pytest.LogCaptureFixture) -> None:
    '''Unknown excluded IDs MUST be warned about without naming a kind when the registry has none.'''
    caplog.set_level(logging.WARNING)
    registry: LiteAutodetectionRegistry[Any] = LiteAutodetectionRegistry()

    assert registry.normalize_excluded(('x',)) == ()
    assert [r.getMessage() for r in caplog.records if r.levelname == 'WARNING'] == ['Ignoring unknown excluded format IDs: x']


def test_registry_empty_warning(caplog: pytest.LogCaptureFixture) -> None:
    '''A registry holding only required formats once its plugins are loaded MUST warn once.'''
    caplog.set_level(logging.WARNING)
    registry: LiteAutodetectionRegistry[Any] = LiteAutodetectionRegistry(plugin_kind=PluginKind.DAT, plugin_manager=PluginManager())
    registry.register(_FirstFormat, required=True)
    registry.register(_FirstFormat)

    len(registry)
    len(registry)

    assert [r.getMessage() for r in caplog.records if r.levelname == 'WARNING'] == [
        'No dat formats are available, as no plugins providing them were loaded.',
    ]


@pytest.mark.parametrize('registry_type', (AutodetectionRegistry, LiteAutodetectionRegistry))
def test_registry_not_empty(caplog: pytest.LogCaptureFixture, registry_type: type[Any]) -> None:
    '''A registry holding formats that are not required MUST NOT warn about being empty.'''
    caplog.set_level(logging.WARNING)
    registry = registry_type(plugin_kind=PluginKind.ROM, plugin_manager=PluginManager())
    registry.register(_FirstFormat, required=True)
    registry.register(_SecondFormat)

    len(registry)

    assert [r for r in caplog.records if r.levelname == 'WARNING'] == []


def test_registry_empty_without_plugins(caplog: pytest.LogCaptureFixture) -> None:
    '''A registry that does not load plugins MUST NOT warn about being empty.'''
    caplog.set_level(logging.WARNING)
    registry: LiteAutodetectionRegistry[Any] = LiteAutodetectionRegistry(plugin_kind=PluginKind.ROM, plugin_manager=None)

    len(registry)

    assert [r for r in caplog.records if r.levelname == 'WARNING'] == []


class _AliasedFormat(
    _FirstFormat, meta=_FormatMeta, name='Aliased', id='compound-test-aliased', aliases=frozenset({'aliased'}),
    file_extensions=frozenset({'.test'}),
):
    __slots__ = ()


@pytest.mark.parametrize('lite', (False, True))
def test_unregister(lite: bool) -> None:
    '''Unregistering MUST remove a format and its aliases, by format or by ID, and only for the owner that registered it.'''
    registry = LiteAutodetectionRegistry[_FirstFormat]() if lite else AutodetectionRegistry[_FirstFormat, _FormatMeta]()
    owner = object()
    registry.register(_AliasedFormat, owner=owner)
    registry.register(_FirstFormat)

    with pytest.raises(KeyError):
        registry.unregister(_AliasedFormat)

    with pytest.raises(KeyError):
        registry.unregister('missing', owner=owner)

    registry.unregister('compound-test-aliased', owner=owner)

    assert 'aliased' not in registry
    assert 'compound-test-aliased' not in registry

    registry.unregister(_FirstFormat)

    assert len(registry) == 0

    with pytest.raises(KeyError):
        registry.unregister(_FirstFormat)


def test_unregister_shared_owners() -> None:
    '''A format registered by several owners MUST stay registered until the last of them unregisters it.'''
    registry: LiteAutodetectionRegistry[_FirstFormat] = LiteAutodetectionRegistry()
    first, second = object(), object()
    registry.register(_FirstFormat, owner=first)
    registry.register(_FirstFormat, owner=second)
    registry.register(_FirstFormat, owner=second)
    generation = registry.generation

    registry.unregister(_FirstFormat, owner=second)

    assert registry['compound-test-first'] is _FirstFormat
    assert registry.generation == generation
    assert registry.registrations(first) == ('compound-test-first',)
    assert registry.registrations(second) == ()

    registry.unregister(_FirstFormat, owner=first)

    assert 'compound-test-first' not in registry
    assert registry.generation > generation


def test_unregister_restores_shadowed() -> None:
    '''Unregistering a format MUST make the format it was shadowing active again.'''
    registry: LiteAutodetectionRegistry[_FirstFormat] = LiteAutodetectionRegistry()
    owner = object()
    registry.register(_FirstFormat)
    registry.register(_DuplicateFormat, owner=owner)

    assert registry['compound-test-first'] is _DuplicateFormat

    registry.unregister(_DuplicateFormat, owner=owner)

    assert registry['compound-test-first'] is _FirstFormat


def test_unregister_required() -> None:
    '''Required formats MUST NOT be unregistered, but extra owners of them MAY be removed.'''
    registry: LiteAutodetectionRegistry[_FirstFormat] = LiteAutodetectionRegistry()
    owner = object()
    registry.register(_FirstFormat, required=True)
    registry.register(_FirstFormat, owner=owner)

    registry.unregister(_FirstFormat, owner=owner)

    with pytest.raises(FormatConflict):
        registry.unregister(_FirstFormat)

    assert registry['compound-test-first'] is _FirstFormat


def test_unregister_compound_member() -> None:
    '''A member of an active compound format MUST NOT be unregistered while the compound format is registered.'''
    registry: AutodetectionRegistry[_FirstFormat, _FormatMeta] = AutodetectionRegistry()
    compound: CompoundFormat[_FirstFormat, _FormatMeta] = CompoundFormat(
        meta=_FormatMeta, name='Compound', id='compound-test', formats=(_FirstFormat, _SecondFormat),
    )
    owner = object()
    registry.register(_FirstFormat, owner=owner)
    registry.register(_SecondFormat, owner=owner)
    registry.register(compound, owner=owner)

    with pytest.raises(FormatConflict):
        registry.unregister(_FirstFormat, owner=owner)

    assert registry.registrations(owner) == ('compound-test-first', 'compound-test-second', 'compound-test')
    assert registry.unregister_owner(owner) == ('compound-test', 'compound-test-second', 'compound-test-first')
    assert len(registry) == 0
    assert registry.unregister_owner(owner) == ()


def test_unregister_shadowed_compound_member() -> None:
    '''A member of a shadowed compound format MUST be unregistered like any other format.'''
    registry: AutodetectionRegistry[_FirstFormat, _FormatMeta] = AutodetectionRegistry()
    compound: CompoundFormat[_FirstFormat, _FormatMeta] = CompoundFormat(
        meta=_FormatMeta, name='Compound', id='compound-test-first', formats=(_SecondFormat,),
        priority=_FirstFormat.META.priority + 1,
    )
    registry.register(_FirstFormat)
    registry.register(_SecondFormat)
    registry.register(compound)

    registry.unregister(_SecondFormat)

    assert registry['compound-test-first'] is _FirstFormat
    assert 'compound-test-second' not in registry


def test_unregister_owner_compound_first() -> None:
    '''unregister_owner() MUST remove compound formats before their members, even when they were registered first.'''
    registry: AutodetectionRegistry[_FirstFormat, _FormatMeta] = AutodetectionRegistry()
    compound: CompoundFormat[_FirstFormat, _FormatMeta] = CompoundFormat(
        meta=_FormatMeta, name='Compound', id='compound-test', formats=(_FirstFormat, _SecondFormat),
    )
    owner = object()
    registry.register(compound, owner=owner)
    registry.register(_FirstFormat, owner=owner)
    registry.register(_SecondFormat, owner=owner)

    assert registry.unregister_owner(owner) == ('compound-test', 'compound-test-second', 'compound-test-first')
    assert len(registry) == 0


def test_unregister_owner_conflict() -> None:
    '''unregister_owner() MUST remove what it can, and then raise the first conflict.'''
    registry: AutodetectionRegistry[_FirstFormat, _FormatMeta] = AutodetectionRegistry()
    compound: CompoundFormat[_FirstFormat, _FormatMeta] = CompoundFormat(
        meta=_FormatMeta, name='Compound', id='compound-test', formats=(_FirstFormat,),
    )
    owner = object()
    registry.register(_FirstFormat, owner=owner)
    registry.register(_SecondFormat, owner=owner)
    registry.register(_AliasedFormat, required=True, owner=owner)
    registry.register(compound)

    with pytest.raises(FormatConflict, match='compound-test-aliased'):
        registry.unregister_owner(owner)

    assert set(registry) == {'compound-test-first', 'compound-test-aliased', 'compound-test'}


def test_registry_empty_warning_repeats(caplog: pytest.LogCaptureFixture) -> None:
    '''A registry MUST warn again when unregistering leaves it holding only required formats.'''
    caplog.set_level(logging.WARNING)
    registry: LiteAutodetectionRegistry[Any] = LiteAutodetectionRegistry(plugin_kind=PluginKind.DAT, plugin_manager=PluginManager())
    registry.register(_FirstFormat, required=True)
    len(registry)
    registry.register(_SecondFormat)
    len(registry)
    registry.unregister(_SecondFormat)
    len(registry)

    assert [r.getMessage() for r in caplog.records if r.levelname == 'WARNING'] == [
        'No dat formats are available, as no plugins providing them were loaded.',
    ] * 2


class _AliasClashFormat(
    _FirstFormat, meta=_FormatMeta, name='Alias Clash', id='compound-test-clash', aliases=frozenset({'aliased'}),
    file_extensions=frozenset({'.test'}), priority=50,
):
    __slots__ = ()


class _IDClashFormat(
    _FirstFormat, meta=_FormatMeta, name='ID Clash', id='aliased', file_extensions=frozenset({'.test'}), priority=600,
):
    __slots__ = ()


def test_alias_shadowing(caplog: pytest.LogCaptureFixture) -> None:
    '''Aliases MUST be resolved by priority like IDs, and removing a shadowed claim MUST NOT change anything.'''
    caplog.set_level(logging.INFO)
    registry: LiteAutodetectionRegistry[_FirstFormat] = LiteAutodetectionRegistry()
    registry.register(_AliasedFormat)
    registry.init()
    registry.register(_AliasClashFormat)
    registry.register(_IDClashFormat)

    assert registry['aliased'] is _AliasClashFormat
    assert registry['compound-test-aliased'] is _AliasedFormat
    assert registry.aliases == {'aliased': 'compound-test-clash'}
    assert _info(caplog) == [
        f'Format alias aliased of compound-test-aliased ({__name__}._AliasedFormat) is now shadowed by higher-priority format '
        f'compound-test-clash ({__name__}._AliasClashFormat)',
        f'Format aliased ({__name__}._IDClashFormat) is shadowed by higher-priority format compound-test-clash ({__name__}._AliasClashFormat)',
    ]

    caplog.clear()
    registry.unregister(_AliasClashFormat)
    generation = registry.generation
    registry.unregister(_IDClashFormat)

    assert registry['aliased'] is _AliasedFormat
    assert registry.generation == generation
    assert _info(caplog) == []

    registry.register(_AliasClashFormat)
    registry.init()

    assert _info(caplog) == [
        f'Format alias aliased of compound-test-aliased ({__name__}._AliasedFormat) is now shadowed by higher-priority format '
        f'compound-test-clash ({__name__}._AliasClashFormat)',
    ]


def test_alias_shadowed_on_registration(caplog: pytest.LogCaptureFixture) -> None:
    '''An alias of a newly registered format that is claimed by a higher-priority format MUST be reported.'''
    caplog.set_level(logging.INFO)
    registry: LiteAutodetectionRegistry[_FirstFormat] = LiteAutodetectionRegistry()
    registry.register(_AliasClashFormat)
    registry.register(_AliasedFormat)

    assert registry['aliased'] is _AliasClashFormat
    assert _info(caplog) == [
        f'Format alias aliased of compound-test-aliased ({__name__}._AliasedFormat) is shadowed by higher-priority format '
        f'compound-test-clash ({__name__}._AliasClashFormat)',
    ]


def test_registry_concurrent_read_write(tmp_path: Path) -> None:
    '''Concurrent registry reads MUST NOT raise or see torn state while formats are registered and unregistered.'''
    from threading import Barrier, Event, Thread

    sample = tmp_path / 'sample.test'
    sample.write_bytes(b'data')

    for registry_cls in (AutodetectionRegistry, LiteAutodetectionRegistry):
        registry: Any = registry_cls(plugin_manager=None)
        registry.register(_FirstFormat)
        stop = Event()
        barrier = Barrier(3)
        errors: list[BaseException] = []

        def writer(reg: Any = registry) -> None:
            barrier.wait()
            try:
                for _ in range(100):
                    reg.register(_AliasedFormat)
                    reg.register(_AliasClashFormat)
                    reg.unregister(_AliasClashFormat)
                    reg.unregister(_AliasedFormat)
            except BaseException as exc:
                errors.append(exc)
            finally:
                stop.set()

        def reader(reg: Any = registry) -> None:
            barrier.wait()
            try:
                while not stop.is_set():
                    len(reg)
                    tuple(reg)
                    _ = reg.formats
                    _ = reg.aliases
                    _ = reg.extensions
                    _ = reg.generation
                    _ = reg.priority(_AliasedFormat)
                    _ = 'aliased' in reg
                    reg.detect_format(sample)
                    try:
                        resolved = reg.resolve('aliased')
                        assert resolved in ('compound-test-aliased', 'compound-test-clash')
                    except KeyError:
                        pass
                    try:
                        fmt = reg['aliased']
                        assert fmt in (_AliasedFormat, _AliasClashFormat)
                    except KeyError:
                        pass
            except BaseException as exc:
                errors.append(exc)

        threads = [Thread(target=writer), Thread(target=reader), Thread(target=reader)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        assert errors == []

    # Also exercise re-assigning the same plugin_manager (no-op branch) and switching managers.
    manager1 = PluginManager()
    manager2 = PluginManager()
    reg_pm: LiteAutodetectionRegistry[_FirstFormat] = LiteAutodetectionRegistry(plugin_manager=manager1)
    reg_pm.plugin_manager = manager1
    reg_pm.plugin_manager = manager2
    reg_pm.plugin_manager = None
    assert reg_pm.plugin_manager is None


def test_file_match_cache_concurrent_eviction(tmp_path: Path) -> None:
    '''FormatBase.file_match() MUST NOT raise KeyError when _MATCH_CACHE is evicted concurrently.'''
    from threading import Barrier, Event, Thread

    sample = tmp_path / 'sample.test'
    sample.write_bytes(b'data')
    expected = _FirstFormat.file_match(sample)
    stop = Event()
    barrier = Barrier(3)
    errors: list[BaseException] = []

    def clear_loop() -> None:
        barrier.wait()
        try:
            for _ in range(200):
                _FirstFormat._MATCH_CACHE.clear()
        except BaseException as exc:
            errors.append(exc)
        finally:
            stop.set()

    def match_loop() -> None:
        barrier.wait()
        try:
            while not stop.is_set():
                assert _FirstFormat.file_match(sample) == expected
        except BaseException as exc:
            errors.append(exc)

    threads = [Thread(target=clear_loop), Thread(target=match_loop), Thread(target=match_loop)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert errors == []


@pytest.mark.parametrize('ordinary, priority, expected', (
    (FormatMatch.POSSIBLE_MATCH, 9998, ()),
    (FormatMatch.NO_MATCH, 9998, (_SecondFormat,)),
    (FormatMatch.POSSIBLE_MATCH, 9999, (_FirstFormat, _SecondFormat)),
))
def test_last_resort_detection(
    ordinary: FormatMatch, priority: int, expected: tuple[type[_FirstFormat], ...], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''Final-tier formats MUST only be checked when enabled and no earlier tier matched, including with return_all.'''
    monkeypatch.setattr(_FirstFormat, 'MATCH', ordinary)
    monkeypatch.setattr(_SecondFormat, 'MATCH', FormatMatch.FULL_MATCH)
    registry = LiteAutodetectionRegistry[_FirstFormat]()
    registry.register(_FirstFormat, priority=priority)
    registry.register(_SecondFormat, priority=9999)
    source = tmp_path / 'source.test'
    source.touch()

    assert all(fmt is not _SecondFormat for fmt, _ in registry.detect_format(source, return_all=True))
    assert {fmt for fmt, _ in registry.detect_format(source, return_all=True, last_resort=True) if registry.priority(fmt) == 9999} == set(expected)
    assert registry.detect_format(source, formats=(_SecondFormat.META.id,)) == [(_SecondFormat, FormatMatch.FULL_MATCH)]


@pytest.mark.parametrize('return_all', (False, True))
def test_explicit_last_resort_is_checked_after_earlier_match(
    return_all: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''Explicit final-tier matches MUST be checked even when an earlier format fully matches.'''
    checked: list[Path | FileObjectInfo] = []

    def final(file: Path | FileObjectInfo) -> FormatMatch:
        checked.append(file)
        return FormatMatch.FULL_MATCH

    monkeypatch.setattr(_FirstFormat, 'MATCH', FormatMatch.FULL_MATCH)
    monkeypatch.setattr(_SecondFormat, '_match_format', staticmethod(final))
    registry = LiteAutodetectionRegistry[_FirstFormat]()
    registry.register(_FirstFormat, priority=9998)
    registry.register(_SecondFormat, priority=9999)
    source = tmp_path / 'source.test'
    source.touch()

    results = registry.detect_format(source, formats=(_FirstFormat.META.id, _SecondFormat.META.id), return_all=return_all)
    assert checked == [source]
    assert results == (
        [(_FirstFormat, FormatMatch.FULL_MATCH), (_SecondFormat, FormatMatch.FULL_MATCH)]
        if return_all else [(_FirstFormat, FormatMatch.FULL_MATCH)]
    )


def test_format_constraints() -> None:
    '''Format classes MUST opt into absent extensions, and the registry MUST enforce its priority limit.'''
    with pytest.raises(ValueError, match='file_extensions must be defined'):
        class Missing(_FirstFormat, meta=_FormatMeta, name='Missing extensions', id='missing-extensions'):
            __slots__ = ()

    with pytest.raises(ValueError, match='file_extensions must be empty'):
        class Conflicting(
            _FirstFormat, meta=_FormatMeta, name='Conflicting extensions', id='conflicting-extensions',
            any_extension=True, file_extensions=frozenset({'.test'}),
        ):
            __slots__ = ()

    class TooLate(_FirstFormat, meta=_FormatMeta, name='Too late', id='too-late', any_extension=True, priority=10000):
        __slots__ = ()

    registry = LiteAutodetectionRegistry[_FirstFormat]()
    with pytest.raises(ValueError, match='at most 9999'):
        registry.register(TooLate)
    with pytest.raises(ValueError, match='at most 9999'):
        registry.register(_FirstFormat, priority=10000)
