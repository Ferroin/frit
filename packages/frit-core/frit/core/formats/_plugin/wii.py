# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Configuration and lifecycle management for the built-in Wii formats.'''

import logging

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from .rvz import RVZPluginConfig
from ...plugin import FormatPlugin, PluginKind, ROMInfoCacheAction, active_plugin_config
lazy from .cache import crossed_release
lazy from ...registry import FORMAT_REGISTRY

if TYPE_CHECKING:
    from typing import Final, Self

_LOGGER: Final = logging.getLogger(__name__)

_RA_HASH_FORMATS: Final = frozenset({
    'nintendo-wii',
    'nintendo-wii-ciso',
    'nintendo-wii-gcz',
    'nintendo-wii-iso',
    'nintendo-wii-isz',
    'nintendo-wii-nfs',
    'nintendo-wii-rvz',
    'nintendo-wii-wbfs',
    'nintendo-wii-wia',
})


@dataclass(kw_only=True, frozen=True, slots=True)
class WiiPluginConfig(RVZPluginConfig):
    '''Wii format options, including optional common keys for encrypted Wii titles and RVZ conversion options.'''

    wii_common_key: str | None = field(default=None, repr=False, doc=(
        'Wii common key as a hexadecimal string encoding 16 bytes, used to decrypt Wii disc images and WAD tickets with index 0.'
    ))
    wii_korean_common_key: str | None = field(default=None, repr=False, doc=(
        'Korean Wii common key as a hexadecimal string encoding 16 bytes, used to decrypt WAD tickets with index 1.'
    ))
    vwii_common_key: str | None = field(default=None, repr=False, doc=(
        'vWii common key as a hexadecimal string encoding 16 bytes, used to decrypt WAD tickets with index 2.'
    ))

    def __post_init__(self: Self) -> None:
        # Explicit super arguments avoid the replacement class created by dataclass(slots=True).
        super(WiiPluginConfig, self).__post_init__()
        for name in ('wii_common_key', 'wii_korean_common_key', 'vwii_common_key'):
            value = getattr(self, name)
            if value is None:
                continue

            try:
                if not isinstance(value, str):
                    raise ValueError('expected a hexadecimal string')
                raw = bytes.fromhex(value.strip())
                if len(raw) != 16:
                    raise ValueError('expected 16 bytes')
            except ValueError:
                _LOGGER.warning('Invalid Wii Common Key: expected a 32-character hexadecimal string; proceeding without a key.')
                object.__setattr__(self, name, None)
            else:
                object.__setattr__(self, name, raw.hex())


class WiiPlugin(
    FormatPlugin[WiiPluginConfig],
    name='Built-in nintendo wii ROM formats',
    config=WiiPluginConfig,
    config_requirements=frozendict({
        'wii_common_key': 'The Wii common key unlocks encrypted Wii disc partitions and WAD content with ticket key index 0.',
        'wii_korean_common_key': 'The Korean Wii common key is required to decrypt WAD content with ticket key index 1.',
        'vwii_common_key': 'The vWii common key is required to decrypt WAD content with ticket key index 2.',
    }),
    kind=PluginKind.ROM,
    registry=lambda: FORMAT_REGISTRY,
    modules=('frit.core.formats.nintendo.wii',),
):
    '''Provide the Wii formats, with the common keys returned by wii_keys() and RVZ conversion options as configuration.

       Changing the configuration or unloading the plugin does not revoke the title keys or partition streams already held
       by existing ROM objects. Reopen a ROM to apply a changed key or to gain access to encrypted partitions.
       '''

    __slots__ = ()

    def rom_info_cache_action(
        self: Self, format_id: str, previous_version: str, current_version: str,
    ) -> ROMInfoCacheAction:
        # Through 0.3.0, the RetroAchievements hashes of disc images did not match those of RetroAchievements, ISO images
        # without the .iso extension had a libretro ID based on their serial number, and ISZ images had no libretro ID.
        if format_id in _RA_HASH_FORMATS and crossed_release(previous_version, current_version, (0, 3, 0)):
            return ROMInfoCacheAction.REFRESH_ALL
        # Before NKit support, compacted disc images could be reported as ISO or GCZ.
        if format_id in ('nintendo-wii-iso', 'nintendo-wii-gcz', 'nintendo-wii') and crossed_release(
            previous_version, current_version, (0, 1, 0),
        ):
            return ROMInfoCacheAction.REFRESH_ALL
        return super().rom_info_cache_action(format_id, previous_version, current_version)



def wii_keys() -> tuple[bytes | None, bytes | None, bytes | None]:
    '''Return the Wii common key, Korean common key, and vWii common key configured for the built-in `nintendo_wii` plugin.

       The keys of the plugin loaded by the active plugin manager are used. Keys that are not configured, and all of them if
       the plugin is not loaded, are None. The order matches the common key index in Wii tickets.'''
    config = active_plugin_config('frit.core.formats', 'nintendo_wii')
    if not isinstance(config, WiiPluginConfig):
        return None, None, None
    return _key(config.wii_common_key), _key(config.wii_korean_common_key), _key(config.vwii_common_key)


def _key(value: str | None) -> bytes | None:
    return None if value is None else bytes.fromhex(value)
