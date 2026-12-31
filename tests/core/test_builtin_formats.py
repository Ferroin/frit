# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests that the built-in format registries contain the expected formats.

`tests/data/builtin-formats.json` records the formats, compound members,
aliases, and extensions independently of format registration order.
'''

from pathlib import Path
from typing import TYPE_CHECKING, cast
lazy import importlib
lazy import importlib.util
lazy import json
lazy import pkgutil
lazy import shutil
lazy import sys

import pytest

lazy import frit.core.dat.formats as dat_formats
lazy import frit.core.file.naming as naming
lazy import frit.core.formats.nintendo.nes as nes

lazy from frit.core.dat.formats.frit_cache import DATCache
lazy from frit.core.dat.registry import DATABASE_REGISTRY
lazy from frit.core.file.node import Archive
lazy from frit.core.formats import FRIT_PLUGINS
lazy from frit.core.formats.nintendo.wii import RAWiiHash
lazy from frit.core.plugin import BUILTIN_MODULES, PLUGIN_MANAGER, FormatPlugin, FritPluginModule, ROMInfoCacheAction, validate_plugin_module
lazy from frit.core.registry import CONTAINER_REGISTRY, FORMAT_REGISTRY, PATCH_REGISTRY
lazy from frit.core.rom.base import ROM, CompoundROMFormat, ROMViewRole
lazy from frit.core.rom.flat import HeaderROM
lazy from frit.core.rom.optical.base import OpticalROM
lazy from frit.core.types.format import FormatMatch
lazy from tests.helpers import SYNTHETIC_ROMS

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Any, Final

_SNAPSHOT: Final = Path(__file__).parents[1] / 'data' / 'builtin-formats.json'

#: Formats that are only registered when their optional dependencies are available.
_OPTIONAL: Final = frozenset({
    'lha', 'lha-sfx', 'rar-rars', 'rar-rars-sfx', 'arj', 'arj-sfx', 'microsoft-cab',
    'microsoft-cab-sfx', 'xar',
})


def _registry(kind: str) -> Any:
    '''Return the global registry for a kind of format.'''
    return {'rom': FORMAT_REGISTRY, 'patch': PATCH_REGISTRY, 'container': CONTAINER_REGISTRY, 'dat': DATABASE_REGISTRY}[kind]


def _snapshot(registry: Any) -> dict[str, Any]:
    '''Describe the contents of a registry in the form used by the snapshot.'''
    snapshot: dict[str, Any] = {
        'formats': sorted(registry.formats),
        'compound': {k: [f.META.id for f in v.formats] for k, v in registry.compound.items()},
        'aliases': [[a, i] for a, i in sorted(registry.aliases.items())],
        'extensions': {k: sorted(f.META.id for f in v) for k, v in registry.extensions.items()},
    }
    tuning = {
        fmt.META.id: {'chd': {'hash_window_bytes': chd.hash_window_bytes, 'hunks_per_thread': chd.hunks_per_thread}}
        for fmt in registry.formats.values()
        if issubclass(fmt, ROM) and (chd := fmt.META.tuning.chd) is not None
    }
    if tuning:
        snapshot['tuning'] = tuning
    return snapshot


def _without_unavailable(expected: dict[str, Any], registry: Any) -> dict[str, Any]:
    '''Remove optional formats that are not registered, as their dependencies are not available, from a snapshot.'''
    missing = {x for x in _OPTIONAL if x not in registry.formats}
    return {
        **expected,
        'formats': [x for x in expected['formats'] if x not in missing],
        'compound': expected['compound'],
        'aliases': [x for x in expected['aliases'] if x[1] not in missing],
        'extensions': {k: w for k, v in expected['extensions'].items() if (w := [x for x in v if x not in missing])},
    }


@pytest.mark.parametrize('kind', ('rom', 'patch', 'container', 'dat'))
def test_builtin_formats(kind: str) -> None:
    '''The global registries MUST hold exactly the recorded built-in formats.'''
    registry = _registry(kind)
    expected = _without_unavailable(json.loads(_SNAPSHOT.read_text(encoding='utf-8'))[kind], registry)

    assert _snapshot(registry) == expected


def test_raw_fallback_has_no_extension() -> None:
    '''The raw fallback MUST be registered without an entry in the extension index.'''
    raw = FORMAT_REGISTRY.formats['unknown-raw']
    assert all(raw not in formats for formats in FORMAT_REGISTRY.extensions.values())


def _declared_formats(package: str) -> list[Any]:
    '''Return the formats listed in the FORMATS tuples of all modules in a package.'''
    ret: list[Any] = []

    for info in pkgutil.walk_packages(importlib.import_module(package).__path__, f'{package}.'):
        ret.extend(getattr(importlib.import_module(info.name), 'FORMATS', ()))

    return ret


@pytest.mark.parametrize(('kind', 'packages'), (
    ('rom', ('frit.core.formats',)),
    ('patch', ('frit.core.file.patch',)),
    ('container', ('frit.core.file.container',)),
    ('dat', ('frit.core.dat.formats',)),
))
def test_declared_formats(kind: str, packages: tuple[str, ...]) -> None:
    '''Each built-in format MUST be listed in the FORMATS tuple of exactly one module.'''
    registry = _registry(kind)
    declared = [x for package in packages for x in _declared_formats(package)]

    assert len(declared) == len({id(x) for x in declared})
    assert {x.META.id for x in declared} == {*registry.formats, *registry.compound}
    assert all(registry[x.META.id] is x for x in declared)


#: The IDs of the plugins provided by each built-in plugin module.
_BUILTIN_PLUGINS: Final = {
    'frit.core.file.container': ('arj', 'bzip2', 'cab', 'gzip', 'lha', 'rar', 'seven_zip', 'tar', 'xar', 'xz', 'zip', 'zstd'),
    'frit.core.file.patch': ('aps', 'bps', 'bsdiff', 'ips', 'pmsr', 'ppf', 'rup', 'ups', 'vcdiff', 'xdelta1'),
    'frit.core.formats': (
        'amstrad_cpc',
        'amstrad_gx4000',
        'apple_apple2',
        'apple_macos',
        'arcade_arcade',
        'arduboy_arduboy',
        'atari_a2600',
        'atari_a5200',
        'atari_a7800',
        'atari_a8bit',
        'atari_jaguar',
        'atari_jaguarcd',
        'atari_lynx',
        'atari_st',
        'bandai_sufami_turbo',
        'bandai_wonderswan',
        'bizhawk_multidisk',
        'bytepusher_bytepusher',
        'chailove_chailove',
        'chip8_chip8',
        'coleco_colecovision',
        'commodore_amiga',
        'commodore_c128',
        'commodore_c64',
        'commodore_cbm2',
        'commodore_cbm8bit',
        'commodore_plus4',
        'commodore_vic20',
        'doom_doom',
        'dosbox_pure',
        'elektor_tvgc',
        'emerson_arcadia2001',
        'fairchild_channel_f',
        'fallback_coff',
        'fallback_csw',
        'fallback_d88',
        'fallback_disc',
        'fallback_dsk',
        'fallback_elf',
        'fallback_mfm',
        'fallback_psf',
        'fallback_raw',
        'fallback_td0',
        'fallback_tzx',
        'fallback_voc',
        'fallback_wav',
        'fujitsu_fmtowns',
        'gce_vectrex',
        'ibm_pc',
        'ibm_pcjr',
        'interton_vc4000',
        'j2me_midp',
        'lowresnx_lowresnx',
        'lutro_lutro',
        'madrigal_mgw',
        'magnavox_odyssey2',
        'mattel_intellicart',
        'mattel_intellivision',
        'media_bd',
        'media_cd',
        'media_dvd',
        'media_m3u',
        'media_sacd',
        'media_umd',
        'microsoft_dos',
        'microsoft_msx',
        'microsoft_windows',
        'microsoft_xbox',
        'nec_pc88',
        'nec_pce',
        'nec_pcecd',
        'nec_pcfx',
        'nintendo_ds',
        'nintendo_fds',
        'nintendo_gameboy',
        'nintendo_gamecube',
        'nintendo_gba',
        'nintendo_n3ds',
        'nintendo_n64',
        'nintendo_nes',
        'nintendo_pokemon_mini',
        'nintendo_satellaview',
        'nintendo_snes',
        'nintendo_virtual_boy',
        'nintendo_wii',
        'palm_palmos',
        'philips_cdi',
        'pico8_pico8',
        'sega_dreamcast',
        'sega_mcd',
        'sega_md',
        'sega_saturn',
        'sega_sg1k',
        'sega_sms',
        'sinclair_zx80',
        'sinclair_zx81',
        'sinclair_zx_spectrum',
        'snk_neocd',
        'snk_neosd',
        'snk_ngp',
        'sony_ps1',
        'sony_ps2',
        'sony_psp',
        'threedo_threedo',
        'tic80_tic80',
        'timex_ts2068',
        'uzebox_uzebox',
        'vircon32_vircon32',
        'vmlabs_nuon',
        'wasm4_wasm4',
        'watara_supervision',
        'welback_megaduck',
    ),
    'frit.core.file.naming': ('nointro', 'redump', 'tosec'),
    'frit.core.dat.formats': (
        'ares_bml', 'bizhawk_gamedb', 'clrmamepro', 'doscenter', 'fdat', 'logiqx', 'mame_listxml', 'openmsx', 'ra_json', 'smdb', 'libretro_rdb',
    ),
}


def test_builtin_modules() -> None:
    '''The built-in plugin modules MUST be default modules of PLUGIN_MANAGER.'''
    core = set(_BUILTIN_PLUGINS) | {'frit.core.dat.databases'}

    assert set(BUILTIN_MODULES) == core
    assert set(PLUGIN_MANAGER.default_modules) == core


@pytest.mark.parametrize(('format_id', 'extension'), (('arcade', '.zip'), ('unknown-cue', '.cue'), ('7z', '.7z'), ('zip', '.zip')))
def test_restricted_output_extensions(format_id: str, extension: str) -> None:
    '''Formats with extensions that are wrong for the files FRIT writes MUST NOT allow them for these files.'''
    registry: Any = FORMAT_REGISTRY if format_id in {'arcade', 'unknown-cue'} else CONTAINER_REGISTRY
    fmt = registry[format_id]
    assert fmt.META.output_extensions == {extension} < fmt.META.file_extensions
    assert registry.output_extension(fmt) == extension


@pytest.mark.parametrize('kind', ('rom', 'patch', 'container', 'dat'))
def test_preferred_extensions(kind: str) -> None:
    '''Built-in formats that FRIT can write with several extensions MUST prefer one, as a warning is logged for those that do not.'''
    formats = [x.META for x in _registry(kind).formats.values() if len(x.META.output_extensions) > 1]
    writable = {'rom': 'converter', 'patch': 'create', 'container': 'writable', 'dat': 'writable'}[kind]
    checked = [meta for meta in formats if getattr(meta, writable)]
    assert checked
    assert [meta.id for meta in checked if meta.preferred_extension is None] == []


@pytest.mark.parametrize(('format_id', 'extension'), (
    ('atari-7800-raw', '.bin'),
    ('nintendo-64-native', '.z64'),
    ('nintendo-gameboy-advance', '.gba'),
    ('nintendo-64-byte-swapped', '.v64'),
    ('super-nintendo-entertainment-system-raw', '.sfc'),
    ('nintendo-3ds-cxi', '.cxi'),
    ('sega-mega-cd-iso', '.iso'),
    ('unknown-udf', '.iso'),
))
def test_usual_extensions(format_id: str, extension: str) -> None:
    '''Files MUST get the extension that is usual for the format, and not one that is only accepted for it.'''
    assert FORMAT_REGISTRY.output_extension(cast('type[ROM]', FORMAT_REGISTRY[format_id])) == extension


@pytest.mark.parametrize('modname', tuple(_BUILTIN_PLUGINS))
def test_builtin_plugins(modname: str) -> None:
    '''The built-in plugin modules MUST provide one valid format plugin for each format module.'''
    module = importlib.import_module(modname)

    assert isinstance(module, FritPluginModule)
    assert module.FRIT_PLUGIN_API_MIN_VERSION == (1, 0)
    plugins = validate_plugin_module(modname, module).FRIT_PLUGINS
    assert set(plugins) == set(_BUILTIN_PLUGINS[modname])

    for pid, plugin in plugins.items():
        # ROM plugin IDs join the manufacturer package and the platform module with an underscore.
        module_suffix = pid.replace('_', '.', 1) if modname == 'frit.core.formats' else pid

        assert issubclass(plugin, FormatPlugin)
        assert plugin.MODULES == (f'{modname}.{module_suffix}',)


def test_builtin_database_plugins() -> None:
    from frit.core.dat import databases
    from frit.core.dat.plugin import DatabasePlugin

    assert set(databases.FRIT_PLUGINS) == {
        'bizhawk', 'fbneo', 'libretro', 'lost_level_archive', 'mame', 'nointro', 'redump', 'retroachievements', 'tosec',
    }
    for plugin_id, plugin in databases.FRIT_PLUGINS.items():
        assert issubclass(plugin, DatabasePlugin)
        assert plugin.DB_INFO.db_id == plugin_id
        assert plugin.__module__ == f'frit.core.dat.databases.{plugin_id}'


def test_required_dat_format() -> None:
    '''The frit DAT cache format MUST be registered as a required format, without being provided by a plugin.'''
    assert DATABASE_REGISTRY['frit-dat-cache-v1'] is DATCache
    assert DATABASE_REGISTRY._required == {'frit-dat-cache-v1'}
    assert all('frit_cache' not in plugin.MODULES[0] for plugin in dat_formats.FRIT_PLUGINS.values())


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
    assert set(BUILTIN_MODULES) <= set(modules)

    for modname in modules:
        PLUGIN_MANAGER.unload_plugin_module(modname)

    for kind in ('rom', 'patch', 'container'):
        assert _registry(kind)._current().formats == {}

    assert set(DATABASE_REGISTRY._current().formats) == {'frit-dat-cache-v1'}

    for modname in modules:
        PLUGIN_MANAGER.reload_plugin_module(modname)

    snapshot = json.loads(_SNAPSHOT.read_text(encoding='utf-8'))
    assert sorted(naming.REGISTRY) == snapshot['naming']['formats']

    for kind in ('rom', 'patch', 'container', 'dat'):
        registry = _registry(kind)
        assert _snapshot(registry) == _without_unavailable(snapshot[kind], registry)


def test_builtin_naming_formats() -> None:
    '''The naming registry MUST hold every declared built-in parser at its recorded priority.'''
    expected = json.loads(_SNAPSHOT.read_text(encoding='utf-8'))['naming']
    registry = naming.REGISTRY
    assert sorted(registry) == expected['formats']
    assert {key: registry[key]._PRIO for key in registry} == expected['priorities']
    declared = _declared_formats('frit.core.file.naming')
    assert len(declared) == len({id(x) for x in declared})
    assert {x.ID for x in declared} == set(registry)
    assert all(registry[x.ID] is x for x in declared)


def test_manufacturer_exports_load_only_requested_modules() -> None:
    '''Manufacturer namespaces and their public exports defer loading unrelated sibling formats.'''
    from subprocess import run

    run((sys.executable, '-c', '''
