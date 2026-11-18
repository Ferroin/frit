# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests that the built-in formats are registered completely and in a stable order.

`tests/data/builtin-formats.json` records the contents of the global format registries, including the order formats
were registered in, which decides how formats with equal priority are ordered during detection. It MUST only be
regenerated when built-in formats are intentionally added, removed, or reordered.
'''

from pathlib import Path
from typing import TYPE_CHECKING

lazy import importlib
lazy import json
lazy import pkgutil

import pytest

lazy import frit.dat.formats as dat_formats

lazy from frit.core.file.node import Archive
lazy from frit.core.plugin import BUILTIN_MODULES, PLUGIN_API_VERSION, PLUGIN_MANAGER, FormatPlugin, FritPluginModule, PluginUnavailable
lazy from frit.core.registry import CONTAINER_REGISTRY, FORMAT_REGISTRY, PATCH_REGISTRY
lazy from frit.dat.formats import LIBRETRO_RDB_AVAILABLE
lazy from frit.dat.formats.frit_cache import DATCache
lazy from frit.dat.registry import DATABASE_REGISTRY

if TYPE_CHECKING:
    from typing import Any, Final

_SNAPSHOT: Final = Path(__file__).parents[1] / 'data' / 'builtin-formats.json'

#: Formats that are only registered when their optional dependencies or external tools are available.
_OPTIONAL: Final = frozenset({'libretro-rdb', 'rar', 'rar-libarchive', '7z-libarchive'})


def _registry(kind: str) -> Any:
    '''Return the global registry for a kind of format.'''
    return {'rom': FORMAT_REGISTRY, 'patch': PATCH_REGISTRY, 'container': CONTAINER_REGISTRY, 'dat': DATABASE_REGISTRY}[kind]


def _snapshot(registry: Any) -> dict[str, Any]:
    '''Describe the contents of a registry in the form used by the snapshot.'''
    return {
        'formats': list(registry.formats),
        'compound': {k: [f.META.id for f in v.formats] for k, v in registry.compound.items()},
        'aliases': [[a, i] for a, i in sorted(registry.aliases.items())],
        'detection_order': [f.META.id for f in registry._detection_order()],
        'extensions': {k: [f.META.id for f in v] for k, v in registry.extensions.items()},
    }


def _without_unavailable(expected: dict[str, Any], registry: Any) -> dict[str, Any]:
    '''Remove optional formats that are not registered, as their dependencies are not available, from a snapshot.'''
    missing = {x for x in _OPTIONAL if x not in registry.formats}
    return {
        'formats': [x for x in expected['formats'] if x not in missing],
        'compound': expected['compound'],
        'aliases': [x for x in expected['aliases'] if x[1] not in missing],
        'detection_order': [x for x in expected['detection_order'] if x not in missing],
        'extensions': {k: w for k, v in expected['extensions'].items() if (w := [x for x in v if x not in missing])},
    }


@pytest.mark.parametrize('kind', ('rom', 'patch', 'container', 'dat'))
def test_builtin_formats(kind: str) -> None:
    '''The global registries MUST hold exactly the built-in formats, registered in the recorded order.'''
    registry = _registry(kind)
    expected = _without_unavailable(json.loads(_SNAPSHOT.read_text(encoding='utf-8'))[kind], registry)

    assert _snapshot(registry) == expected


def _declared_formats(package: str) -> list[Any]:
    '''Return the formats listed in the FORMATS tuples of all modules in a package.'''
    ret: list[Any] = []

    for info in pkgutil.walk_packages(importlib.import_module(package).__path__, f'{package}.'):
        if info.name.endswith('libretro_rdb') and not LIBRETRO_RDB_AVAILABLE:
            continue

        ret.extend(getattr(importlib.import_module(info.name), 'FORMATS', ()))

    return ret


@pytest.mark.parametrize(('kind', 'packages'), (
    ('rom', ('frit.core.formats',)),
    ('patch', ('frit.core.file.patch',)),
    ('container', ('frit.core.file.container',)),
    ('dat', ('frit.dat.formats',)),
))
def test_declared_formats(kind: str, packages: tuple[str, ...]) -> None:
    '''Each built-in format MUST be listed in the FORMATS tuple of exactly one module.'''
    registry = _registry(kind)
    declared = [x for package in packages for x in _declared_formats(package)]

    assert len(declared) == len({id(x) for x in declared})
    assert {x.META.id for x in declared} == {*registry.formats, *registry.compound}
    assert all(registry[x.META.id] is x for x in declared)


#: The IDs of the plugins provided by each built-in plugin module, in the order they are loaded.
_BUILTIN_PLUGINS: Final = {
    'frit.core.file.container': ('bzip2', 'gzip', 'rar', 'seven_zip', 'xz', 'zip', 'zstd'),
    'frit.core.file.patch': ('bps', 'bsdiff', 'ips', 'ppf', 'rup', 'ups', 'vcdiff', 'xdelta1'),
    'frit.dat.formats': ('clrmamepro', 'logiqx', 'ra_json', 'libretro_rdb'),
}


def test_builtin_modules() -> None:
    '''The built-in plugin modules MUST be default modules of PLUGIN_MANAGER, in order.'''
    core = tuple(x for x in _BUILTIN_PLUGINS if x.startswith('frit.core.'))

    assert BUILTIN_MODULES == core
    assert PLUGIN_MANAGER.default_modules == (*core, 'frit.dat.formats')


@pytest.mark.parametrize('modname', tuple(_BUILTIN_PLUGINS))
def test_builtin_plugins(modname: str) -> None:
    '''The built-in plugin modules MUST provide one valid format plugin for each format module, in order.'''
    module = importlib.import_module(modname)

    assert isinstance(module, FritPluginModule)
    assert module.FRIT_PLUGIN_API_VERSION == PLUGIN_API_VERSION
    assert tuple(module.FRIT_PLUGINS) == _BUILTIN_PLUGINS[modname]

    for pid, plugin in module.FRIT_PLUGINS.items():
        assert issubclass(plugin, FormatPlugin)
        assert plugin.MODULES == (f'{modname}.{pid}',)


def test_required_dat_format() -> None:
    '''The frit DAT cache format MUST be registered as a required format, without being provided by a plugin.'''
    assert DATABASE_REGISTRY['frit-dat-cache-v0'] is DATCache
    assert DATABASE_REGISTRY._required == {'frit-dat-cache-v0'}
    assert all('frit_cache' not in plugin.MODULES[0] for plugin in dat_formats.FRIT_PLUGINS.values())


def test_libretro_rdb_plugin(monkeypatch: pytest.MonkeyPatch) -> None:
    '''The libretro RDB plugin MUST be unavailable without msgpack, and available with it.'''
    monkeypatch.setattr(dat_formats, 'LIBRETRO_RDB_AVAILABLE', False)
    with pytest.raises(PluginUnavailable, match='msgpack'):
        dat_formats.FRIT_PLUGINS['libretro_rdb'](None)

    monkeypatch.setattr(dat_formats, 'LIBRETRO_RDB_AVAILABLE', True)
    assert dat_formats.FRIT_PLUGINS['libretro_rdb'](None).config is None


def test_container_definition_not_registered() -> None:
    '''Defining a container format class MUST NOT register it.'''
    class _Unregistered(Archive, name='Unregistered', id='unregistered-test-container', file_extensions=frozenset({'.unreg'})):
        __slots__ = ()

    assert 'unregistered-test-container' not in CONTAINER_REGISTRY
