# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format handling for frit.

   Most users will want to use the REGISTRY object to do format lookups
   instead of directly interacting with the format modules themselves.

   This package is also the plugin module providing the built-in ROM
   formats, with one plugin for each platform module. The ID of each plugin
   is the name of the manufacturer package and the name of the platform
   module, separated by an underscore, such as `nintendo_nes`. The modules
   are only imported when their plugin is loaded, which happens when
   `REGISTRY` is first read.'''

from typing import TYPE_CHECKING

from ._plugin.cache import PlatformDetectionPlugin, changed_formats_plugin, crossed_release
from ._plugin.chd import CHDCDPluginConfig, chd_plugin
from ._plugin.ds import DSPlugin
from ._plugin.neosd import NeoSDPlugin
from ._plugin.psp import PSPPlugin
from ._plugin.rvz import GameCubePlugin
from ._plugin.wii import WiiPlugin
from ..plugin import FormatPlugin, PluginKind, ROMInfoCacheAction, format_plugin
from ..version import VERSION
lazy from . import (
    amstrad,
    apple,
    arcade,
    arduboy,
    atari,
    bandai,
    bizhawk,
    bytepusher,
    chailove,
    chip8,
    coleco,
    commodore,
    doom,
    dosbox,
    elektor,
    emerson,
    fairchild,
    fallback,
    fujitsu,
    gce,
    ibm,
    interton,
    j2me,
    lowresnx,
    lutro,
    madrigal,
    magnavox,
    mattel,
    media,
    microsoft,
    nec,
    nintendo,
    palm,
    philips,
    pico8,
    sega,
    sinclair,
    snk,
    sony,
    threedo,
    tic80,
    timex,
    uzebox,
    vircon32,
    vmlabs,
    wasm4,
    watara,
    welback,
)
lazy from ..registry import FORMAT_REGISTRY as REGISTRY

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Final, Self

#: The manufacturer packages and platform modules providing the built-in ROM formats.
_MODULES: Final = (
    ('amstrad', 'cpc'),
    ('amstrad', 'gx4000'),
    ('apple', 'apple2'),
    ('apple', 'macos'),
    ('arcade', 'arcade'),
    ('arduboy', 'arduboy'),
    ('atari', 'a2600'),
    ('atari', 'a5200'),
    ('atari', 'a7800'),
    ('atari', 'a8bit'),
    ('atari', 'jaguar'),
    ('atari', 'jaguarcd'),
    ('atari', 'lynx'),
    ('atari', 'st'),
    ('bandai', 'sufami_turbo'),
    ('bandai', 'wonderswan'),
    ('bizhawk', 'multidisk'),
    ('bytepusher', 'bytepusher'),
    ('chailove', 'chailove'),
    ('chip8', 'chip8'),
    ('coleco', 'colecovision'),
    ('commodore', 'amiga'),
    ('commodore', 'c128'),
    ('commodore', 'c64'),
    ('commodore', 'cbm2'),
    ('commodore', 'cbm8bit'),
    ('commodore', 'plus4'),
    ('commodore', 'vic20'),
    ('doom', 'doom'),
    ('dosbox', 'pure'),
    ('elektor', 'tvgc'),
    ('emerson', 'arcadia2001'),
    ('fairchild', 'channel_f'),
    ('fallback', 'coff'),
    ('fallback', 'csw'),
    ('fallback', 'd88'),
    ('fallback', 'disc'),
    ('fallback', 'dsk'),
    ('fallback', 'elf'),
    ('fallback', 'mfm'),
    ('fallback', 'psf'),
    ('fallback', 'raw'),
    ('fallback', 'td0'),
    ('fallback', 'tzx'),
    ('fallback', 'voc'),
    ('fallback', 'wav'),
    ('fujitsu', 'fmtowns'),
    ('gce', 'vectrex'),
    ('ibm', 'pc'),
    ('ibm', 'pcjr'),
    ('interton', 'vc4000'),
    ('j2me', 'midp'),
    ('lowresnx', 'lowresnx'),
    ('lutro', 'lutro'),
    ('madrigal', 'mgw'),
    ('magnavox', 'odyssey2'),
    ('mattel', 'intellicart'),
    ('mattel', 'intellivision'),
    ('media', 'bd'),
    ('media', 'cd'),
    ('media', 'dvd'),
    ('media', 'm3u'),
    ('media', 'sacd'),
    ('media', 'umd'),
    ('microsoft', 'dos'),
    ('microsoft', 'msx'),
    ('microsoft', 'windows'),
    ('microsoft', 'xbox'),
    ('nec', 'pc88'),
    ('nec', 'pce'),
    ('nec', 'pcecd'),
    ('nec', 'pcfx'),
    ('nintendo', 'ds'),
    ('nintendo', 'fds'),
    ('nintendo', 'gameboy'),
    ('nintendo', 'gamecube'),
    ('nintendo', 'gba'),
    ('nintendo', 'n3ds'),
    ('nintendo', 'n64'),
    ('nintendo', 'nes'),
    ('nintendo', 'pokemon_mini'),
    ('nintendo', 'satellaview'),
    ('nintendo', 'snes'),
    ('nintendo', 'virtual_boy'),
    ('nintendo', 'wii'),
    ('palm', 'palmos'),
    ('philips', 'cdi'),
    ('pico8', 'pico8'),
    ('sega', 'dreamcast'),
    ('sega', 'mcd'),
    ('sega', 'md'),
    ('sega', 'saturn'),
    ('sega', 'sg1k'),
    ('sega', 'sms'),
    ('sinclair', 'zx80'),
    ('sinclair', 'zx81'),
    ('sinclair', 'zx_spectrum'),
    ('snk', 'neocd'),
    ('snk', 'neosd'),
    ('snk', 'ngp'),
    ('sony', 'ps1'),
    ('sony', 'ps2'),
    ('sony', 'psp'),
    ('threedo', 'threedo'),
    ('tic80', 'tic80'),
    ('timex', 'ts2068'),
    ('uzebox', 'uzebox'),
    ('vircon32', 'vircon32'),
    ('vmlabs', 'nuon'),
    ('wasm4', 'wasm4'),
    ('watara', 'supervision'),
    ('welback', 'megaduck'),
)

FRIT_PLUGIN_API_MIN_VERSION: Final = (1, 0)
FRIT_PLUGIN_MODULE_NAME: Final = 'Built-in ROM formats'
FRIT_PLUGIN_VERSION: Final = VERSION
_CHD_PLUGINS: Final = frozendict({
    ('atari', 'jaguarcd'): (True, False),
    ('fallback', 'disc'): (True, True),
    ('media', 'bd'): (False, True),
    ('media', 'cd'): (True, False),
    ('media', 'dvd'): (False, True),
    ('media', 'sacd'): (True, True),
    ('media', 'umd'): (False, True),
    ('nec', 'pcecd'): (True, False),
    ('nec', 'pcfx'): (True, False),
    ('philips', 'cdi'): (True, False),
    ('sega', 'dreamcast'): (True, False),
    ('sega', 'mcd'): (True, False),
    ('sega', 'saturn'): (True, False),
    ('snk', 'neocd'): (True, False),
    ('sony', 'ps2'): (True, True),
    ('threedo', 'threedo'): (True, False),
})
_CHD_CHANGES: Final[Mapping[tuple[str, str], Mapping[str, tuple[int, int, int] | frozenset[tuple[int, int, int]]]]] = frozendict({
    # BIN/CUE images had no libretro ID. Those of CHD images of all systems are found without reading the parent of the CHD.
    ('atari', 'jaguarcd'): frozendict({'atari-jaguar-cd-chd': (0, 3, 0), 'atari-jaguar-cd-cue': (0, 3, 0)}),
    # BIN/CUE and CHD images had no libretro ID. RetroArch does not decode ISZ images of any system, so their libretro ID is
    # the CRC32 of the file, as is that of bare images without the .iso extension.
    ('fallback', 'disc'): frozendict({
        # The data for hashing also changed after 0.2.0.
        'unknown-chd': frozenset({(0, 2, 0), (0, 3, 0)}),
        'unknown-cue': (0, 3, 0),
        'unknown-iso9660': (0, 3, 0),
        'unknown-isz': (0, 3, 0),
        'unknown-udf': (0, 3, 0),
    }),
    # The libretro IDs of BIN/CUE images are also found if the CUE sheet names files with UTF-8 characters, and those
    # of CD-style CHD images include the pregap of the data track.
    ('media', 'bd'): frozendict({
        'media-bd-video-chd': (0, 3, 0),
        'media-bd-video-chd-cd': (0, 3, 0),
        'media-bd-video-cue': (0, 3, 0),
        'media-bd-video-iso': (0, 3, 0),
        'media-bd-video-isz': (0, 3, 0),
    }),
    ('media', 'cd'): frozendict({
        'media-audio-cd-chd': (0, 3, 0),
        'media-audio-cd-cue': (0, 3, 0),
        'media-cdeg-chd': (0, 3, 0),
        'media-cdeg-cue': (0, 3, 0),
        'media-cdg-chd': (0, 3, 0),
        'media-cdg-cue': (0, 3, 0),
        'media-enhanced-cd-chd': (0, 3, 0),
        'media-enhanced-cd-cue': (0, 3, 0),
        'media-pcd-chd': (0, 3, 0),
        'media-pcd-cue': (0, 3, 0),
        'media-svcd-chd': (0, 3, 0),
        'media-svcd-cue': (0, 3, 0),
        'media-vcd-chd': (0, 3, 0),
        'media-vcd-cue': (0, 3, 0),
    }),
    ('media', 'dvd'): frozendict({
        'media-dvd-video-chd': (0, 3, 0),
        'media-dvd-video-chd-cd': (0, 3, 0),
        'media-dvd-video-cue': (0, 3, 0),
        'media-dvd-video-iso': (0, 3, 0),
        'media-dvd-video-isz': (0, 3, 0),
    }),
    ('media', 'sacd'): frozendict({
        'media-sacd-chd': (0, 3, 0),
        'media-sacd-chd-cd': (0, 3, 0),
        'media-sacd-cue': (0, 3, 0),
        'media-sacd-iso': (0, 3, 0),
        'media-sacd-isz': (0, 3, 0),
    }),
    ('media', 'umd'): frozendict({
        'media-umd-video-chd': (0, 3, 0),
        'media-umd-video-chd-cd': (0, 3, 0),
        'media-umd-video-cue': (0, 3, 0),
        'media-umd-video-iso': (0, 3, 0),
        'media-umd-video-isz': (0, 3, 0),
    }),
    # The libretro ID uses the data track that RetroArch selects.
    ('nec', 'pcecd'): frozendict({'nec-pc-engine-cd-chd': (0, 3, 0), 'nec-pc-engine-cd-cue': (0, 3, 0)}),
    ('nec', 'pcfx'): frozendict({'nec-pc-fx-chd': (0, 3, 0), 'nec-pc-fx-cue': (0, 3, 0)}),
    ('philips', 'cdi'): frozendict({'philips-cd-i-chd': (0, 3, 0), 'philips-cd-i-cue': (0, 3, 0)}),
    ('sega', 'dreamcast'): frozendict({
        'media-mil-cd-chd': (0, 3, 0),
        'media-mil-cd-cue': (0, 3, 0),
        'media-mil-cd-iso': (0, 3, 0),
        'media-mil-cd-isz': (0, 3, 0),
        'sega-dreamcast-chd': (0, 3, 0),
        'sega-dreamcast-cue': (0, 3, 0),
        'sega-dreamcast-gdi': (0, 3, 0),
    }),
    ('sega', 'mcd'): frozendict({
        'sega-mega-cd-chd': (0, 3, 0),
        'sega-mega-cd-cue': (0, 3, 0),
        'sega-mega-cd-iso': (0, 3, 0),
        'sega-mega-cd-isz': (0, 3, 0),
        'sega-mega-cd-raw': (0, 3, 0),
    }),
    ('sega', 'saturn'): frozendict({
        'sega-saturn-chd': (0, 3, 0),
        'sega-saturn-cue': (0, 3, 0),
        'sega-saturn-iso': (0, 3, 0),
        'sega-saturn-isz': (0, 3, 0),
    }),
    ('snk', 'neocd'): frozendict({'snk-neo-geo-cd-chd': (0, 3, 0), 'snk-neo-geo-cd-cue': (0, 3, 0)}),
    # The libretro ID follows RetroArch's own detection.
    ('sony', 'ps2'): frozendict({
        'sony-playstation-2-chd': (0, 3, 0),
        'sony-playstation-2-chd-cd': (0, 3, 0),
        'sony-playstation-2-cue': (0, 3, 0),
        'sony-playstation-2-iso': (0, 3, 0),
        'sony-playstation-2-isz': (0, 3, 0),
    }),
    # The libretro ID uses the data track that RetroArch selects.
    ('threedo', 'threedo'): frozendict({
        '3do-3do-chd': (0, 3, 0),
        '3do-3do-cooked': (0, 3, 0),
        '3do-3do-cue': (0, 3, 0),
        '3do-3do-iso': (0, 3, 0),
        '3do-3do-isz': (0, 3, 0),
    }),
})
# Formats whose reports changed after 0.3.0, for modules with plugins that need nothing else.
_REPORT_CHANGES: Final = frozendict({
    # These had no libretro ID.
    ('apple', 'macos'): frozenset({'apple-macos-pef'}),
    ('commodore', 'amiga'): frozenset({'commodore-amiga-hunk'}),
    ('fallback', 'coff'): frozenset({'unknown-coff'}),
    ('fallback', 'csw'): frozenset({'unknown-csw'}),
    ('fallback', 'd88'): frozenset({'unknown-d88'}),
    ('fallback', 'dsk'): frozenset({'unknown-dsk', 'unknown-edsk'}),
    ('fallback', 'elf'): frozenset({'unknown-elf'}),
    ('fallback', 'mfm'): frozenset({'unknown-mfm'}),
    ('fallback', 'raw'): frozenset({'unknown-raw'}),
    ('fallback', 'td0'): frozenset({'unknown-td0'}),
    ('fallback', 'tzx'): frozenset({'unknown-tzx'}),
    ('fallback', 'voc'): frozenset({'unknown-voc'}),
    ('fallback', 'wav'): frozenset({'unknown-wav'}),
    # ROMs with the footer of Rom Weaver have a format of their own.
    ('nintendo', 'gba'): frozenset({'nintendo-gameboy-advance'}),
    # The same applies to cartridge images, and the product code is used as the libretro ID of CXI files.
    ('nintendo', 'n3ds'): frozenset({'nintendo-3ds-cci', 'nintendo-3ds-cxi', 'nintendo-3ds-zcci'}),
})


class _AppleIIPlugin(
    FormatPlugin,
    name='Built-in Apple II ROM formats',
    kind=PluginKind.ROM,
    registry=lambda: REGISTRY,
    modules=('frit.core.formats.apple.apple2',),
):
    __slots__ = ()

    def rom_info_cache_action(
        self: Self, format_id: str, previous_version: str, current_version: str,
    ) -> ROMInfoCacheAction:
        if (
            format_id in ('apple-ii-2img', 'apple-ii-hdv', 'apple-ii-iie', 'apple-ii-mai')
            and crossed_release(previous_version, current_version, (0, 1, 0))
        ):
            return ROMInfoCacheAction.REFRESH_ALL
        if (
            format_id in ('apple-ii-d13', 'apple-ii-dos-order', 'apple-ii-prodos-order')
            and crossed_release(previous_version, current_version, (0, 2, 0))
        ):
            return ROMInfoCacheAction.REFRESH_ALL
        return super().rom_info_cache_action(format_id, previous_version, current_version)


class _DOSPlugin(
    FormatPlugin,
    name='Built-in microsoft dos ROM formats',
    kind=PluginKind.ROM,
    registry=lambda: REGISTRY,
    modules=('frit.core.formats.microsoft.dos',),
):
    __slots__ = ()

    def rom_info_cache_action(
        self: Self, format_id: str, previous_version: str, current_version: str,
    ) -> ROMInfoCacheAction:
        if format_id in ('microsoft-dos-bat', 'microsoft-dos-com') and crossed_release(previous_version, current_version, (0, 2, 0)):
            return ROMInfoCacheAction.REFRESH_ALL
        # Programs had no libretro ID.
        if (
            format_id in ('microsoft-dos-bat', 'microsoft-dos-com', 'microsoft-dos-mz')
            and crossed_release(previous_version, current_version, (0, 3, 0))
        ):
            return ROMInfoCacheAction.REFRESH_ALL
        return super().rom_info_cache_action(format_id, previous_version, current_version)


class _WindowsPlugin(
    FormatPlugin,
    name='Built-in microsoft windows ROM formats',
    kind=PluginKind.ROM,
    registry=lambda: REGISTRY,
    modules=('frit.core.formats.microsoft.windows',),
):
    __slots__ = ()

    def rom_info_cache_action(
        self: Self, format_id: str, previous_version: str, current_version: str,
    ) -> ROMInfoCacheAction:
        # Executables had no libretro ID.
        if (
            format_id in (
                'microsoft-windows-le', 'microsoft-windows-lx', 'microsoft-windows-ne', 'microsoft-windows-pe', 'microsoft-windows-pe32plus',
            )
            and crossed_release(previous_version, current_version, (0, 3, 0))
        ):
            return ROMInfoCacheAction.REFRESH_ALL
        return super().rom_info_cache_action(format_id, previous_version, current_version)


class _FDSPlugin(
    FormatPlugin,
    name='Built-in nintendo fds ROM formats',
    kind=PluginKind.ROM,
    registry=lambda: REGISTRY,
    modules=('frit.core.formats.nintendo.fds',),
):
    __slots__ = ()

    def rom_info_cache_action(
        self: Self, format_id: str, previous_version: str, current_version: str,
    ) -> ROMInfoCacheAction:
        # The disk sides without the header were not offered for matching.
        if format_id in ('nintendo-fds-fwnes', 'nintendo-fds-qd-tnes') and crossed_release(previous_version, current_version, (0, 3, 0)):
            return ROMInfoCacheAction.REFRESH_ALL
        return super().rom_info_cache_action(format_id, previous_version, current_version)


class _MSXPlugin(
    FormatPlugin,
    name='Built-in MSX ROM formats',
    kind=PluginKind.ROM,
    registry=lambda: REGISTRY,
    modules=('frit.core.formats.microsoft.msx',),
):
    __slots__ = ()

    def rom_info_cache_action(
        self: Self, format_id: str, previous_version: str, current_version: str,
    ) -> ROMInfoCacheAction:
        if (
            format_id in ('microsoft-msx-fdi', 'microsoft-msx-wav', 'microsoft-msx-xsa')
            and crossed_release(previous_version, current_version, (0, 1, 0))
        ):
            return ROMInfoCacheAction.REFRESH_ALL
        if format_id in ('microsoft-msx-csw', 'microsoft-msx-disk', 'microsoft-msx-mfm', 'microsoft-msx-td0') and crossed_release(
            previous_version, current_version, (0, 2, 0),
        ):
            return ROMInfoCacheAction.REFRESH_ALL
        return super().rom_info_cache_action(format_id, previous_version, current_version)


class _ZX80Plugin(
    FormatPlugin,
    name='Built-in Sinclair ZX80 ROM formats',
    kind=PluginKind.ROM,
    registry=lambda: REGISTRY,
    modules=('frit.core.formats.sinclair.zx80',),
):
    __slots__ = ()

    def rom_info_cache_action(
        self: Self, format_id: str, previous_version: str, current_version: str,
    ) -> ROMInfoCacheAction:
        if format_id == 'sinclair-zx80-o' and previous_version != current_version:
            try:
                old = tuple(map(int, previous_version.split('.')))
                new = tuple(map(int, current_version.split('.')))
            except ValueError:
                return ROMInfoCacheAction.REFRESH_ALL
            if min(old, new) <= (0, 1, 0) < max(old, new):
                return ROMInfoCacheAction.REFRESH_ALL
        return super().rom_info_cache_action(format_id, previous_version, current_version)


class _PlayStationPlugin(
    FormatPlugin[CHDCDPluginConfig],
    name='Built-in Sony PlayStation ROM formats',
    kind=PluginKind.ROM,
    config=CHDCDPluginConfig,
    registry=lambda: REGISTRY,
    modules=('frit.core.formats.sony.ps1',),
):
    __slots__ = ()

    def rom_info_cache_action(
        self: Self, format_id: str, previous_version: str, current_version: str,
    ) -> ROMInfoCacheAction:
        if format_id in ('sony-playstation-1-cbin', 'sony-playstation-1-cue') and previous_version != current_version:
            try:
                old = tuple(map(int, previous_version.split('.')))
                new = tuple(map(int, current_version.split('.')))
            except ValueError:
                return ROMInfoCacheAction.REFRESH_ALL
            if min(old, new) <= (0, 1, 0) < max(old, new):
                return ROMInfoCacheAction.REFRESH_ALL
        # The libretro ID uses the data track that RetroArch selects, and all of the systems that it detects, and is the CRC32 of
        # the file for ISZ images.
        if (
            format_id in ('sony-playstation-1-chd', 'sony-playstation-1-cue', 'sony-playstation-1-iso', 'sony-playstation-1-isz')
            and crossed_release(previous_version, current_version, (0, 3, 0))
        ):
            return ROMInfoCacheAction.REFRESH_ALL
        return super().rom_info_cache_action(format_id, previous_version, current_version)


class _GameBoyPlugin(
    FormatPlugin,
    name='Built-in Nintendo Game Boy ROM formats',
    kind=PluginKind.ROM,
    registry=lambda: REGISTRY,
    modules=('frit.core.formats.nintendo.gameboy',),
):
    __slots__ = ()

    def rom_info_cache_action(
        self: Self, format_id: str, previous_version: str, current_version: str,
    ) -> ROMInfoCacheAction:
        # A file with a GBX footer may previously have matched a raw cartridge format.
        if format_id in (
            'nintendo-gameboy-cgb-supported', 'nintendo-gameboy-cgb-unsupported', 'nintendo-gameboy-color', 'nintendo-gameboy-gbx',
        ) and previous_version != current_version:
            try:
                old = tuple(map(int, previous_version.split('.')))
                new = tuple(map(int, current_version.split('.')))
            except ValueError:
                return ROMInfoCacheAction.REFRESH_ALL
            if min(old, new) <= (0, 1, 0) < max(old, new):
                return ROMInfoCacheAction.REFRESH_ALL
        # GBX files had no libretro ID.
        if format_id == 'nintendo-gameboy-gbx' and crossed_release(previous_version, current_version, (0, 3, 0)):
            return ROMInfoCacheAction.REFRESH_ALL
        return super().rom_info_cache_action(format_id, previous_version, current_version)


class _SNESPlugin(
    FormatPlugin,
    name='Built-in nintendo snes ROM formats',
    kind=PluginKind.ROM,
    registry=lambda: REGISTRY,
    modules=('frit.core.formats.nintendo.snes',),
):
    __slots__ = ()

    def rom_info_cache_action(
        self: Self, format_id: str, previous_version: str, current_version: str,
    ) -> ROMInfoCacheAction:
        # Game folders had no libretro ID.
        if format_id == 'super-nintendo-entertainment-system-bml' and crossed_release(previous_version, current_version, (0, 3, 0)):
            return ROMInfoCacheAction.REFRESH_ALL
        return super().rom_info_cache_action(format_id, previous_version, current_version)


class _Atari5200Plugin(
    FormatPlugin,
    name='Built-in Atari 5200 ROM formats',
    kind=PluginKind.ROM,
    registry=lambda: REGISTRY,
    modules=('frit.core.formats.atari.a5200',),
):
    __slots__ = ()

    def rom_info_cache_action(
        self: Self, format_id: str, previous_version: str, current_version: str,
    ) -> ROMInfoCacheAction:
        # atari-5200 was split into atari-5200-raw and atari-5200-car.
        if format_id in (
            'atari-5200', 'atari-5200-car', 'atari-5200-raw',
        ) and previous_version != current_version:
            try:
                old = tuple(map(int, previous_version.split('.')))
                new = tuple(map(int, current_version.split('.')))
            except ValueError:
                return ROMInfoCacheAction.REFRESH_ALL
            if min(old, new) <= (0, 1, 0) < max(old, new):
                return ROMInfoCacheAction.REFRESH_ALL
        return super().rom_info_cache_action(format_id, previous_version, current_version)


class _Atari7800Plugin(
    FormatPlugin,
    name='Built-in atari a7800 ROM formats',
    kind=PluginKind.ROM,
    registry=lambda: REGISTRY,
    modules=('frit.core.formats.atari.a7800',),
):
    __slots__ = ()

    def rom_info_cache_action(
        self: Self, format_id: str, previous_version: str, current_version: str,
    ) -> ROMInfoCacheAction:
        # CDF descriptors had no libretro ID.
        if format_id == 'atari-7800-cdf' and crossed_release(previous_version, current_version, (0, 3, 0)):
            return ROMInfoCacheAction.REFRESH_ALL
        return super().rom_info_cache_action(format_id, previous_version, current_version)


class _DOSBoxPurePlugin(
    PlatformDetectionPlugin,
    name='Built-in dosbox pure ROM formats',
    kind=PluginKind.ROM,
    registry=lambda: REGISTRY,
    modules=('frit.core.formats.dosbox.pure',),
):
    __slots__ = ()
    _CHANGED_FORMATS = ('dosbox-pure-dosc', 'dosbox-pure-dosz')
    # Packages had no libretro ID, and the softpatches of game packages were not reported as auxiliary files.
    _IDENTIFIER_CHANGED_FORMATS = _CHANGED_FORMATS


class _FMTownsPlugin(
    PlatformDetectionPlugin,
    name='Built-in fujitsu fmtowns ROM formats',
    kind=PluginKind.ROM,
    registry=lambda: REGISTRY,
    modules=('frit.core.formats.fujitsu.fmtowns',),
):
    __slots__ = ()
    _CHANGED_FORMATS = ('fujitsu-fm-towns-d88', 'fujitsu-fm-towns-mfm', 'fujitsu-fm-towns-td0')
    # The CRC32 of the file was used, which RetroArch only does for images it does not read.
    _IDENTIFIER_CHANGED_FORMATS = ('fujitsu-fm-towns-chd', 'fujitsu-fm-towns-cue', 'fujitsu-fm-towns-iso')

    def rom_info_cache_action(
        self: Self, format_id: str, previous_version: str, current_version: str,
    ) -> ROMInfoCacheAction:
        if (
            format_id in ('fujitsu-fm-towns-d88', 'fujitsu-fm-towns-hdd')
            and crossed_release(previous_version, current_version, (0, 3, 0))
        ):
            return ROMInfoCacheAction.REFRESH_ALL
        return super().rom_info_cache_action(format_id, previous_version, current_version)


class _PCPlugin(
    PlatformDetectionPlugin,
    name='Built-in ibm pc ROM formats',
    kind=PluginKind.ROM,
    registry=lambda: REGISTRY,
    modules=('frit.core.formats.ibm.pc',),
):
    __slots__ = ()
    _CHANGED_FORMATS = (
        'ibm-pc-dsk', 'ibm-pc-edsk', 'ibm-pc-floppy', 'ibm-pc-hd-raw', 'ibm-pc-mfm', 'ibm-pc-qcow', 'ibm-pc-qcow2', 'ibm-pc-td0', 'ibm-pc-vhd',
    )
    # Disk images had no libretro ID, and ibm-pc-floppy gained alias extensions.
    _IDENTIFIER_CHANGED_FORMATS = _CHANGED_FORMATS


class _PCjrPlugin(
    PlatformDetectionPlugin,
    name='Built-in ibm pcjr ROM formats',
    kind=PluginKind.ROM,
    registry=lambda: REGISTRY,
    modules=('frit.core.formats.ibm.pcjr',),
):
    __slots__ = ()
    _CHANGED_FORMATS = ('ibm-pcjr-jrc',)
    # Cartridge images had no libretro ID.
    _IDENTIFIER_CHANGED_FORMATS = _CHANGED_FORMATS


class _PC88Plugin(
    PlatformDetectionPlugin,
    name='Built-in nec pc88 ROM formats',
    kind=PluginKind.ROM,
    registry=lambda: REGISTRY,
    modules=('frit.core.formats.nec.pc88',),
):
    __slots__ = ()
    _CHANGED_FORMATS = ('nec-pc-88-d88', 'nec-pc-88-mfm', 'nec-pc-88-td0')

    def rom_info_cache_action(
        self: Self, format_id: str, previous_version: str, current_version: str,
    ) -> ROMInfoCacheAction:
        if format_id == 'nec-pc-88-d88' and crossed_release(previous_version, current_version, (0, 3, 0)):
            return ROMInfoCacheAction.REFRESH_ALL
        return super().rom_info_cache_action(format_id, previous_version, current_version)


class _CPCPlugin(
    PlatformDetectionPlugin,
    name='Built-in amstrad cpc ROM formats',
    kind=PluginKind.ROM,
    registry=lambda: REGISTRY,
    modules=('frit.core.formats.amstrad.cpc',),
):
    __slots__ = ()
    _CHANGED_FORMATS = (
        'amstrad-cpc-cdt', 'amstrad-cpc-csw', 'amstrad-cpc-dsk', 'amstrad-cpc-edsk', 'amstrad-cpc-mfm', 'amstrad-cpc-td0', 'amstrad-cpc-voc',
    )


class _ZX81Plugin(
    PlatformDetectionPlugin,
    name='Built-in sinclair zx81 ROM formats',
    kind=PluginKind.ROM,
    registry=lambda: REGISTRY,
    modules=('frit.core.formats.sinclair.zx81',),
):
    __slots__ = ()
    _CHANGED_FORMATS = ('sinclair-zx81-csw',)


class _SpectrumPlugin(
    PlatformDetectionPlugin,
    name='Built-in sinclair zx_spectrum ROM formats',
    kind=PluginKind.ROM,
    registry=lambda: REGISTRY,
    modules=('frit.core.formats.sinclair.zx_spectrum',),
):
    __slots__ = ()
    _CHANGED_FORMATS = ('sinclair-zx-spectrum-csw', 'sinclair-zx-spectrum-mfm', 'sinclair-zx-spectrum-td0', 'sinclair-zx-spectrum-tzx')


class _LutroPlugin(
    FormatPlugin,
    name='Built-in lutro lutro ROM formats',
    kind=PluginKind.ROM,
    registry=lambda: REGISTRY,
    modules=('frit.core.formats.lutro.lutro',),
):
    __slots__ = ()

    def rom_info_cache_action(
        self: Self, format_id: str, previous_version: str, current_version: str,
    ) -> ROMInfoCacheAction:
        if format_id == 'lutro-lutro' and crossed_release(previous_version, current_version, (0, 3, 0)):
            return ROMInfoCacheAction.REFRESH_ALL
        return super().rom_info_cache_action(format_id, previous_version, current_version)


class _J2MEPlugin(
    FormatPlugin,
    name='Built-in j2me midp ROM formats',
    kind=PluginKind.ROM,
    registry=lambda: REGISTRY,
    modules=('frit.core.formats.j2me.midp',),
):
    __slots__ = ()

    def rom_info_cache_action(
        self: Self, format_id: str, previous_version: str, current_version: str,
    ) -> ROMInfoCacheAction:
        # A descriptor next to its JAR file was reported without it, and an archive holding both as the JAR file.
        if format_id in ('j2me-jad', 'j2me-jad-jar', 'j2me-jar') and crossed_release(previous_version, current_version, (0, 3, 0)):
            return ROMInfoCacheAction.REFRESH_ALL
        return super().rom_info_cache_action(format_id, previous_version, current_version)


class _NUONPlugin(
    FormatPlugin,
    name='Built-in vmlabs nuon ROM formats',
    kind=PluginKind.ROM,
    registry=lambda: REGISTRY,
    modules=('frit.core.formats.vmlabs.nuon',),
):
    __slots__ = ()

    def rom_info_cache_action(
        self: Self, format_id: str, previous_version: str, current_version: str,
    ) -> ROMInfoCacheAction:
        if (
            format_id in ('vmlabs-nuon-bles', 'vmlabs-nuon-coff', 'vmlabs-nuon-romdisk')
            and crossed_release(previous_version, current_version, (0, 3, 0))
        ):
            return ROMInfoCacheAction.REFRESH_ALL
        return super().rom_info_cache_action(format_id, previous_version, current_version)


class _AtariSTPlugin(
    PlatformDetectionPlugin,
    name='Built-in atari st ROM formats',
    kind=PluginKind.ROM,
    registry=lambda: REGISTRY,
    modules=('frit.core.formats.atari.st',),
):
    __slots__ = ()
    _CHANGED_FORMATS = ('atari-st-hdd',)
    _RELEASE = (0, 3, 0)


class _CBM8BitPlugin(
    PlatformDetectionPlugin,
    name='Built-in commodore cbm8bit ROM formats',
    kind=PluginKind.ROM,
    registry=lambda: REGISTRY,
    modules=('frit.core.formats.commodore.cbm8bit',),
):
    __slots__ = ()
    _CHANGED_FORMATS = ('commodore-8bit-g64',)
    _RELEASE = (0, 3, 0)


class _FallbackD88Plugin(
    PlatformDetectionPlugin,
    name='Built-in fallback d88 ROM formats',
    kind=PluginKind.ROM,
    registry=lambda: REGISTRY,
    modules=('frit.core.formats.fallback.d88',),
):
    __slots__ = ()
    _CHANGED_FORMATS = ('unknown-d88',)
    _RELEASE = (0, 3, 0)


class _SG1000Plugin(
    PlatformDetectionPlugin,
    name='Built-in sega sg1k ROM formats',
    kind=PluginKind.ROM,
    registry=lambda: REGISTRY,
    modules=('frit.core.formats.sega.sg1k',),
):
    __slots__ = ()
    _CHANGED_FORMATS = ('sega-sg-1000',)
    _RELEASE = (0, 3, 0)


class _MegaDuckPlugin(
    PlatformDetectionPlugin,
    name='Built-in welback megaduck ROM formats',
    kind=PluginKind.ROM,
    registry=lambda: REGISTRY,
    modules=('frit.core.formats.welback.megaduck',),
):
    __slots__ = ()
    _CHANGED_FORMATS = ('welback-megaduck',)
    _RELEASE = (0, 3, 0)


_CONFIGURED_PLUGINS: Final = frozendict({
    ('dosbox', 'pure'): _DOSBoxPurePlugin,
    ('amstrad', 'cpc'): _CPCPlugin,
    ('apple', 'apple2'): _AppleIIPlugin,
    ('atari', 'a5200'): _Atari5200Plugin,
    ('atari', 'a7800'): _Atari7800Plugin,
    ('atari', 'st'): _AtariSTPlugin,
    ('commodore', 'cbm8bit'): _CBM8BitPlugin,
    ('fallback', 'd88'): _FallbackD88Plugin,
    ('fujitsu', 'fmtowns'): _FMTownsPlugin,
    ('ibm', 'pc'): _PCPlugin,
    ('ibm', 'pcjr'): _PCjrPlugin,
    ('j2me', 'midp'): _J2MEPlugin,
    ('lutro', 'lutro'): _LutroPlugin,
    ('microsoft', 'dos'): _DOSPlugin,
    ('microsoft', 'msx'): _MSXPlugin,
    ('microsoft', 'windows'): _WindowsPlugin,
    ('nec', 'pc88'): _PC88Plugin,
    ('nintendo', 'ds'): DSPlugin,
    ('nintendo', 'fds'): _FDSPlugin,
    ('nintendo', 'gameboy'): _GameBoyPlugin,
    ('nintendo', 'gamecube'): GameCubePlugin,
    ('nintendo', 'snes'): _SNESPlugin,
    ('nintendo', 'wii'): WiiPlugin,
    ('sega', 'sg1k'): _SG1000Plugin,
    ('sinclair', 'zx80'): _ZX80Plugin,
    ('sinclair', 'zx81'): _ZX81Plugin,
    ('sinclair', 'zx_spectrum'): _SpectrumPlugin,
    ('snk', 'neosd'): NeoSDPlugin,
    ('sony', 'ps1'): _PlayStationPlugin,
    ('sony', 'psp'): PSPPlugin,
    ('vmlabs', 'nuon'): _NUONPlugin,
    ('welback', 'megaduck'): _MegaDuckPlugin,
    **{
        key: chd_plugin(
            f'{key[0]}_{key[1]}',
            module=__name__,
            name=f'Built-in {key[0]} {key[1]} ROM formats',
            target_module=f'{__name__}.{key[0]}.{key[1]}',
            cd=cd,
            dvd=dvd,
            changed_formats=_CHD_CHANGES.get(key, frozendict()),
        )
        for key, (cd, dvd) in _CHD_PLUGINS.items()
    },
    **{
        key: changed_formats_plugin(
            f'{key[0]}_{key[1]}',
            module=__name__,
            name=f'Built-in {key[0]} {key[1]} ROM formats',
            target_module=f'{__name__}.{key[0]}.{key[1]}',
            changed_formats=changed,
        )
        for key, changed in _REPORT_CHANGES.items()
    },
})
FRIT_PLUGINS: Final = frozendict({
    f'{manufacturer}_{module}': _CONFIGURED_PLUGINS[manufacturer, module] if (manufacturer, module) in _CONFIGURED_PLUGINS else format_plugin(
        f'{manufacturer}_{module}',
        module=__name__,
        name=f'Built-in {manufacturer} {module} ROM formats',
        kind=PluginKind.ROM,
        registry=lambda: REGISTRY,
        modules=(f'{__name__}.{manufacturer}.{module}',),
    )
    for manufacturer, module in _MODULES
})

__all__: Final = (
    'FRIT_PLUGINS',
    'FRIT_PLUGIN_API_MIN_VERSION',
    'FRIT_PLUGIN_MODULE_NAME',
    'FRIT_PLUGIN_VERSION',
    'REGISTRY',
    'amstrad',
    'apple',
    'arcade',
    'arduboy',
    'atari',
    'bandai',
    'bizhawk',
    'bytepusher',
    'chailove',
    'chip8',
    'coleco',
    'commodore',
    'doom',
    'dosbox',
    'elektor',
    'emerson',
    'fairchild',
    'fallback',
    'fujitsu',
    'gce',
    'ibm',
    'interton',
    'j2me',
    'lowresnx',
    'lutro',
    'madrigal',
    'magnavox',
    'mattel',
    'media',
    'microsoft',
    'nec',
    'nintendo',
    'palm',
    'philips',
    'pico8',
    'sega',
    'sinclair',
    'snk',
    'sony',
    'threedo',
    'tic80',
    'timex',
    'uzebox',
    'vircon32',
    'vmlabs',
    'wasm4',
    'watara',
    'welback',
)
