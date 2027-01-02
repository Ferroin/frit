# Copyright (c) 2026-2027 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format classes for Amstrad CPC disk images in DSK and extended DSK formats.'''

import re
import struct

from typing import TYPE_CHECKING, cast
lazy import zipfile

lazy from binascii import crc_hqx
lazy from struct import unpack

from ..platform import Platform
from ...rom.base import FileSizeConstraint, ROMMedia
from ...rom.flat import FlatROM
from ...rom.fs.cpm import CPMImage
from ...rom.hash import LibRetroCRC, RAFullMD5, RANotSupported
from ...rom.header.core import FixedHeader
from ...rom.header.data import HeaderDataMeta
from ...rom.header.exceptions import BadHeader
from ...rom.header.fields import FieldType, HeaderFieldMeta
from ...rom.magnetic.base import MagneticMedia, MagneticROM, _MagneticROMMeta
from ...rom.magnetic.disk.dsk_rom import DSKROM, CPCDSKHeader, CPCExtendedDSKHeader, cpm_geometry as _cpm_geometry, open_cpm, open_cpm_from_sectors
from ...rom.magnetic.disk.mfm import MFM_HEADER_SIZE, MFMHeader, read_mfm_track_sectors
from ...rom.magnetic.disk.td0 import TD0_MIN_SIZE, TD0Header, read_td0_sectors
from ...rom.magnetic.disk.td0_convert import td0_converter
from ...rom.magnetic.tape.csw import CSW_HEADER_MIN_SIZE, CSWHeader, read_csw_pulses
from ...rom.magnetic.tape.voc import VOC_HEADER_SIZE, VOCHeader as CPCVOCHeader, voc_blocks
lazy from ...rom.magnetic.disk.td0_convert import td0_from_dsk_image, td0_from_mfm
lazy from ...rom.magnetic.tape.tzx import tzx_blocks, tzx_compatible_computer, tzx_header
lazy from ...types.format import FormatMatch
lazy from ...util import file_size, stream_lock

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping
    from pathlib import Path
    from typing import Any, Final, Self

    from ...file import FileObjectInfo
    from ...file.tempfile import SpooledCompressedTempFile
    from ...rom.base import ROM
    from ...rom.header.core import BaseHeader, VariableHeader
    from ...rom.magnetic.disk.dsk import DSKImage
    from ...rom.magnetic.disk.td0 import TD0Disk
    from ...types.file import ROBinary
    from ...types.info import InfoDict

# Identify Amstrad CPC firmware cassette records in PCM VOC audio.

type _PCM = tuple[int, int, int]  # Sample rate, bytes per sample, channels.


