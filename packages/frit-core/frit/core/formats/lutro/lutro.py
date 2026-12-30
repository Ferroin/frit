# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Lutro game packages.'''

from typing import TYPE_CHECKING, Self

from ..platform import Platform
from ...rom.base import FileSizeConstraint, ROMMedia
from ...rom.flat import FlatROM
from ...rom.hash import DeferredHash, RANotSupported
from ...rom.header.core import FixedHeader
from ...rom.helpers.zip_package import ZIP_SIGNATURE, ZIP_SIGNATURE_FIELDS, script_members
from ...types.format import PRIORITY_DIRECTORY

if TYPE_CHECKING:
    from typing import Final

    from ...rom.base import ROM


class LutroHeader(
    FixedHeader,
    name='Lutro package directory',
    regex=ZIP_SIGNATURE,
    fields=ZIP_SIGNATURE_FIELDS,
    data=(script_members('main.lua', 'main.luac'),),
):
    '''The ZIP directory of the game package.'''
    __slots__ = ()


class LutroLibRetroID(
    DeferredHash,
    name='Lutro libretro ID',
):
    '''Deferred hash for the libretro ID of a Lutro game package.

       RetroArch records `.lutro` packages as `00000000|crc`. Other extensions
       use the standard flat ROM CRC32.'''
    __slots__ = ('__value',)

    def __init__(self: Self) -> None:
        self.__value = '00000000|crc'

    def update(self: Self, rom: ROM) -> None:
        if rom.path.suffix.lower() == '.lutro':
            self.__value = '00000000|crc'
        else:
            crc = rom.hashes._legacy_digest('crc32')
            assert crc is not None
            self.__value = f'{crc.upper()}|crc'

    @property
    def value(self: Self) -> str:
        return self.__value


class LutroPackageLibRetroID(
    DeferredHash,
    name='Lutro libretro ID of `.lutro` packages',
):
    '''Deferred hash for the libretro ID of a Lutro game package if it had the `.lutro` extension, which is always `00000000|crc`.'''
    __slots__ = ()

    def update(self: Self, rom: ROM) -> None:
        pass

    @property
    def value(self: Self) -> str:
        return '00000000|crc'


class Lutro(
    FlatROM,
    name='Lutro Game Package',
    id='lutro-lutro',
    priority=PRIORITY_DIRECTORY,
    file_extensions=frozenset({'.love', '.lutro'}),
    platform=Platform.LUTRO,
    media_types=(ROMMedia.DIGITAL_ARCHIVE,),
    file_size=FileSizeConstraint(minimum=22),
    headers=(LutroHeader,),
    ra_hash=RANotSupported,
    lr_crc=LutroLibRetroID,
    libretro_derived_id=LutroPackageLibRetroID,
):
    '''A ZIP package with a Lutro entry script at its root.'''
    __slots__ = ()


FORMATS: Final = (Lutro,)
