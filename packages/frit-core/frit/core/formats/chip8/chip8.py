# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Headerless bytecode for CHIP-8, S-CHIP, and XO-CHIP.'''

from typing import TYPE_CHECKING

from .._platform import Platform
from ...rom.base import FileSizeConstraint, ROMMedia
from ...rom.flat import FlatROM
from ...rom.hash import LibRetroCRC, RANotSupported
from ...types.format import PRIORITY_HEURISTIC
lazy from ...types.format import FormatMatch

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Any, Final

    from ...file import FileObjectInfo
    from ...types.file import ROBinary


class CHIP8(
    FlatROM,
    name='CHIP-8 / S-CHIP / XO-CHIP Bytecode Program',
    id='chip8-bytecode',
    priority=PRIORITY_HEURISTIC,
    file_extensions=frozenset({'.ch8', '.sc8', '.xo8'}),
    platform=Platform.CHIP8,
    media_types=(ROMMedia.DIGITAL_FILE,),
    file_size=FileSizeConstraint(minimum=2, maximum=0x1_0000 - 0x0200),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''A headerless program loaded at 0x0200, with embedded data allowed.'''
    __slots__ = ()

    @classmethod
    def _match_format(
        cls: type[CHIP8],
        file: Path | FileObjectInfo,
        *args: Any,
        ignore_extensions: bool = False,
        **kwargs: Any,
    ) -> FormatMatch:
        # The first instruction screens out some malformed files but is
        # too weak by itself to identify headerless CHIP-8 bytecode.
        if ignore_extensions:
            return FormatMatch.NO_MATCH
        return super()._match_format(file, *args, **kwargs)

    @classmethod
    def _heuristic_match(cls: type[FlatROM], file: ROBinary, size: int) -> bool:
        instruction = int.from_bytes(file.read(2), 'big')
        group = instruction >> 12
        low = instruction & 0xf
        match group:
            case 0:
                # Legacy SYS instructions are allowed, including interpreter extensions.
                return instruction != 0
            case 5:
                return low in (0, 2, 3)
            case 8:
                return low in (0, 1, 2, 3, 4, 5, 6, 7, 0xe)
            case 9:
                return low == 0
            case 0xe:
                return instruction & 0xff in (0x9e, 0xa1)
            case 0xf:
                if instruction == 0xf000:
                    return size >= 4
                return (
                    instruction == 0xf002
                    or low == 1
                    or instruction & 0xff in (0x07, 0x0a, 0x15, 0x18, 0x1e, 0x29, 0x30, 0x33, 0x3a, 0x55, 0x65, 0x75, 0x85)
                )
            case _:
                return True


FORMATS: Final = (CHIP8,)
