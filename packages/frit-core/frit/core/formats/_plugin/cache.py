# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Cache compatibility helpers shared by the built-in ROM format plugins.'''

from typing import ClassVar, Self

from ...plugin import FormatPlugin
lazy from ...plugin import ROMInfoCacheAction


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

    def rom_info_cache_action(
        self: Self, format_id: str, previous_version: str, current_version: str,
    ) -> ROMInfoCacheAction:
        if format_id in self._CHANGED_FORMATS and crossed_release(previous_version, current_version, (0, 2, 0)):
            return ROMInfoCacheAction.REFRESH_ALL
        if format_id in self._IDENTIFIER_CHANGED_FORMATS and crossed_release(previous_version, current_version, (0, 3, 0)):
            return ROMInfoCacheAction.REFRESH_ALL
        return super().rom_info_cache_action(format_id, previous_version, current_version)
