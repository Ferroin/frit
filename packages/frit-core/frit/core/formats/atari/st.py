# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format classes for Atari ST, STE, TT, and Falcon ROMs and disk images.'''

import re

from typing import TYPE_CHECKING, cast

from ._st_disk import (
    DIM_HEADER_SIZE,
    MSA_HEADER_SIZE,
    MSA_MAX_SPT,
    MSA_MAX_TRACK,
    ST_SECTOR_SIZE,
    STX_HEADER_SIZE,
    byteswap_words,
    decode_dim,
    decode_msa,
    encode_st_to_msa,
    extract_stx_sectors,
    parse_st_hdd_partitions,
    validate_stx,
)
from .._helpers.caps import (
    CAPS_ENCODERS,
    CAPS_INFO_RECORD_SIZE,
    CAPS_MAGIC_RECORD,
    CAPS_PLATFORM_ATARI_ST,
    CAPS_RECORD_HEADER_SIZE,
    CAPSInfo,
    parse_caps_container,
)
from ..platform import Platform
from ...rom.base import CompoundROMFormat, FileSizeConstraint, ROMFile, ROMMedia
from ...rom.convert import ROMConverter
from ...rom.flat import FlatROM, HeaderROM, convert_strip_header
from ...rom.hash import LibRetroCRC, RANotSupported
from ...rom.header.core import BaseHeader, FixedHeader
from ...rom.header.data import HeaderDataMeta, ValidationStatus
from ...rom.header.exceptions import BadHeader
from ...rom.header.fields import FieldType, HeaderFieldMeta
from ...rom.magnetic.base import MagneticMedia, MagneticROM, _MagneticROMMeta
from ...rom.magnetic.disk.mfm import MFM_HEADER_SIZE, MFMHeader
from ...types.format import PRIORITY_HEURISTIC
lazy from ...file.tempfile import SpooledCompressedTempFile
lazy from ...rom.fs.fat import FATImage
lazy from ...rom.magnetic.disk.mfm import read_mfm_track_sectors
lazy from ...util import file_size, new_output, stream_lock

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Any, Final, Self

    from ...rom.base import ROM
    from ...types.file import ROBinary
    from ...types.info import InfoDict

PLATFORM: Final = Platform.ATARI_ST

_CART_MIN_SIZE: Final = 40
_CART_MAX_SIZE: Final = 0x20000
_CART_STC_HEADER_SIZE: Final = 4
_CART_STC_SIZE: Final = _CART_MAX_SIZE + _CART_STC_HEADER_SIZE

_STC_DUMMY_HEADER_REGEX: Final = re.compile(rb'.{4}', re.DOTALL)

_TOS_MIN_SIZE: Final = 0x4000
_TOS_FC_MAX_SIZE: Final = 224 * 1024
_TOS_MAX_SIZE: Final = 1024 * 1024
_TOS_HEADER_REGEX: Final = re.compile(rb'\x60.{7}\x00[\xe0\xfc]\x00\x00.{36}', re.DOTALL)
_TOS_BASE_FC: Final = 0x00fc_0000

_GEMDOS_HEADER_SIZE: Final = 28
_GEMDOS_HEADER_REGEX: Final = re.compile(rb'\x60\x1a.{26}', re.DOTALL)
_JAGR_MAGIC: Final = b'JAGR'

_ST_MIN_SIZE: Final = ST_SECTOR_SIZE * 9
_ST_MAX_SIZE: Final = 4 * 1024 * 1024
_ST_BOOT_CHECKSUM: Final = 0x1234

_MSA_HEADER_REGEX: Final = re.compile(rb'\x0e\x0f.{8}', re.DOTALL)
_DIM_HEADER_REGEX: Final = re.compile(rb'BB.{30}', re.DOTALL)
_STX_HEADER_REGEX: Final = re.compile(rb'RSY\x00.{12}', re.DOTALL)

_STX_TOOLS: Final = frozendict({
    0x01: 'Atari Tool',
    0xcc: 'Discovery Cartridge',
})

_MFM_ATARI_ST_INTERFACES: Final = frozenset({0x02, 0x03})
_CAPS_HEADER_REGEX: Final = re.compile(re.escape(CAPS_MAGIC_RECORD), re.DOTALL)
_HDD_ROOT_REGEX: Final = re.compile(rb'.{512}', re.DOTALL)

_TOS_COUNTRIES: Final = frozendict({
    0: 'USA',
    1: 'Germany',
    2: 'France',
    3: 'United Kingdom',
    4: 'Spain',
    5: 'Italy',
    6: 'Sweden',
    7: 'Switzerland (French)',
    8: 'Switzerland (German)',
    9: 'Turkey',
    10: 'Finland',
    11: 'Norway',
    12: 'Denmark',
    13: 'Saudi Arabia',
    14: 'Netherlands',
    15: 'Czech Republic',
    16: 'Hungary',
    127: 'All',
})

_CART_MAGIC_APP: Final = 0xabcdef42
_CART_MAGIC_DIAG: Final = 0xfa52235f

_CART_HEADER_REGEX: Final = re.compile(rb'''
(?:\xab\xcd\xef\x42|\xfa\x52\x23\x5f)  # Application or diagnostic cartridge magic
''', re.VERBOSE | re.DOTALL)


def _parse_cart_type(header: BaseHeader) -> str:
    '''Return the Atari ST cartridge type from its 32-bit magic word.'''
    magic = header.fields.get_value(int, 'Magic')
    return 'Application' if magic == _CART_MAGIC_APP else 'Diagnostic'


def _validate_tos_entry(entry: int) -> ValidationStatus:
    '''Reject GEMDOS 0x601A executable magic so .tos programs do not match TOS ROMs.'''
    if entry == 0x601a:
        return (False, '0x601A is a GEMDOS executable header, not a TOS ROM')
    return (True, '')


def _parse_tos_version(header: BaseHeader) -> str:
    '''Format the 16-bit BCD TOS version number as major.minor.'''
    ver = header.fields.get_value(int, 'Version Raw')
    return f'{ver >> 8}.{ver & 0xff:02x}'


