# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Common ROM and filesystem handling for CPCEMU disk images.'''

import re

from abc import abstractmethod
from typing import TYPE_CHECKING

from ._cpm import CPMGeometry, CPMImage
from ._dsk import DSK_MAGIC, EDSK_MAGIC, read_dsk
from ...rom.header.core import FixedHeader
from ...rom.header.data import HeaderDataMeta, parse_decode, validate_via_header_regex
from ...rom.header.fields import FieldType, HeaderFieldMeta
from ...rom.magnetic.base import MagneticROM, _MagneticROMMeta
lazy from ...file.tempfile import SpooledCompressedTempFile
lazy from ...rom.fs.fat import FATImage
lazy from ...types.format import FormatMatch, InvalidFormat
lazy from ...util import preserve_stream_position

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path
    from typing import Any, Final, Self

    from ._dsk import DSKImage
    from ...file import FileObjectInfo
    from ...rom.base import ROMFSImage
    from ...rom.header.core import VariableHeader
    from ...types.file import ROBinary
    from ...types.info import InfoDict


# Single-sided AMSDOS formats by the record number of the first sector of track 0.
_FIXED_FORMATS: Final = frozendict({
    0xc1: CPMGeometry(name='Data', tracks=40, sectors=9),
    0x41: CPMGeometry(name='System', tracks=40, sectors=9, reserved=2),
})

# Single-sided 173 KiB PCW / Spectrum +3 format, assumed when the disk specification is filled with E5.
_PCW_DEFAULT: Final = CPMGeometry(name='PCW/+3', tracks=40, sectors=9, reserved=1)

# CP/M-86 format for IBM PC compatible disks, which have no disk specification.
_IBM: Final = CPMGeometry(name='IBM', tracks=40, sectors=8, reserved=1)


def _cpm_geometry_from_spec(
    first: int, spec: bytes, track_sector_count: int, sides: int,
) -> tuple[CPMGeometry, int, int] | None:
    if first in _FIXED_FORMATS:
        return _FIXED_FORMATS[first], 0, first
    if first != 1:
        return None
    if spec[:0x10] == b'\xe5' * 0x10:
        return _PCW_DEFAULT, 0, 1
    if len(spec) >= 0x10 and spec[0] in (0, 3) and spec[1] & 3 < 3 and spec[2] and spec[3] and spec[4] <= 3 \
            and 3 <= spec[6] <= 7 and spec[7]:
        sidedness = spec[1] & 3
        if sidedness and sides < 2:
            return None
        geometry = CPMGeometry(
            name='PCW/+3', tracks=spec[2] * (2 if sidedness else 1), sectors=spec[3], sector_size=0x80 << spec[4], reserved=spec[5],
            block_size=0x80 << spec[6], directory_blocks=spec[7],
        )
        return geometry, sidedness, 1
    if track_sector_count == _IBM.sectors:
        return _IBM, 0, 1
    return None


def cpm_geometry(dsk: DSKImage, source: ROBinary) -> tuple[CPMGeometry, int, int] | None:
    '''Choose the CP/M format of a disk, returning its geometry, sidedness, and first sector record number.

       Disks whose first sector is numbered C1 or 41 use the AMSDOS data and system formats.
       Disks whose first sector is numbered 01 hold the 16-byte PCW / Spectrum +3 disk
       specification at its start: the format number (0 or 3), the sidedness (0 single,
       1 alternating sides, 2 up and over; higher bits are flags), tracks per side, sectors
       per track, the sector size as a shift of 128 bytes, reserved tracks, the block size
       as a shift of 128 bytes, the number of directory blocks, two gap lengths, five unused
       bytes, and a checksum adjustment. A specification filled with E5 means the 173 KiB
       default format, and disks with 8 sectors on their first track and no valid
       specification use the IBM format.'''
    track = dsk.track_map.get((0, 0), ())
    if not track:
        return None
    first = min(track, key=lambda s: s.record)
    if first.record in _FIXED_FORMATS:
        return _FIXED_FORMATS[first.record], 0, first.record
    source.seek(first.offset)
    spec = source.read(first.size)
    return _cpm_geometry_from_spec(first.record, spec, len(track), dsk.sides)


def open_cpm_from_sectors(
    track_sectors: Mapping[tuple[int, int], Mapping[int, bytes]], sides: int,
) -> tuple[SpooledCompressedTempFile, CPMImage] | None:
    '''Open a CP/M filesystem from decoded (track, side) -> {sector_id: data} sectors.'''
    track0 = track_sectors.get((0, 0))
    if not track0:
        return None
    first = min(track0)
    found = _cpm_geometry_from_spec(first, track0[first], len(track0), sides)
    if found is None:
        return None
    geometry, sidedness, first_id = found
    cylinders = geometry.tracks // (2 if sidedness else 1)
    if sidedness == 0:
        order = [(cyl, 0) for cyl in range(cylinders)]
    elif sidedness == 1:
        order = [(cyl, head) for cyl in range(cylinders) for head in (0, 1)]
    else:
        order = [(cyl, 0) for cyl in range(cylinders)] + [(cyl, 1) for cyl in reversed(range(cylinders))]
    buf = SpooledCompressedTempFile()
    zero = bytes(geometry.sector_size)
    for key in order:
        secs = track_sectors.get(key)
        for sec_id in range(first_id, first_id + geometry.sectors):
            payload = secs.get(sec_id) if secs is not None else None
            buf.write(payload if payload is not None and len(payload) == geometry.sector_size else zero)
    buf.seek(0)
    try:
        return buf, CPMImage(buf, geometry)
    except ValueError:
        buf.close()
        return None


