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
lazy import importlib.util
lazy import json
lazy import pkgutil
lazy import sys

import pytest

lazy import frit.core.file.naming as naming
lazy import frit.core.formats.nintendo.nes as nes
lazy import frit.dat.formats as dat_formats

lazy from frit.core.file.node import Archive
lazy from frit.core.plugin import BUILTIN_MODULES, PLUGIN_API_VERSION, PLUGIN_MANAGER, FormatPlugin, FritPluginModule, PluginUnavailable
lazy from frit.core.registry import CONTAINER_REGISTRY, FORMAT_REGISTRY, PATCH_REGISTRY
lazy from frit.core.rom.base import CompoundROMFormat
lazy from frit.dat.formats import LIBRETRO_RDB_AVAILABLE
lazy from frit.dat.formats.frit_cache import DATCache
lazy from frit.dat.registry import DATABASE_REGISTRY
lazy from tests.helpers import native_available

if TYPE_CHECKING:
    from typing import Any, Final

_SNAPSHOT: Final = Path(__file__).parents[1] / 'data' / 'builtin-formats.json'

#: Formats that are only registered when their optional dependencies or external tools are available.
_OPTIONAL: Final = frozenset({'libretro-rdb', 'lha-libarchive', 'rar', 'rar-libarchive', '7z-libarchive'})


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

        # The shared libarchive backend can only be imported with frit.native.archive, and the modules using it only
        # declare their libarchive formats when it is installed.
        if info.name.endswith('._libarchive') and not native_available('archive'):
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


@pytest.mark.parametrize('modname', ('frit.core.formats', 'frit.core.file.patch', 'frit.core.file.container', 'frit.core.file.naming',
                                     'frit.dat.formats'))
def test_plugin_format_order(modname: str) -> None:
    '''Each built-in format plugin MUST register its formats in lexical order of their primary format IDs.'''
    for plugin in importlib.import_module(modname).FRIT_PLUGINS.values():
        if plugin.MODULES[0].endswith('libretro_rdb') and not LIBRETRO_RDB_AVAILABLE:
            continue

        ids = [x.ID if modname == 'frit.core.file.naming' else x.META.id for m in plugin.MODULES for x in importlib.import_module(m).FORMATS]

        assert ids == sorted(ids), plugin.MODULES