def _validate_tos_version(version: int, header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Validate TOS version and base address against image size per Hatari tos.c.'''
    size = file_size(file)
    base = header.fields.get_value(int, 'Base Address')
    if version == 0 and size == _TOS_MIN_SIZE:
        return (True, '')
    if not (0x0100 <= version < 0x0700):
        return (False, f'Unsupported TOS version 0x{version:04x}')
    if base == _TOS_BASE_FC and size > _TOS_FC_MAX_SIZE:
        return (False, f'0xFC0000 TOS image exceeds 224 KiB ({size} bytes)')
    return (True, '')


def _parse_tos_date(header: BaseHeader) -> str:
    '''Format the 32-bit BCD MMDDYYYY build date from the TOS header.'''
    raw = header.fields.get_value(int, 'Date Raw')
    digits = f'{raw:08x}'
    if digits.isdigit():
        month, day, year = int(digits[0:2]), int(digits[2:4]), int(digits[4:8])
        if 1 <= month <= 12 and 1 <= day <= 31:
            return f'{year:04d}-{month:02d}-{day:02d}'
    return f'0x{raw:08x}'


def _parse_tos_country(header: BaseHeader) -> str:
    '''Return the country name encoded in bits 1..15 of os_conf.'''
    code = header.fields.get_value(int, 'Config') >> 1
    return _TOS_COUNTRIES.get(code, f'Unknown ({code})')


def _parse_tos_video(header: BaseHeader) -> str:
    '''Return PAL or NTSC from bit 0 of os_conf.'''
    return 'PAL' if (header.fields.get_value(int, 'Config') & 1) else 'NTSC'


def _parse_tos_emutos(header: BaseHeader) -> bool:
    '''Return True if the TOS header carries the ETOS signature at offset 0x2C.'''
    return header.fields.get_value(bytes, 'Extended Signature') == b'ETOS'


def _parse_gemdos_payload_size(header: BaseHeader) -> int:
    '''Compute the minimum file size implied by a GEMDOS PH header.'''
    return (
        _GEMDOS_HEADER_SIZE
        + header.fields.get_value(int, 'Text Size')
        + header.fields.get_value(int, 'Data Size')
        + header.fields.get_value(int, 'Symbol Table Size')
    )


def _validate_gemdos_payload(sz: int, _header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Validate GEMDOS file size and reject Atari Jaguar Server JAGR binaries.'''
    with stream_lock(file):
        actual = file_size(file)
        if actual >= _GEMDOS_HEADER_SIZE + len(_JAGR_MAGIC):
            file.seek(_GEMDOS_HEADER_SIZE)
            if file.read(len(_JAGR_MAGIC)) == _JAGR_MAGIC:
                return (False, 'File carries an Atari Jaguar Server JAGR header')
    if sz > actual:
        return (False, f'Header indicates at least {sz} bytes, but file is only {actual} bytes')
    return (True, '')


def _parse_gemdos_relocatable(header: BaseHeader) -> bool:
    '''Return True if ph_absflag is zero (relocation table present).'''
    return header.fields.get_value(int, 'Relocation Flag') == 0


def _open_st_fat(source: ROBinary) -> FATImage | None:
    '''Open an Atari ST FAT12/FAT16 filesystem from a seekable binary stream.'''
    try:
        return FATImage(source, require_x86_jump=False)
    except ValueError:
        return None


def _has_st_boot_checksum(boot: bytes) -> bool:
    '''Return True if the 512-byte boot sector has the Atari ST 0x1234 word sum.'''
    total = sum(int.from_bytes(boot[i:i + 2], 'big') for i in range(0, ST_SECTOR_SIZE, 2))
    return (total & 0xffff) == _ST_BOOT_CHECKSUM


def _parse_msa_sides(header: BaseHeader) -> int:
    '''Return the 1-based side count (1 or 2) from an MSA header.'''
    return header.fields.get_value(int, 'Sides Raw') + 1


def _validate_msa_stream(_val: int, header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Validate MSA header geometry and all track blocks.'''
    spt = header.fields.get_value(int, 'Sectors per Track')
    sides_raw = header.fields.get_value(int, 'Sides Raw')
    start_track = header.fields.get_value(int, 'Starting Track')
    end_track = header.fields.get_value(int, 'Ending Track')
    if not (1 <= spt <= MSA_MAX_SPT) or sides_raw not in (0, 1) or start_track > end_track or end_track > MSA_MAX_TRACK:
        return (False, 'Invalid MSA geometry or track range')
    try:
        decode_msa(file)
    except ValueError as exc:
        return (False, str(exc))
    return (True, '')


def _convert_msa_to_st(rom: ROM, target: Path) -> None:
    '''Decompress a full-disk MSA image starting at track 0 to a raw .st image.'''
    if cast('AtariSTMSA', rom).headers['Atari ST MSA Header']['Starting Track'].value != 0:
        raise ValueError('Partial MSA images starting after track 0 cannot be converted to raw .st')
    with new_output(target) as out:
        decode_msa(rom['patched'], out)


def _convert_dim_to_st(rom: ROM, target: Path) -> None:
    '''Expand a full-disk DIM image starting at track 0 to a raw .st image.'''
    if cast('AtariSTDIM', rom).headers['Atari ST DIM Header']['Starting Track'].value != 0:
        raise ValueError('Partial DIM images starting after track 0 cannot be converted to raw .st')
    src = rom['patched']
    with new_output(target) as out:
        decode_dim(src, file_size(src), out)


def _convert_st_to_msa(rom: ROM, target: Path) -> None:
    '''Compress a raw .st disk image into an MSA image.'''
    src = rom['patched']
    with new_output(target) as out:
        encode_st_to_msa(src, file_size(src), out)


def _parse_dim_sides(header: BaseHeader) -> int:
    '''Return the 1-based side count (1 or 2) from a DIM header.'''
    return header.fields.get_value(int, 'Sides Raw') + 1


def _parse_dim_used_only(header: BaseHeader) -> bool:
    '''Return True if a DIM image stores only used sectors.'''
    return header.fields.get_value(int, 'Disk Config') == 1 and header.fields.get_value(int, 'Used Sectors Flag') == 1


def _parse_dim_density(header: BaseHeader) -> str:
    '''Return the density label for a DIM image.'''
    return 'High Density' if header.fields.get_value(int, 'Density Raw') == 1 else 'Double Density'


def _validate_dim_stream(_val: int, _header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Validate the 32-byte DIM header and its sector/cluster payload.'''
    try:
        decode_dim(file, file_size(file))
    except ValueError as exc:
        return (False, str(exc))
    return (True, '')


def _parse_stx_tool(header: BaseHeader) -> str:
    '''Return the imaging tool name from an STX header.'''
    tool = header.fields.get_value(int, 'Imaging Tool Raw')
    return _STX_TOOLS.get(tool, f'Unknown (0x{tool:04x})')


def _validate_stx_stream(_val: int, _header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Validate the Pasti STX header and all track blocks.'''
    try:
        validate_stx(file, file_size(file))
    except ValueError as exc:
        return (False, str(exc))
    return (True, '')


class AtariSTCartHeader(
    FixedHeader,
    name='Atari ST Cartridge Header',
    regex=_CART_HEADER_REGEX,
    required=True,
    fields=(
        HeaderFieldMeta(
            name='Magic',
            type=FieldType.INTEGER,
            size=4,
            little_endian=False,
        ),
    ),
    data=(
        HeaderDataMeta(
            name='Cartridge Type',
            parser=_parse_cart_type,
        ),
    ),
):
    '''4-byte signature header at the start of an Atari ST cartridge ROM.'''
    __slots__ = ()


class AtariSTCartRaw(
    FlatROM,
    name='Atari ST Raw Cartridge Dump',
    id='atari-st-cart-raw',
    file_extensions=frozenset({
        '.img',
        '.rom',
    }),
    platform=PLATFORM,
    media_types=(ROMMedia.CARTRIDGE,),
    headers=(AtariSTCartHeader,),
    file_size=FileSizeConstraint(
        minimum=_CART_MIN_SIZE,
        maximum=_CART_MAX_SIZE,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
    converter=ROMConverter({
        'atari-st-cart-stc': convert_strip_header,
    }),
):
    '''Class for raw Atari ST cartridge ROM dumps up to 128 KiB.'''
    __slots__ = ()


class AtariSTCartSTCDummyHeader(
    FixedHeader,
    name='Atari ST STC Header',
    regex=_STC_DUMMY_HEADER_REGEX,
    required=True,
    fields=(
        HeaderFieldMeta(
            name='Dummy Header',
            type=FieldType.FIXED_STRING,
            size=_CART_STC_HEADER_SIZE,
        ),
    ),
    data=(
        HeaderDataMeta(
            name='Dummy Header',
            type=bytes,
        ),
    ),
):
    '''4-byte dummy prefix prepended to 128 KiB Atari ST STC cartridge images.'''
    __slots__ = ()


class AtariSTCartSTCMagicHeader(
    FixedHeader,
    name='Atari ST Cartridge Header',
    regex=_CART_HEADER_REGEX,
    offset=_CART_STC_HEADER_SIZE,
    required=True,
    fields=(
        HeaderFieldMeta(
            name='Magic',
            type=FieldType.INTEGER,
            size=4,
            little_endian=False,
        ),
    ),
    data=(
        HeaderDataMeta(
            name='Cartridge Type',
            parser=_parse_cart_type,
        ),
    ),
):
    '''4-byte signature header following the 4-byte STC prefix.'''
    __slots__ = ()


class AtariSTCartSTC(
    HeaderROM,
    name='Atari ST Cartridge Dump (STC)',
    id='atari-st-cart-stc',
    file_extensions=frozenset({
        '.stc',
    }),
    platform=PLATFORM,
    media_types=(ROMMedia.CARTRIDGE,),
    copier_header=AtariSTCartSTCDummyHeader,
    headers=(AtariSTCartSTCDummyHeader, AtariSTCartSTCMagicHeader),
    file_size=FileSizeConstraint(
        minimum=_CART_STC_SIZE,
        maximum=_CART_STC_SIZE,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''Class for 128 KiB Atari ST cartridge ROM dumps with a 4-byte STC header.'''
    __slots__ = ()


class AtariSTTOSHeader(
    FixedHeader,
    name='Atari ST TOS Header',
    regex=_TOS_HEADER_REGEX,
    required=True,
    fields=(
        HeaderFieldMeta(name='Entry', type=FieldType.INTEGER, size=2, little_endian=False),
        HeaderFieldMeta(name='Version Raw', type=FieldType.INTEGER, size=2, little_endian=False),
        HeaderFieldMeta(name='Reset Handler', type=FieldType.INTEGER, size=4, little_endian=False),
        HeaderFieldMeta(name='Base Address', type=FieldType.INTEGER, size=4, little_endian=False),
        HeaderFieldMeta(name='OS End', type=FieldType.INTEGER, size=4, little_endian=False),
        HeaderFieldMeta(name='Reserved', type=FieldType.INTEGER, size=4, little_endian=False),
        HeaderFieldMeta(name='GEM Magic', type=FieldType.INTEGER, size=4, little_endian=False),
        HeaderFieldMeta(name='Date Raw', type=FieldType.INTEGER, size=4, little_endian=False),
        HeaderFieldMeta(name='Config', type=FieldType.INTEGER, size=2, little_endian=False),
        HeaderFieldMeta(name='DOS Date', type=FieldType.INTEGER, size=2, little_endian=False),
        HeaderFieldMeta(name='OS Root', type=FieldType.INTEGER, size=4, little_endian=False),
        HeaderFieldMeta(name='Keyboard Shift', type=FieldType.INTEGER, size=4, little_endian=False),
        HeaderFieldMeta(name='OS Run', type=FieldType.INTEGER, size=4, little_endian=False),
        HeaderFieldMeta(name='Extended Signature', type=FieldType.FIXED_STRING, size=4),
    ),
    data=(
        HeaderDataMeta(name='Entry', type=int, validator=_validate_tos_entry),
        HeaderDataMeta(name='Version Raw', type=int, validator=_validate_tos_version),
        HeaderDataMeta(name='TOS Version', parser=_parse_tos_version),
        HeaderDataMeta(name='Base Address', type=int),
        HeaderDataMeta(name='Build Date', parser=_parse_tos_date),
        HeaderDataMeta(name='Country', parser=_parse_tos_country),
        HeaderDataMeta(name='Video Standard', parser=_parse_tos_video),
        HeaderDataMeta(name='EmuTOS', parser=_parse_tos_emutos),
    ),
):
    '''48-byte OSHEADER structure at the start of an Atari ST TOS ROM image.'''
    __slots__ = ()


class AtariSTTOS(
    FlatROM,
    name='Atari ST TOS Firmware Image',
    id='atari-st-tos',
    file_extensions=frozenset({
        '.img',
        '.rom',
        '.tos',
    }),
    platform=PLATFORM,
    media_types=(ROMMedia.FIRMWARE,),
    headers=(AtariSTTOSHeader,),
    file_size=FileSizeConstraint(
        minimum=_TOS_MIN_SIZE,
        maximum=_TOS_MAX_SIZE,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''Class for Atari ST / STE / TT / Falcon TOS and EmuTOS firmware ROM images.'''
    __slots__ = ()


class AtariSTGEMDOSHeader(
    FixedHeader,
    name='Atari ST GEMDOS Header',
    regex=_GEMDOS_HEADER_REGEX,
    required=True,
    fields=(
        HeaderFieldMeta(name='Magic', type=FieldType.INTEGER, size=2, little_endian=False),
        HeaderFieldMeta(name='Text Size', type=FieldType.INTEGER, size=4, little_endian=False),
        HeaderFieldMeta(name='Data Size', type=FieldType.INTEGER, size=4, little_endian=False),
        HeaderFieldMeta(name='BSS Size', type=FieldType.INTEGER, size=4, little_endian=False),
        HeaderFieldMeta(name='Symbol Table Size', type=FieldType.INTEGER, size=4, little_endian=False),
        HeaderFieldMeta(name='Reserved', type=FieldType.INTEGER, size=4, little_endian=False),
        HeaderFieldMeta(name='Program Flags', type=FieldType.INTEGER, size=4, little_endian=False),
        HeaderFieldMeta(name='Relocation Flag', type=FieldType.INTEGER, size=2, little_endian=False),
    ),
    data=(
        HeaderDataMeta(name='Text Size', type=int),
        HeaderDataMeta(name='Data Size', type=int),
        HeaderDataMeta(name='BSS Size', type=int),
        HeaderDataMeta(name='Symbol Table Size', type=int),
        HeaderDataMeta(name='Program Flags', type=int),
        HeaderDataMeta(name='Relocatable', parser=_parse_gemdos_relocatable),
        HeaderDataMeta(name='Payload Size', parser=_parse_gemdos_payload_size, validator=_validate_gemdos_payload),
    ),
):
    '''28-byte GEMDOS executable (PH) header starting with 0x601A.'''
    __slots__ = ()


class AtariSTGEMDOS(
    FlatROM,
    name='Atari ST GEMDOS Executable',
    id='atari-st-gemdos',
    file_extensions=frozenset({
        '.app',
        '.prg',
        '.tos',
        '.ttp',
    }),
    platform=PLATFORM,
    media_types=(ROMMedia.DIGITAL_FILE,),
    headers=(AtariSTGEMDOSHeader,),
    file_size=FileSizeConstraint(
        minimum=_GEMDOS_HEADER_SIZE,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''Class for Atari ST GEMDOS executables (.prg, .tos, .ttp, .app).'''
    __slots__ = ()


class AtariSTDisk(
    MagneticROM,
    meta=_MagneticROMMeta,
    name='Atari ST Disk Image (ST)',
    id='atari-st-st',
    priority=PRIORITY_HEURISTIC,
    file_extensions=frozenset({
        '.st',
    }),
    platform=PLATFORM,
    media_types=(MagneticMedia.FLOPPY_35,),
    file_size=FileSizeConstraint(
        minimum=_ST_MIN_SIZE,
        maximum=_ST_MAX_SIZE,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
    converter=ROMConverter({
        'atari-st-dim': _convert_dim_to_st,
        'atari-st-msa': _convert_msa_to_st,
    }),
    multi_image=True,
):
    '''Class for headerless raw Atari ST floppy disk images (.st).'''
    __slots__ = ('_filesystem',)

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        self._filesystem = _open_st_fat(self._parts['patched'])
        if self._filesystem is not None:
            self._parts['data'] = self._filesystem
            self._parts['fs0'] = self._filesystem

    @classmethod
    def _heuristic_match(cls: type[AtariSTDisk], file: ROBinary, size: int) -> bool:
        if size % ST_SECTOR_SIZE != 0:
            return False
        if _open_st_fat(file) is not None:
            return True
        with stream_lock(file):
            file.seek(0)
            boot = file.read(ST_SECTOR_SIZE)
        return _has_st_boot_checksum(boot)

    @property
    def filesystem(self: Self) -> FATImage | None:
        '''The FAT filesystem on the disk, or None if none was recognized.'''
        return self._filesystem

    @property
    def info(self: Self) -> InfoDict:
        filesystem = self._filesystem
        return super().info | {
            'filesystem': None if filesystem is None else f'FAT{filesystem.fat_bits}',
            'volume_label': None if filesystem is None else filesystem.name,
        }


class AtariSTMSAHeader(
    FixedHeader,
    name='Atari ST MSA Header',
    regex=_MSA_HEADER_REGEX,
    required=True,
    fields=(
        HeaderFieldMeta(name='Magic', type=FieldType.INTEGER, size=2, little_endian=False),
        HeaderFieldMeta(name='Sectors per Track', type=FieldType.INTEGER, size=2, little_endian=False),
        HeaderFieldMeta(name='Sides Raw', type=FieldType.INTEGER, size=2, little_endian=False),
        HeaderFieldMeta(name='Starting Track', type=FieldType.INTEGER, size=2, little_endian=False),
        HeaderFieldMeta(name='Ending Track', type=FieldType.INTEGER, size=2, little_endian=False),
    ),
    data=(
        HeaderDataMeta(name='Sectors per Track', type=int),
        HeaderDataMeta(name='Sides', parser=_parse_msa_sides),
        HeaderDataMeta(name='Starting Track', type=int),
        HeaderDataMeta(name='Ending Track', type=int, validator=_validate_msa_stream),
    ),
):
    '''10-byte Magic Shadow Archiver (MSA) floppy image header.'''
    __slots__ = ()


class AtariSTMSA(
    MagneticROM,
    meta=_MagneticROMMeta,
    name='Atari ST Disk Image (MSA)',
    id='atari-st-msa',
    file_extensions=frozenset({
        '.msa',
    }),
    platform=PLATFORM,
    media_types=(MagneticMedia.FLOPPY_35,),
    headers=(AtariSTMSAHeader,),
    file_size=FileSizeConstraint(
        minimum=MSA_HEADER_SIZE + 2,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
    converter=ROMConverter({
        'atari-st-st': _convert_st_to_msa,
    }),
    multi_image=True,
):
    '''Class for Magic Shadow Archiver (MSA) Atari ST floppy disk images.'''
    __slots__ = ('_decoded', '_filesystem')

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        self._decoded: SpooledCompressedTempFile | None = None
        self._filesystem: FATImage | None = None
        if self.headers['Atari ST MSA Header']['Starting Track'].value == 0:
            buf = SpooledCompressedTempFile()
            decode_msa(self._parts['patched'], buf)
            buf.seek(0)
            fs = _open_st_fat(buf)
            if fs is not None:
                self._decoded = buf
                self._filesystem = fs
                self._parts['data'] = fs
                self._parts['fs0'] = fs
            else:
                buf.close()

    @property
    def filesystem(self: Self) -> FATImage | None:
        '''The FAT filesystem on the decompressed disk, or None if none was recognized.'''
        return self._filesystem

    @property
    def info(self: Self) -> InfoDict:
        filesystem = self._filesystem
        return super().info | {
            'filesystem': None if filesystem is None else f'FAT{filesystem.fat_bits}',
            'volume_label': None if filesystem is None else filesystem.name,
        }


class AtariSTDIMHeader(
    FixedHeader,
    name='Atari ST DIM Header',
    regex=_DIM_HEADER_REGEX,
    required=True,
    fields=(
        HeaderFieldMeta(name='Magic', type=FieldType.INTEGER, size=2, little_endian=False),
        HeaderFieldMeta(name='Disk Config', type=FieldType.INTEGER, size=1, little_endian=False),
        HeaderFieldMeta(name='Used Sectors Flag', type=FieldType.INTEGER, size=1, little_endian=False),
        HeaderFieldMeta(name='Reserved', type=FieldType.INTEGER, size=1, little_endian=False),
        HeaderFieldMeta(name='Sides Raw', type=FieldType.INTEGER, size=2, little_endian=False),
        HeaderFieldMeta(name='Sectors per Track', type=FieldType.INTEGER, size=2, little_endian=False),
        HeaderFieldMeta(name='Starting Track', type=FieldType.INTEGER, size=2, little_endian=False),
        HeaderFieldMeta(name='Ending Track', type=FieldType.INTEGER, size=2, little_endian=False),
        HeaderFieldMeta(name='Density Raw', type=FieldType.INTEGER, size=1, little_endian=False),
        HeaderFieldMeta(name='BPB', type=FieldType.FIXED_STRING, size=18),
    ),
    data=(
        HeaderDataMeta(name='Sectors per Track', type=int),
        HeaderDataMeta(name='Sides', parser=_parse_dim_sides),
        HeaderDataMeta(name='Starting Track', type=int),
        HeaderDataMeta(name='Ending Track', type=int, validator=_validate_dim_stream),
        HeaderDataMeta(name='Used Sectors Only', parser=_parse_dim_used_only),
        HeaderDataMeta(name='Density', parser=_parse_dim_density),
    ),
):
    '''32-byte FastCopy Pro (DIM) floppy image header.'''
    __slots__ = ()


class AtariSTDIM(
    MagneticROM,
    meta=_MagneticROMMeta,
    name='Atari ST Disk Image (DIM)',
    id='atari-st-dim',
    file_extensions=frozenset({
        '.dim',
    }),
    platform=PLATFORM,
    media_types=(MagneticMedia.FLOPPY_35,),
    headers=(AtariSTDIMHeader,),
    file_size=FileSizeConstraint(
        minimum=DIM_HEADER_SIZE + ST_SECTOR_SIZE,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
    multi_image=True,
):
    '''Class for FastCopy Pro (DIM) Atari ST floppy disk images.'''
    __slots__ = ('_decoded', '_filesystem')

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        self._decoded: SpooledCompressedTempFile | None = None
        self._filesystem: FATImage | None = None
        if self.headers['Atari ST DIM Header']['Starting Track'].value == 0:
            buf = SpooledCompressedTempFile()
            src = self._parts['patched']
            decode_dim(src, file_size(src), buf)
            buf.seek(0)
            fs = _open_st_fat(buf)
            if fs is not None:
                self._decoded = buf
                self._filesystem = fs
                self._parts['data'] = fs
                self._parts['fs0'] = fs
            else:
                buf.close()

    @property
    def filesystem(self: Self) -> FATImage | None:
        '''The FAT filesystem on the expanded disk, or None if none was recognized.'''
        return self._filesystem

    @property
    def info(self: Self) -> InfoDict:
        filesystem = self._filesystem
        return super().info | {
            'filesystem': None if filesystem is None else f'FAT{filesystem.fat_bits}',
            'volume_label': None if filesystem is None else filesystem.name,
        }


class AtariSTSTXHeader(
    FixedHeader,
    name='Atari ST Pasti STX Header',
    regex=_STX_HEADER_REGEX,
    required=True,
    fields=(
        HeaderFieldMeta(name='Magic', type=FieldType.FIXED_STRING, size=4),
        HeaderFieldMeta(name='Version', type=FieldType.INTEGER, size=2, little_endian=True),
        HeaderFieldMeta(name='Imaging Tool Raw', type=FieldType.INTEGER, size=2, little_endian=True),
        HeaderFieldMeta(name='Reserved 1', type=FieldType.INTEGER, size=2, little_endian=True),
        HeaderFieldMeta(name='Tracks', type=FieldType.INTEGER, size=1, little_endian=True),
        HeaderFieldMeta(name='Revision', type=FieldType.INTEGER, size=1, little_endian=True),
        HeaderFieldMeta(name='Reserved 2', type=FieldType.INTEGER, size=4, little_endian=True),
    ),
    data=(
        HeaderDataMeta(name='Version', type=int),
        HeaderDataMeta(name='Imaging Tool', parser=_parse_stx_tool),
        HeaderDataMeta(name='Tracks', type=int),
        HeaderDataMeta(name='Revision', type=int, validator=_validate_stx_stream),
    ),
):
    '''16-byte Pasti STX floppy image header.'''
    __slots__ = ()


class AtariSTSTX(
    MagneticROM,
    meta=_MagneticROMMeta,
    name='Atari ST Disk Image (Pasti STX)',
    id='atari-st-stx',
    file_extensions=frozenset({
        '.stx',
    }),
    platform=PLATFORM,
    media_types=(MagneticMedia.FLOPPY_35,),
    headers=(AtariSTSTXHeader,),
    file_size=FileSizeConstraint(
        minimum=STX_HEADER_SIZE + 16,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
    multi_image=True,
):
    '''Class for Pasti STX copy-protected Atari ST floppy disk images.'''
    __slots__ = ('_decoded', '_filesystem')

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        self._decoded: SpooledCompressedTempFile | None = None
        self._filesystem: FATImage | None = None
        buf = SpooledCompressedTempFile()
        if extract_stx_sectors(self._parts['patched'], buf):
            buf.seek(0)
            fs = _open_st_fat(buf)
            if fs is not None:
                self._decoded = buf
                self._filesystem = fs
                self._parts['data'] = fs
                self._parts['fs0'] = fs
                return
        buf.close()

    @property
    def filesystem(self: Self) -> FATImage | None:
        '''The FAT filesystem reconstructed from standard 512-byte STX sectors, or None.'''
        return self._filesystem

    @property
    def info(self: Self) -> InfoDict:
        filesystem = self._filesystem
        return super().info | {
            'filesystem': None if filesystem is None else f'FAT{filesystem.fat_bits}',
            'volume_label': None if filesystem is None else filesystem.name,
        }


class AtariSTMFMHeader(
    MFMHeader,
    name='HxC MFM floppy header',
    regex=MFMHeader.META.regex,
    fields=MFMHeader.META.fields,
    data=MFMHeader.META.data,
):
    '''19-byte HxC MFM floppy image header for Atari ST disks.'''
    __slots__ = ()

    def _init_header(self: Self, file: ROBinary) -> None:
        super()._init_header(file)
        iftype = cast(bytes, self.fields['MFM header'])[14]
        if iftype in _MFM_ATARI_ST_INTERFACES:
            return
        track0 = self.track_table.get((0, 0))
        if track0 is not None:
            boot = read_mfm_track_sectors(file, track0[0], track0[1]).get(1)
            if boot is not None and len(boot) == ST_SECTOR_SIZE and not boot.startswith(b'IPL4'):
                if _has_st_boot_checksum(boot) or (boot[0] == 0x60 and int.from_bytes(boot[0x0b:0x0d], 'little') == ST_SECTOR_SIZE):
                    return
        raise BadHeader('HxC MFM image does not identify as an Atari ST floppy disk')


class AtariSTMFM(
    MagneticROM,
    meta=_MagneticROMMeta,
    name='Atari ST Floppy Disk Image (HxC MFM)',
    id='atari-st-mfm',
    file_extensions=frozenset({
        '.mfm',
    }),
    platform=PLATFORM,
    media_types=(MagneticMedia.FLOPPY_35,),
    headers=(AtariSTMFMHeader,),
    file_size=FileSizeConstraint(
        minimum=MFM_HEADER_SIZE,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
    multi_image=True,
):
    '''Class for Atari ST floppy disk images in HxC MFM format.'''
    __slots__ = ('_decoded', '_filesystem')

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        self._decoded: SpooledCompressedTempFile | None = None
        self._filesystem: FATImage | None = None
        hdr = cast(AtariSTMFMHeader, self.headers['HxC MFM floppy header'])
        track0 = hdr.track_table.get((0, 0))
        if track0 is None:
            return
        src = self._parts['patched']
        t0_secs = read_mfm_track_sectors(src, track0[0], track0[1])
        boot = t0_secs.get(1)
        if boot is None or len(boot) != ST_SECTOR_SIZE:
            return
        spt = int.from_bytes(boot[0x18:0x1a], 'little')
        sides = int.from_bytes(boot[0x1a:0x1c], 'little')
        if not (1 <= spt <= MSA_MAX_SPT) or sides not in (1, 2):
            return
        buf = SpooledCompressedTempFile()
        zero_sec = bytes(ST_SECTOR_SIZE)
        for cyl in range(hdr.tracks):
            for side in range(sides):
                entry = hdr.track_table.get((cyl, side))
                secs = read_mfm_track_sectors(src, entry[0], entry[1]) if entry is not None else frozendict()
                for sec_id in range(1, spt + 1):
                    sec = secs.get(sec_id)
                    buf.write(sec if sec is not None and len(sec) == ST_SECTOR_SIZE else zero_sec)
        buf.seek(0)
        fs = _open_st_fat(buf)
        if fs is not None:
            self._decoded = buf
            self._filesystem = fs
            self._parts['data'] = fs
            self._parts['fs0'] = fs
        else:
            buf.close()

    @property
    def filesystem(self: Self) -> FATImage | None:
        '''The FAT filesystem decoded from the MFM tracks, or None if none was recognized.'''
        return self._filesystem

    @property
    def info(self: Self) -> InfoDict:
        filesystem = self._filesystem
        return super().info | {
            'filesystem': None if filesystem is None else f'FAT{filesystem.fat_bits}',
            'volume_label': None if filesystem is None else filesystem.name,
        }


def _caps_encoder(header: BaseHeader) -> str:
    enc = cast('_AtariSTCAPSHeader', header).caps_info.encoder_type
    return CAPS_ENCODERS.get(enc, f'Unknown ({enc})')


def _caps_release(header: BaseHeader) -> int:
    return cast('_AtariSTCAPSHeader', header).caps_info.release


def _caps_revision(header: BaseHeader) -> int:
    return cast('_AtariSTCAPSHeader', header).caps_info.revision


def _caps_cylinders(header: BaseHeader) -> int:
    info = cast('_AtariSTCAPSHeader', header).caps_info
    return info.max_cylinder - info.min_cylinder + 1


def _caps_sides(header: BaseHeader) -> int:
    info = cast('_AtariSTCAPSHeader', header).caps_info
    return info.max_head - info.min_head + 1


def _caps_disk_number(header: BaseHeader) -> int:
    return cast('_AtariSTCAPSHeader', header).caps_info.disk_number


def _ipf_tracks(header: BaseHeader) -> int:
    return cast('AtariSTIPFHeader', header).caps_info.image_count


def _ctraw_tracks(header: BaseHeader) -> int:
    return cast('AtariSTCTRawHeader', header).caps_info.track_count


def _hdd_scheme(header: BaseHeader) -> str:
    return cast('AtariSTHDDHeader', header).scheme


def _hdd_byte_swapped(header: BaseHeader) -> bool:
    return cast('AtariSTHDDHeader', header).byte_swapped


def _hdd_partition_count(header: BaseHeader) -> int:
    return len(cast('AtariSTHDDHeader', header).partitions)


class _AtariSTCAPSHeader(
    FixedHeader,
    base=True,
    fields=(
        HeaderFieldMeta(name='CAPS Record', type=FieldType.FIXED_STRING, size=CAPS_RECORD_HEADER_SIZE),
    ),
):
    '''Base header for Atari ST CAPS/SPS container images (IPF and CTRaw).'''
    __slots__ = ('_caps_info',)

    @property
    def caps_info(self: Self) -> CAPSInfo:
        '''Parsed CAPS container metadata.'''
        return self._caps_info

    def _parse_caps(self: Self, file: ROBinary) -> CAPSInfo:
        try:
            info = parse_caps_container(file)
        except ValueError as exc:
            raise BadHeader(str(exc)) from exc
        if CAPS_PLATFORM_ATARI_ST not in info.platforms:
            raise BadHeader('CAPS container is not tagged for Atari ST')
        self._caps_info = info
        return info


class AtariSTIPFHeader(
    _AtariSTCAPSHeader,
    name='Atari ST IPF Header',
    regex=_CAPS_HEADER_REGEX,
    required=True,
    fields=(
        HeaderFieldMeta(name='CAPS Record', type=FieldType.FIXED_STRING, size=CAPS_RECORD_HEADER_SIZE),
    ),
    data=(
        HeaderDataMeta(name='Encoder', parser=_caps_encoder),
        HeaderDataMeta(name='Release', parser=_caps_release),
        HeaderDataMeta(name='Revision', parser=_caps_revision),
        HeaderDataMeta(name='Cylinders', parser=_caps_cylinders),
        HeaderDataMeta(name='Sides', parser=_caps_sides),
        HeaderDataMeta(name='Tracks', parser=_ipf_tracks),
        HeaderDataMeta(name='Disk Number', parser=_caps_disk_number),
    ),
):
    '''CAPS/SPS container header for Atari ST IPF disk images.'''
    __slots__ = ()

    def _init_header(self: Self, file: ROBinary) -> None:
        super()._init_header(file)
        info = self._parse_caps(file)
        if info.image_count == 0 or info.track_count > 0:
            raise BadHeader('CAPS container is not an IPF image')


class AtariSTIPF(
    MagneticROM,
    meta=_MagneticROMMeta,
    name='Atari ST Disk Image (IPF)',
    id='atari-st-ipf',
    file_extensions=frozenset({
        '.ipf',
    }),
    platform=PLATFORM,
    media_types=(MagneticMedia.FLOPPY_35,),
    headers=(AtariSTIPFHeader,),
    file_size=FileSizeConstraint(
        minimum=CAPS_RECORD_HEADER_SIZE + CAPS_INFO_RECORD_SIZE,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
    multi_image=True,
):
    '''Class for Atari ST floppy disk images in SPS IPF format.'''
    __slots__ = ()


class AtariSTCTRawHeader(
    _AtariSTCAPSHeader,
    name='Atari ST CTRaw Header',
    regex=_CAPS_HEADER_REGEX,
    required=True,
    fields=(
        HeaderFieldMeta(name='CAPS Record', type=FieldType.FIXED_STRING, size=CAPS_RECORD_HEADER_SIZE),
    ),
    data=(
        HeaderDataMeta(name='Encoder', parser=_caps_encoder),
        HeaderDataMeta(name='Release', parser=_caps_release),
        HeaderDataMeta(name='Revision', parser=_caps_revision),
        HeaderDataMeta(name='Cylinders', parser=_caps_cylinders),
        HeaderDataMeta(name='Sides', parser=_caps_sides),
        HeaderDataMeta(name='Tracks', parser=_ctraw_tracks),
        HeaderDataMeta(name='Disk Number', parser=_caps_disk_number),
    ),
):
    '''CAPS/SPS container header for Atari ST CTRaw raw floppy captures.'''
    __slots__ = ()

    def _init_header(self: Self, file: ROBinary) -> None:
        super()._init_header(file)
        info = self._parse_caps(file)
        if info.track_count == 0:
            raise BadHeader('CAPS container does not contain CTRaw TRCK records')


class AtariSTCTRaw(
    MagneticROM,
    meta=_MagneticROMMeta,
    name='Atari ST Raw Floppy Capture (CTRaw)',
    id='atari-st-ctr',
    file_extensions=frozenset({
        '.ctr',
    }),
    platform=PLATFORM,
    media_types=(MagneticMedia.FLOPPY_35,),
    headers=(AtariSTCTRawHeader,),
    file_size=FileSizeConstraint(
        minimum=CAPS_RECORD_HEADER_SIZE + CAPS_INFO_RECORD_SIZE,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
    multi_image=True,
):
    '''Class for Atari ST raw floppy captures in CAPS CTRaw format.'''
    __slots__ = ()


class AtariSTHDDHeader(
    FixedHeader,
    name='Atari ST Hard Disk Partition Table',
    regex=_HDD_ROOT_REGEX,
    required=True,
    fields=(
        HeaderFieldMeta(name='Root Sector', type=FieldType.FIXED_STRING, size=ST_SECTOR_SIZE),
    ),
    data=(
        HeaderDataMeta(name='Partition Scheme', parser=_hdd_scheme),
        HeaderDataMeta(name='Byte Swapped', parser=_hdd_byte_swapped),
        HeaderDataMeta(name='Partitions', parser=_hdd_partition_count),
    ),
):
    '''512-byte root sector holding an AHDI, ICD, or MBR partition table.'''
    __slots__ = ('_scheme', '_byte_swapped', '_partitions')

    @property
    def scheme(self: Self) -> str:
        '''Detected partition table scheme (AHDI, ICD, or MBR).'''
        return self._scheme

    @property
    def byte_swapped(self: Self) -> bool:
        '''True if the image uses 16-bit byte-swapped IDE sector ordering.'''
        return self._byte_swapped

    @property
    def partitions(self: Self) -> tuple[tuple[str, int, int], ...]:
        '''Tuple of (kind, byte_offset, byte_size) for each partition.'''
        return self._partitions

    def _init_header(self: Self, file: ROBinary) -> None:
        super()._init_header(file)
        root = cast(bytes, self.fields['Root Sector'])
        try:
            self._scheme, self._byte_swapped, self._partitions = parse_st_hdd_partitions(root, file_size(file))
        except ValueError as exc:
            raise BadHeader(str(exc)) from exc


class AtariSTHDD(
    MagneticROM,
    meta=_MagneticROMMeta,
    name='Atari ST / TT / Falcon Hard Disk Image',
    id='atari-st-hdd',
    file_extensions=frozenset({
        '.hd',
        '.img',
    }),
    platform=PLATFORM,
    media_types=(MagneticMedia.HARD_DISK,),
    headers=(AtariSTHDDHeader,),
    file_size=FileSizeConstraint(
        minimum=ST_SECTOR_SIZE * 2,
        alignment=ST_SECTOR_SIZE,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''Class for raw Atari ST / TT / Falcon ACSI, SCSI, and IDE hard disk images.'''
    __slots__ = ('_decoded', '_filesystems')

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        hdr = cast(AtariSTHDDHeader, self.headers['Atari ST Hard Disk Partition Table'])
        decoded: list[SpooledCompressedTempFile] = []
        filesystems: list[FATImage | None] = []
        src = self._parts['patched']
        for index, (_kind, start, size) in enumerate(hdr.partitions, 1):
            part_file = ROMFile(file=src, name=f'Partition {index}', start=start, size=size)
            if hdr.byte_swapped:
                buf = SpooledCompressedTempFile()
                with stream_lock(src):
                    src.seek(start)
                    remaining = size
                    while remaining > 0:
                        chunk = src.read(min(remaining, 0x10000))
                        buf.write(byteswap_words(chunk))
                        remaining -= len(chunk)
                buf.seek(0)
                fs = _open_st_fat(buf)
                if fs is not None:
                    decoded.append(buf)
                else:
                    buf.close()
            else:
                fs = _open_st_fat(part_file)
            filesystems.append(fs)
            self._parts[f'partition{index:02}'] = fs or part_file
        self._decoded = tuple(decoded)
        self._filesystems = tuple(filesystems)
        recognized = tuple(fs for fs in filesystems if fs is not None)
        for idx, fs in enumerate(recognized):
            self._parts[f'fs{idx}'] = fs
        if recognized:
            self._parts['data'] = recognized[0]

    @property
    def filesystems(self: Self) -> tuple[FATImage | None, ...]:
        '''Recognized FAT filesystems for each partition, or None where unrecognized.'''
        return self._filesystems

    @property
    def info(self: Self) -> InfoDict:
        return super().info | {
            'filesystems': tuple(f'FAT{fs.fat_bits}' for fs in self._filesystems if fs is not None),
        }


ATARI_ST_CART: Final = CompoundROMFormat(
    name='Atari ST Cartridge Dump',
    id='atari-st-cart',
    aliases=frozenset(),
    platform=PLATFORM,
    formats=(
        AtariSTCartSTC,
        AtariSTCartRaw,
    ),
)

ATARI_ST: Final = CompoundROMFormat(
    name='Atari ST ROM',
    id='atari-st',
    aliases=frozenset(),
    platform=PLATFORM,
    formats=(
        AtariSTCartSTC,
        AtariSTCartRaw,
        AtariSTTOS,
        AtariSTGEMDOS,
        AtariSTMSA,
        AtariSTDIM,
        AtariSTSTX,
        AtariSTMFM,
        AtariSTIPF,
        AtariSTCTRaw,
        AtariSTHDD,
        AtariSTDisk,
    ),
)

#: The formats provided by this module.
FORMATS: Final = (
    ATARI_ST,
    ATARI_ST_CART,
    AtariSTCTRaw,
    AtariSTCartRaw,
    AtariSTCartSTC,
    AtariSTDIM,
    AtariSTDisk,
    AtariSTGEMDOS,
    AtariSTHDD,
    AtariSTIPF,
    AtariSTMFM,
    AtariSTMSA,
    AtariSTSTX,
    AtariSTTOS,
)
