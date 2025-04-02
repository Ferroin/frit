# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Utility classes and functions for PyRMTK.'''

from __future__ import annotations

import logging
import logging.config

from collections.abc import Iterator, Mapping
from typing import Final, Self, TypeVar

_logger: Final = logging.getLogger(__name__)


K = TypeVar('K')
V = TypeVar('V')


def bytes_to_iec(b: int) -> str:
    '''Convert bytes to a human readable string with IEC units.'''
    factors: Final = {
        1: 'B',
        2 ** 10: 'KiB',
        2 ** 20: 'MiB',
        2 ** 30: 'GiB',
        2 ** 40: 'TiB',
        2 ** 50: 'PiB',
        2 ** 60: 'EiB',
    }

    if not isinstance(b, int):
        raise TypeError('argument must be integer')

    if b < 0:
        raise ValueError('argument must be a >= 0')

    factor = 1

    for f in factors:
        if f > b:
            break

        factor = f

    return f'{b / factor:.3f} {factors[factor]}'


class FrozenMap(Mapping[K, V]):
    '''A simple immutable mapping type.'''
    __slots__ = (
        '__data',
    )

    def __init__(self: Self, data: Mapping[K, V]) -> None:
        self.__data = data

    def __len__(self: Self) -> int:
        return len(self.__data)

    def __iter__(self: Self) -> Iterator[K]:
        return iter(self.__data)

    def __getitem__(self: Self, key: K) -> V:
        return self.__data[key]


__all__ = (
    'FrozenMap',
    'bytes_to_iec',
)