import sys
from frit.core.formats import fallback, nec
for name in ('nec.pcfx', 'nec.pc88', 'nec.pce', 'fallback.psf', 'fallback.disc'):
    assert f'frit.core.formats.{name}' not in sys.modules, name
assert nec.PCFXCUE.META.id == 'nec-pc-fx-cue'
assert fallback.GenericPSF.META.id == 'unknown-portable-sound-format'
for name in ('nec.pc88', 'nec.pce', 'fallback.disc'):
    assert f'frit.core.formats.{name}' not in sys.modules, name
'''), check=True)


def test_test_rom_formats() -> None:
    '''Each ROM recorded in tests/data/roms.json MUST name the canonical ID of a registered format.'''
    roms = json.loads((_SNAPSHOT.parent / 'roms.json').read_text(encoding='utf-8'))
    assert [rom['format'] for rom in roms if rom['format'] not in FORMAT_REGISTRY.formats] == []


@pytest.mark.romtest
def test_view_derivations(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''Every DERIVED view of the test data in each built-in ROM format it matches MUST state how it was derived.'''
    data = _SNAPSHOT.parent
    files = [path.relative_to(data).as_posix() for path in data.rglob('*') if path.is_file() and path.suffix not in ('.json', '.md')]
    # Sheets need the files they name next to them, so the test data is unpacked into one directory.
    for name in (*files, *SYNTHETIC_ROMS):
        target = tmp_path / name.removesuffix('.zst')
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(get_test_data(name.removesuffix('.zst')), target)

    derived = set()
    # Patches and the audio tracks of discs are not ROMs, and probing the tracks as cassette recordings is slow.
    skipped = ('.bps', '.fdat', '.ips', '.ups', '.wav')
    for path in sorted(path for path in tmp_path.rglob('*') if path.is_file() and path.suffix not in skipped):
        for fmt, match in FORMAT_REGISTRY.detect_format(path, return_all=True):
            # Weaker matches, such as by extension only, may not be loadable.
            if match < FormatMatch.STRUCTURE_MATCH:
                continue
            for view in fmt(path).match_views:
                assert (view.role is ROMViewRole.STORED) is not bool(view.derivations), (path.name, fmt.META.id, view)
                assert view.role is ROMViewRole.STORED or view.path is None, (path.name, fmt.META.id, view)
                if view.derivations:
                    derived.add(fmt.META.id)

    assert {'nintendo-entertainment-system-ines', 'sony-playstation-1-chd'} <= derived


