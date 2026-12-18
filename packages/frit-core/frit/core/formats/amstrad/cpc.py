# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format classes for Amstrad CPC disk images in DSK and extended DSK formats.'''

import re
import struct

from typing import TYPE_CHECKING, cast
lazy import zipfile

from ._cpm import CPMGeometry, CPMImage
from ._dsk import DSK_MAGIC, EDSK_MAGIC, read_dsk
from .._platform import Platform
from ...rom.base import FileSizeConstraint, ROMMedia
from ...rom.flat import FlatROM
from ...rom.hash import LibRetroCRC, RAFullMD5, RANotSupported
from ...rom.header.core import FixedHeader
from ...rom.header.data import HeaderDataMeta, parse_decode, validate_via_header_regex
from ...rom.header.exceptions import BadHeader
from ...rom.header.fields import FieldType, HeaderFieldMeta
from ...rom.magnetic import MagneticMedia, MagneticROM, _MagneticROMMeta
lazy from ..sinclair._tapes import tzx_blocks, tzx_compatible_computer, tzx_header
lazy from ...types.format import FormatMatch
lazy from ...util import file_size, stream_lock

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path
    from typing import Any, Final, Self

    from ._dsk import DSKImage
    from ...file import FileObjectInfo
    from ...rom.header.core import BaseHeader, VariableHeader
    from ...types.file import ROBinary
    from ...types.info import InfoDict

PLATFORM: Final = Platform.AMSTRAD_CPC

# Single-sided AMSDOS formats by the record number of the first sector of track 0.
_FIXED_FORMATS: Final = frozendict({
    0xc1: CPMGeometry(name='Data', tracks=40, sectors=9),
    0x41: CPMGeometry(name='System', tracks=40, sectors=9, reserved=2),
})

# Single-sided 173 KiB PCW / Spectrum +3 format, assumed when the disk specification is filled with E5.
_PCW_DEFAULT: Final = CPMGeometry(name='PCW/+3', tracks=40, sectors=9, reserved=1)

# CP/M-86 format for IBM PC compatible disks, which have no disk specification.
_IBM: Final = CPMGeometry(name='IBM', tracks=40, sectors=8, reserved=1)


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
    if first.record != 1:
        return None
    source.seek(first.offset)
    spec = source.read(first.size)
    if spec[:0x10] == b'\xe5' * 0x10:
        return _PCW_DEFAULT, 0, 1
    if len(spec) >= 0x10 and spec[0] in (0, 3) and spec[1] & 3 < 3 and spec[2] and spec[3] and spec[4] <= 3 \
            and 3 <= spec[6] <= 7 and spec[7]:
        sidedness = spec[1] & 3
        if sidedness and dsk.sides < 2:
            return None
        geometry = CPMGeometry(
            name='PCW/+3', tracks=spec[2] * (2 if sidedness else 1), sectors=spec[3], sector_size=0x80 << spec[4], reserved=spec[5],
            block_size=0x80 << spec[6], directory_blocks=spec[7],
        )
        return geometry, sidedness, 1
    if len(track) == _IBM.sectors:
        return _IBM, 0, 1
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


class _CPCDisk(
    MagneticROM,
    meta=_MagneticROMMeta,
    base=True,
):
    '''Base class for Amstrad CPC disk images, exposing their CP/M filesystem as the `data` part when one is found.

       The filesystem format is chosen as described for cpm_geometry().'''
    __slots__ = ('_dsk', '_filesystem', '_cpm_format')

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        source = self._parts['patched']
        self._dsk: DSKImage | None = None
        self._filesystem: CPMImage | None = None
        self._cpm_format: str | None = None
        try:
            self._dsk = read_dsk(source)
            found = cpm_geometry(self._dsk, source)
            if found is not None:
                geometry, sidedness, first = found
                stream = self._dsk.stream(source, sidedness=sidedness, first=first, sectors=geometry.sectors,
                                          sector_size=geometry.sector_size)
                self._filesystem = CPMImage(stream, geometry)
                self._cpm_format = geometry.name
        except ValueError:
            self._filesystem = None
        if self._filesystem is not None:
            self._parts['data'] = self._filesystem
            self._parts['fs0'] = self._filesystem

    @property
    def dsk(self: Self) -> DSKImage | None:
        '''The structure of the image, or None if its track data is invalid.'''
        return self._dsk

    @property
    def filesystem(self: Self) -> CPMImage | None:
        '''The CP/M filesystem on the disk, or None if none was recognized.'''
        return self._filesystem

    @property
    def info(self: Self) -> InfoDict:
        return super().info | {
            'filesystem': None if self._cpm_format is None or self._filesystem is None else f'CP/M ({self._cpm_format} format)',
            'files': () if self._filesystem is None else tuple(self._filesystem.children),
        }


