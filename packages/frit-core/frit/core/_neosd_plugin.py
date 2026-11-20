# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Layout catalog configuration for NeoSD conversion.'''

from dataclasses import dataclass
from typing import TYPE_CHECKING

from .plugin import FormatPlugin, FormatPluginConfig, PluginKind
lazy from .formats._neogeo import configure_catalog
lazy from .registry import FORMAT_REGISTRY

if TYPE_CHECKING:
    from typing import Self


@dataclass(kw_only=True, frozen=True, slots=True)
class NeoSDConfig(FormatPluginConfig):
    layout_dat: str | None = None


class NeoSDPlugin(
    FormatPlugin[NeoSDConfig], name='Built-in snk neosd ROM formats', config=NeoSDConfig, kind=PluginKind.ROM,
    registry=lambda: FORMAT_REGISTRY, modules=('frit.core.formats.snk.neosd',),
):
    __slots__ = ()

    def plugin_load(self: Self) -> None:
        super().plugin_load()
        configure_catalog(self.config.layout_dat)

    def plugin_unload(self: Self) -> None:
        configure_catalog(None)
        super().plugin_unload()
