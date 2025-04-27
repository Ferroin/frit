# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM class for GCE Vectrex ROMs.'''

from __future__ import annotations

import re

from typing import TYPE_CHECKING, Final

from ..base import RAMD5, FlatHeaderROM, FormatInfo, LibretroCRC
from ..header import (FixedHeaderFieldMeta, HeaderDataMeta, HeaderFieldMap, HeaderFieldSequenceMeta, ROMHeader,
                      VariableHeaderFieldMeta, VariableHeaderMeta, parse_decode, validate_via_header_regex)

if TYPE_CHECKING:
    from ...types.file import ROBinaryFile

VECTREX_HEADER_REGEX: Final = re.compile(rb'(g GCE[ -~]*?\x80..(.{4}[ -~]+?\x80)*?\0)', re.DOTALL)
VECTREX_STRING_REGEX: Final = re.compile(rb'([ -~]+?)\x80')


def _parse_vectrex_game_title(value: HeaderFieldMap, _data: bytes, _file: ROBinaryFile) -> str:
    '''Parse the game title out of a list of header fields.'''
    ret = ''

    assert isinstance(value['Title Data'], list)

    for f in value['Title Data']:
        assert isinstance(f['Title Line'], bytes)

        ret += f' {f["Title Line"].decode("ascii")}'

    return ret.lstrip().rstrip()


class VectrexHeader(ROMHeader):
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
    META = VariableHeaderMeta(
        name='GCE Vectrex Header',
        regex=VECTREX_HEADER_REGEX,
        min_offset=0,
        min_size=19,
        max_size=512,
        little_endian=False,
        required=True,
        fields=(
            VariableHeaderFieldMeta(
                name='Copyright String',
                regex=VECTREX_STRING_REGEX,
            ),
            FixedHeaderFieldMeta(
                name='Startup Music Address',
                fmt='H',
            ),
            HeaderFieldSequenceMeta(
                name='Title Data',
                min_count=1,
                max_count=None,
                fields=(
                    FixedHeaderFieldMeta(
                        name='Line Height',
                        fmt='B',
                    ),
                    FixedHeaderFieldMeta(
                        name='Line Width',
                        fmt='B',
                    ),
                    FixedHeaderFieldMeta(
                        name='Line Position Y',
                        fmt='b',
                    ),
                    FixedHeaderFieldMeta(
                        name='Line Position X',
                        fmt='b',
                    ),
                    VariableHeaderFieldMeta(
                        name='Title Line',
                        regex=VECTREX_STRING_REGEX,
                    ),
                ),
            ),
            FixedHeaderFieldMeta(
                name='End of Header Marker',
                fmt='B',
            ),
        ),
        data=(
            HeaderDataMeta(
                name='Copyright String',
                parse=parse_decode('ascii', 'Copyright String'),
                validate=validate_via_header_regex,
                must_validate=True,
            ),
            HeaderDataMeta(
                name='Startup Music Address',
            ),
            HeaderDataMeta(
                name='Game Title',
                parse=_parse_vectrex_game_title,
            ),
            HeaderDataMeta(
                name='End of Header Marker',
                validate=validate_via_header_regex,
                must_validate=True,
            ),
        ),
    )


class Vectrex(FlatHeaderROM):
    '''Class for Vectrex format ROMs.

       All Vectrex ROMs start with the exact string ‘g GCE’ in
       ASCII. This is usually followed immediately by a space and then
       a four-digit year indicating the copyright year.'''
    META = FormatInfo(
        name='GCE Vectrex Cartridge Dump',
        id='gce-vectrex',
        aliases=frozenset({
            'vectrex',
        }),
        file_extensions=frozenset({
            '.vec',
        }),
        preferred_file_extension='.vec',
        bin_valid=False,
        platform='GCE Vectrex',
        minimum_size=5,
        headers=(
            VectrexHeader,
        ),
        ra_hash=RAMD5,
        lr_crc=LibretroCRC,
    )
