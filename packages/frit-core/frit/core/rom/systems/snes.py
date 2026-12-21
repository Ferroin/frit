# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Data of the Super Nintendo Entertainment System shared by the formats of several manufacturers.'''

from typing import TYPE_CHECKING
lazy import hashlib

from ..hash import FullHash

if TYPE_CHECKING:
    from typing import Self


class SNESRAHash(
    FullHash,
    name='Custom (MD5 of headerless ROM)',
):
    '''SNES RetroAchievements hash.

       RA looks at the file size to identify if there is a file header
       or not. If the size is exactly 512 bytes greater than a multiple
       of 8192 bytes, it skips the first 512 bytes and hashes the rest
       of the file. Otherwise it hashes the whole file.'''
    __slots__ = (
        '__size',
        '__state1',
        '__state2',
    )

    def __init__(self: Self) -> None:
        self.__state1 = hashlib.md5(usedforsecurity=False)
        self.__state2 = hashlib.md5(usedforsecurity=False)
        self.__size = 0

    def update(self: Self, data: bytes) -> None:
        self.__state1.update(data)

        skip = max(0, 0x200 - self.__size)
        self.__state2.update(data[skip:])

        self.__size += len(data)

    @property
    def value(self: Self) -> str:
        if (self.__size - 512) % 8192 == 0:
            return self.__state2.digest().hex()

        return self.__state1.digest().hex()
