# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ChaiLove game packages.'''

from typing import TYPE_CHECKING

from ..platform import Platform
from ...rom.base import FileSizeConstraint, ROMMedia
from ...rom.flat import FlatROM
from ...rom.hash import LibRetroCRC, RANotSupported
from ...rom.header.core import FixedHeader
from ...rom.helpers.zip_package import ZIP_SIGNATURE, ZIP_SIGNATURE_FIELDS, script_members
from ...types.format import PRIORITY_DIRECTORY

if TYPE_CHECKING:
    from typing import Final


class ChaiLoveHeader(
    FixedHeader,
    name='ChaiLove package directory',
    regex=ZIP_SIGNATURE,
    fields=ZIP_SIGNATURE_FIELDS,
    data=(script_members('main.chai'),),
):
    '''The ZIP directory of the game package.'''
    __slots__ = ()


class ChaiLove(
    FlatROM,
    name='ChaiLove Game Package',
    id='chailove-chailove',
    priority=PRIORITY_DIRECTORY,
    file_extensions=frozenset({'.chailove'}),
    platform=Platform.CHAILOVE,
    media_types=(ROMMedia.DIGITAL_ARCHIVE,),
    file_size=FileSizeConstraint(minimum=22),
    headers=(ChaiLoveHeader,),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''A ZIP package with a ChaiLove entry script at its root.'''
    __slots__ = ()


FORMATS: Final = (ChaiLove,)
