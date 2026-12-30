# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Fallback format for COFF, ECOFF, and XCOFF executable files.'''

from typing import TYPE_CHECKING, Self, cast

from ..platform import Platform
from ...rom.base import FileSizeConstraint, ROMMedia
from ...rom.flat import FlatROM
from ...rom.hash import LibRetroCRC, RANotSupported
from ...rom.header.core import FixedHeader
from ...rom.header.data import HeaderDataMeta
from ...rom.header.fields import HeaderFieldMeta
from ...rom.helpers.executable.coff import COFF_MAGIC_REGEX
from ...struct import FieldType
from ...types.format import PRIORITY_FALLBACK
lazy from ...rom.header.exceptions import BadHeader
lazy from ...rom.helpers.executable.coff import InvalidCOFF, parse_coff
lazy from ...util import stream_lock

if TYPE_CHECKING:
    from typing import Final

    from ...rom.header.core import BaseHeader
    from ...rom.helpers.executable.coff import COFFHeader, COFFSection
    from ...types.file import ROBinary


def _coff_variant(header: BaseHeader) -> str:
    return cast('GenericCOFFHeader', header).coff.variant


def _coff_bits(header: BaseHeader) -> int:
    return cast('GenericCOFFHeader', header).coff.bits


def _coff_byte_order(header: BaseHeader) -> str:
    return cast('GenericCOFFHeader', header).coff.byte_order


def _coff_machine(header: BaseHeader) -> str:
    return cast('GenericCOFFHeader', header).coff.machine


def _coff_flags(header: BaseHeader) -> int:
    return cast('GenericCOFFHeader', header).coff.flags


def _coff_entry_point(header: BaseHeader) -> int | None:
    return cast('GenericCOFFHeader', header).coff.entry_point


def _coff_sections(header: BaseHeader) -> tuple[COFFSection, ...]:
    return cast('GenericCOFFHeader', header).coff.sections


class GenericCOFFHeader(
    FixedHeader,
    name='COFF header',
    regex=COFF_MAGIC_REGEX,
    fields=(HeaderFieldMeta(name='COFF header', type=FieldType.FIXED_STRING, size=0x14),),
    data=(
        HeaderDataMeta(name='Variant', parser=_coff_variant),
        HeaderDataMeta(name='Bits', parser=_coff_bits),
        HeaderDataMeta(name='Byte Order', parser=_coff_byte_order),
        HeaderDataMeta(name='Machine', parser=_coff_machine),
        HeaderDataMeta(name='Flags', parser=_coff_flags),
        HeaderDataMeta(name='Entry Point', parser=_coff_entry_point),
        HeaderDataMeta(name='Sections', parser=_coff_sections),
    ),
):
    '''COFF, ECOFF, or XCOFF file header.'''
    __slots__ = ('_coff',)

    @property
    def coff(self: Self) -> COFFHeader:
        '''Parsed COFF header, including optional header and sections.'''
        return self._coff

    def _init_header(self: Self, file: ROBinary) -> None:
        with stream_lock(file):
            super()._init_header(file)

        try:
            self._coff = parse_coff(file)
        except InvalidCOFF as error:
            raise BadHeader(str(error)) from error


class GenericCOFF(
    FlatROM,
    name='Generic COFF executable',
    id='unknown-coff',
    priority=PRIORITY_FALLBACK,
    aliases=frozenset({'coff'}),
    file_extensions=frozenset({'.coff', '.cof', '.ecoff', '.o', '.obj', '.out', '.xcoff'}),
    fallback=True,
    platform=Platform.UNKNOWN,
    media_types=(ROMMedia.DIGITAL_FILE,),
    headers=(GenericCOFFHeader,),
    file_size=FileSizeConstraint(minimum=0x14),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''COFF, ECOFF, and XCOFF executable files that do not match a more specific platform.'''
    __slots__ = ()


FORMATS: Final = (GenericCOFF,)
