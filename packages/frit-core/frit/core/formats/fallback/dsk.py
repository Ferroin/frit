# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Fallback formats for CPCEMU DSK and extended DSK floppy disk images.'''

from typing import TYPE_CHECKING

from ..platform import Platform
from ...rom.base import FileSizeConstraint, ROMFSImage, ROMMedia
from ...rom.hash import LibRetroCRC, RANotSupported
from ...rom.magnetic.base import MagneticMedia, _MagneticROMMeta
from ...rom.magnetic.disk.dsk_rom import DSKROM, CPCDSKHeader, CPCExtendedDSKHeader, open_cpm
from ...types.format import PRIORITY_FALLBACK
lazy from ...rom.fs.fat import FATImage

if TYPE_CHECKING:
    from typing import Final, Self

    from ...rom.magnetic.disk.dsk import DSKImage
    from ...types.file import ROBinary

_MEDIA: Final = (MagneticMedia.FLOPPY_3, MagneticMedia.FLOPPY_35, MagneticMedia.FLOPPY_525)


def _open_fat(disk: DSKImage, source: ROBinary) -> FATImage | None:
    track = disk.track_map.get((0, 0), ())
    if not track or set(range(1, len(track) + 1)) != {sector.record for sector in track}:
        return None
    size_code = track[0].size_code
    if size_code > 5 or any(sector.size_code != size_code for sector in track):
        return None
    stream = disk.stream(source, sidedness=disk.sides - 1, first=1, sectors=len(track), sector_size=128 << size_code)
    try:
        return FATImage(stream)
    except ValueError:
        return None


class _GenericDSK(
    DSKROM[ROMFSImage],
    meta=_MagneticROMMeta,
    base=True,
):
    '''Shared filesystem access for DSK images without a known platform.'''
    __slots__ = ()

    @property
    def media(self: Self) -> ROMMedia:
        return ROMMedia.UNKNOWN

    @classmethod
    def _open_filesystem(cls: type[_GenericDSK], disk: DSKImage, source: ROBinary) -> ROMFSImage | None:
        fat = _open_fat(disk, source)
        return fat if fat is not None else open_cpm(disk, source)


class GenericDSK(
    _GenericDSK,
    meta=_MagneticROMMeta,
    name='Generic DSK floppy disk image',
    id='unknown-dsk',
    priority=PRIORITY_FALLBACK,
    aliases=frozenset({'dsk'}),
    file_extensions=frozenset({'.dsk'}),
    fallback=True,
    platform=Platform.UNKNOWN,
    media_types=_MEDIA,
    headers=(CPCDSKHeader,),
    file_size=FileSizeConstraint(minimum=0x100),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
    multi_image=True,
):
    '''Standard CPCEMU DSK images without a more specific match.'''
    __slots__ = ()


class GenericExtendedDSK(
    _GenericDSK,
    meta=_MagneticROMMeta,
    name='Generic extended DSK floppy disk image',
    id='unknown-edsk',
    priority=PRIORITY_FALLBACK,
    aliases=frozenset({'edsk'}),
    file_extensions=frozenset({'.dsk'}),
    fallback=True,
    platform=Platform.UNKNOWN,
    media_types=_MEDIA,
    headers=(CPCExtendedDSKHeader,),
    file_size=FileSizeConstraint(minimum=0x100),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
    multi_image=True,
):
    '''Extended CPCEMU DSK images without a more specific match.'''
    __slots__ = ()


FORMATS: Final = (GenericDSK, GenericExtendedDSK)