class CPCDSK(
    _CPCDisk,
    meta=_MagneticROMMeta,
    name='Amstrad CPC Disk Image (DSK)',
    id='amstrad-cpc-dsk',
    aliases=frozenset({
        'cpc-dsk',
    }),
    file_extensions=frozenset({
        '.dsk',
    }),
    platform=PLATFORM,
    media_types=(MagneticMedia.FLOPPY_3,),
    headers=(
        CPCDSKHeader,
    ),
    file_size=FileSizeConstraint(
        minimum=0x100,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
    multi_image=True,
):
    '''Class for Amstrad CPC disk images in the original CPCEMU DSK format.'''
    __slots__ = ()


class CPCExtendedDSK(
    _CPCDisk,
    meta=_MagneticROMMeta,
    name='Amstrad CPC Disk Image (Extended DSK)',
    id='amstrad-cpc-edsk',
    aliases=frozenset({
        'cpc-edsk',
    }),
    file_extensions=frozenset({
        '.dsk',
    }),
    platform=PLATFORM,
    media_types=(MagneticMedia.FLOPPY_3,),
    headers=(
        CPCExtendedDSKHeader,
    ),
    file_size=FileSizeConstraint(
        minimum=0x100,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
    multi_image=True,
):
    '''Class for Amstrad CPC disk images in extended DSK format, which records the size of each track and sector.'''
    __slots__ = ()


_CDT_HEADER_SIZE: Final = 10
_CPC_TZX_HARDWARE: Final = range(0x15, 0x1a)
_SNA_HEADER_SIZE: Final = 0x100
_VOC_HEADER_SIZE: Final = 0x1a
_VOC_HEADER_STRUCT: Final = struct.Struct('<20sHHH')
_KCR_PRIMARY_MEMBERS: Final = frozenset({'disk.dsk', 'snapshot.sna'})


class CPCCDTHeader(
    FixedHeader,
    name='Amstrad CPC CDT cassette header',
    regex=re.compile(rb'ZXTape!\x1a..', re.DOTALL),
    fields=(
        HeaderFieldMeta(name='Magic', type=FieldType.FIXED_STRING, size=8),
        HeaderFieldMeta(name='Major Version', type=FieldType.INTEGER, size=1),
        HeaderFieldMeta(name='Minor Version', type=FieldType.INTEGER, size=1),
    ),
    data=(
        HeaderDataMeta(name='Major Version', type=int),
        HeaderDataMeta(name='Minor Version', type=int),
    ),
):
    '''10-byte TZX/CDT header for an Amstrad CPC cassette image.'''
    __slots__ = ()


class CPCCDT(
    MagneticROM,
    meta=_MagneticROMMeta,
    name='Amstrad CPC Cassette Image (CDT)',
    id='amstrad-cpc-cdt',
    file_extensions=frozenset({'.cdt'}),
    platform=PLATFORM,
    media_types=(MagneticMedia.COMPACT_CASSETTE,),
    headers=(CPCCDTHeader,),
    file_size=FileSizeConstraint(minimum=_CDT_HEADER_SIZE),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
):
    '''An Amstrad CPC cassette image in TZX-based CDT format.'''
    __slots__ = ()


    @classmethod
    def _extra_match_checks(
        cls: type[CPCCDT], headers: Mapping[str, FixedHeader | VariableHeader], file: FileObjectInfo, result: FormatMatch,
    ) -> FormatMatch:
        # The signature alone is shared with TZX tapes from other platforms.
        if result != FormatMatch.STRUCTURE_MATCH:
            return result
        source = file.file
        size = source.seek(0, 2)
        source.seek(0)
        compatible = False
        try:
            tzx_header(source)
            for tag, _, length in tzx_blocks(source, size):
                if tag == 0x33:
                    compatible |= tzx_compatible_computer(source, length, _CPC_TZX_HARDWARE)
        except ValueError:
            return FormatMatch.BAD_STRUCTURE
        return result if compatible else FormatMatch.NO_MATCH


def _sna_version(header: BaseHeader) -> int:
    return cast(CPCSNAHeader, header).version


def _sna_ram_size(header: BaseHeader) -> int:
    return cast(CPCSNAHeader, header).ram_kb


class CPCSNAHeader(
    FixedHeader,
    name='Amstrad CPC SNA snapshot header',
    regex=re.compile(rb'MV - SNA.{248}', re.DOTALL),
    fields=(HeaderFieldMeta(name='SNA header', type=FieldType.FIXED_STRING, size=_SNA_HEADER_SIZE),),
    data=(
        HeaderDataMeta(name='Version', parser=_sna_version),
        HeaderDataMeta(name='RAM KiB', parser=_sna_ram_size),
    ),
):
    '''256-byte header of an Amstrad CPC SNA emulator snapshot.'''
    __slots__ = ('_version', '_ram_kb')

    @property
    def version(self: Self) -> int:
        '''Snapshot format version.'''
        return self._version

    @property
    def ram_kb(self: Self) -> int:
        '''RAM size in KiB recorded in the header.'''
        return self._ram_kb

    def _init_header(self: Self, file: ROBinary) -> None:
        with stream_lock(file):
            super()._init_header(file)
            total = file_size(file)
        raw = cast(bytes, self.fields['SNA header'])
        version = int(raw[0x10])
        ram_kb = int(struct.unpack_from('<H', raw, 0x6b)[0])
        if version == 0 or ram_kb == 0 or ram_kb % 64 != 0:
            raise BadHeader('Invalid Amstrad CPC SNA version or RAM size')
        if _SNA_HEADER_SIZE + ram_kb * 1024 > total:
            raise BadHeader('Amstrad CPC SNA payload is truncated')
        self._version = version
        self._ram_kb = ram_kb


class CPCSNA(
    FlatROM,
    name='Amstrad CPC Snapshot (SNA)',
    id='amstrad-cpc-sna',
    file_extensions=frozenset({'.sna'}),
    platform=PLATFORM,
    media_types=(ROMMedia.DIGITAL_FILE,),
    headers=(CPCSNAHeader,),
    file_size=FileSizeConstraint(minimum=_SNA_HEADER_SIZE),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''An Amstrad CPC machine snapshot in SNA format.'''
    __slots__ = ()


def _kcr_members(header: BaseHeader) -> tuple[str, ...]:
    return cast(CPCKCRHeader, header).members


class CPCKCRHeader(
    FixedHeader,
    name='Amstrad CPC KCR package header',
    regex=re.compile(rb'PK\x03\x04'),
    fields=(HeaderFieldMeta(name='Magic', type=FieldType.FIXED_STRING, size=4),),
    data=(
        HeaderDataMeta(name='Members', parser=_kcr_members),
    ),
):
    '''ZIP archive validation for an Amstrad CPC KCR software package.'''
    __slots__ = ('_members',)

    @property
    def members(self: Self) -> tuple[str, ...]:
        '''Sorted member names contained in the KCR archive.'''
        return self._members

    def _init_header(self: Self, file: ROBinary) -> None:
        with stream_lock(file):
            super()._init_header(file)
            file.seek(0)
            try:
                with zipfile.ZipFile(file, 'r') as archive:
                    names = tuple(sorted(archive.namelist()))
            except (zipfile.BadZipFile, OSError) as error:
                raise BadHeader('Invalid ZIP archive for KCR package') from error

        lowered = {name.lower() for name in names}
        if not (lowered & _KCR_PRIMARY_MEMBERS):
            raise BadHeader('ZIP archive does not contain disk.dsk or snapshot.sna')
        self._members = names


class CPCKCR(
    FlatROM,
    name='Amstrad CPC Software Package (KCR)',
    id='amstrad-cpc-kcr',
    file_extensions=frozenset({'.kcr'}),
    platform=PLATFORM,
    media_types=(ROMMedia.DIGITAL_FILE,),
    headers=(CPCKCRHeader,),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''An Amstrad CPC KCR software package archive.'''
    __slots__ = ()


def _voc_version(header: BaseHeader) -> tuple[int, int]:
    return cast(CPCVOCHeader, header).version


def _voc_data_offset(header: BaseHeader) -> int:
    return cast(CPCVOCHeader, header).data_offset


class CPCVOCHeader(
    FixedHeader,
    name='Creative Voice File header',
    regex=re.compile(rb'Creative Voice File\x1a.{6}', re.DOTALL),
    fields=(HeaderFieldMeta(name='VOC header', type=FieldType.FIXED_STRING, size=_VOC_HEADER_SIZE),),
    data=(
        HeaderDataMeta(name='Version', parser=_voc_version),
        HeaderDataMeta(name='Data Offset', parser=_voc_data_offset),
    ),
):
    '''26-byte header of a Creative Voice File cassette recording.'''
    __slots__ = ('_version', '_data_offset')

    @property
    def version(self: Self) -> tuple[int, int]:
        '''Format version as (major, minor).'''
        return self._version

    @property
    def data_offset(self: Self) -> int:
        '''Byte offset where audio data blocks begin.'''
        return self._data_offset

    def _init_header(self: Self, file: ROBinary) -> None:
        with stream_lock(file):
            super()._init_header(file)
            total = file_size(file)
        raw = cast(bytes, self.fields['VOC header'])
        _magic, data_offset, version, check = _VOC_HEADER_STRUCT.unpack(raw)
        if check != ((~version + 0x1234) & 0xffff):
            raise BadHeader('Invalid Creative Voice File version checksum')
        if data_offset < _VOC_HEADER_SIZE or data_offset > total:
            raise BadHeader('Creative Voice File data offset is out of range')
        self._version = (int(version >> 8), int(version & 0xff))
        self._data_offset = int(data_offset)


class CPCVOC(
    MagneticROM,
    meta=_MagneticROMMeta,
    name='Amstrad CPC Cassette Recording (Creative Voice)',
    id='amstrad-cpc-voc',
    file_extensions=frozenset({'.voc'}),
    platform=PLATFORM,
    media_types=(MagneticMedia.COMPACT_CASSETTE,),
    headers=(CPCVOCHeader,),
    file_size=FileSizeConstraint(minimum=_VOC_HEADER_SIZE),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''An Amstrad CPC cassette recording in Creative Voice File (VOC) format.'''
    __slots__ = ()


#: The formats provided by this module.
FORMATS: Final = (
    CPCCDT,
    CPCDSK,
    CPCExtendedDSK,
    CPCKCR,
    CPCSNA,
    CPCVOC,
)
