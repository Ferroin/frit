# Copyright (c) 2026-2027 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the environment that cached ROM information depends on.'''

from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Self, cast
lazy import gc
lazy import sys

lazy from concurrent.futures import ThreadPoolExecutor
lazy from threading import Barrier, Lock, Thread, get_ident
lazy from types import ModuleType, SimpleNamespace

import pytest

from frit.core.plugin import FormatPlugin, FritPlugin, PluginKind, ROMInfoCacheAction
lazy from frit.core.file.container.zip import Zip
lazy from frit.core.file.expansion import get_max_expanded_size, set_max_expanded_size
lazy from frit.core.file.naming import REGISTRY as NAME_REGISTRY
lazy from frit.core.file.naming._base import NameInfoRegistry
lazy from frit.core.file.naming.nointro import NoIntroInfo
lazy from frit.core.file.naming.tosec import TOSECInfo
lazy from frit.core.file.patch.ips import IPSPatch
lazy from frit.core.formats.nintendo.nes import iNES
lazy from frit.core.plugin import PLUGIN_API_VERSION, FormatPluginConfig, PluginInfo, PluginManager, PluginRef, PluginState
lazy from frit.core.registry import ROMAutodetectionRegistry
lazy from frit.core.rom.cache import RecordEnvironment
lazy from frit.core.types.format import AutodetectionRegistry, LiteAutodetectionRegistry
lazy from frit.core.version import VERSION
lazy from frit.frontend._common import rom_environment as module
lazy from frit.frontend._common.rom_environment import Environment, current_environment

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from frit.core.rom.cache import RecordKind

_MODNAME: Final = '_frit_test_environment'


@dataclass(kw_only=True, frozen=True, slots=True)
class _FixedConfig:
    value: object = 0


@dataclass(kw_only=True, slots=True)
class _MutableConfig:
    value: object = 0


@dataclass(kw_only=True, frozen=True, slots=True, eq=False)
class _IdentityConfig:
    '''Configuration that can be hashed whatever its fields hold.'''
    value: object = 0


@dataclass(kw_only=True, frozen=True, slots=True)
class _IgnoringConfig:
    '''Configuration whose hash leaves out a field.'''
    value: object = field(default=0, compare=False)


class _Plugin(FritPlugin[_FixedConfig], name='Fixed', config=_FixedConfig):
    __slots__ = ()

    @property
    def plugin_provides_rom_formats(self: Self) -> bool:
        return True

    def plugin_load(self: Self) -> None:
        pass


class _MutablePlugin(_Plugin, name='Mutable', config=_MutableConfig):
    __slots__ = ()


class _IdentityPlugin(_Plugin, name='Identity', config=_IdentityConfig):
    __slots__ = ()


class _IgnoringPlugin(_Plugin, name='Ignoring', config=_IgnoringConfig):
    __slots__ = ()


class _BarePlugin(FritPlugin, name='Bare'):
    __slots__ = ()

    @property
    def plugin_provides_rom_formats(self: Self) -> bool:
        return True

    def plugin_load(self: Self) -> None:
        pass


class _NESPlugin(
    FormatPlugin, name='NES', kind=PluginKind.ROM, registry=lambda: module.FORMAT_REGISTRY, modules=('frit.core.formats.nintendo.nes',),
):
    __slots__ = ()


