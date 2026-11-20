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

from .._neosd_plugin import NeoSDPlugin
from .._psp_plugin import PSPPlugin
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
    coleco,
    elektor,
    emerson,
    fairchild,
    fallback,
    fujitsu,
    gce,
    interton,
    magnavox,
    mattel,
    media,
    microsoft,
    nec,
    nintendo,
    pico8,
    sega,
    snk,
    sony,
    threedo,
    tic80,
    uzebox,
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
    ('elektor', 'tvgc'),
    ('emerson', 'arcadia2001'),
    ('fairchild', 'channel_f'),
    ('fallback', 'disc'),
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
    ('media', 'sacd'),
    ('sony', 'ps1'),
    ('sony', 'ps2'),
    ('sony', 'psp'),
    ('media', 'umd'),
    ('microsoft', 'msx'),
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
)

FRIT_PLUGIN_API_VERSION: Final = PLUGIN_API_VERSION
FRIT_PLUGIN_MODULE_NAME: Final = 'Built-in ROM formats'
FRIT_PLUGIN_VERSION: Final = VERSION
_CONFIGURED_PLUGINS: Final = frozendict({('nintendo', 'wii'): WiiPlugin, ('snk', 'neosd'): NeoSDPlugin, ('sony', 'psp'): PSPPlugin})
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
    'coleco',
    'elektor',
    'emerson',
    'fairchild',
    'fallback',
    'fujitsu',
    'gce',
    'interton',
    'magnavox',
    'mattel',
    'media',
    'microsoft',
    'nec',
    'nintendo',
    'pico8',
    'sega',
    'snk',
    'sony',
    'threedo',
    'tic80',
    'uzebox',
    'wasm4',
    'watara',
    'welback',
)
