# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Regression tests for runtime availability of declared public exports.'''

import pytest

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


@pytest.mark.parametrize(('plugin_id', 'format_ids', 'other'), (
    ('atari_jaguarcd', ('atari-jaguar-cd-chd', 'atari-jaguar-cd-cue'), 'atari-jaguar-cd-toc'),
    ('fallback_disc', ('unknown-chd', 'unknown-cue'), 'unknown-toc'),
    ('sega_dreamcast', ('media-mil-cd-chd', 'media-mil-cd-cue', 'media-mil-cd-iso'), 'media-mil-cd-toc'),
    (
        'sony_psp',
        ('sony-playstation-portable-chd', 'sony-playstation-portable-chd-cd', 'sony-playstation-portable-iso'),
        'sony-playstation-portable-cso',
    ),
))
def test_missing_libretro_id_cache_action(plugin_id: str, format_ids: tuple[str, ...], other: str) -> None:
    '''Disc images MUST be hashed again for the release that identifies those with a missing or wrong libretro ID as RetroArch does.'''
    plugin_type = export_module.FRIT_PLUGINS[plugin_id]
    assert isinstance(plugin_type, type) and issubclass(plugin_type, FormatPlugin)
    plugin = plugin_type(None)
    for format_id in format_ids:
        assert format_id in export_module.REGISTRY.formats
        for previous, current in (('0.1.0', '0.4.0'), ('0.2.0', '0.4.0'), ('0.3.0', '0.3.1')):
            assert plugin.rom_info_cache_action(format_id, previous, current) is ROMInfoCacheAction.REFRESH_ALL
        assert plugin.rom_info_cache_action(format_id, '0.4.0', '0.5.0') is ROMInfoCacheAction.KEEP
    assert other in export_module.REGISTRY.formats
    assert plugin.rom_info_cache_action(other, '0.3.0', '0.4.0') is ROMInfoCacheAction.KEEP


@pytest.mark.parametrize(('plugin_id', 'format_ids', 'other'), (
    ('nintendo_gba', ('nintendo-gameboy-advance',), 'nintendo-gameboy-advance-rom-weaver-trimmed'),
    ('nintendo_ds', ('nintendo-ds-decrypted', 'nintendo-dsi-decrypted'), 'nintendo-ds-decrypted-supercard'),
    ('nintendo_n3ds', ('nintendo-3ds-cci', 'nintendo-3ds-zcci', 'nintendo-3ds-cxi'), 'nintendo-3ds-cia'),
))
def test_rom_weaver_cache_action(plugin_id: str, format_ids: tuple[str, ...], other: str) -> None:
    '''ROMs MUST be read again for the release that gives those with the footer of Rom Weaver a format of their own.'''
    plugin_type = export_module.FRIT_PLUGINS[plugin_id]
    assert isinstance(plugin_type, type) and issubclass(plugin_type, FormatPlugin)
    plugin = plugin_type(None)
    for format_id in format_ids:
        assert format_id in export_module.REGISTRY.formats
        for previous, current in (('0.2.0', '0.4.0'), ('0.3.0', '0.3.1'), ('0.4.0', '0.3.0')):
            assert plugin.rom_info_cache_action(format_id, previous, current) is ROMInfoCacheAction.REFRESH_ALL
        assert plugin.rom_info_cache_action(format_id, '0.4.0', '0.5.0') is ROMInfoCacheAction.KEEP
    assert other in export_module.REGISTRY.formats
    assert plugin.rom_info_cache_action(other, '0.3.0', '0.4.0') is ROMInfoCacheAction.KEEP


def test_fallback_chd_cache_action() -> None:
    '''Generic CHD images MUST be hashed again for each release that changed them, whichever of them an upgrade crosses.'''
    plugin_type = export_module.FRIT_PLUGINS['fallback_disc']
    assert isinstance(plugin_type, type) and issubclass(plugin_type, FormatPlugin)
    plugin = plugin_type(None)
    for previous, current in (
        ('0.1.0', '0.3.0'), ('0.2.0', '0.3.0'), ('0.3.0', '0.2.0'), ('0.1.0', '0.4.0'), ('0.2.0', '0.4.0'), ('0.3.0', '0.4.0'),
    ):
        assert plugin.rom_info_cache_action('unknown-chd', previous, current) is ROMInfoCacheAction.REFRESH_ALL
    assert plugin.rom_info_cache_action('unknown-chd', '0.1.0', '0.2.0') is ROMInfoCacheAction.KEEP
    assert plugin.rom_info_cache_action('unknown-chd', '0.4.0', '0.5.0') is ROMInfoCacheAction.KEEP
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