@pytest.fixture
def isolated(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    '''Give the module empty registries, and forget the kept environments before and after the test.'''
    module._clear()
    monkeypatch.setattr(module, 'FORMAT_REGISTRY', ROMAutodetectionRegistry())
    monkeypatch.setattr(module, 'CONTAINER_REGISTRY', LiteAutodetectionRegistry())
    monkeypatch.setattr(module, 'PATCH_REGISTRY', AutodetectionRegistry())
    monkeypatch.setattr(module, 'NAME_REGISTRY', NameInfoRegistry())
    yield
    module._clear()


def _manager(monkeypatch: pytest.MonkeyPatch, plugin: type[FritPlugin[Any]], **config: object) -> PluginManager:
    '''Create a manager that has loaded one plugin, with the ID `test`.'''
    plugins = ModuleType(_MODNAME)
    vars(plugins).update(
        FRIT_PLUGIN_API_MIN_VERSION=PLUGIN_API_VERSION, FRIT_PLUGINS={'test': plugin}, FRIT_PLUGIN_VERSION='1.0',
        FRIT_PLUGIN_MODULE_NAME='Test Plugins',
    )
    monkeypatch.setitem(sys.modules, _MODNAME, plugins)
    manager = PluginManager()
    manager.load_plugin_module(_MODNAME, {'test': config})
    manager.load_plugins(PluginKind.ROM)
    assert manager.loaded_plugin(_MODNAME, 'test') is not None
    return manager


def test_builtin_plugins_are_kept() -> None:
    '''The environment of the built-in plugins MUST be kept, so none of them may have configuration that can change unnoticed.'''
    module._clear()
    environment = current_environment()
    assert current_environment() is environment
    assert 'frit.core.formats:nintendo_nes' in environment.plugins
    assert environment.plugins.keys() == environment.versions.keys()
    assert environment.selection_signature != environment.content_signature


@pytest.mark.usefixtures('isolated')
def test_kept_until_a_part_changes(monkeypatch: pytest.MonkeyPatch) -> None:
    '''The same object MUST be returned until the manager, a registry, or the expanded size limit changes.'''
    limit = get_max_expanded_size()
    owner = object()
    with _manager(monkeypatch, _Plugin).activate() as manager:
        selection: tuple[Callable[[], object], ...] = (
            lambda: module.FORMAT_REGISTRY.register(iNES, owner=owner),
            lambda: module.CONTAINER_REGISTRY.register(Zip, owner=owner),
            lambda: module.PATCH_REGISTRY.register(IPSPatch, owner=owner),
        )
        neither: tuple[Callable[[], object], ...] = (
            lambda: module.NAME_REGISTRY.register(NAME_REGISTRY['no-intro'], owner=owner),
        )
        both: tuple[Callable[[], object], ...] = (
            lambda: manager.reload_plugin(_MODNAME, 'test', {'value': 1}),
            lambda: set_max_expanded_size(12345),
            lambda: manager.unload_plugin(_MODNAME, 'test'),
        )
        previous = current_environment()
        try:
            for change in (*selection, *neither, *both):
                assert current_environment() is previous
                change()
                environment = current_environment()
                assert environment is not previous
                assert (environment.selection_signature != previous.selection_signature) is (change not in neither)
                assert (environment.content_signature != previous.content_signature) is (change in both)
                previous = environment
        finally:
            set_max_expanded_size(limit)
    assert previous.plugins == {}


@pytest.mark.usefixtures('isolated')
def test_new_object_without_a_relevant_change(monkeypatch: pytest.MonkeyPatch) -> None:
    '''A reload with the same configuration MUST give a new environment with the new instance, and the same signatures.'''
    with _manager(monkeypatch, _Plugin).activate() as manager:
        first = current_environment()
        manager.reload_plugin(_MODNAME, 'test')
        second = current_environment()
        assert second is not first
        assert second.plugins[f'{_MODNAME}:test'][0] is manager.loaded_plugin(_MODNAME, 'test')
    assert (second.selection_signature, second.content_signature) == (first.selection_signature, first.content_signature)


@pytest.mark.usefixtures('isolated')
def test_replaced_config_is_noticed(monkeypatch: pytest.MonkeyPatch) -> None:
    '''A plugin that replaces its configuration MUST be noticed, and the environment MUST NOT be kept from then on.'''
    with _manager(monkeypatch, _Plugin).activate() as manager:
        first = current_environment()
        assert current_environment() is first
        plugin = manager.loaded_plugin(_MODNAME, 'test')
        assert plugin is not None
        plugin.config = _FixedConfig(value=1)
        second = current_environment()
        assert second.selection_signature != first.selection_signature
        assert second.content_signature != first.content_signature
        assert current_environment() is not second
        assert current_environment() == second


@pytest.mark.usefixtures('isolated')
def test_outdated_environment_is_dropped(monkeypatch: pytest.MonkeyPatch) -> None:
    '''An outdated environment MUST be dropped even if the new one cannot be kept, so that unloaded plugins are not kept alive.'''
    with _manager(monkeypatch, _Plugin).activate() as manager:
        current_environment()
        assert manager in module._KEPT
        manager.reload_plugin(_MODNAME, 'test', {'value': [1]})
        current_environment()
        assert manager not in module._KEPT


@pytest.mark.usefixtures('isolated')
def test_newer_environment_is_not_dropped(monkeypatch: pytest.MonkeyPatch) -> None:
    '''An environment stored by another thread in the meantime MUST NOT be dropped.'''
    snapshot = module._snapshot
    with _manager(monkeypatch, _Plugin).activate() as manager:
        current_environment()
        newer = replace(module._KEPT[manager])

        def storing(manager: PluginManager) -> object:
            module._KEPT[manager] = newer
            return snapshot(manager)

        monkeypatch.setattr(module, '_snapshot', storing)
        manager.reload_plugin(_MODNAME, 'test', {'value': [1]})
        current_environment()
        assert module._KEPT[manager] is newer


@pytest.mark.usefixtures('isolated')
@pytest.mark.parametrize('plugin_class', (_MutablePlugin, _Plugin, _IdentityPlugin, _IgnoringPlugin))
def test_modified_config_is_noticed(monkeypatch: pytest.MonkeyPatch, plugin_class: type[FritPlugin[Any]]) -> None:
    '''Configuration that can be modified MUST be described again for each call, even if its own hash hides that.'''
    value = [1]
    with _manager(monkeypatch, plugin_class, value=value).activate():
        first = current_environment()
        assert current_environment() is not first
        assert current_environment() == first
        value.append(2)
        assert current_environment().selection_signature != first.selection_signature


@pytest.mark.usefixtures('isolated')
def test_config_that_is_not_a_dataclass(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Plugins without configuration MUST allow keeping the environment, and those with an unknown kind of it MUST NOT.'''
    with _manager(monkeypatch, _BarePlugin).activate() as manager:
        first = current_environment()
        assert current_environment() is first
        plugin = manager.loaded_plugin(_MODNAME, 'test')
        assert plugin is not None
        plugin.config = SimpleNamespace(value=1)
        second = current_environment()
        assert second.content_signature != first.content_signature
        assert current_environment() is not second
    assert not module._is_fixed(SimpleNamespace())
    assert not module._is_fixed(_FixedConfig)


@pytest.mark.usefixtures('isolated')
def test_priorities_only_affect_the_selection(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Changed format priorities MUST change the selection signature, and MUST NOT change the content signature.'''
    environments = []
    for priorities in ({}, {iNES.META.id: 123}):
        manager = _manager(monkeypatch, _NESPlugin, priorities=priorities)
        with manager.activate():
            environments.append(current_environment())
        plugin = manager.loaded_plugin(_MODNAME, 'test')
        module.FORMAT_REGISTRY.unregister_owner(plugin)
    first, second = environments
    assert first.selection_signature != second.selection_signature
    assert first.content_signature == second.content_signature


@pytest.mark.usefixtures('isolated')
def test_revision_affects_both_signatures(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Entries of the ROM disk cache from before the derived libretro ID was added MUST NOT be used.'''
    assert module._REPORT_COMPATIBILITY == 8
    current = current_environment()
    module._clear()
    monkeypatch.setattr(module, '_REPORT_COMPATIBILITY', 6)
    previous = current_environment()
    assert previous.selection_signature != current.selection_signature
    assert previous.content_signature != current.content_signature


@pytest.mark.usefixtures('isolated')
@pytest.mark.parametrize('option', ('preferred_extensions', 'conversion'))
def test_output_options_are_ignored(monkeypatch: pytest.MonkeyPatch, option: str) -> None:
    '''Options that only affect files that are written MUST NOT change either signature, whether they are set or not.'''
    environments = []
    for values in ({}, {iNES.META.id: '.nes' if option == 'preferred_extensions' else {}}):
        manager = _manager(monkeypatch, _NESPlugin, **{option: values})
        with manager.activate():
            environments.append(current_environment())
        module.FORMAT_REGISTRY.unregister_owner(manager.loaded_plugin(_MODNAME, 'test'))
    first, second = environments
    assert first.selection_signature == second.selection_signature
    assert first.content_signature == second.content_signature
    # Otherwise, an upgrade from a version without the option would make all entries of the cache outdated.
    assert option not in str(module._config_value(FormatPluginConfig(), set(), ('priorities', 'preferred_extensions', 'conversion')))


@pytest.mark.usefixtures('isolated')
def test_filename_parsers_only_affect_the_metadata(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Changed filename parsers MUST change `name_parsers`, and MUST NOT change the signatures.'''
    with _manager(monkeypatch, _Plugin).activate():
        module.NAME_REGISTRY.register(NoIntroInfo, priority=500)
        module.NAME_REGISTRY.register(TOSECInfo, priority=600)
        first = current_environment()
        module.NAME_REGISTRY.register(TOSECInfo, priority=400)
        second = current_environment()
    assert (first.name_parsers, second.name_parsers) == (('no-intro', 'tosec'), ('tosec', 'no-intro'))
    assert (second.selection_signature, second.content_signature) == (first.selection_signature, first.content_signature)


@pytest.mark.usefixtures('isolated')
def test_built_again_if_changed_meanwhile(monkeypatch: pytest.MonkeyPatch) -> None:
    '''A change while the environment is worked out MUST cause it to be worked out again.'''
    snapshot = module._snapshot
    calls = 0

    def changing(manager: PluginManager) -> object:
        nonlocal calls
        calls += 1
        result = snapshot(manager)
        if calls == 1:
            manager.reload_plugin(_MODNAME, 'test', {'value': 1})
        return result

    monkeypatch.setattr(module, '_snapshot', changing)
    with _manager(monkeypatch, _Plugin).activate() as manager:
        environment = current_environment()
        assert calls == 2
        assert environment.plugins[f'{_MODNAME}:test'][0] is manager.loaded_plugin(_MODNAME, 'test')
        assert current_environment() is environment
    assert calls == 2


@pytest.mark.usefixtures('isolated')
def test_threads_with_different_managers(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Threads with different active managers MUST each get the environment of their own manager.'''
    managers = tuple(_manager(monkeypatch, _Plugin, value=value) for value in range(2))
    barrier = Barrier(4)
    results: list[tuple[int, Environment]] = []

    def run(index: int) -> None:
        with managers[index].activate():
            barrier.wait()
            results.extend((index, current_environment()) for _ in range(20))

    threads = tuple(Thread(target=run, args=(index % 2,)) for index in range(4))
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert len(results) == 80
    for index, environment in results:
        assert environment.plugins[f'{_MODNAME}:test'][0] is managers[index].loaded_plugin(_MODNAME, 'test')
    assert len({environment.selection_signature for _, environment in results}) == 2


@pytest.mark.usefixtures('isolated')
def test_managers_are_not_kept_alive(monkeypatch: pytest.MonkeyPatch) -> None:
    '''The kept environment MUST be dropped with its manager.'''
    manager = _manager(monkeypatch, _Plugin)
    with manager.activate():
        current_environment()
    assert len(module._KEPT) == 1
    del manager
    gc.collect()
    assert len(module._KEPT) == 0


class _FakePlugin:
    __slots__ = ('plugin_provides_rom_formats', 'plugin_provides_patch_formats',
                 'plugin_provides_container_formats', 'plugin_provides_naming_formats', '_action')

    def __init__(self: Self, *, provides_rom: bool = False, action: ROMInfoCacheAction | None = None) -> None:
        self.plugin_provides_rom_formats = provides_rom
        self.plugin_provides_patch_formats = False
        self.plugin_provides_container_formats = False
        self.plugin_provides_naming_formats = False
        self._action = ROMInfoCacheAction.KEEP if action is None else action

    def rom_info_cache_action(self: Self, format_id: str, old_version: str, new_version: str) -> ROMInfoCacheAction:
        return self._action


def test_snapshot_follows_dependencies_and_skips_unloaded() -> None:
    '''_snapshot MUST follow plugin dependencies, skip already-visited/missing entries, and skip None loaded plugins.'''
    dep_ref = PluginRef(module='mod.dep', plugin_id='dep')
    missing_ref = PluginRef(module='mod.missing', plugin_id='missing')
    config = SimpleNamespace(setting='first')
    main_info = PluginInfo(
        module='mod.main', plugin_id='main', name='Main', state=PluginState.LOADED, config=config, requires=(dep_ref, missing_ref),
    )
    dep_info = PluginInfo(
        module='mod.dep', plugin_id='dep', name='Dep', state=PluginState.LOADED, config=None, requires=(),
    )
    gone_info = PluginInfo(
        module='mod.gone', plugin_id='gone', name='Gone', state=PluginState.LOADED, config=None, requires=(),
    )
    main_plugin = _FakePlugin(provides_rom=True)
    dep_plugin = _FakePlugin(provides_rom=False)
    manager: Any = SimpleNamespace(
        modules=lambda: tuple(SimpleNamespace(module=f'mod.{name}', version='1.0.0') for name in ('main', 'dep', 'gone')),
        plugins=lambda: (main_info, dep_info, gone_info),
        loaded_plugin=lambda name, plugin_id: {'main': main_plugin, 'dep': dep_plugin}.get(plugin_id),
    )

    environment, configs = module._snapshot(manager)
    assert set(environment.versions) == {'mod.main:main', 'mod.dep:dep'}
    assert set(environment.plugins) == {'mod.main:main', 'mod.dep:dep'}
    assert configs is None

    config.setting = 'second'
    assert module._snapshot(manager)[0].selection_signature != environment.selection_signature


@pytest.mark.parametrize(('value', 'fixed'), (
    (None, True),
    (('a', b'b', 1, 2.5, True), True),
    (Path('a'), True),
    (PluginKind.ROM, True),
    (frozendict({'a': (1, frozenset({2}))}), True),
    (_IdentityConfig(value=_IgnoringConfig(value=1)), True),
    ([1], False),
    (([1],), False),
    (_MutableConfig(), False),
    ((_IdentityConfig(value=[1]),), False),
    (frozendict({'a': _IgnoringConfig(value=[1])}), False),
    (frozendict({_IdentityConfig(value=[1]): 'a'}), False),
    (frozenset({_IdentityConfig(value=[1])}), False),
    (object(), False),
    (_FixedConfig, False),
))
def test_nested_values_are_checked(value: object, fixed: bool) -> None:
    '''Configuration MUST only count as fixed if nothing in it can be modified, even if its hash hides that.'''
    assert module._is_fixed(_FixedConfig(value=value)) is fixed


def test_config_value_handles_a_cycle_inside_a_dataclass() -> None:
    '''A self-referential configuration field can be fingerprinted consistently.'''
    first: list[object] = []
    first.append(first)
    second: list[object] = []
    second.append(second)

    first_signature = module._digest(module._config_value(_FixedConfig(value=first), set()))
    second_signature = module._digest(module._config_value(_FixedConfig(value=second), set()))
    assert first_signature == second_signature


def test_config_value_distinguishes_dataclass_types() -> None:
    '''Dataclass types with identical field names and values have different fingerprints.'''
    first_signature = module._digest(module._config_value(_FixedConfig(), set()))
    second_signature = module._digest(module._config_value(_MutableConfig(), set()))
    assert first_signature != second_signature


def _environment(versions: dict[str, str], *, signatures: tuple[str, str] = ('selection', 'content'), **plugin: Any) -> Environment:
    '''Return an environment with a plugin for the `raw` format for each of the versions.'''
    return Environment(
        selection_signature=signatures[0], content_signature=signatures[1], versions=frozendict(versions),
        plugins=frozendict({name: (cast('Any', _FakePlugin(**plugin)), ('raw',)) for name in versions}), name_parsers=(),
    )


@pytest.fixture
def kept_environment(monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[[Environment], None]]:
    '''Return a function that sets the current environment.'''
    module._clear()
    yield lambda environment: monkeypatch.setattr(module, 'current_environment', lambda: environment)
    module._clear()


def test_check_environment_compares_plugins_and_versions(kept_environment: Callable[[Environment], None]) -> None:
    '''Nothing MUST be kept if the plugins differ, or if the entry was made by a newer or unknown version of FRIT.'''
    environment = _environment({'m:p': '1.0.0'})
    entry = module.record_environment(environment)
    assert entry == RecordEnvironment(
        selection_signature='selection', content_signature='content', plugins=frozendict({'m:p': '1.0.0'}), version=VERSION,
    )
    kept_environment(environment)
    assert module.check_environment(entry, 'content', 'raw') is ROMInfoCacheAction.KEEP
    assert module.check_environment(replace(entry, version='0.0.0'), 'content', 'raw') is ROMInfoCacheAction.KEEP
    for version in ('999.0.0', 'not-a-version'):
        assert module.check_environment(replace(entry, version=version), 'content', 'raw') is ROMInfoCacheAction.REFRESH_ALL

    kept_environment(_environment({'m:other': '1.0.0'}))
    assert module.check_environment(entry, 'content', 'raw') is ROMInfoCacheAction.REFRESH_ALL


@pytest.mark.parametrize('action', tuple(ROMInfoCacheAction))
@pytest.mark.parametrize('format_id', ('raw', 'other'))
def test_check_environment_uses_the_plugin_decision(
    action: ROMInfoCacheAction, format_id: str, kept_environment: Callable[[Environment], None], monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''check_environment() MUST return what a plugin with another version decides, and ask it only once.'''
    calls = []

    def decide(_plugin: _FakePlugin, format_id: str, old_version: str, new_version: str) -> ROMInfoCacheAction:
        calls.append((format_id, old_version, new_version))
        return action

    monkeypatch.setattr(_FakePlugin, 'rom_info_cache_action', decide)
    entry = module.record_environment(_environment({'m:p': '1.0.0'}))
    kept_environment(_environment({'m:p': '2.0.0'}))
    for kind in ('content', 'metadata'):
        assert module.check_environment(entry, cast('Any', kind), format_id) is action
    assert calls == [('raw', '1.0.0', '2.0.0')]


def test_check_environment_in_threads(
    kept_environment: Callable[[Environment], None], monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''The kept answers MUST only be used with the lock held, which plugins MUST NOT be called with, and MUST stay limited.'''
    limit = 4
    holders: set[int] = set()

    class Actions(dict[Any, ROMInfoCacheAction]):
        def get(self: Self, key: Any, default: Any = None, /) -> Any:
            assert get_ident() in holders
            return super().get(key, default)

        def __setitem__(self: Self, key: Any, value: ROMInfoCacheAction, /) -> None:
            assert get_ident() in holders
            super().__setitem__(key, value)

    def decide(_plugin: _FakePlugin, _format_id: str, old_version: str, _new_version: str) -> ROMInfoCacheAction:
        assert get_ident() not in holders
        return ROMInfoCacheAction.REFRESH_METADATA if int(old_version[0]) % 2 else ROMInfoCacheAction.KEEP

    class TrackedLock:
        '''A lock that knows which thread holds it.'''
        def __init__(self: Self) -> None:
            self.lock = Lock()

        def __enter__(self: Self) -> None:
            self.lock.acquire()
            holders.add(get_ident())

        def __exit__(self: Self, *_args: object) -> None:
            holders.discard(get_ident())
            self.lock.release()

    environment = _environment({'m:p': '9.0.0'})
    kept_environment(environment)
    monkeypatch.setattr(_FakePlugin, 'rom_info_cache_action', decide)
    monkeypatch.setattr(module, '_MAX_ACTIONS', limit)
    monkeypatch.setattr(module, '_ACTIONS_LOCK', TrackedLock())
    monkeypatch.setattr(module, '_ACTIONS', (environment, Actions()))
    entries = tuple(module.record_environment(_environment({'m:p': f'{version}.0.0'})) for version in range(8))
    barrier = Barrier(4)

    def check() -> list[ROMInfoCacheAction]:
        barrier.wait()
        return [module.check_environment(entry, 'content', 'raw') for _ in range(20) for entry in entries]

    with ThreadPoolExecutor(4) as executor:
        results = [future.result() for future in [executor.submit(check) for _ in range(4)]]
    expected = [ROMInfoCacheAction.KEEP, ROMInfoCacheAction.REFRESH_METADATA] * 80
    assert results == [expected] * 4
    assert module._ACTIONS is not None
    assert len(module._ACTIONS[1]) <= limit


@pytest.mark.parametrize(('signatures', 'kind', 'format_id', 'kept'), (
    (('selection', 'other'), 'selection', 'raw', True),
    (('selection', 'other'), 'content', 'raw', False),
    (('other', 'content'), 'selection', 'raw', False),
    (('other', 'content'), 'content', 'raw', True),
    (('other', 'content'), 'metadata', 'raw', True),
    (('other', 'content'), 'content', 'm3u', False),
    (('selection', 'content'), 'content', 'm3u', True),
))
def test_check_environment_signatures(
    signatures: tuple[str, str], kind: RecordKind, format_id: str, kept: bool, kept_environment: Callable[[Environment], None],
) -> None:
    '''Selections and entries of playlists MUST be compared by the signature that covers priorities, and others by the other one.'''
    entry = module.record_environment(_environment({'m:p': '1.0.0'}))
    kept_environment(_environment({'m:p': '1.0.0'}, signatures=signatures))
    assert module.check_environment(entry, kind, format_id) is (ROMInfoCacheAction.KEEP if kept else ROMInfoCacheAction.REFRESH_ALL)
