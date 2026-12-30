# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''IBM PCjr cartridge images produced by JrRipCart.'''

import re

from typing import TYPE_CHECKING, Final

from ..platform import Platform
from ...rom.base import FileSizeConstraint, ROMMedia
from ...rom.flat import HeaderROM
from ...rom.hash import LibRetroCRC, RANotSupported
from ...rom.header.core import FixedHeader
from ...rom.header.data import HeaderDataMeta
from ...rom.header.fields import HeaderFieldMeta
from ...struct import FieldType
from ...types.format import PRIORITY_DEFAULT

if TYPE_CHECKING:
    from ...types.file import ROBinary

_SIGNATURE: Final = b'PCjr'


class JRCHeader(
    FixedHeader,
    name='JrRipCart header',
    regex=re.compile(rb'PCjr.{508}', re.DOTALL),
    fields=(
        HeaderFieldMeta(name='Signature', type=FieldType.FIXED_STRING, size=4),
        HeaderFieldMeta(name='Header Prefix', type=FieldType.FIXED_STRING, size=0x1ca),
        HeaderFieldMeta(name='Load Segment', type=FieldType.INTEGER, size=2, little_endian=True),
        HeaderFieldMeta(name='Header Suffix', type=FieldType.FIXED_STRING, size=0x30),
    ),
    data=(HeaderDataMeta(name='Load Segment', type=int),),
):
    '''The emulator header preceding the cartridge bytes.'''
    __slots__ = ()


class PCjrCartridge(
    HeaderROM,
    name='IBM PCjr Cartridge Dump (JrRipCart)',
    id='ibm-pcjr-jrc',
    priority=PRIORITY_DEFAULT,
    file_extensions=frozenset({'.jrc'}),
    platform=Platform.IBM_PCJR,
    media_types=(ROMMedia.CARTRIDGE,),
    copier_header=JRCHeader,
    canonical_extension='.bin',
    file_size=FileSizeConstraint(minimum=0x201, maximum=0x10200),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''A JrRipCart image with a 512-byte header and cartridge payload.'''
    __slots__ = ()

    @classmethod
    def _probe_structure(cls: type[PCjrCartridge], file: ROBinary, size: int) -> bool:
        return file.read(len(_SIGNATURE)) == _SIGNATURE


FORMATS: Final = (PCjrCartridge,)
