# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM class for GCE Vectrex ROMs.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.formats._platform',
    'frit.core.rom.base',
    'frit.core.rom.flat',
    'frit.core.rom.hash',
    'frit.core.rom.header.core',
    'frit.core.rom.header.data',
    'frit.core.rom.header.fields',
    're',
    'typing',
)

import re

from typing import TYPE_CHECKING

from .._platform import Platform
from ...rom.base import FileSizeConstraint, ROMMedia
from ...rom.flat import FlatROM
from ...rom.hash import LibRetroCRC, RAFullMD5
from ...rom.header.core import BaseHeader, VariableHeader
from ...rom.header.data import HeaderDataMeta, parse_ascii, validate_via_header_regex
from ...rom.header.fields import FieldType, HeaderFieldMeta, HeaderFieldSequenceMeta

if TYPE_CHECKING:
    from typing import Final


VECTREX_HEADER_REGEX: Final = re.compile(rb'(g GCE[ -~]*?\x80..(.{4}[ -~]+?\x80)*?\0)', re.DOTALL)
VECTREX_STRING_REGEX: Final = re.compile(rb'([ -~]+?)\x80')


def _parse_vectrex_game_title(header: BaseHeader) -> str:
    '''Parse the game title out of a list of header fields.'''
    ret = ''
    title_data = header.fields.get_sequence('Title Data')

    for f in title_data:
        assert isinstance(f['Title Line'], bytes)

        ret += f' {f.get_value(bytes, "Title Line").decode("ascii")}'

    return ret.lstrip().rstrip()


class VectrexHeader(
    VariableHeader,
    name='GCE Vectrex Header',
    regex=VECTREX_HEADER_REGEX,
    min_offset=0,
    min_size=19,
    max_size=512,
    required=True,
    fields=(
        HeaderFieldMeta(
            name='Copyright String',
            type=FieldType.VARIABLE_STRING,
            extra=b'\x80',
        ),
        HeaderFieldMeta(
            name='Startup Music Address',
            type=FieldType.INTEGER,
            size=2,
        ),
        HeaderFieldSequenceMeta(
            name='Title Data',
            min_count=1,
            max_count=None,
            fields=(
                HeaderFieldMeta(
                    name='Line Height',
                    type=FieldType.INTEGER,
                    size=1,
                ),
                HeaderFieldMeta(
                    name='Line Width',
                    type=FieldType.INTEGER,
                    size=1,
                ),
                HeaderFieldMeta(
                    name='Line Position Y',
                    type=FieldType.SIGNED_INTEGER,
                    size=1,
                ),
                HeaderFieldMeta(
                    name='Line Position X',
                    type=FieldType.SIGNED_INTEGER,
                    size=1,
                ),
                HeaderFieldMeta(
                    name='Title Line',
                    type=FieldType.VARIABLE_STRING,
                    extra=b'\x80',
                ),
            ),
        ),
        HeaderFieldMeta(
            name='End of Header Marker',
            type=FieldType.INTEGER,
            size=1,
        ),
    ),
    data=(
        HeaderDataMeta(
            name='Copyright String',
            parser=parse_ascii('Copyright String'),
            validator=validate_via_header_regex,
            must_validate=True,
        ),
        HeaderDataMeta(
            name='Startup Music Address',
            type=int,
        ),
        HeaderDataMeta(
            name='Game Title',
            parser=_parse_vectrex_game_title,
        ),
        HeaderDataMeta(
            name='End of Header Marker',
            validator=validate_via_header_regex,
            must_validate=True,
        ),
    ),
):
    '''Class for Vectrex ROM headers.

       Vectrex ROMs consist of a variable-length header block followed
       by the ROM code.

       The header block must start with the exact ASCII string ‘g
       GCE’, which is usually followed by a space, a four digit year
       for the copyright and then a single byte with the value 0x80
       (used as a string terminator by the Vectrex firmware).

       After that is a big-endian 16-bit address which indicates the
       address of the music data to use for the game startup, followed
       by one or more blocks of data describing the title screen, with
       each block consisting of four bytes of positioning data and one
       variable-length string terminated with a single byte with the
       value 0x80.

       Finally, the last byte of the header is a null byte.

       This class assumes that the header is at most 512 bytes long
       (this is the case for all commercial cartridges and almost all
       homebrew ROMs). The minimum size of the header is 19 characters.

       The ‘g GCE’ string at the start of the header must be valid
       for the class to recognize it.'''
    __slots__ = ()


class Vectrex(
    FlatROM,
    name='GCE Vectrex Cartridge Dump',
    id='gce-vectrex',
    aliases=frozenset({
        'vectrex',
    }),
    file_extensions=frozenset({
        '.vec',
    }),
    platform=Platform.GCE_VECTREX,
    media_types=(ROMMedia.CARTRIDGE,),
    file_size=FileSizeConstraint(
        maximum=16 * 1024,
    ),
    headers=(
        VectrexHeader,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
):
    '''Class for GCE Vectrex format ROMs.

       All Vectrex ROMs start with the exact string ‘g GCE’ in
       ASCII. This is usually followed immediately by a space and then
       a four-digit year indicating the copyright year.'''
    __slots__ = ()
