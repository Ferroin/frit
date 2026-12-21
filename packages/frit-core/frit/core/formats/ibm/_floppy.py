# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''IBM PC floppy disk geometry and sector ordering.'''

from dataclasses import dataclass
from typing import TYPE_CHECKING

from ...rom.magnetic import MagneticMedia
lazy from ...util import preserve_stream_position

if TYPE_CHECKING:
    from typing import Final, Self

    from ...types.file import ROBinary

SECTOR_SIZE: Final = 512
MIN_FLOPPY: Final = 160 * 1024
MAX_FLOPPY: Final = 2880 * 1024


@dataclass(frozen=True, slots=True)
class FloppyGeometry:
    cylinders: int
    heads: int
    sectors: int

    @property
    def bytes(self: Self) -> int:
        return self.cylinders * self.heads * self.sectors * SECTOR_SIZE

    @property
    def media(self: Self) -> MagneticMedia:
        if self.cylinders <= 42 or self == _HD_525:
            return MagneticMedia.FLOPPY_525
        return MagneticMedia.FLOPPY_35


_HD_525: Final = FloppyGeometry(80, 2, 15)
_GEOMETRIES: Final = frozendict({
    geometry.bytes: geometry
    for geometry in (
        FloppyGeometry(40, 1, 8), FloppyGeometry(40, 1, 9),
        FloppyGeometry(40, 2, 8), FloppyGeometry(40, 2, 9),
        FloppyGeometry(80, 2, 9), _HD_525, FloppyGeometry(80, 2, 18), FloppyGeometry(80, 2, 36),
    )
})


def bpb_geometry(boot: bytes, size: int) -> FloppyGeometry | None:
    '''Use the BPB geometry when it describes this complete floppy image.'''
    if len(boot) < SECTOR_SIZE or boot[0] not in (0xe9, 0xeb) or boot[0xb:0xd] != b'\x00\x02':
        return None
    sectors = int.from_bytes(boot[0x18:0x1a], 'little')
    heads = int.from_bytes(boot[0x1a:0x1c], 'little')
    total = int.from_bytes(boot[0x13:0x15], 'little') or int.from_bytes(boot[0x20:0x24], 'little')
    if not 1 <= sectors <= 63 or heads not in (1, 2) or total * SECTOR_SIZE != size:
        return None
    cylinders, remainder = divmod(total, heads * sectors)
    if remainder or not 1 <= cylinders <= 128:
        return None
    return FloppyGeometry(cylinders, heads, sectors)


def floppy_geometry(source: ROBinary, size: int) -> FloppyGeometry | None:
    '''Determine the geometry of a raw floppy by its BPB or a standard capacity.'''
    if not MIN_FLOPPY <= size <= MAX_FLOPPY or size % SECTOR_SIZE:
        return None
    with preserve_stream_position(source):
        source.seek(0)
        boot = source.read(SECTOR_SIZE)
    return bpb_geometry(boot, size) or _GEOMETRIES.get(size)


def mfm_bitrate(geometry: FloppyGeometry) -> int:
    '''Return the conventional IBM PC MFM data rate for this sector layout.'''
    if geometry.sectors > 21:
        return 1000
    if geometry.sectors > 9:
        return 500
    return 250