@pytest.mark.parametrize('module', ('bd', 'cd', 'dvd', 'sacd', 'umd'))
def test_media_libretro_cache_action(module: str) -> None:
    '''BIN/CUE and CHD images MUST be hashed again for the release that changes how their libretro IDs are found.'''
    plugin_type = export_module.FRIT_PLUGINS[f'media_{module}']
    assert isinstance(plugin_type, type) and issubclass(plugin_type, FormatPlugin)
    plugin = plugin_type(None)
    suffixes = ('-cue', '-chd', '-chd-cd')
    format_ids = [
        fmt.META.id for fmt in FORMAT_REGISTRY.formats.values()
        if fmt.__module__ == f'frit.core.formats.media.{module}' and fmt.META.id.endswith(suffixes)
    ]
    assert {format_id.endswith('-cue') for format_id in format_ids} == {False, True}
    for format_id in format_ids:
        assert plugin.rom_info_cache_action(format_id, '0.3.0', '0.4.0') is ROMInfoCacheAction.REFRESH_ALL, format_id
        assert plugin.rom_info_cache_action(format_id, '0.4.0', '0.5.0') is ROMInfoCacheAction.KEEP, format_id


@pytest.mark.parametrize(('plugin_id', 'format_ids'), (
    ('fujitsu_fmtowns', ('fujitsu-fm-towns-chd', 'fujitsu-fm-towns-cue')),
    ('nec_pcecd', ('nec-pc-engine-cd-chd', 'nec-pc-engine-cd-cue')),
    ('nec_pcfx', ('nec-pc-fx-chd', 'nec-pc-fx-cue')),
    ('philips_cdi', ('philips-cd-i-chd', 'philips-cd-i-cue')),
    ('sega_dreamcast', ('sega-dreamcast-chd', 'sega-dreamcast-cue', 'sega-dreamcast-gdi')),
    ('sega_mcd', ('sega-mega-cd-chd', 'sega-mega-cd-cue')),
    ('sega_saturn', ('sega-saturn-chd', 'sega-saturn-cue')),
    ('snk_neocd', ('snk-neo-geo-cd-chd', 'snk-neo-geo-cd-cue')),
    ('sony_ps1', ('sony-playstation-1-chd', 'sony-playstation-1-cue', 'sony-playstation-1-iso')),
    ('threedo_threedo', ('3do-3do-chd', '3do-3do-cue')),
))
def test_libretro_data_track_cache_action(plugin_id: str, format_ids: tuple[str, ...]) -> None:
    '''Disc images MUST be hashed again for the release that selects their data tracks as RetroArch does.'''
    plugin_type = export_module.FRIT_PLUGINS[plugin_id]
    assert isinstance(plugin_type, type) and issubclass(plugin_type, FormatPlugin)
    plugin = plugin_type(None)
    for format_id in format_ids:
        assert format_id in export_module.REGISTRY.formats
        assert plugin.rom_info_cache_action(format_id, '0.2.0', '0.4.0') is ROMInfoCacheAction.REFRESH_ALL
        assert plugin.rom_info_cache_action(format_id, '0.3.0', '0.3.1') is ROMInfoCacheAction.REFRESH_ALL
        assert plugin.rom_info_cache_action(format_id, '0.4.0', '0.5.0') is ROMInfoCacheAction.KEEP
    other = format_ids[0].removesuffix('-chd') + '-toc'
    assert other in export_module.REGISTRY.formats
    assert plugin.rom_info_cache_action(other, '0.3.0', '0.4.0') is ROMInfoCacheAction.KEEP


