# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Configuration and lifecycle management for the built-in Wii formats.'''

import logging

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from .plugin import FormatPlugin, FormatPluginConfig, PluginKind

lazy from .formats.nintendo.wii import WiiISO
lazy from .registry import FORMAT_REGISTRY

if TYPE_CHECKING:
    from typing import Final, Self

_LOGGER: Final = logging.getLogger(__name__)


@dataclass(kw_only=True, frozen=True, slots=True)
class WiiPluginConfig(FormatPluginConfig):
    '''Wii format options, including an optional hexadecimal common key for encrypted ISO partitions.'''

    wii_common_key: str | None = field(default=None, repr=False)

    def __post_init__(self: Self) -> None:
        # Explicit super arguments avoid the replacement class created by dataclass(slots=True).
        super(WiiPluginConfig, self).__post_init__()
        value = self.wii_common_key
        if value is None:
            return

        try:
            if not isinstance(value, str):
                raise ValueError('expected a hexadecimal string')
            raw = bytes.fromhex(value.strip())
            if len(raw) != 16:
                raise ValueError('expected 16 bytes')
        except ValueError:
            _LOGGER.warning('Invalid Wii Common Key: expected a 32-character hexadecimal string; proceeding without a key.')
            object.__setattr__(self, 'wii_common_key', None)
        else:
            object.__setattr__(self, 'wii_common_key', raw.hex())


class WiiPlugin(
    FormatPlugin[WiiPluginConfig],
    name='Built-in nintendo wii ROM formats',
    config=WiiPluginConfig,
    kind=PluginKind.ROM,
    registry=lambda: FORMAT_REGISTRY,
    modules=('frit.core.formats.nintendo.wii',),
):
    '''Own the common key for newly constructed Wii ISO objects while the plugin is loaded.

       Format classes and their key are process-wide. Reloading or unloading does not revoke the title keys or partition
       streams already held by existing ROM objects. Reopen a ROM to apply a changed key or to gain access to encrypted partitions.
       '''

    __slots__ = ()

    def plugin_load(self: Self) -> None:
        super().plugin_load()
        WiiISO._common_key = None if self.config.wii_common_key is None else bytes.fromhex(self.config.wii_common_key)

    def plugin_unload(self: Self) -> None:
        WiiISO._common_key = None
        super().plugin_unload()
