# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Configuration and lifecycle management for the built-in PSP formats.'''

import logging

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from .chd import CHDDVDPluginConfig
from ...plugin import FormatPlugin, PluginKind, ROMInfoCacheAction, active_plugin_manager
lazy from .cache import crossed_release
lazy from ...registry import FORMAT_REGISTRY

if TYPE_CHECKING:
    from typing import Final, Self

#: The six KIRK and AMCTRL keys needed to decrypt fixed-key NPDRM discs.
type NPDRMKeys = tuple[bytes, bytes, bytes, bytes, bytes, bytes]


_LOGGER: Final = logging.getLogger(__name__)
# Formats with a libretro ID that changed after 0.3.0.
_LIBRETRO_ID_FORMATS: Final = frozenset({
    'sony-playstation-portable-chd',
    'sony-playstation-portable-chd-cd',
    'sony-playstation-portable-iso',
    'sony-playstation-portable-isz',
})


def _key(value: str | None) -> bytes:
    if not isinstance(value, str) or len(raw := bytes.fromhex(value)) != 16:
        raise ValueError('Expected a 16-byte hexadecimal key')
    return raw


@dataclass(kw_only=True, frozen=True, slots=True)
class PSPPluginConfig(CHDDVDPluginConfig):
    '''Optional KIRK and AMCTRL key material for fixed-key NPDRM discs, plus DVD CHD options.'''

    kirk_38: str | None = field(default=None, repr=False, doc=(
        'KIRK key 0x38 as a 32-digit hexadecimal string, needed with the other five keys to decrypt fixed-key NPDRM discs.'
    ))
    kirk_39: str | None = field(default=None, repr=False, doc=(
        'KIRK key 0x39 as a 32-digit hexadecimal string, needed with the other five keys to decrypt fixed-key NPDRM discs.'
    ))
    kirk_63: str | None = field(default=None, repr=False, doc=(
        'KIRK key 0x63 as a 32-digit hexadecimal string, needed with the other five keys to decrypt fixed-key NPDRM discs.'
    ))
    amctrl_1cd4: str | None = field(default=None, repr=False, doc=(
        'AMCTRL key 0x1CD4 as a 32-digit hexadecimal string, needed with the other five keys to decrypt fixed-key NPDRM discs.'
    ))
    amctrl_1ce4: str | None = field(default=None, repr=False, doc=(
        'AMCTRL key 0x1CE4 as a 32-digit hexadecimal string, needed with the other five keys to decrypt fixed-key NPDRM discs.'
    ))
    amctrl_1cf4: str | None = field(default=None, repr=False, doc=(
        'AMCTRL key 0x1CF4 as a 32-digit hexadecimal string, needed with the other five keys to decrypt fixed-key NPDRM discs.'
    ))


class PSPPlugin(
    FormatPlugin[PSPPluginConfig],
    name='Built-in sony psp ROM formats',
    config=PSPPluginConfig,
    config_requirements=frozendict.fromkeys(
        ('kirk_38', 'kirk_39', 'kirk_63', 'amctrl_1cd4', 'amctrl_1ce4', 'amctrl_1cf4'),
        'Decrypting fixed-key NPUMDIMG archives inside PSP PBP disc images requires all six KIRK and AMCTRL keys.',
    ),
    kind=PluginKind.ROM,
    registry=lambda: FORMAT_REGISTRY,
    modules=('frit.core.formats.sony.psp',),
):
    '''Provide the PSP formats, with the NPDRM key material returned by npdrm_keys() and DVD CHD options as configuration.

       `keys` holds the NPDRM key material once the plugin is loaded, if all of it is configured and valid, and is None otherwise.'''

    __slots__ = ('keys',)

    def __init__(self: Self, config: PSPPluginConfig) -> None:
        super().__init__(config)
        self.keys: NPDRMKeys | None = None

    def plugin_load(self: Self) -> None:
        config = self.config
        values = (config.kirk_38, config.kirk_39, config.kirk_63, config.amctrl_1cd4, config.amctrl_1ce4, config.amctrl_1cf4)
        if not all(value is None for value in values):
            try:
                kirk_38, kirk_39, kirk_63, amctrl_1cd4, amctrl_1ce4, amctrl_1cf4 = map(_key, values)
            except ValueError:
                _LOGGER.warning('Invalid PSP NPDRM configuration: supply all six 16-byte hexadecimal values.')
            else:
                self.keys = (kirk_38, kirk_39, kirk_63, amctrl_1cd4, amctrl_1ce4, amctrl_1cf4)
        super().plugin_load()

    def rom_info_cache_action(
        self: Self, format_id: str, previous_version: str, current_version: str,
    ) -> ROMInfoCacheAction:
        # Through 0.3.0, the libretro ID of ISZ images, and of ISO images without the .iso extension, was the serial number
        # instead of the CRC32 of the file, and CHD images without a serial number that RetroArch detects had none.
        if format_id in _LIBRETRO_ID_FORMATS and crossed_release(previous_version, current_version, (0, 3, 0)):
            return ROMInfoCacheAction.REFRESH_ALL
        return super().rom_info_cache_action(format_id, previous_version, current_version)


def npdrm_keys() -> NPDRMKeys | None:
    '''Return the NPDRM key material of the built-in `sony_psp` plugin loaded by the active plugin manager.

       None is returned if the plugin is not loaded, or if its key material is not configured or not valid.'''
    plugin = active_plugin_manager().loaded_plugin('frit.core.formats', 'sony_psp')
    return plugin.keys if isinstance(plugin, PSPPlugin) else None
