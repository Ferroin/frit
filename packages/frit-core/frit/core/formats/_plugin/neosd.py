# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Layout catalog configuration for NeoSD conversion.'''

from dataclasses import dataclass, field
from threading import Lock
from typing import TYPE_CHECKING
lazy from pathlib import Path

from ...plugin import PATH_OPTION, FormatPlugin, FormatPluginConfig, PluginKind
lazy from ...plugin import active_plugin_manager
lazy from ...registry import FORMAT_REGISTRY
lazy from ...rom.systems import neogeo as _neogeo

if TYPE_CHECKING:
    from typing import Self

    from ...rom.systems.neogeo import Layout


@dataclass(kw_only=True, frozen=True, slots=True)
class NeoSDConfig(FormatPluginConfig):
    layout_dat: str | None = field(default=None, metadata=PATH_OPTION, doc=(
        'Path to a local DAT whose chip layouts replace the bundled MAME layouts, or `null` to use the bundled layouts.'
    ))


class NeoSDPlugin(
    FormatPlugin[NeoSDConfig], name='Built-in snk neosd ROM formats', config=NeoSDConfig, kind=PluginKind.ROM,
    registry=lambda: FORMAT_REGISTRY, modules=('frit.core.formats.snk.neosd',),
):
    '''Provide the NeoSD formats, with the layout DAT used in place of the built-in catalog as configuration.

       The layouts are returned by catalog_layouts().'''
    __slots__ = ('_layouts', '_lock')

    def __init__(self: Self, config: NeoSDConfig) -> None:
        super().__init__(config)
        self._layouts: tuple[Layout, ...] | None = None
        self._lock = Lock()

    def layouts(self: Self) -> tuple[Layout, ...] | None:
        '''Return the layouts from the configured layout DAT, which is parsed once per instance, or None if there is none.

           InvalidFormat is raised if the DAT cannot be used.'''
        if not self.config.layout_dat:
            return None

        with self._lock:
            layouts = self._layouts

        if layouts is None:
            # The DAT is parsed without holding the lock, which may load DAT plugins, so concurrent callers may parse it more than once.
            parsed = _neogeo.dat_catalog(Path(self.config.layout_dat).expanduser())

            with self._lock:
                if self._layouts is None:
                    self._layouts = parsed

                layouts = self._layouts

        return layouts


def catalog_layouts() -> tuple[Layout, ...]:
    '''Return the layouts from the DAT configured for the `snk_neosd` plugin of the active plugin manager.

       The built-in catalog is returned if the plugin is not loaded or has no DAT configured.'''
    plugin = active_plugin_manager().loaded_plugin('frit.core.formats', 'snk_neosd')
    layouts = plugin.layouts() if isinstance(plugin, NeoSDPlugin) else None
    return _neogeo.builtin_catalog() if layouts is None else layouts
