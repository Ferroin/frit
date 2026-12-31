# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Cache compatibility helpers shared by the built-in ROM format plugins.'''

from typing import TYPE_CHECKING, ClassVar, Self

from ...plugin import FormatPlugin, PluginKind
lazy from ...plugin import ROMInfoCacheAction
lazy from ...registry import FORMAT_REGISTRY

if TYPE_CHECKING:
    from collections.abc import Collection


def crossed_release(previous: str, current: str, release: tuple[int, int, int]) -> bool:
    if previous == current:
        return False
    try:
        old = tuple(map(int, previous.split('.')))
        new = tuple(map(int, current.split('.')))
    except ValueError:
        return True
    return min(old, new) <= release < max(old, new)


class PlatformDetectionPlugin(FormatPlugin):
    '''Refresh reports when upgrading past the release preceding a change to detection or identifiers.

       `_CHANGED_FORMATS` lists the formats with detection that changed after 0.2.0, and `_IDENTIFIER_CHANGED_FORMATS`
       those with a libretro ID that changed after 0.3.0.'''
    __slots__ = ()

    _CHANGED_FORMATS: ClassVar[tuple[str, ...]]
    _IDENTIFIER_CHANGED_FORMATS: ClassVar[tuple[str, ...]] = ()
    _RELEASE: ClassVar[tuple[int, int, int]] = (0, 2, 0)

    def rom_info_cache_action(
        self: Self, format_id: str, previous_version: str, current_version: str,
    ) -> ROMInfoCacheAction:
        if format_id in self._CHANGED_FORMATS and crossed_release(previous_version, current_version, self._RELEASE):
            return ROMInfoCacheAction.REFRESH_ALL
        if format_id in self._IDENTIFIER_CHANGED_FORMATS and crossed_release(previous_version, current_version, (0, 3, 0)):
            return ROMInfoCacheAction.REFRESH_ALL
        return super().rom_info_cache_action(format_id, previous_version, current_version)


def changed_formats_plugin(
    plugin_id: str, *, module: str, name: str, target_module: str, changed_formats: Collection[str],
) -> type[FormatPlugin]:
    '''Build a FormatPlugin subclass for the formats of `target_module` that refreshes outdated reports.

       `changed_formats` holds the IDs of the formats whose detection or libretro ID changed after 0.3.0. The other
       arguments are as described for frit.core.plugin.format_plugin().'''

    class _ChangedFormatsPlugin(
        FormatPlugin,
        name=name,
        kind=PluginKind.ROM,
        registry=lambda: FORMAT_REGISTRY,
        modules=(target_module,),
    ):
        __slots__ = ()

        def rom_info_cache_action(
            self: Self, format_id: str, previous_version: str, current_version: str,
        ) -> ROMInfoCacheAction:
            if format_id in changed_formats and crossed_release(previous_version, current_version, (0, 3, 0)):
                return ROMInfoCacheAction.REFRESH_ALL
            return super().rom_info_cache_action(format_id, previous_version, current_version)

    _ChangedFormatsPlugin.__module__ = module
    _ChangedFormatsPlugin.__name__ = f'{plugin_id}_plugin'
    _ChangedFormatsPlugin.__qualname__ = f'{plugin_id}_plugin'
    return _ChangedFormatsPlugin