@pytest.mark.parametrize(('plugin_id', 'format_id'), (
    ('apple_apple2', 'apple-ii-d13'),
    ('microsoft_dos', 'microsoft-dos-bat'),
    ('microsoft_msx', 'microsoft-msx-td0'),
    ('ibm_pc', 'ibm-pc-td0'),
))
def test_cache_refreshes_format_reports_across_dos_release(plugin_id: str, format_id: str) -> None:
    plugin_type = FRIT_PLUGINS[plugin_id]
    assert isinstance(plugin_type, type) and issubclass(plugin_type, FormatPlugin)
    plugin = plugin_type(None)
    assert plugin.rom_info_cache_action(format_id, '0.2.0', '0.2.1') is ROMInfoCacheAction.REFRESH_ALL
    assert plugin.rom_info_cache_action(format_id, '0.2.1', '0.2.2') is ROMInfoCacheAction.KEEP


def test_canonical_extensions() -> None:
    '''The extension of data without a header MUST be one that the format of such data uses, if there is one.'''
    headerless = {
        'atari-lynx-lnx': 'atari-lynx-raw', 'atari-lynx-lnx2': 'atari-lynx-raw', 'atari-5200-car': 'atari-5200-raw',
        'atari-7800-a78': 'atari-7800-raw', 'atari-st-cart-stc': 'atari-st-cart-raw', 'bandai-sufami-turbo-copier': 'bandai-sufami-turbo-raw',
        'nec-pc-engine-copier': 'nec-pc-engine-raw', 'nec-supergrafx-copier': 'nec-supergrafx-raw',
        'nintendo-satellaview-swc': 'nintendo-satellaview-raw', 'nintendo-ds-decrypted-supercard': 'nintendo-ds-decrypted',
        'nintendo-dsi-decrypted-supercard': 'nintendo-dsi-decrypted',
        'nintendo-dsi-digital-decrypted-supercard': 'nintendo-dsi-digital-decrypted',
        'super-nintendo-entertainment-system-swc': 'super-nintendo-entertainment-system-raw',
        'nintendo-entertainment-system-ines': 'nintendo-entertainment-system-raw',
        'nintendo-entertainment-system-nes2.0': 'nintendo-entertainment-system-raw',
        'nintendo-entertainment-system-tnes': 'nintendo-entertainment-system-raw',
        # There are no formats for these without a header.
        'atari-8bit-car': None, 'ibm-pcjr-jrc': None,
    }
    declared = {
        fmt.META.id: fmt.META.canonical_extension for fmt in FORMAT_REGISTRY.formats.values()
        if issubclass(fmt, HeaderROM) and fmt.META.canonical_extension is not None
    }
    assert declared.keys() == headerless.keys()
    assert [
        (format_id, extension) for format_id, extension in declared.items()
        if (raw := headerless[format_id]) is not None and extension not in FORMAT_REGISTRY[raw].META.file_extensions
    ] == []
    # These headers do not only precede an exact dump.
    assert {'super-nintendo-entertainment-system-gdsf', 'amstrad-gx4000-cpr', 'nintendo-gameboy-gbx'}.isdisjoint(declared)


