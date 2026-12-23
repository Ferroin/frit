# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Integration tests for plugin-owned filename parsing mechanisms.'''

import re

from typing import TYPE_CHECKING
lazy import sys

lazy from concurrent.futures import ThreadPoolExecutor
lazy from types import ModuleType

import pytest

import frit.core.file.naming as naming

from frit.core.file.naming import NameInfo, NameInfoRegistry
from frit.core.plugin import FritPlugin, PluginKind, PluginManager
lazy from frit.core.plugin import PLUGIN_API_VERSION, PluginState, format_plugin

if TYPE_CHECKING:
    from collections.abc import Iterator
    from typing import Self


class _Short(NameInfo, id='short', priority=10, regex=re.compile(r'(?P<title>.+)')):
    __slots__ = ()


class _Detailed(NameInfo, id='detailed', priority=20, regex=re.compile(r'(?P<title>.+) \((?P<region>.+)\)')):
    __slots__ = ()


class _Custom(NameInfo, id='custom'):
    '''An invented separator convention independent of regular expressions.'''
    __slots__ = ()

    def _parse_fields(self: Self, name: str) -> dict[str, str]:
        title, separator, region = name.partition('|')
        if not separator:
            raise ValueError('Missing separator')
        return {'title': title, 'region': region}


@pytest.fixture
def manager() -> Iterator[PluginManager]:
    instance = PluginManager()
    yield instance
    instance.shutdown()


def _types(results: tuple[NameInfo, ...]) -> tuple[type[NameInfo], ...]:
    return tuple(type(x) for x in results)


def test_all_matches_by_priority() -> None:
    '''Every matching parser MUST be reported, ordered by priority, even when a later one extracts more fields.'''
    registry = NameInfoRegistry()
    registry.register(_Detailed)
    registry.register(_Short)
    results = registry.parse_names('Example (USA)')
    assert _types(results) == (_Short, _Detailed)
    assert results[0].fields == frozenset({'title'})
    assert results[1].fields == frozenset({'title', 'region'})
    # An explicit parser remains selectable regardless of priority.
    assert isinstance(registry.parse_name('Example (USA)', 'detailed'), _Detailed)


@pytest.mark.parametrize('reverse', (False, True))
def test_equal_priority_order(reverse: bool) -> None:
    '''Parsers with the same priority MUST be reported by ID, regardless of registration order.'''
    class _Other(NameInfo, id='other', regex=re.compile(r'(?P<title>.+)')):
        __slots__ = ()

    registry = NameInfoRegistry()
    formats = (_Short, _Detailed, _Other)

    for fmt in reversed(formats) if reverse else formats:
        registry.register(fmt, priority=20)

    assert _types(registry.parse_names('Example (USA)')) == (_Detailed, _Other, _Short)
    assert _types(registry.parse_names('Example')) == (_Other, _Short)


def test_name_format_priority_limit() -> None:
    '''Direct registration MUST enforce the same priority cap as plugin configuration.'''
    class TooLate(NameInfo, id='too-late', priority=10000):
        __slots__ = ()

    registry = NameInfoRegistry()
    with pytest.raises(ValueError, match='at most 9999'):
        registry.register(TooLate)
    with pytest.raises(ValueError, match='at most 9999'):
        registry.register(_Short, priority=10000)
    assert len(registry) == 0

    registry.register(_Short, priority=9999)
    assert registry.parse_name('Example', 'short') is not None


def test_nonmatches_left_out() -> None:
    '''Parsers that do not match MUST be left out of the results.'''
    registry = NameInfoRegistry()
    registry.register(_Detailed, priority=10)
    registry.register(_Short, priority=20)
    assert _types(registry.parse_names('Example')) == (_Short,)
    assert registry.parse_names('') == ()
    assert registry.parse_name('', 'short') is None
    assert registry.parse_name('Example', 'missing') is None
    assert NameInfoRegistry().parse_names('Example') == ()


