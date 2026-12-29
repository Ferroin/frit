# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Regression tests for runtime availability of declared public exports.'''


lazy import frit.core.formats as export_module

lazy from frit.core.formats import _Atari5200Plugin
lazy from frit.core.plugin import FormatPlugin, ROMInfoCacheAction
lazy from frit.core.registry import FORMAT_REGISTRY


def test_declared_exports() -> None:
    '''Every declared public export MUST be available at runtime.'''
    for name in export_module.__all__:
        assert hasattr(export_module, name), name


def test_multi_file_formats() -> None:
    '''BIN/CUE and GDI formats MUST be marked as multi-file formats.'''
    for fmt in FORMAT_REGISTRY.formats.values():
        if fmt.META.file_extensions & {'.cue', '.gdi'}:
            assert fmt.META.multi_file is True, fmt.META.id


def test_atari_5200_cache_action() -> None:
    plugin = _Atari5200Plugin(None)
    assert plugin.rom_info_cache_action('atari-5200', '0.1.0', '0.2.0') is ROMInfoCacheAction.REFRESH_ALL
    assert plugin.rom_info_cache_action('atari-5200', 'bad', '0.2.0') is ROMInfoCacheAction.REFRESH_ALL
    assert plugin.rom_info_cache_action('atari-5200', '0.2.0', '0.3.0') is ROMInfoCacheAction.KEEP


def test_fallback_chd_cache_action() -> None:
    plugin_type = export_module.FRIT_PLUGINS['fallback_disc']
    assert isinstance(plugin_type, type) and issubclass(plugin_type, FormatPlugin)
    plugin = plugin_type(None)
    assert plugin.rom_info_cache_action('unknown-chd', '0.1.0', '0.3.0') is ROMInfoCacheAction.REFRESH_ALL
    assert plugin.rom_info_cache_action('unknown-chd', '0.2.0', '0.3.0') is ROMInfoCacheAction.REFRESH_ALL
    assert plugin.rom_info_cache_action('unknown-cue', '0.2.0', '0.3.0') is ROMInfoCacheAction.KEEP


def test_j2me_cache_action() -> None:
    '''Descriptors and JAR files MUST be detected again for the release that pairs them.'''
    plugin_type = export_module.FRIT_PLUGINS['j2me_midp']
    assert isinstance(plugin_type, type) and issubclass(plugin_type, FormatPlugin)
    plugin = plugin_type(None)
    for format_id in ('j2me-jad', 'j2me-jad-jar', 'j2me-jar'):
        assert plugin.rom_info_cache_action(format_id, '0.2.0', '0.4.0') is ROMInfoCacheAction.REFRESH_ALL
        assert plugin.rom_info_cache_action(format_id, '0.3.0', '0.3.1') is ROMInfoCacheAction.REFRESH_ALL
        assert plugin.rom_info_cache_action(format_id, '0.4.0', '0.5.0') is ROMInfoCacheAction.KEEP


def test_playstation_2_cache_action() -> None:
    '''Disc images MUST be hashed again for the release that changes their libretro IDs.'''
    plugin_type = export_module.FRIT_PLUGINS['sony_ps2']
    assert isinstance(plugin_type, type) and issubclass(plugin_type, FormatPlugin)
    plugin = plugin_type(None)
    for kind in ('chd', 'chd-cd', 'cue', 'iso', 'isz'):
        format_id = f'sony-playstation-2-{kind}'
        assert format_id in export_module.REGISTRY.formats
        assert plugin.rom_info_cache_action(format_id, '0.2.0', '0.4.0') is ROMInfoCacheAction.REFRESH_ALL
        assert plugin.rom_info_cache_action(format_id, '0.3.0', '0.3.1') is ROMInfoCacheAction.REFRESH_ALL
        assert plugin.rom_info_cache_action(format_id, '0.4.0', '0.5.0') is ROMInfoCacheAction.KEEP
    assert plugin.rom_info_cache_action('sony-playstation-2-cso', '0.3.0', '0.4.0') is ROMInfoCacheAction.KEEP


def test_dosbox_pure_cache_action() -> None:
    '''Reports of game packages MUST be made again for the release that lists their softpatches, unless they are hashed again anyway.'''
    plugin_type = export_module.FRIT_PLUGINS['dosbox_pure']
    assert isinstance(plugin_type, type) and issubclass(plugin_type, FormatPlugin)
    plugin = plugin_type(None)
    assert plugin.rom_info_cache_action('dosbox-pure-dosz', '0.2.0', '0.4.0') is ROMInfoCacheAction.REFRESH_ALL
    assert plugin.rom_info_cache_action('dosbox-pure-dosz', '0.3.0', '0.3.1') is ROMInfoCacheAction.REFRESH_METADATA
    assert plugin.rom_info_cache_action('dosbox-pure-dosz', '0.4.0', '0.5.0') is ROMInfoCacheAction.KEEP
    assert plugin.rom_info_cache_action('dosbox-pure-dosc', '0.3.0', '0.4.0') is ROMInfoCacheAction.KEEP


def test_nuon_cache_action() -> None:
    plugin_type = export_module.FRIT_PLUGINS['vmlabs_nuon']
    assert isinstance(plugin_type, type) and issubclass(plugin_type, FormatPlugin)
    plugin = plugin_type(None)
    for format_id in ('vmlabs-nuon-bles', 'vmlabs-nuon-coff', 'vmlabs-nuon-romdisk'):
        assert plugin.rom_info_cache_action(format_id, '0.2.0', '0.4.0') is ROMInfoCacheAction.REFRESH_ALL
        assert plugin.rom_info_cache_action(format_id, '0.3.0', '0.3.1') is ROMInfoCacheAction.REFRESH_ALL
        assert plugin.rom_info_cache_action(format_id, '0.4.0', '0.5.0') is ROMInfoCacheAction.KEEP
    assert plugin.rom_info_cache_action('unknown-raw', '0.3.0', '0.4.0') is ROMInfoCacheAction.KEEP