@pytest.mark.parametrize(('plugin_id', 'format_id'), (
    ('fallback_disc', 'unknown-isz'),
    ('media_bd', 'media-bd-video-isz'),
    ('media_dvd', 'media-dvd-video-isz'),
    ('media_sacd', 'media-sacd-isz'),
    ('media_umd', 'media-umd-video-isz'),
    ('nintendo_gamecube', 'nintendo-gamecube-isz'),
    ('nintendo_wii', 'nintendo-wii-isz'),
    ('sega_dreamcast', 'media-mil-cd-isz'),
    ('sega_mcd', 'sega-mega-cd-isz'),
    ('sega_saturn', 'sega-saturn-isz'),
    ('sony_ps1', 'sony-playstation-1-isz'),
    ('sony_psp', 'sony-playstation-portable-isz'),
    ('threedo_threedo', '3do-3do-isz'),
))
def test_isz_libretro_cache_action(plugin_id: str, format_id: str) -> None:
    '''ISZ images MUST be hashed again for the release that identifies them by the CRC32 of the file, as RetroArch does.'''
    plugin_type = export_module.FRIT_PLUGINS[plugin_id]
    assert isinstance(plugin_type, type) and issubclass(plugin_type, FormatPlugin)
    plugin = plugin_type(None)
    assert format_id in export_module.REGISTRY.formats
    assert plugin.rom_info_cache_action(format_id, '0.2.0', '0.4.0') is ROMInfoCacheAction.REFRESH_ALL
    assert plugin.rom_info_cache_action(format_id, '0.3.0', '0.3.1') is ROMInfoCacheAction.REFRESH_ALL
    assert plugin.rom_info_cache_action(format_id, '0.4.0', '0.5.0') is ROMInfoCacheAction.KEEP


@pytest.mark.parametrize(('plugin_id', 'format_ids'), (
    ('apple_macos', ('apple-macos-pef',)),
    ('commodore_amiga', ('commodore-amiga-hunk',)),
    ('dosbox_pure', ('dosbox-pure-dosc', 'dosbox-pure-dosz')),
    ('fallback_coff', ('unknown-coff',)),
    ('fallback_csw', ('unknown-csw',)),
    ('fallback_d88', ('unknown-d88',)),
    ('fallback_dsk', ('unknown-dsk', 'unknown-edsk')),
    ('fallback_elf', ('unknown-elf',)),
    ('fallback_mfm', ('unknown-mfm',)),
    ('fallback_raw', ('unknown-raw',)),
    ('fallback_td0', ('unknown-td0',)),
    ('fallback_tzx', ('unknown-tzx',)),
    ('fallback_voc', ('unknown-voc',)),
    ('fallback_wav', ('unknown-wav',)),
    ('ibm_pc', (
        'ibm-pc-dsk', 'ibm-pc-edsk', 'ibm-pc-floppy', 'ibm-pc-hd-raw', 'ibm-pc-mfm', 'ibm-pc-qcow', 'ibm-pc-qcow2', 'ibm-pc-td0', 'ibm-pc-vhd',
    )),
    ('ibm_pcjr', ('ibm-pcjr-jrc',)),
    ('microsoft_dos', ('microsoft-dos-bat', 'microsoft-dos-com', 'microsoft-dos-mz')),
    ('microsoft_windows', (
        'microsoft-windows-le', 'microsoft-windows-lx', 'microsoft-windows-ne', 'microsoft-windows-pe', 'microsoft-windows-pe32plus',
    )),
    ('nintendo_n3ds', ('nintendo-3ds-cxi',)),
))
def test_libretro_id_cache_action(plugin_id: str, format_ids: tuple[str, ...]) -> None:
    '''Files MUST be hashed again for the release that gives them a libretro ID or changes it.'''
    plugin_type = export_module.FRIT_PLUGINS[plugin_id]
    assert isinstance(plugin_type, type) and issubclass(plugin_type, FormatPlugin)
    plugin = plugin_type(None)
    for format_id in format_ids:
        assert format_id in export_module.REGISTRY.formats
        assert plugin.rom_info_cache_action(format_id, '0.2.0', '0.4.0') is ROMInfoCacheAction.REFRESH_ALL
        assert plugin.rom_info_cache_action(format_id, '0.3.0', '0.3.1') is ROMInfoCacheAction.REFRESH_ALL
        assert plugin.rom_info_cache_action(format_id, '0.4.0', '0.5.0') is ROMInfoCacheAction.KEEP
    assert plugin.rom_info_cache_action('unrelated', '0.3.0', '0.4.0') is ROMInfoCacheAction.KEEP