@pytest.mark.parametrize('format_id', ('nintendo-fds-fwnes', 'nintendo-fds-qd-tnes'))
def test_cache_refreshes_disks_with_headers(format_id: str) -> None:
    '''Cached reports that lack the view without the header MUST NOT be used.'''
    plugin_type = FRIT_PLUGINS['nintendo_fds']
    assert isinstance(plugin_type, type) and issubclass(plugin_type, FormatPlugin)
    plugin = plugin_type(None)
    assert plugin.rom_info_cache_action(format_id, '0.3.0', '0.4.0') is ROMInfoCacheAction.REFRESH_ALL
    assert plugin.rom_info_cache_action(format_id, '0.4.0', '0.5.0') is ROMInfoCacheAction.KEEP
    assert plugin.rom_info_cache_action('nintendo-fds', '0.3.0', '0.4.0') is ROMInfoCacheAction.KEEP


@pytest.mark.parametrize('format_id', ('media-cdg-chd', 'media-cdeg-chd'))
def test_cache_refreshes_cds_with_graphics(format_id: str) -> None:
    '''Cached reports that lack the tracks with their graphics MUST NOT be used.'''
    plugin_type = FRIT_PLUGINS['media_cd']
    assert isinstance(plugin_type, type) and issubclass(plugin_type, FormatPlugin)
    plugin = plugin_type(None)
    assert plugin.rom_info_cache_action(format_id, '0.3.0', '0.4.0') is ROMInfoCacheAction.REFRESH_ALL
    assert plugin.rom_info_cache_action(format_id, '0.4.0', '0.5.0') is ROMInfoCacheAction.KEEP
    assert plugin.rom_info_cache_action('media-audio-cd-toc', '0.3.0', '0.4.0') is ROMInfoCacheAction.KEEP


