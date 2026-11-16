# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format class for Mattel Intellivision ROMs.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.formats._platform',
    'frit.core.rom.base',
    'frit.core.rom.flat',
    'frit.core.rom.hash',
    'typing',
)

from typing import TYPE_CHECKING

from .._platform import Platform
from ...rom.base import FileSizeConstraint, ROMMedia
from ...rom.flat import FlatROM
from ...rom.hash import LibRetroCRC, RAFullMD5

if TYPE_CHECKING:
    from typing import Final

    from ...types.file import ROBinary

# The size in bytes of each word of a dump.
_WORD_SIZE: Final = 2

# The largest value of the upper byte of a word, as the ROMs of
# cartridges hold 10-bit words.
_MAX_HIGH_BYTE: Final = 0x03

# Minimum number of words using the upper two of their ten bits needed
# for a match.
_MIN_WIDE_WORDS: Final = 16

# An arbitrary lower bound on the size of a dump. The smallest ROM
# chips used by cartridges hold 4096 words.
_MIN_ROM_SIZE: Final = 0x400

# The size of the address space of the CP1610 in bytes of a dump, which
# no cartridge can exceed without paging hardware.
_MAX_ROM_SIZE: Final = 0x1_0000 * _WORD_SIZE


def _looks_like_intellivision(data: bytes) -> bool:
    '''Heuristically check whether data looks like an Intellivision ROM.

       The CP1610 processor of the console works with 16-bit words, but
       the ROMs of cartridges only hold 10-bit ones, called decles.
       Dumps store each of them as a big-endian 16-bit word, so the
       upper six bits of every word are zero. This checks that this is
       the case for all of the data, and that some words use the upper
       two of their ten bits, as most instructions of a program do.

       The required number of such words is an arbitrary choice.

       Dumps of cartridges with 16-bit ROMs, which only exist as
       homebrew, are not detected.'''
    high = data[::_WORD_SIZE]

    return max(high) <= _MAX_HIGH_BYTE and len(high) - high.count(0) >= _MIN_WIDE_WORDS


class Intellivision(
    FlatROM,
    name='Mattel Intellivision Cartridge Dump',
    id='mattel-intellivision-raw',
    aliases=frozenset({
        'intellivision',
        'intv',
    }),
    file_extensions=frozenset({
        '.int',
        '.bin',
    }),
    platform=Platform.MATTEL_INTELLIVISION,
    media_types=(ROMMedia.CARTRIDGE,),
    file_size=FileSizeConstraint(
        minimum=_MIN_ROM_SIZE,
        maximum=_MAX_ROM_SIZE,
        alignment=_WORD_SIZE,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
):
    '''Class for Mattel Intellivision format ROMs.

       These are raw dumps of the 10-bit words of the cartridge ROMs,
       each stored as a big-endian 16-bit word, with the parts of the
       cartridge joined in the order of their addresses. Nothing in a
       dump records where its parts are mapped, which emulators take
       from a separate configuration file or a database instead.

       Most cartridges start with a block of data that the EXEC, which
       is the system software of the console, uses to start them, but
       cartridges that do not use the EXEC lack it, so it is not treated
       as a header.

       Files with a matching extension are additionally checked
       heuristically for consisting of 10-bit words only, reporting
       FormatMatch.HEURISTIC_MATCH if the check passes. Dumps of
       cartridges with 16-bit ROMs are not detected.

       Images in the Intellicart and Cuttle Cart 3 formats, which use
       the `.rom` extension and record where their parts are mapped,
       are handled by the Intellicart and CuttleCart3 classes.'''
    __slots__ = ()

    @classmethod
    def _heuristic_match(cls: type[Intellivision], file: ROBinary, size: int) -> bool:
        return _looks_like_intellivision(file.read(size))
