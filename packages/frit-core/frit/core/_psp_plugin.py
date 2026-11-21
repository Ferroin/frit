# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Configuration and lifecycle management for the built-in PSP formats.'''

import logging

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from ._chd_plugin import CHDDVDPluginConfig, clear_chd_options, set_dvd_options
from .plugin import FormatPlugin, PluginKind
lazy from .formats.sony.psp import PSPNPDRM
lazy from .registry import FORMAT_REGISTRY

if TYPE_CHECKING:
    from typing import Final, Self

_LOGGER: Final = logging.getLogger(__name__)


def _key(value: str | None) -> bytes:
    if not isinstance(value, str) or len(raw := bytes.fromhex(value)) != 16:
        raise ValueError('Expected a 16-byte hexadecimal key')
    return raw


@dataclass(kw_only=True, frozen=True, slots=True)
class PSPPluginConfig(CHDDVDPluginConfig):
    '''Optional KIRK and AMCTRL key material for fixed-key NPDRM discs, plus DVD CHD options.'''

    kirk_38: str | None = field(default=None, repr=False)
    kirk_39: str | None = field(default=None, repr=False)
    kirk_63: str | None = field(default=None, repr=False)
    amctrl_1cd4: str | None = field(default=None, repr=False)
    amctrl_1ce4: str | None = field(default=None, repr=False)
    amctrl_1cf4: str | None = field(default=None, repr=False)


class PSPPlugin(
    FormatPlugin[PSPPluginConfig],
    name='Built-in sony psp ROM formats',
    config=PSPPluginConfig,
    kind=PluginKind.ROM,
    registry=lambda: FORMAT_REGISTRY,
    modules=('frit.core.formats.sony.psp',),
):
    '''Install NPDRM key material for newly opened images.'''

    __slots__ = ()

    def plugin_load(self: Self) -> None:
        config = self.config
        set_dvd_options('sony_psp', tuple(config.chd_dvd_compression), config.chd_dvd_hunk_size)
        values = (config.kirk_38, config.kirk_39, config.kirk_63, config.amctrl_1cd4, config.amctrl_1ce4, config.amctrl_1cf4)
        if not all(value is None for value in values):
            try:
                kirk_38, kirk_39, kirk_63, amctrl_1cd4, amctrl_1ce4, amctrl_1cf4 = map(_key, values)
            except ValueError:
                _LOGGER.warning('Invalid PSP NPDRM configuration: supply all six 16-byte hexadecimal values.')
            else:
                PSPNPDRM._keys = (kirk_38, kirk_39, kirk_63, amctrl_1cd4, amctrl_1ce4, amctrl_1cf4)
        try:
            super().plugin_load()
        except BaseException:
            clear_chd_options('sony_psp')
            PSPNPDRM._keys = None
            raise

    def plugin_unload(self: Self) -> None:
        try:
            super().plugin_unload()
        finally:
            clear_chd_options('sony_psp')
            PSPNPDRM._keys = None
