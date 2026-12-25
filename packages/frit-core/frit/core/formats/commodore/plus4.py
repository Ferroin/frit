# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format classes for Commodore Plus/4 and C16 cartridges.'''

import re

from typing import TYPE_CHECKING

from ._crt import (
    CHIP_HEADER_SIZE,
    HEADER_SIZE,
    PLUS4_SIGNATURE,
    CRTCartridge,
    header_data,
    header_fields,
    header_regex,
    read_chips_data,
    read_patched,
    write_crt,
)
from ..platform import Platform
from ...rom.base import CompoundROMFormat, FileSizeConstraint, ROMMedia
from ...rom.convert import ROMConverter
from ...rom.flat import FlatROM
from ...rom.hash import LibRetroCRC, RANotSupported
from ...rom.header.core import FixedHeader
from ...rom.header.data import HeaderDataMeta
from ...rom.header.fields import FieldType, HeaderFieldMeta
lazy from ...util import new_output

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

    from ...rom.base import ROM

PLATFORM: Final = Platform.COMMODORE_PLUS4

#: Plus/4 CRT hardware types from the CRT chapter of the VICE file formats specification.
PLUS4_HARDWARE_TYPES: Final = frozendict({
    0: 'Generic cartridge',
    1: 'C264 Magic Cart',
    2: 'Plus4 Multi Cart',
    3: '1MB Cartridge',
    4: 'Speedy freezer cartridge',
})


#: Size of the smallest cartridge ROM.
_ROM_UNIT: Final = 0x2000
#: Size of each of the c1lo, c1hi, c2lo, and c2hi sockets.
_SOCKET_SIZE: Final = 0x4000
#: The (bank, load address) of the c1lo, c1hi, c2lo, and c2hi sockets of a generic CRT image, in raw dump order.
_SOCKETS: Final = ((0, 0x8000), (0, 0xc000), (1, 0x8000), (1, 0xc000))


def _convert_raw_to_crt(source: ROM, target: Path) -> None:
    '''Wrap a raw cartridge dump in a generic Plus/4 CRT image with one CHIP packet per socket it fills.'''
    data = read_patched(source)
    chips = tuple(
        (bank, address, data[index * _SOCKET_SIZE:(index + 1) * _SOCKET_SIZE])
        for index, (bank, address) in enumerate(_SOCKETS)
        if index * _SOCKET_SIZE < len(data)
    )
    write_crt(target, PLUS4_SIGNATURE, chips, version=0x0200)


def _convert_crt_to_raw(source: ROM, target: Path) -> None:
    '''Extract the sockets of a generic Plus/4 CRT image in raw dump order.

       The chips must fill the sockets in order from c1lo, each holding
       16 KiB except for the last, which may hold 8 KiB, and the c1lo ROM must
       carry the CBM module signature.'''
    if not isinstance(source, Plus4CRT):
        raise ValueError(f'{source.META.id} is not a Plus/4 CRT cartridge image')
    if source.headers['CRT Header']['Hardware Type ID'].value != 0:
        raise ValueError('Only generic CRT cartridges hold a raw dump')
    chips = sorted(source.chips, key=lambda c: (c.bank, c.load_address))
    if [(c.bank, c.load_address) for c in chips] != list(_SOCKETS[:len(chips)]):
        raise ValueError('CRT image does not fill the cartridge sockets in order')
    if any(c.size != _SOCKET_SIZE for c in chips[:-1]) or chips[-1].size not in (_ROM_UNIT, _SOCKET_SIZE):
        raise ValueError('CRT image holds sockets of sizes that do not fit a raw dump')
    data = read_chips_data(source, chips)
    if data[0x7:0xa] != b'CBM':
        raise ValueError('CRT image does not hold the CBM module signature')
    with new_output(target) as out:
        out.write(data)


class Plus4CRTHeader(
    FixedHeader,
    name='CRT Header',
    regex=header_regex(PLUS4_SIGNATURE),
    required=True,
    fields=header_fields(),
    data=header_data(PLUS4_HARDWARE_TYPES),
):
    '''Class for the header of Plus/4 CRT cartridge images.'''
    __slots__ = ()


class Plus4CRT(
    CRTCartridge,
    name='Commodore Plus/4 / C16 Cartridge Image in CRT Format',
    id='commodore-plus4-crt',
    file_extensions=frozenset({
        '.crt',
    }),
    platform=PLATFORM,
    media_types=(ROMMedia.CARTRIDGE,),
    headers=(Plus4CRTHeader,),
    file_size=FileSizeConstraint(
        minimum=HEADER_SIZE + CHIP_HEADER_SIZE,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
    converter=ROMConverter({
        'commodore-plus4-raw': _convert_raw_to_crt,
    }),
):
    '''Class for Commodore Plus/4 and C16 cartridge images in the VICE CRT format.

       Images start with a header holding the `PLUS4 CARTRIDGE` signature and
       the hardware type, followed by CHIP packets. Generic cartridges map bank
       0 to the C1 sockets and bank 1 to the C2 sockets, with the low ROM at
       $8000 and the high ROM at $C000.'''
    __slots__ = ()


_RAW_HEADER_REGEX: Final = re.compile(rb'.{7}CBM', re.DOTALL)


class Plus4RawHeader(
    FixedHeader,
    name='Cartridge ROM Header',
    regex=_RAW_HEADER_REGEX,
    required=True,
    fields=(
        HeaderFieldMeta(name='Cold Start Entry', type=FieldType.FIXED_STRING, size=3),
        HeaderFieldMeta(name='Warm Start Entry', type=FieldType.FIXED_STRING, size=3),
        HeaderFieldMeta(name='Module ID', type=FieldType.INTEGER, size=1),
        HeaderFieldMeta(name='Signature', type=FieldType.FIXED_STRING, size=3),
    ),
    data=(
        HeaderDataMeta(name='Module ID', type=int),
    ),
):
    '''Class for the module header at the start of a Plus/4 cartridge ROM.'''
    __slots__ = ()


class Plus4Raw(
    FlatROM,
    name='Commodore Plus/4 / C16 Raw Cartridge Dump',
    id='commodore-plus4-raw',
    file_extensions=frozenset({
        '.bin',
        '.rom',
    }),
    preferred_extension='.bin',
    platform=PLATFORM,
    media_types=(ROMMedia.CARTRIDGE,),
    headers=(Plus4RawHeader,),
    file_size=FileSizeConstraint(
        minimum=_ROM_UNIT,
        maximum=4 * _SOCKET_SIZE,
        alignment=_ROM_UNIT,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
    converter=ROMConverter({
        'commodore-plus4-crt': _convert_crt_to_raw,
    }),
):
    '''Class for headerless dumps of Commodore Plus/4 and C16 cartridges.

       Dumps hold the c1lo, c1hi, c2lo, and c2hi sockets in that order, up to
       16 KiB each, and must start with the cold and warm start entries, a
       module ID byte, and the `CBM` module signature.'''
    __slots__ = ()


COMMODORE_PLUS4: Final = CompoundROMFormat(
    name='Commodore Plus/4 / C16 ROM',
    id='commodore-plus4',
    aliases=frozenset(),
    platform=PLATFORM,
    formats=(
        Plus4CRT,
        Plus4Raw,
    ),
)

#: The formats provided by this module.
FORMATS: Final = (
    COMMODORE_PLUS4,
    Plus4CRT,
    Plus4Raw,
)