def test_nuon_cache_action() -> None:
    plugin_type = export_module.FRIT_PLUGINS['vmlabs_nuon']
    assert isinstance(plugin_type, type) and issubclass(plugin_type, FormatPlugin)
    plugin = plugin_type(None)
    for format_id in ('vmlabs-nuon-bles', 'vmlabs-nuon-coff', 'vmlabs-nuon-romdisk'):
        assert plugin.rom_info_cache_action(format_id, '0.2.0', '0.4.0') is ROMInfoCacheAction.REFRESH_ALL
        assert plugin.rom_info_cache_action(format_id, '0.3.0', '0.3.1') is ROMInfoCacheAction.REFRESH_ALL
        assert plugin.rom_info_cache_action(format_id, '0.4.0', '0.5.0') is ROMInfoCacheAction.KEEP
    assert plugin.rom_info_cache_action('unknown-raw', '0.3.0', '0.4.0') is ROMInfoCacheAction.KEEP


@pytest.mark.parametrize(('plugin_id', 'format_ids'), (
    ('fallback_disc', ('unknown-iso9660', 'unknown-udf')),
    ('fujitsu_fmtowns', ('fujitsu-fm-towns-iso',)),
    ('media_bd', ('media-bd-video-iso',)),
    ('media_dvd', ('media-dvd-video-iso',)),
    ('media_sacd', ('media-sacd-iso',)),
    ('media_umd', ('media-umd-video-iso',)),
    ('sega_mcd', ('sega-mega-cd-iso', 'sega-mega-cd-raw')),
    ('sega_saturn', ('sega-saturn-iso',)),
    ('sony_ps1', ('sony-playstation-1-iso',)),
    ('sony_ps2', ('sony-playstation-2-iso',)),
    ('threedo_threedo', ('3do-3do-cooked', '3do-3do-iso')),
))
def test_bare_image_libretro_cache_action(plugin_id: str, format_ids: tuple[str, ...]) -> None:
    '''Images without a descriptor MUST be hashed again for the release that identifies them by extension as RetroArch does.'''
    plugin_type = export_module.FRIT_PLUGINS[plugin_id]
    assert isinstance(plugin_type, type) and issubclass(plugin_type, FormatPlugin)
    plugin = plugin_type(None)
    for format_id in format_ids:
        assert format_id in export_module.REGISTRY.formats
        assert plugin.rom_info_cache_action(format_id, '0.3.0', '0.4.0') is ROMInfoCacheAction.REFRESH_ALL
        assert plugin.rom_info_cache_action(format_id, '0.4.0', '0.5.0') is ROMInfoCacheAction.KEEP


@pytest.mark.parametrize(('plugin_id', 'format_id'), (
    ('atari_st', 'atari-st-hdd'),
    ('commodore_cbm8bit', 'commodore-8bit-g64'),
    ('fallback_d88', 'unknown-d88'),
    ('fallback_disc', 'unknown-cue'),
    ('fujitsu_fmtowns', 'fujitsu-fm-towns-d88'),
    ('fujitsu_fmtowns', 'fujitsu-fm-towns-hdd'),
    ('ibm_pc', 'ibm-pc-floppy'),
    ('nec_pc88', 'nec-pc-88-d88'),
    ('sega_sg1k', 'sega-sg-1000'),
    ('welback_megaduck', 'welback-megaduck'),
))
def test_alias_extension_cache_action(plugin_id: str, format_id: str) -> None:
    '''Formats gaining alias file extensions MUST refresh cached reports across the release.'''
    plugin_type = export_module.FRIT_PLUGINS[plugin_id]
    assert isinstance(plugin_type, type) and issubclass(plugin_type, FormatPlugin)
    plugin = plugin_type(None)
    assert format_id in export_module.REGISTRY.formats
    assert plugin.rom_info_cache_action(format_id, '0.2.0', '0.4.0') is ROMInfoCacheAction.REFRESH_ALL
    assert plugin.rom_info_cache_action(format_id, '0.3.0', '0.3.1') is ROMInfoCacheAction.REFRESH_ALL
    assert plugin.rom_info_cache_action(format_id, '0.4.0', '0.5.0') is ROMInfoCacheAction.KEEP
