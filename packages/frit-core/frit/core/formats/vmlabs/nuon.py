# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format classes for VM Labs NUON executables and program images.'''

import re

from struct import Struct
from typing import TYPE_CHECKING, Final, Self, cast

from ..platform import Platform
from ...rom.base import CompoundROMFormat, FileSizeConstraint, ROMFile, ROMMedia
from ...rom.flat import FlatROM
from ...rom.hash import DeferredHash, RANotSupported
from ...rom.header.core import FixedHeader
from ...rom.header.data import HeaderDataMeta
from ...rom.header.fields import HeaderFieldMeta
from ...struct import FieldType
from ...types.format import PRIORITY_DEFAULT
lazy from ...rom.hash import hash_data
lazy from ...rom.header.exceptions import BadHeader
lazy from ...rom.helpers.executable.coff import InvalidCOFF, parse_coff
lazy from ...util import file_size, read_exact, stream_lock

if TYPE_CHECKING:
    from ...rom.base import ROM
    from ...rom.header.core import BaseHeader
    from ...rom.helpers.executable.coff import COFFHeader, COFFSection
    from ...types.file import ROBinary

PLATFORM: Final = Platform.VM_LABS_NUON

_NUON_COFF_MAGIC: Final = 0x0120
_BLES_MAGIC: Final = b'Bles'
_ROMDISK_MAGIC: Final = b'NUONROM-DISK'
_ROMDISK_BOOT_NAMES: Final = frozenset({'cd_app.cof', 'nuon.run'})
_ROMDISK_ENTRY: Final = Struct('>32sII')


class _LibRetroNUONCRC(
    DeferredHash,
    name='CRC32 of the stored NUON file',
):
    '''RetroArch identifies NUON files by the CRC32 of their complete, unpatched bytes.'''
    __slots__ = ('_value',)

    def __init__(self: Self) -> None:
        self._value = ''

    def update(self: Self, rom: ROM) -> None:
        crc = hash_data(rom['raw'], ('crc32',))['crc32']
        self._value = f'{crc.upper()}|crc'

    @property
    def value(self: Self) -> str:
        return self._value


def _coff_entry_point(header: BaseHeader) -> int | None:
    return cast('VMLabsNUONCOFFHeader', header).coff.entry_point


def _coff_sections(header: BaseHeader) -> tuple[COFFSection, ...]:
    return cast('VMLabsNUONCOFFHeader', header).coff.sections


class VMLabsNUONCOFFHeader(
    FixedHeader,
    name='VM Labs NUON COFF header',
    regex=re.compile(rb'\x01\x20.{18}', re.DOTALL),
    fields=(HeaderFieldMeta(name='COFF header', type=FieldType.FIXED_STRING, size=0x14),),
    data=(
        HeaderDataMeta(name='Entry Point', parser=_coff_entry_point),
        HeaderDataMeta(name='Sections', parser=_coff_sections),
    ),
):
    '''Big-endian 0x0120 COFF executable header for VM Labs NUON.'''
    __slots__ = ('_coff',)

    @property
    def coff(self: Self) -> COFFHeader:
        '''Parsed COFF header.'''
        return self._coff

    def _init_header(self: Self, file: ROBinary) -> None:
        with stream_lock(file):
            super()._init_header(file)

        try:
            coff = parse_coff(file)
        except InvalidCOFF as error:
            raise BadHeader(str(error)) from error

        if (coff.magic, coff.byte_order) != (_NUON_COFF_MAGIC, 'big'):
            raise BadHeader('Expected a big-endian 0x0120 NUON COFF executable')
        self._coff = coff


class VMLabsNUONCOFF(
    FlatROM,
    name='VM Labs NUON Executable (COFF)',
    id='vmlabs-nuon-coff',
    aliases=frozenset({'nuon-coff'}),
    priority=PRIORITY_DEFAULT,
    file_extensions=frozenset({'.cof', '.run'}),
    platform=PLATFORM,
    media_types=(ROMMedia.DIGITAL_FILE,),
    headers=(VMLabsNUONCOFFHeader,),
    file_size=FileSizeConstraint(minimum=0x14),
    ra_hash=RANotSupported,
    lr_crc=_LibRetroNUONCRC,
):
    '''A VM Labs NUON executable in big-endian 0x0120 COFF format.'''
    __slots__ = ()