def test_cache_refreshes_lutro_package_reports() -> None:
    plugin_type = FRIT_PLUGINS['lutro_lutro']
    assert isinstance(plugin_type, type) and issubclass(plugin_type, FormatPlugin)
    plugin = plugin_type(None)
    assert plugin.rom_info_cache_action('lutro-lutro', '0.3.0', '0.3.1') is ROMInfoCacheAction.REFRESH_ALL
    assert plugin.rom_info_cache_action('lutro-lutro', '0.2.0', '0.4.0') is ROMInfoCacheAction.REFRESH_ALL
    assert plugin.rom_info_cache_action('lutro-lutro', '0.3.1', '0.4.0') is ROMInfoCacheAction.KEEP
    assert plugin.rom_info_cache_action('unrelated', '0.3.0', '0.3.1') is ROMInfoCacheAction.KEEP


def test_cache_refreshes_gamecube_discs() -> None:
    '''Cached reports with libretro IDs based on serial numbers that RetroArch does not read MUST NOT be used.'''
    plugin_type = FRIT_PLUGINS['nintendo_gamecube']
    assert isinstance(plugin_type, type) and issubclass(plugin_type, FormatPlugin)
    plugin = plugin_type(None)
    for format_id in ('nintendo-gamecube', 'nintendo-gamecube-gcz', 'nintendo-gamecube-iso'):
        assert plugin.rom_info_cache_action(format_id, '0.2.0', '0.4.0') is ROMInfoCacheAction.REFRESH_ALL
        assert plugin.rom_info_cache_action(format_id, '0.3.0', '0.3.1') is ROMInfoCacheAction.REFRESH_ALL
        assert plugin.rom_info_cache_action(format_id, '0.4.0', '0.5.0') is ROMInfoCacheAction.KEEP
    assert plugin.rom_info_cache_action('nintendo-gamecube-rvz', '0.3.0', '0.4.0') is ROMInfoCacheAction.KEEP


