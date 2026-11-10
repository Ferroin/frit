# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Classes and functions for ROM format conversion.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.struct',
    'frit.core.types.frozen',
    'frit.core.util',
    'functools',
    'os',
    'types',
    'typing',
)

import os
import types

from functools import partial
from typing import TYPE_CHECKING, Final, Self, cast

from ..struct import byte_order_transform
from ..types.frozen import frozendict
from ..util import copy_file_data

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from pathlib import Path

    from .base import ROM


class ROMConverter:
    '''Class describing format conversion behavior for a ROM format.

       Takes a mapping of source ROM format IDs to functions for converting to that format.

       Each conversion function should take a ROM instance of the
       associated type and a Path object pointing to the location to
       write the new file and return nothing.

       Instances can be called to perform the conversion, and will return
       NotImplemented if the source ROM is not a supported type.'''
    __slots__ = (
        '__converters',
    )

    def __init__(self: Self, converters: Mapping[str, Callable[[ROM, Path], None]] = frozendict()) -> None:
        self.__converters = frozendict(converters)

    def __bool__(self: Self) -> bool:
        return bool(self.__converters)

    def __call__(self: Self, rom: ROM, target: Path) -> None | types.NotImplementedType:
        if rom.META.id in self.__converters:
            return self.__converters[rom.META.id](rom, target)

        return cast(None | types.NotImplementedType, NotImplemented)

    @property
    def formats(self: Self) -> frozenset[str]:
        '''Frozen set of source formats supported by the converter.'''
        return frozenset(self.__converters.keys())


def convert_byte_order(transform: Sequence[int]) -> Callable[[ROM, Path], None]:
    '''Factory function for generating functions that convert ROM images between specific byte orders.

       The generated functions convert the whole ROM file with any
       softpatches applied.'''
    def f(source: ROM, target: Path) -> None:
        cur = source['patched'].tell()
        source['patched'].seek(0, os.SEEK_SET)

        with target.open('xb') as t:
            copy_file_data(
                source['patched'],
                t,
                transform=partial(
                    byte_order_transform,
                    transform=transform,
                ),
            )

        source['patched'].seek(cur, os.SEEK_SET)

    return f