_FIELDS: Final = (
    HeaderFieldMeta(name='Magic', type=FieldType.FIXED_STRING, size=0x22),
    HeaderFieldMeta(name='Creator', type=FieldType.FIXED_STRING, size=0xe),
    HeaderFieldMeta(name='Tracks', type=FieldType.INTEGER, size=1),
    HeaderFieldMeta(name='Sides', type=FieldType.INTEGER, size=1),
)

_DATA: Final = (
    HeaderDataMeta(name='Magic', type=bytes, validator=validate_via_header_regex, must_validate=True),
    HeaderDataMeta(name='Creator', parser=parse_decode('latin-1', 'Creator')),
    HeaderDataMeta(name='Tracks', type=int),
    HeaderDataMeta(name='Sides', type=int),
)


class CPCDSKHeader(
    FixedHeader,
    name='CPCEMU DSK Disk Information Block',
    regex=re.compile(re.escape(DSK_MAGIC) + rb'.{42}', re.DOTALL),
    offset=0,
    required=True,
    fields=_FIELDS,
    data=_DATA,
):
    '''Class for the start of the disk information block of DSK images, identified by ‘MV - CPC’.'''
    __slots__ = ()


class CPCExtendedDSKHeader(
    FixedHeader,
    name='Extended DSK Disk Information Block',
    regex=re.compile(re.escape(EDSK_MAGIC) + rb'.{16}', re.DOTALL),
    offset=0,
    required=True,
    fields=_FIELDS,
    data=_DATA,
):
    '''Class for the start of the disk information block of extended DSK images.'''
    __slots__ = ()


def open_cpm(disk: DSKImage, source: ROBinary) -> CPMImage | None:
    '''Open CP/M using the disk geometry when it can be determined.'''
    try:
        found = cpm_geometry(disk, source)
        if found is None:
            return None
        geometry, sidedness, first = found
        stream = disk.stream(source, sidedness=sidedness, first=first, sectors=geometry.sectors, sector_size=geometry.sector_size)
        return CPMImage(stream, geometry)
    except ValueError:
        return None


class DSKROM[FilesystemT: ROMFSImage](
    MagneticROM,
    meta=_MagneticROMMeta,
    base=True,
):
    '''A CPCEMU disk image with parsed track structure and an optional filesystem.'''
    __slots__ = ('_dsk', '_filesystem')

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        source = self._parts['patched']
        self._dsk: DSKImage | None = None
        self._filesystem: FilesystemT | None = None
        with preserve_stream_position(source):
            try:
                self._dsk = read_dsk(source)
            except ValueError as exc:
                if self.META.fallback:
                    raise InvalidFormat(f'{path} is not a valid DSK disk image: {exc}') from exc
            else:
                self._filesystem = self._open_filesystem(self._dsk, source)
        if self._filesystem is not None:
            self._parts['data'] = self._filesystem
            self._parts['fs0'] = self._filesystem

    @classmethod
    @abstractmethod
    def _open_filesystem(cls: type[DSKROM[FilesystemT]], disk: DSKImage, source: ROBinary) -> FilesystemT | None:
        '''Open a filesystem supported by the format.'''

    @classmethod
    def _platform_match(cls: type[DSKROM[FilesystemT]], disk: DSKImage) -> bool:
        '''Check for any additional platform-specific evidence required by the format.'''
        return True

    @classmethod
    def _extra_match_checks(
        cls: type[DSKROM[FilesystemT]], headers: Mapping[str, FixedHeader | VariableHeader], file: FileObjectInfo, result: FormatMatch,
    ) -> FormatMatch:
        try:
            disk = read_dsk(file.file)
        except ValueError:
            return FormatMatch.BAD_STRUCTURE
        return result if cls._platform_match(disk) else FormatMatch.NO_MATCH

    @property
    def dsk(self: Self) -> DSKImage | None:
        '''The disk structure, or None if the track data is invalid.'''
        return self._dsk

    @property
    def filesystem(self: Self) -> FilesystemT | None:
        '''The filesystem on the disk, if recognized.'''
        return self._filesystem

    @property
    def info(self: Self) -> InfoDict:
        filesystem = self._filesystem
        name = None
        if isinstance(filesystem, CPMImage):
            name = f'CP/M ({filesystem.geometry.name} format)'
        elif isinstance(filesystem, FATImage):
            name = f'FAT{filesystem.fat_bits}'
        return super().info | {
            'filesystem': name,
            'files': () if filesystem is None else tuple(filesystem.children),
        }