def test_custom_mechanism_and_definition_isolation() -> None:
    registry = NameInfoRegistry()
    assert 'custom' not in naming.REGISTRY
    assert len(registry) == 0
    registry.register(_Custom)
    (result,) = registry.parse_names('Example|USA')
    assert result.info == {'title': 'Example', 'region': 'USA', 'filename_format': 'custom'}
    assert result.name == 'Example|USA'
    assert len(result) == 2
    assert 'title' in result
    assert dict(result) == {'title': 'Example', 'region': 'USA'}
    assert '_Custom' in repr(result)
    assert registry.parse_names('Example') == ()


def test_missing_mechanism_propagates() -> None:
    class _Missing(NameInfo, id='missing'):
        __slots__ = ()

    registry = NameInfoRegistry()
    registry.register(_Missing)
    with pytest.raises(NotImplementedError, match='_parse_fields'):
        registry.parse_names('Example')
    with pytest.raises(NotImplementedError, match='_parse_fields'):
        registry.parse_name('Example', 'missing')


def test_duplicate_ids_and_owner_cleanup() -> None:
    class _Replacement(NameInfo, id='short', regex=re.compile(r'(?P<title>.+)')):
        __slots__ = ()

    registry = NameInfoRegistry()
    first, second = object(), object()
    registry.register(_Short, owner=first)
    registry.register(_Replacement, owner=second, priority=5)
    assert len(registry) == 1
    assert registry['short'] is _Replacement
    with pytest.raises(ValueError, match='Duplicate name format ID'):
        registry.register(_Replacement, owner=first, priority=5)
    assert registry.unregister_owner(second) == ('short',)
    assert registry['short'] is _Short
    registry.register(_Detailed, owner=first)
    assert registry.unregister_owner(first) == ('detailed', 'short')
    assert registry.unregister_owner(first) == ()
    assert tuple(registry) == ()


@pytest.mark.parametrize('priority', (True, '10', 1.5))
def test_invalid_priority(priority: object) -> None:
    # Exercise the untyped plugin boundary with invalid runtime data.
    from typing import cast
    with pytest.raises(TypeError, match='must be integers'):
        NameInfoRegistry().register(_Short, priority=cast(int, priority))