def _bles_version(header: BaseHeader) -> int:
    return cast('VMLabsNUONBLESHeader', header).version


def _bles_coff_offset(header: BaseHeader) -> int:
    return cast('VMLabsNUONBLESHeader', header).coff_offset


def _bles_entry_point(header: BaseHeader) -> int | None:
    return cast('VMLabsNUONBLESHeader', header).coff.entry_point


def _bles_sections(header: BaseHeader) -> tuple[COFFSection, ...]:
    return cast('VMLabsNUONBLESHeader', header).coff.sections


class VMLabsNUONBLESHeader(
    FixedHeader,
    name='VM Labs NUON BLES header',
    regex=re.compile(re.escape(_BLES_MAGIC) + rb'.{80}', re.DOTALL),
    fields=(HeaderFieldMeta(name='BLES header', type=FieldType.FIXED_STRING, size=0x54),),
    data=(
        HeaderDataMeta(name='Version', parser=_bles_version),
        HeaderDataMeta(name='COFF Offset', parser=_bles_coff_offset),
        HeaderDataMeta(name='Entry Point', parser=_bles_entry_point),
        HeaderDataMeta(name='Sections', parser=_bles_sections),
    ),
):
    '''VM Labs NUON BLES wrapper header around a NUON COFF executable.'''
    __slots__ = ('_version', '_coff_offset', '_coff')

    @property
    def version(self: Self) -> int:
        '''BLES header version.'''
        return self._version

    @property
    def coff_offset(self: Self) -> int:
        '''Byte offset of the wrapped COFF executable.'''
        return self._coff_offset

    @property
    def coff(self: Self) -> COFFHeader:
        '''Parsed header of the wrapped NUON COFF executable.'''
        return self._coff

    def _init_header(self: Self, file: ROBinary) -> None:
        with stream_lock(file):
            super()._init_header(file)
            position = file.tell()
            try:
                size = file_size(file)
                file.seek(0x04)
                version = int.from_bytes(read_exact(file, 4), 'big')
                if version != 1:
                    raise BadHeader(f'Unsupported NUON BLES version: {version}')
                file.seek(0x52)
                coff_offset = int.from_bytes(read_exact(file, 2), 'big')
            except OSError as error:
                raise BadHeader('Could not read NUON BLES header') from error
            finally:
                file.seek(position)

        if coff_offset < 0x54 or coff_offset + 0x14 > size:
            raise BadHeader('NUON BLES COFF offset is out of range')

        wrapped = ROMFile(file=file, name='', start=coff_offset, size=size - coff_offset)
        try:
            coff = parse_coff(wrapped)
        except InvalidCOFF as error:
            raise BadHeader(f'Invalid COFF payload in NUON BLES file: {error}') from error

        if (coff.magic, coff.byte_order) != (_NUON_COFF_MAGIC, 'big'):
            raise BadHeader('NUON BLES payload is not a 0x0120 NUON COFF executable')

        self._version = version
        self._coff_offset = coff_offset
        self._coff = coff


class VMLabsNUONBLES(
    FlatROM,
    name='VM Labs NUON Executable (BLES)',
    id='vmlabs-nuon-bles',
    aliases=frozenset({'nuon-bles'}),
    priority=PRIORITY_DEFAULT,
    file_extensions=frozenset({'.run'}),
    platform=PLATFORM,
    media_types=(ROMMedia.DIGITAL_FILE,),
    headers=(VMLabsNUONBLESHeader,),
    file_size=FileSizeConstraint(minimum=0x68),
    ra_hash=RANotSupported,
    lr_crc=_LibRetroNUONCRC,
):
    '''A VM Labs NUON executable in BLES wrapper format.'''
    __slots__ = ()


def _romdisk_boot_file(header: BaseHeader) -> str:
    return cast('VMLabsNUONROMDiskHeader', header).boot_file


def _romdisk_boot_offset(header: BaseHeader) -> int:
    return cast('VMLabsNUONROMDiskHeader', header).boot_offset


def _romdisk_boot_length(header: BaseHeader) -> int:
    return cast('VMLabsNUONROMDiskHeader', header).boot_length


