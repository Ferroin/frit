# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Format auto-detection logic for pyrmtk.'''

from __future__ import annotations

from typing import TYPE_CHECKING, Self

from .base import BaseROM, FormatMatch
from ..file import ROMFile

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path


class AutodetectionRegistry:
    '''Class for managing ROM format autodetection.

       Most users will not need to instantiate this class themselves
       and can instead use the global registry managed by the pyrmtk.format
       module.'''
    __slots__ = (
        '__formats',
    )

    def __init__(self: Self) -> None:
        self.__formats: set[type[BaseROM]] = set()

    def formats(self: Self) -> frozenset[type[BaseROM]]:
        '''A set containing all currently registered format classes.'''
        return frozenset(self.__formats)

    def register(self: Self, fmt: type[BaseROM]) -> None:
        '''Register a format for autodetection.

           This method is idempotent.'''
        self.__formats.add(fmt)

    def unregister(self: Self, fmt: type[BaseROM]) -> None:
        '''Unregister a format for autodetection.

           This method is idempotent.'''
        self.__formats.remove(fmt)

    def detect_format(
        self: Self,
        /,
        path: Path,
        *,
        formats: Sequence[str] = [],
        return_all: bool = False,
    ) -> list[tuple[type[BaseROM], FormatMatch]]:
        '''Run autodetection on a given path.

           This will create a ROMFile instance for the path and try the
           file_match() method of every registered format class on it,
           returning a list of tuples consisting of a format class and
           the FormatMatch value returned by the file_match method.

           Only formats with their ID listed in `formats` will be
           checked. If `formats` is empty (the default), then all
           registered formats will be checked.

           If `return_all` is the False (the default), then only the
           best matches will be returned. Otherwise, results from all
           registered formats will be returned.'''
        ret: list[tuple[type[BaseROM], FormatMatch]] = []
        best_match = FormatMatch.POSSIBLE_MATCH

        rom = ROMFile(path)

        for f in self.formats():
            if formats and f.INFO.id not in formats:
                continue

            r = f.file_match(rom)

            if return_all:
                ret.append((f, r))
            else:
                if r > best_match:
                    best_match = r
                    ret.clear()

                if r == best_match:
                    ret.append((f, r))

        return ret
