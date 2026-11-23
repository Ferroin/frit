# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Vircon32 cartridge and BIOS ROMs.'''

import re

from struct import Struct, error as StructError
from typing import TYPE_CHECKING, cast

from .._platform import Platform
from ...rom.base import FileSizeConstraint, ROMMedia
from ...rom.flat import FlatROM
from ...rom.hash import LibRetroCRC, RANotSupported
from ...rom.header.core import FixedHeader
from ...rom.header.data import HeaderDataMeta
from ...rom.header.fields import FieldType, HeaderFieldMeta
lazy from ...util import file_size, stream_lock

if TYPE_CHECKING:
    from typing import Final

    from ...rom.header.core import BaseHeader
    from ...rom.header.data import ValidationStatus
    from ...types.file import ROBinary

_HEADER_SIZE: Final = 0x80
_BINARY: Final = Struct('<8sI')
_TEXTURE: Final = Struct('<8sII')
_SOUND: Final = Struct('<8sI')
_SECTIONS: Final = ('Program', 'Video', 'Audio')
_NUMBERS: Final = (
    'Console Version', 'Console Revision', 'ROM Version', 'ROM Revision', 'Textures', 'Sounds',
    *(f'{section} {item}' for section in _SECTIONS for item in ('Offset', 'Length')),
)


def _text_title(header: BaseHeader) -> str:
    return cast(bytes, header.fields['Title']).split(b'\0', 1)[0].decode('utf-8', errors='replace')


def _texture_section(file: ROBinary, start: int, end: int, count: int) -> bool:
    for _ in range(count):
        if start + _TEXTURE.size > end:
            return False
        file.seek(start)
        signature, width, height = _TEXTURE.unpack(file.read(_TEXTURE.size))
        if signature != b'V32-VTEX' or not (1 <= width <= 1024 and 1 <= height <= 1024):
            return False
        start += _TEXTURE.size + width * height * 4
    return start == end


def _sound_section(file: ROBinary, start: int, end: int, count: int) -> bool:
    samples = 0
    for _ in range(count):
        if start + _SOUND.size > end:
            return False
        file.seek(start)
        signature, length = _SOUND.unpack(file.read(_SOUND.size))
        if signature != b'V32-VSND' or length == 0:
            return False
        samples += length
        start += _SOUND.size + length * 4
    return start == end and samples <= 256 * 1024 * 1024


def _valid_sections(header: BaseHeader, file: ROBinary) -> bool:
    program, program_len, video, video_len, audio, audio_len = (
        cast(int, header.fields[name]) for name in _NUMBERS[6:]
    )
    textures = cast(int, header.fields['Textures'])
    sounds = cast(int, header.fields['Sounds'])
    bios = header.fields['Signature'] == b'V32-BIOS'

    if textures > 256 or sounds > 1024 or (bios and (textures, sounds) != (1, 1)):
        return False

    try:
        with stream_lock(file):
            size = file_size(file)
            if program != _HEADER_SIZE or video != program + program_len or audio != video + video_len or size != audio + audio_len:
                return False
            if program_len < _BINARY.size:
                return False
            file.seek(program)
            signature, words = _BINARY.unpack(file.read(_BINARY.size))
            if signature != b'V32-VBIN' or not 1 <= words <= 128 * 1024 * 1024 or program_len != _BINARY.size + words * 4:
                return False
            return _texture_section(file, video, audio, textures) and _sound_section(file, audio, size, sounds)
    except StructError:
        return False


def _validate_sections(valid: bool) -> ValidationStatus:
    return (True, '') if valid else (False, 'Invalid Vircon32 program, video, or audio section')


class Vircon32Header(
    FixedHeader,
    name='Vircon32 ROM header',
    regex=re.compile(rb'V32-(?:CART|BIOS).{120}', re.DOTALL),
    fields=(
        HeaderFieldMeta(name='Signature', type=FieldType.FIXED_STRING, size=8),
        *(HeaderFieldMeta(name=name, type=FieldType.INTEGER, size=4, little_endian=True) for name in _NUMBERS[:2]),
        HeaderFieldMeta(name='Title', type=FieldType.FIXED_STRING, size=64),
        *(HeaderFieldMeta(name=name, type=FieldType.INTEGER, size=4, little_endian=True) for name in _NUMBERS[2:]),
        HeaderFieldMeta(name='Reserved', type=FieldType.FIXED_STRING, size=8),
    ),
    data=(
        HeaderDataMeta(name='Signature', type=bytes),
        HeaderDataMeta(name='Title', parser=_text_title),
        *(HeaderDataMeta(name=name, type=int) for name in _NUMBERS),
        HeaderDataMeta(name='Valid Section Layout', parser=_valid_sections, validator=_validate_sections, must_validate=True),
    ),
):
    '''The 128-byte ROM header and the geometry of its three sections.'''
    __slots__ = ()


class Vircon32(
    FlatROM,
    name='Vircon32 Virtual Console ROM',
    id='vircon32-v32',
    file_extensions=frozenset({'.v32'}),
    platform=Platform.VIRCON32,
    media_types=(ROMMedia.DIGITAL_FILE,),
    file_size=FileSizeConstraint(minimum=_HEADER_SIZE + _BINARY.size + 4, alignment=4),
    headers=(Vircon32Header,),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''A complete Vircon32 cartridge or BIOS image.'''
    __slots__ = ()


FORMATS: Final = (Vircon32,)