def _pcm_chunks(source: ROBinary, start: int, end: int, channel: int) -> Iterator[tuple[_PCM, bytes] | None]:
    '''Yield interleaved integer PCM, with gaps for silence and unsupported audio.'''
    pcm: _PCM | None = None
    extended: tuple[int, int, int] | None = None
    for tag, length in voc_blocks(source, start, end):
        match tag:
            case 8:
                divisor, codec, mode = unpack('<HBB', source.read(4))
                channels = mode + 1
                extended = (256_000_000 // ((65536 - divisor) * channels), channels, codec)
                continue
            case 1:
                divisor, codec = source.read(2)
                rate, channels, codec = extended or (1_000_000 // (256 - divisor), 1, codec)
                extended = None
                pcm = (rate, 1, channels) if codec == 0 else None
                length -= 2
            case 9:
                rate, bits, channels, codec, _ = unpack('<IBBHI', source.read(12))
                pcm = (rate, bits // 8, channels) if (bits, codec) in ((8, 0), (16, 4)) else None
                length -= 12
            case 2:
                if pcm is None:
                    yield None
                    continue
            case 3 | 6 | 7:
                yield None
                continue
            case _:
                continue

        if pcm is None or pcm[0] < 8000 or pcm[2] not in (1, 2) or channel >= pcm[2]:
            yield None
            continue
        stride = pcm[1] * pcm[2]
        if length % stride:
            raise ValueError('Partial PCM frame in VOC audio block')
        while length:
            count = min(length, 16384)
            data = source.read(count)
            if len(data) != count:
                raise ValueError('Truncated VOC audio block')
            yield pcm, data
            length -= count


def _half_waves(chunks: Iterator[tuple[_PCM, bytes] | None], channel: int) -> Iterator[int]:
    '''Measure samples between polarity changes, retaining timing across continuation blocks.'''
    previous_pcm = None
    sign = length = silence = 0
    for chunk in chunks:
        pcm = chunk[0] if chunk is not None else None
        if pcm != previous_pcm:
            if sign:
                yield length
            yield 0
            sign = length = silence = 0
            previous_pcm = pcm
        if chunk is None:
            continue
        (rate, width, channels), samples = chunk
        stride = width * channels
        threshold = 1 << (width * 8 - 6)
        for offset in range(width * channel, len(samples), stride):
            value = samples[offset] - 128 if width == 1 else int.from_bytes(samples[offset:offset + width], 'little', signed=True)
            polarity = (value > threshold) - (value < -threshold)
            if polarity:
                silence = 0
                if polarity != sign:
                    if sign:
                        yield length
                    sign = polarity
                    length = 0
            else:
                silence += 1
                if sign and silence == rate // 500:
                    yield length - silence + 1
                    yield 0
                    sign = 0
            length += 1
    if sign:
        yield length


def _bit(first: int, second: int, leader: float) -> int:
    '''Decode a CPC bit consisting of two half-waves of the same length.'''
    if leader * 0.30 <= first <= leader * 0.70 and leader * 0.30 <= second <= leader * 0.70:
        return 0
    if leader * 0.73 <= first <= leader * 1.30 and leader * 0.73 <= second <= leader * 1.30:
        return 1
    raise ValueError('Invalid CPC cassette pulse')


def _record(pulses: Iterator[int], leader: float, first: int) -> bool:
    '''Check the zero start bit, the firmware sync byte, and the first segment CRC.'''
    def read_byte() -> int:
        value = 0
        for _ in range(8):
            value = (value << 1) | _bit(next(pulses, 0), next(pulses, 0), leader)
        return value

    try:
        if _bit(first, next(pulses, 0), leader) or read_byte() not in (0x2c, 0x16):
            return False
        data = bytes(read_byte() for _ in range(256))
        return ((read_byte() << 8) | read_byte()) == (crc_hqx(data, 0xffff) ^ 0xffff)
    except ValueError:
        return False


def _has_record(pulses: Iterator[int]) -> bool:
    '''Find a steady leader and use it to calibrate the following record.'''
    count = total = 0
    for pulse in pulses:
        if pulse:
            leader = total / count if count else pulse
            if leader * 0.75 <= pulse <= leader * 1.25:
                count += 1
                total += pulse
                continue
            if count >= 256 and leader * 0.30 <= pulse <= leader * 0.70 and _record(pulses, leader, pulse):
                return True
        count = total = 0
    return False


def has_cpc_pulses(pulses: Iterable[int]) -> bool:
    '''Identify a CPC firmware cassette record in a stream of half-wave pulse lengths.'''
    return _has_record(iter(pulses))


def has_cpc_record(source: ROBinary, start: int, end: int) -> bool:
    '''Identify a firmware record on either channel of a VOC audio stream.'''
    return any(_has_record(_half_waves(_pcm_chunks(source, start, end, channel), channel)) for channel in (0, 1))


PLATFORM: Final = Platform.AMSTRAD_CPC
cpm_geometry: Final = _cpm_geometry

_AMSDOS_SECTORS: Final = (frozenset(range(0xc1, 0xca)), frozenset(range(0x41, 0x4a)))
_MFM_CPC_INTERFACE: Final = 0x06


class _CPCDisk(
    DSKROM[CPMImage],
    meta=_MagneticROMMeta,
    base=True,
):
    '''CPCEMU disk images containing tracks with the AMSDOS data or system sector layout.'''
    __slots__ = ()

    @classmethod
    def _platform_match(cls: type[_CPCDisk], disk: DSKImage) -> bool:
        for track in disk.track_map.values():
            records = frozenset(
                sector.record for sector in track
                if sector.size_code == 2 and sector.size >= 512 and sector.size % 512 == 0
            )
            if any(expected <= records for expected in _AMSDOS_SECTORS):
                return True
        return False

    @classmethod
    def _open_filesystem(cls: type[_CPCDisk], disk: DSKImage, source: ROBinary) -> CPMImage | None:
        return open_cpm(disk, source)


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


class CPCVOC(
    MagneticROM,
    meta=_MagneticROMMeta,
    name='Amstrad CPC Cassette Recording (Creative Voice)',
    id='amstrad-cpc-voc',
    file_extensions=frozenset({'.voc'}),
    platform=PLATFORM,
    media_types=(MagneticMedia.COMPACT_CASSETTE,),
    headers=(CPCVOCHeader,),
    file_size=FileSizeConstraint(minimum=VOC_HEADER_SIZE),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''An Amstrad CPC cassette recording in Creative Voice File (VOC) format.'''
    __slots__ = ()


    @classmethod
    def _extra_match_checks(
        cls: type[CPCVOC], headers: Mapping[str, FixedHeader | VariableHeader], file: FileObjectInfo, result: FormatMatch,
    ) -> FormatMatch:
        header = cast(CPCVOCHeader, headers[CPCVOCHeader.META.name])
        source = file.file
        end = source.seek(0, 2)
        try:
            return result if has_cpc_record(source, header.data_offset, end) else FormatMatch.NO_MATCH
        except ValueError:
            return FormatMatch.BAD_STRUCTURE


class CPCCSW(
    MagneticROM,
    meta=_MagneticROMMeta,
    name='Amstrad CPC Cassette Image (CSW)',
    id='amstrad-cpc-csw',
    file_extensions=frozenset({'.csw'}),
    platform=PLATFORM,
    media_types=(MagneticMedia.COMPACT_CASSETTE,),
    headers=(CSWHeader,),
    file_size=FileSizeConstraint(minimum=CSW_HEADER_MIN_SIZE),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''An Amstrad CPC cassette image in Compressed Square Wave (CSW) format.'''
    __slots__ = ()

    @classmethod
    def _extra_match_checks(
        cls: type[CPCCSW], headers: Mapping[str, FixedHeader | VariableHeader], file: FileObjectInfo, result: FormatMatch,
    ) -> FormatMatch:
        header = cast(CSWHeader, headers[CSWHeader.META.name])
        pulses = read_csw_pulses(file.file, header.data_offset, header.encoded_bytes, header.compression)
        if pulses is None:
            return FormatMatch.BAD_STRUCTURE
        return result if has_cpc_pulses(pulses) else FormatMatch.NO_MATCH


class CPCMFMHeader(
    MFMHeader,
    name='HxC MFM floppy header',
    regex=MFMHeader.META.regex,
    fields=MFMHeader.META.fields,
    data=MFMHeader.META.data,
):
    '''19-byte HxC MFM floppy image header for Amstrad CPC disks.'''
    __slots__ = ()

    def _init_header(self: Self, file: ROBinary) -> None:
        super()._init_header(file)
        iftype = cast(bytes, self.fields['MFM header'])[0x0e]
        if iftype == _MFM_CPC_INTERFACE:
            return
        for offset, size in self.track_table.values():
            sectors = read_mfm_track_sectors(file, offset, size)
            records = frozenset(sec_id for sec_id, data in sectors.items() if len(data) == 0x200)
            if any(expected <= records for expected in _AMSDOS_SECTORS):
                return
        raise BadHeader('HxC MFM image does not identify as an Amstrad CPC floppy disk')


class CPCMFM(
    MagneticROM,
    meta=_MagneticROMMeta,
    name='Amstrad CPC Floppy Disk Image (HxC MFM)',
    id='amstrad-cpc-mfm',
    file_extensions=frozenset({'.mfm'}),
    platform=PLATFORM,
    media_types=(MagneticMedia.FLOPPY_3,),
    headers=(CPCMFMHeader,),
    file_size=FileSizeConstraint(minimum=MFM_HEADER_SIZE),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
    multi_image=True,
):
    '''An Amstrad CPC floppy disk image in HxC MFM bitstream format.'''
    __slots__ = ('_decoded', '_filesystem')

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        self._decoded: SpooledCompressedTempFile | None = None
        self._filesystem: CPMImage | None = None
        hdr = cast(CPCMFMHeader, self.headers[CPCMFMHeader.META.name])
        src = self._parts['patched']
        track_sectors = {
            key: read_mfm_track_sectors(src, offset, size)
            for key, (offset, size) in hdr.track_table.items()
        }
        opened = open_cpm_from_sectors(track_sectors, hdr.sides)
        if opened is not None:
            self._decoded, self._filesystem = opened
            self._parts['data'] = self._filesystem
            self._parts['fs0'] = self._filesystem

    @property
    def filesystem(self: Self) -> CPMImage | None:
        '''The CP/M filesystem decoded from the MFM tracks, or None if none was recognized.'''
        return self._filesystem

    @property
    def info(self: Self) -> InfoDict:
        filesystem = self._filesystem
        return super().info | {
            'filesystem': None if filesystem is None else f'CP/M ({filesystem.geometry.name} format)',
            'files': () if filesystem is None else tuple(filesystem.children),
        }


class CPCTD0Header(
    TD0Header,
    name='TeleDisk floppy header',
    regex=TD0Header.META.regex,
    fields=TD0Header.META.fields,
    data=TD0Header.META.data,
):
    '''12-byte Sydex TeleDisk (TD0) floppy image header for Amstrad CPC disks.'''
    __slots__ = ()

    def _init_header(self: Self, file: ROBinary) -> None:
        super()._init_header(file)
        tracks = read_td0_sectors(file)
        if tracks is not None:
            for sectors in tracks.values():
                records = frozenset(sec_id for sec_id, data in sectors.items() if len(data) == 0x200)
                if any(expected <= records for expected in _AMSDOS_SECTORS):
                    return
        raise BadHeader('TeleDisk image does not identify as an Amstrad CPC floppy disk')


def _dsk_to_td0(rom: ROM) -> TD0Disk:
    return td0_from_dsk_image(rom['patched'])


def _mfm_to_td0(rom: ROM) -> TD0Disk:
    return td0_from_mfm(rom['patched'])


class CPCTD0(
    MagneticROM,
    meta=_MagneticROMMeta,
    name='Amstrad CPC Floppy Disk Image (TeleDisk)',
    id='amstrad-cpc-td0',
    file_extensions=frozenset({'.td0'}),
    platform=PLATFORM,
    media_types=(MagneticMedia.FLOPPY_3,),
    headers=(CPCTD0Header,),
    file_size=FileSizeConstraint(minimum=TD0_MIN_SIZE),
    converter=td0_converter({
        'amstrad-cpc-dsk': _dsk_to_td0,
        'amstrad-cpc-edsk': _dsk_to_td0,
        'amstrad-cpc-mfm': _mfm_to_td0,
    }, CPCTD0Header),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
    multi_image=True,
):
    '''An Amstrad CPC floppy disk image in Sydex TeleDisk (TD0) format.'''
    __slots__ = ('_decoded', '_filesystem')

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        self._decoded: SpooledCompressedTempFile | None = None
        self._filesystem: CPMImage | None = None
        hdr = cast(CPCTD0Header, self.headers[CPCTD0Header.META.name])
        track_sectors = read_td0_sectors(self._parts['patched'])
        if track_sectors is not None:
            opened = open_cpm_from_sectors(track_sectors, hdr.sides)
            if opened is not None:
                self._decoded, self._filesystem = opened
                self._parts['data'] = self._filesystem
                self._parts['fs0'] = self._filesystem

    @property
    def filesystem(self: Self) -> CPMImage | None:
        '''The CP/M filesystem decoded from the TeleDisk sectors, or None if none was recognized.'''
        return self._filesystem

    @property
    def info(self: Self) -> InfoDict:
        filesystem = self._filesystem
        return super().info | {
            'filesystem': None if filesystem is None else f'CP/M ({filesystem.geometry.name} format)',
            'files': () if filesystem is None else tuple(filesystem.children),
        }


#: The formats provided by this module.
FORMATS: Final = (
    CPCCDT,
    CPCCSW,
    CPCDSK,
    CPCExtendedDSK,
    CPCKCR,
    CPCMFM,
    CPCSNA,
    CPCTD0,
    CPCVOC,
)