def _romdisk_boot_format(header: BaseHeader) -> str:
    return cast('VMLabsNUONROMDiskHeader', header).boot_format


class VMLabsNUONROMDiskHeader(
    FixedHeader,
    name='VM Labs NUONROM-DISK header',
    regex=re.compile(re.escape(_ROMDISK_MAGIC) + rb'.{92}', re.DOTALL),
    fields=(HeaderFieldMeta(name='NUONROM-DISK header', type=FieldType.FIXED_STRING, size=0x68),),
    data=(
        HeaderDataMeta(name='Boot File', parser=_romdisk_boot_file),
        HeaderDataMeta(name='Boot Offset', parser=_romdisk_boot_offset),
        HeaderDataMeta(name='Boot Length', parser=_romdisk_boot_length),
        HeaderDataMeta(name='Boot Format', parser=_romdisk_boot_format),
    ),
):
    '''VM Labs NUONROM-DISK header and boot entry.'''
    __slots__ = ('_boot_file', '_boot_offset', '_boot_length', '_boot_format')

    @property
    def boot_file(self: Self) -> str:
        '''Boot entry filename.'''
        return self._boot_file

    @property
    def boot_offset(self: Self) -> int:
        '''Byte offset of the boot payload.'''
        return self._boot_offset

    @property
    def boot_length(self: Self) -> int:
        '''Byte length of the boot payload.'''
        return self._boot_length

    @property
    def boot_format(self: Self) -> str:
        '''Format of the boot payload (`COFF` or `BLES`).'''
        return self._boot_format

    def _init_header(self: Self, file: ROBinary) -> None:
        with stream_lock(file):
            super()._init_header(file)
            position = file.tell()
            try:
                size = file_size(file)
                file.seek(0x40)
                raw_name, boot_offset, boot_length = cast(tuple[bytes, int, int], _ROMDISK_ENTRY.unpack(read_exact(file, _ROMDISK_ENTRY.size)))
                boot_name = raw_name.split(b'\x00', 1)[0].decode('ascii', errors='replace')
                if boot_name.lower() not in _ROMDISK_BOOT_NAMES:
                    raise BadHeader(f'Unexpected NUONROM-DISK boot entry: {boot_name!r}')
                if boot_offset < 0x68 or boot_length < 0x14 or boot_offset + boot_length > size:
                    raise BadHeader('NUONROM-DISK boot payload offset or length is out of range')
                file.seek(boot_offset)
                magic = read_exact(file, 4)
            except OSError as error:
                raise BadHeader('Could not read NUONROM-DISK header') from error
            finally:
                file.seek(position)

        if magic[:2] == b'\x01\x20':
            boot_format = 'COFF'
        elif magic == _BLES_MAGIC:
            boot_format = 'BLES'
        else:
            raise BadHeader('NUONROM-DISK boot payload is neither COFF nor BLES')

        self._boot_file = boot_name
        self._boot_offset = boot_offset
        self._boot_length = boot_length
        self._boot_format = boot_format


class VMLabsNUONROMDisk(
    FlatROM,
    name='VM Labs NUON Program Image (NUONROM-DISK)',
    id='vmlabs-nuon-romdisk',
    aliases=frozenset({'nuon-romdisk'}),
    priority=PRIORITY_DEFAULT,
    file_extensions=frozenset({'.cd', '.nuon', '.run'}),
    platform=PLATFORM,
    media_types=(ROMMedia.DIGITAL_FILE,),
    headers=(VMLabsNUONROMDiskHeader,),
    file_size=FileSizeConstraint(minimum=0x7c),
    ra_hash=RANotSupported,
    lr_crc=_LibRetroNUONCRC,
):
    '''A VM Labs NUON program image in NUONROM-DISK format.'''
    __slots__ = ()


VM_LABS_NUON: Final = CompoundROMFormat(
    name='VM Labs NUON',
    id='vmlabs-nuon',
    aliases=frozenset({'nuon'}),
    platform=PLATFORM,
    formats=(
        VMLabsNUONCOFF,
        VMLabsNUONBLES,
        VMLabsNUONROMDisk,
    ),
)

FORMATS: Final = (
    VMLabsNUONCOFF,
    VMLabsNUONBLES,
    VMLabsNUONROMDisk,
    VM_LABS_NUON,
)
