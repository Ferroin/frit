# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Fallback reader for Portable Sound Format files.'''

from typing import TYPE_CHECKING

from ..platform import Platform
from ...rom.base import FileSizeConstraint
from ...rom.helpers.sound import PSFHeader, SoundRip
from ...types.format import PRIORITY_FALLBACK

if TYPE_CHECKING:
    from typing import Final


class GenericPSFHeader(PSFHeader, name='Portable Sound Format header'):
    '''The PSF header with any platform version byte.'''
    __slots__ = ()


class GenericPSF(
    SoundRip,
    name='Generic Portable Sound Format',
    id='unknown-portable-sound-format',
    priority=PRIORITY_FALLBACK,
    file_extensions=frozenset({
        '.2sf', '.2sflib', '.dsf', '.dsflib', '.gsf', '.gsflib', '.mini2sf', '.minidsf', '.minigsf', '.minincsf',
        '.minipsf', '.minipsf1', '.minipsf2', '.miniqsf', '.minisnsf', '.minissf', '.miniusf', '.ncsf', '.ncsflib',
        '.psf', '.psf1', '.psf1lib', '.psf2', '.psf2lib', '.psflib', '.qsf', '.qsflib', '.snsf', '.snsflib',
        '.ssf', '.ssflib', '.usf', '.usflib',
    }),
    platform=Platform.UNKNOWN,
    headers=(GenericPSFHeader,),
    file_size=FileSizeConstraint(minimum=0x10),
    fallback=True,
):
    '''A Portable Sound Format file without a more specific match.'''
    __slots__ = ()


FORMATS: Final = (GenericPSF,)