#: The IDs of the plugins provided by each built-in plugin module, in the order they are loaded.
_BUILTIN_PLUGINS: Final = {
    'frit.core.file.container': ('bzip2', 'gzip', 'lha', 'rar', 'seven_zip', 'tar', 'xz', 'zip', 'zstd'),
    'frit.core.file.patch': ('aps', 'bps', 'bsdiff', 'ips', 'pmsr', 'ppf', 'rup', 'ups', 'vcdiff', 'xdelta1'),
    'frit.core.formats': (
        'amstrad_cpc',
        'apple_apple2',
        'arduboy_arduboy',
        'atari_a2600',
        'atari_a5200',
        'atari_a7800',
        'atari_jaguar',
        'atari_jaguarcd',
        'atari_lynx',
        'nintendo_ds',
        'nintendo_fds',
        'nintendo_gameboy',
        'nintendo_gamecube',
        'nintendo_gba',
        'nintendo_n64',
        'nintendo_nes',
        'nintendo_pokemon_mini',
        'nintendo_snes',
        'nintendo_satellaview',
        'nintendo_virtual_boy',
        'nintendo_wii',
        'bandai_sufami_turbo',
        'bandai_wonderswan',
        'coleco_colecovision',
        'doom_doom',
        'elektor_tvgc',
        'emerson_arcadia2001',
        'fairchild_channel_f',
        'fallback_disc',
        'fallback_psf',
        'fujitsu_fmtowns',
        'gce_vectrex',
        'interton_vc4000',
        'magnavox_odyssey2',
        'mattel_intellicart',
        'mattel_intellivision',
        'arcade_arcade',
        'media_bd',
        'media_cd',
        'media_dvd',
        'bizhawk_multidisk',
        'media_m3u',
        'media_sacd',
        'sony_ps1',
        'sony_ps2',
        'sony_psp',
        'media_umd',
        'microsoft_msx',
        'microsoft_xbox',
        'nec_pc88',
        'nec_pce',
        'nec_pcecd',
        'nec_pcfx',
        'pico8_pico8',
        'sega_dreamcast',
        'sega_md',
        'sega_mcd',
        'sega_saturn',
        'sega_sg1k',
        'sega_sms',
        'snk_neocd',
        'snk_neosd',
        'snk_ngp',
        'threedo_threedo',
        'tic80_tic80',
        'uzebox_uzebox',
        'wasm4_wasm4',
        'watara_supervision',
        'welback_megaduck',
        'chailove_chailove',
        'chip8_chip8',
        'j2me_midp',
        'lowresnx_lowresnx',
        'lutro_lutro',
        'madrigal_mgw',
        'palm_palmos',
        'vircon32_vircon32',
        'philips_cdi',
    ),
    'frit.core.file.naming': ('nointro', 'redump', 'tosec'),
    'frit.dat.formats': ('ares_bml', 'bizhawk_gamedb', 'clrmamepro', 'doscenter', 'logiqx', 'openmsx', 'ra_json', 'smdb', 'libretro_rdb'),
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
        # ROM plugin IDs join the manufacturer package and the platform module with an underscore.
        module = pid.replace('_', '.', 1) if modname == 'frit.core.formats' else pid

        assert issubclass(plugin, FormatPlugin)
        assert plugin.MODULES == (f'{modname}.{module}',)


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


def test_rom_definition_not_registered(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Defining ROM format classes or creating compound ROM formats MUST NOT register them.'''
    registered: list[object] = []
    monkeypatch.setattr(type(FORMAT_REGISTRY), 'register', lambda self, fmt, /, **kwargs: registered.append(fmt))
    # A copy of a platform module defining both format classes and a compound format, executed under another name.
    name = 'frit.core.formats.nintendo._nes_registration_test'
    spec = importlib.util.spec_from_file_location(name, nes.__file__)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, name, module)

    spec.loader.exec_module(module)

    assert any(isinstance(x, CompoundROMFormat) for x in module.FORMATS)
    assert registered == []


def test_container_definition_not_registered() -> None:
    '''Defining a container format class MUST NOT register it.'''
    class _Unregistered(Archive, name='Unregistered', id='unregistered-test-container', file_extensions=frozenset({'.unreg'})):
        __slots__ = ()

    assert 'unregistered-test-container' not in CONTAINER_REGISTRY


def test_builtin_modules_reload() -> None:
    '''Unloading and reloading every built-in plugin module MUST leave the global registries holding exactly the recorded formats.'''
    for kind in ('rom', 'patch', 'container', 'dat'):
        len(_registry(kind))

    modules = tuple(m.module for m in PLUGIN_MANAGER.modules())
    assert set(BUILTIN_MODULES) | {'frit.dat.formats'} <= set(modules)

    for modname in modules:
        PLUGIN_MANAGER.unload_plugin_module(modname)

    for kind in ('rom', 'patch', 'container'):
        assert _registry(kind)._formats == {}

    assert set(DATABASE_REGISTRY._formats) == {'frit-dat-cache-v0'}

    for modname in modules:
        PLUGIN_MANAGER.reload_plugin_module(modname)

    snapshot = json.loads(_SNAPSHOT.read_text(encoding='utf-8'))
    assert list(naming.REGISTRY) == snapshot['naming']['formats']

    for kind in ('rom', 'patch', 'container', 'dat'):
        registry = _registry(kind)
        assert _snapshot(registry) == _without_unavailable(snapshot[kind], registry)


def test_builtin_naming_formats() -> None:
    '''The naming registry MUST hold every declared built-in parser at its recorded priority.'''
    expected = json.loads(_SNAPSHOT.read_text(encoding='utf-8'))['naming']
    registry = naming.REGISTRY
    assert list(registry) == expected['formats']
    assert {key: registry[key]._PRIO for key in registry} == expected['priorities']
    declared = _declared_formats('frit.core.file.naming')
    assert len(declared) == len({id(x) for x in declared})
    assert {x.ID for x in declared} == set(registry)
    assert all(registry[x.ID] is x for x in declared)
