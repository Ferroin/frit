# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Configuration for the built-in DS and DSi formats.'''

import logging

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from ...plugin import FormatPlugin, FormatPluginConfig, PluginKind, active_plugin_config
lazy from .cache import crossed_release
lazy from ...plugin import ROMInfoCacheAction
lazy from ...registry import FORMAT_REGISTRY

if TYPE_CHECKING:
    from typing import Final, Self

_LOGGER: Final = logging.getLogger(__name__)


@dataclass(kw_only=True, frozen=True, slots=True)
class DSPluginConfig(FormatPluginConfig):
    '''Priorities for DS and DSi formats and an optional common key for DSi archives.'''

    dsi_common_key: str | None = field(default=None, repr=False, doc=(
        'The common key for the DSi TAD being opened, as a hexadecimal string encoding 16 bytes.'
    ))

    def __post_init__(self: Self) -> None:
        super(DSPluginConfig, self).__post_init__()
        value = self.dsi_common_key
        if value is None:
            return

        try:
            if not isinstance(value, str):
                raise ValueError('expected a hexadecimal string')
            key = bytes.fromhex(value)
            if len(key) != 16:
                raise ValueError('expected 16 bytes')
        except ValueError:
            _LOGGER.warning('Invalid DSi common key. Expected a hexadecimal string encoding 16 bytes.')
            object.__setattr__(self, 'dsi_common_key', None)
        else:
            object.__setattr__(self, 'dsi_common_key', key.hex())


class DSPlugin(
    FormatPlugin[DSPluginConfig],
    name='Built-in nintendo ds ROM formats',
    config=DSPluginConfig,
    config_requirements=frozendict({'dsi_common_key': 'The matching DSi common key unlocks encrypted TAD content.'}),
    kind=PluginKind.ROM,
    registry=lambda: FORMAT_REGISTRY,
    modules=('frit.core.formats.nintendo.ds',),
):
    '''Provide the DS and DSi formats.'''

    __slots__ = ()

    def rom_info_cache_action(self: Self, format_id: str, previous_version: str, current_version: str) -> ROMInfoCacheAction:
        # ROMs with the footer of Rom Weaver had the format of ROMs without it.
        if (
            format_id in ('nintendo-ds-decrypted', 'nintendo-dsi-decrypted')
            and crossed_release(previous_version, current_version, (0, 3, 0))
        ):
            return ROMInfoCacheAction.REFRESH_ALL
        return super().rom_info_cache_action(format_id, previous_version, current_version)


def dsi_common_key() -> bytes | None:
    '''Return the common key configured in the active Nintendo DS plugin, if any.'''
    config = active_plugin_config('frit.core.formats', 'nintendo_ds')
    if isinstance(config, DSPluginConfig) and config.dsi_common_key is not None:
        return bytes.fromhex(config.dsi_common_key)
    return None
