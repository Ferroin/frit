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

from .._chd_plugin import chd_plugin
from .._neosd_plugin import NeoSDPlugin
from .._psp_plugin import PSPPlugin
from .._rvz_plugin import GameCubePlugin
from .._wii_plugin import WiiPlugin
from ..plugin import PLUGIN_API_VERSION, PluginKind, format_plugin
from ..version import VERSION
lazy from . import (
    amstrad,
    apple,
    arcade,
    arduboy,
    atari,
    bandai,
    bizhawk,
    chailove,
    chip8,
    coleco,
    doom,
    elektor,
    emerson,
    fairchild,
    fallback,
    fujitsu,
    gce,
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
    snk,
    sony,
    threedo,
    tic80,
    uzebox,
    vircon32,
    wasm4,
    watara,
    welback,
)
lazy from ..registry import FORMAT_REGISTRY as REGISTRY

if TYPE_CHECKING:
    from typing import Final

#: The manufacturer packages and platform modules providing the built-in ROM formats, in the order their plugins are loaded,
#: which preserves the order the formats were registered in before they were provided by plugins.
_MODULES: Final = (
    ('amstrad', 'cpc'),
    ('apple', 'apple2'),
    ('arduboy', 'arduboy'),
    ('atari', 'a2600'),
    ('atari', 'a5200'),
    ('atari', 'a7800'),
    ('atari', 'jaguar'),
    ('atari', 'jaguarcd'),
    ('atari', 'lynx'),
    ('nintendo', 'ds'),
    ('nintendo', 'fds'),
    ('nintendo', 'gameboy'),
    ('nintendo', 'gamecube'),
    ('nintendo', 'gba'),
    ('nintendo', 'n64'),
    ('nintendo', 'nes'),
    ('nintendo', 'pokemon_mini'),
    ('nintendo', 'snes'),
    ('nintendo', 'satellaview'),
    ('nintendo', 'virtual_boy'),
    ('nintendo', 'wii'),
    ('bandai', 'sufami_turbo'),
    ('bandai', 'wonderswan'),
    ('coleco', 'colecovision'),
    ('doom', 'doom'),
    ('elektor', 'tvgc'),
    ('emerson', 'arcadia2001'),
    ('fairchild', 'channel_f'),
    ('fallback', 'disc'),
    ('fallback', 'psf'),
    ('fujitsu', 'fmtowns'),
    ('gce', 'vectrex'),
    ('interton', 'vc4000'),
    ('magnavox', 'odyssey2'),
    ('mattel', 'intellicart'),
    ('mattel', 'intellivision'),
    ('arcade', 'arcade'),
    ('media', 'bd'),
    ('media', 'cd'),
    ('media', 'dvd'),
    ('bizhawk', 'multidisk'),
    ('media', 'm3u'),
    ('media', 'sacd'),
    ('sony', 'ps1'),
    ('sony', 'ps2'),
    ('sony', 'psp'),
    ('media', 'umd'),
    ('microsoft', 'msx'),
    ('microsoft', 'xbox'),
    ('nec', 'pc88'),
    ('nec', 'pce'),
    ('nec', 'pcecd'),
    ('nec', 'pcfx'),
    ('pico8', 'pico8'),
    ('sega', 'dreamcast'),
    ('sega', 'md'),
    ('sega', 'mcd'),
    ('sega', 'saturn'),
    ('sega', 'sg1k'),
    ('sega', 'sms'),
    ('snk', 'neocd'),
    ('snk', 'neosd'),
    ('snk', 'ngp'),
    ('threedo', 'threedo'),
    ('tic80', 'tic80'),
    ('uzebox', 'uzebox'),
    ('wasm4', 'wasm4'),
    ('watara', 'supervision'),
    ('welback', 'megaduck'),
    ('chailove', 'chailove'),
    ('chip8', 'chip8'),
    ('j2me', 'midp'),
    ('lowresnx', 'lowresnx'),
    ('lutro', 'lutro'),
    ('madrigal', 'mgw'),
    ('palm', 'palmos'),
    ('vircon32', 'vircon32'),
    ('philips', 'cdi'),
)

FRIT_PLUGIN_API_VERSION: Final = PLUGIN_API_VERSION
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
    ('sony', 'ps1'): (True, False),
    ('sony', 'ps2'): (True, True),
    ('threedo', 'threedo'): (True, False),
})
_CONFIGURED_PLUGINS: Final = frozendict({
    ('nintendo', 'gamecube'): GameCubePlugin,
    ('nintendo', 'wii'): WiiPlugin,
    ('snk', 'neosd'): NeoSDPlugin,
    ('sony', 'psp'): PSPPlugin,
    **{
        key: chd_plugin(
            f'{key[0]}_{key[1]}',
            module=__name__,
            name=f'Built-in {key[0]} {key[1]} ROM formats',
            target_module=f'{__name__}.{key[0]}.{key[1]}',
            cd=cd,
            dvd=dvd,
        )
        for key, (cd, dvd) in _CHD_PLUGINS.items()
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
    'FRIT_PLUGIN_API_VERSION',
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
    'chailove',
    'chip8',
    'coleco',
    'doom',
    'elektor',
    'emerson',
    'fairchild',
    'fallback',
    'fujitsu',
    'gce',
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
    'snk',
    'sony',
    'threedo',
    'tic80',
    'uzebox',
    'vircon32',
    'wasm4',
    'watara',
    'welback',
)
