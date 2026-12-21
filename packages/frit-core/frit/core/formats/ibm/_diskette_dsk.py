# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Shared sector geometry for IBM PC CPCEMU DSK images.'''

from typing import TYPE_CHECKING

from ._floppy import MAX_FLOPPY, MIN_FLOPPY, SECTOR_SIZE, FloppyGeometry

if TYPE_CHECKING:
    from ..amstrad._dsk import DSKImage


def dsk_geometry(dsk: DSKImage) -> FloppyGeometry | None:
    '''Identify a rectangular disk that can be presented in logical order.'''
    track = dsk.track_map.get((0, 0), ())
    if not 1 <= len(track) <= 63 or len(dsk.track_map) != dsk.tracks * dsk.sides:
        return None
    geometry = FloppyGeometry(dsk.tracks, dsk.sides, len(track))
    if not MIN_FLOPPY <= geometry.bytes <= MAX_FLOPPY:
        return None
    records = set(range(1, geometry.sectors + 1))
    for (cylinder, head), sectors in dsk.track_map.items():
        if len(sectors) != geometry.sectors or {sector.record for sector in sectors} != records:
            return None
        if any((sector.cylinder, sector.head, sector.size_code, sector.size) != (cylinder, head, 2, SECTOR_SIZE) for sector in sectors):
            return None
    return geometry