def test_builtin_lifecycle(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    registry = NameInfoRegistry(plugin_manager=manager)
    monkeypatch.setattr(naming, 'REGISTRY', registry)
    manager.add_default_module(naming.__name__)
    manager.load_plugin_module(naming.__name__, config={'nointro': {'priorities': {'no-intro': 10}}}, exclude=('tosec',))
    assert all(info.state is PluginState.UNLOADED for info in manager.plugins())
    assert _types(registry.parse_names('Example (USA)')) == (naming.nointro.NoIntroInfo, naming.redump.ReDumpInfo)
    assert set(registry) == {'no-intro', 'redump'}
    manager.unload_plugin(naming.__name__, 'nointro')
    assert set(registry) == {'redump'}
    manager.reload_plugin(naming.__name__, 'nointro', {'priorities': {'no-intro': 600}})
    assert _types(registry.parse_names('Example (USA)')) == (naming.redump.ReDumpInfo, naming.nointro.NoIntroInfo)
    manager.reload_plugin(naming.__name__, 'nointro', {'priorities': {'no-intro': 10}})
    assert _types(registry.parse_names('Example (USA)')) == (naming.nointro.NoIntroInfo, naming.redump.ReDumpInfo)
    manager.unload_plugin_module(naming.__name__, disable=True)
    assert len(registry) == 0
    manager.enable_module(naming.__name__)
    assert set(registry) == {'no-intro', 'redump', 'tosec'}
    manager.shutdown()
    assert registry.parse_names('Example (USA)') == ()


def test_builtin_default_disabled(monkeypatch: pytest.MonkeyPatch, manager: PluginManager) -> None:
    registry = NameInfoRegistry(plugin_manager=manager)
    monkeypatch.setattr(naming, 'REGISTRY', registry)
    manager.add_default_module(naming.__name__)
    manager.disable_module(naming.__name__)
    assert len(registry) == 0
    manager.enable_module(naming.__name__)
    assert len(registry) == 3


def _install[ConfigT](monkeypatch: pytest.MonkeyPatch, plugin: type[FritPlugin[ConfigT]], module_name: str) -> None:
    module = ModuleType(module_name)
    vars(module).update(
        FRIT_PLUGIN_API_MIN_VERSION=PLUGIN_API_VERSION, FRIT_PLUGIN_MODULE_NAME='Test naming', FRIT_PLUGIN_VERSION='1',
        FRIT_PLUGINS={'parser': plugin}, FORMATS=(_Custom,),
    )
    monkeypatch.setitem(sys.modules, module_name, module)


@pytest.mark.parametrize('fail', (False, True))
def test_custom_plugin_cleanup(monkeypatch: pytest.MonkeyPatch, manager: PluginManager, fail: bool) -> None:
    registry = NameInfoRegistry(plugin_manager=manager)

    class _Plugin(FritPlugin, name='Custom mechanism'):
        __slots__ = ()

        @property
        def plugin_provides_naming_formats(self: Self) -> bool:
            return True

        def plugin_load(self: Self) -> None:
            registry.register(_Custom, owner=self)
            if fail:
                raise RuntimeError('Failed after registration')

    module = '_frit_test_naming_custom'
    _install(monkeypatch, _Plugin, module)
    manager.load_plugin_module(module)
    assert len(registry) == (0 if fail else 1)
    assert manager.plugins()[0].state is (PluginState.FAILED if fail else PluginState.LOADED)
    manager.unload_plugin_module(module)
    assert len(registry) == 0


@pytest.mark.parametrize('priorities', ({}, {'custom': 3}, {'unknown': 3}))
def test_format_plugin_helper(monkeypatch: pytest.MonkeyPatch, manager: PluginManager, priorities: dict[str, int]) -> None:
    registry = NameInfoRegistry(plugin_manager=manager)
    module = '_frit_test_naming_helper'
    plugin = format_plugin('parser', module=module, name='Naming helper', kind=PluginKind.NAMING,
                           registry=lambda: registry, modules=(module,))
    _install(monkeypatch, plugin, module)
    manager.load_plugin_module(module, config={'parser': {'priorities': priorities}})
    if 'unknown' in priorities:
        assert len(registry) == 0
        assert manager.plugins()[0].state is PluginState.FAILED
    else:
        assert _types(registry.parse_names('Example|USA')) == (_Custom,)
        manager.reload_plugin(module, 'parser', {'priorities': {'custom': 4}})
        assert _types(registry.parse_names('Example|USA')) == (_Custom,)
        manager.unload_plugin(module, 'parser')
        assert len(registry) == 0


def test_manager_reassignment(manager: PluginManager) -> None:
    registry = NameInfoRegistry(plugin_manager=manager)
    registry.plugin_manager = None
    assert registry.plugin_manager is None
    # Shutdown of the old manager must not remove registrations after detaching.
    registry.register(_Short)
    manager.shutdown()
    assert registry['short'] is _Short


def test_concurrent_registry_snapshots() -> None:
    '''Reads and registration cleanup MUST safely run concurrently.'''
    registry = NameInfoRegistry()
    registry.register(_Short)

    def read() -> None:
        for _ in range(100):
            assert _types(registry.parse_names('Example')) == (_Short,)
            assert 'short' in tuple(registry)

    def mutate() -> None:
        owner = object()
        for _ in range(100):
            registry.register(_Detailed, owner=owner)
            registry.unregister_owner(owner)

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = (executor.submit(read), executor.submit(mutate))
        for future in futures:
            future.result()


def test_builtin_imports_are_lazy() -> None:
    from subprocess import run
    code = '''
import sys
import frit.core.file.naming as naming
implementations = tuple(f'frit.core.file.naming.{name}' for name in ('nointro', 'redump', 'tosec'))
assert all(name not in sys.modules for name in implementations)
assert len(naming.REGISTRY) == 3
assert all(name in sys.modules for name in implementations)
'''
    result = run((sys.executable, '-c', code), capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr
