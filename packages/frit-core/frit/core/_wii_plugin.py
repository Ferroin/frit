# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Configuration and lifecycle management for the built-in Wii formats.'''

import logging

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from ._rvz_plugin import RVZPluginConfig, register_rvz_options, unregister_rvz_options
from .plugin import FormatPlugin, PluginKind
lazy from .formats.nintendo.wii import WiiWAD, _EncryptedWiiDisc
lazy from .registry import FORMAT_REGISTRY

if TYPE_CHECKING:
    from typing import Final, Self

_LOGGER: Final = logging.getLogger(__name__)


@dataclass(kw_only=True, frozen=True, slots=True)
class WiiPluginConfig(RVZPluginConfig):
    '''Wii format options, including optional common keys for encrypted Wii titles and RVZ conversion options.'''

    wii_common_key: str | None = field(default=None, repr=False)
    wii_korean_common_key: str | None = field(default=None, repr=False)
    vwii_common_key: str | None = field(default=None, repr=False)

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
    kind=PluginKind.ROM,
    registry=lambda: FORMAT_REGISTRY,
    modules=('frit.core.formats.nintendo.wii',),
):
    '''Own the common keys for newly constructed Wii disc image and WAD objects while the plugin is loaded.

       Format classes and their key are process-wide. Reloading or unloading does not revoke the title keys or partition
       streams already held by existing ROM objects. Reopen a ROM to apply a changed key or to gain access to encrypted partitions.
       '''

    __slots__ = ()

    def plugin_load(self: Self) -> None:
        register_rvz_options('nintendo_wii', self.config)
        keys = (self.config.wii_common_key, self.config.wii_korean_common_key, self.config.vwii_common_key)
        WiiWAD._keys = tuple(bytes.fromhex(key) if key is not None else None for key in keys)
        _EncryptedWiiDisc._common_key = WiiWAD._keys[0]
        try:
            super().plugin_load()
        except BaseException:
            unregister_rvz_options('nintendo_wii')
            WiiWAD._keys = ()
            _EncryptedWiiDisc._common_key = None
            raise

    def plugin_unload(self: Self) -> None:
        try:
            super().plugin_unload()
        finally:
            unregister_rvz_options('nintendo_wii')
            WiiWAD._keys = ()
            _EncryptedWiiDisc._common_key = None