def test_cache_refreshes_wii_discs() -> None:
    '''Cached reports with RetroAchievements hashes that do not match those of RetroAchievements MUST NOT be used.'''
    plugin_type = FRIT_PLUGINS['nintendo_wii']
    assert isinstance(plugin_type, type) and issubclass(plugin_type, FormatPlugin)
    plugin = plugin_type(None)
    changed = {fmt.META.id for fmt in FORMAT_REGISTRY.formats.values() if fmt.META.ra_hash is RAWiiHash}
    assert len(changed) == 8
    for format_id in (*changed, 'nintendo-wii'):
        assert plugin.rom_info_cache_action(format_id, '0.3.0', '0.4.0') is ROMInfoCacheAction.REFRESH_ALL
        assert plugin.rom_info_cache_action(format_id, '0.4.0', '0.5.0') is ROMInfoCacheAction.KEEP
    assert plugin.rom_info_cache_action('nintendo-wii-wad', '0.3.0', '0.4.0') is ROMInfoCacheAction.KEEP


def test_canonical_images() -> None:
    '''Only disc images that hold all data of the original MUST be declared to be exact.'''
    assert {
        fmt.META.id for fmt in FORMAT_REGISTRY.formats.values() if issubclass(fmt, OpticalROM) and fmt._CANONICAL_IMAGE
    } == {f'nintendo-{platform}-{kind}' for platform in ('gamecube', 'wii') for kind in ('gcz', 'rvz', 'wia')}
