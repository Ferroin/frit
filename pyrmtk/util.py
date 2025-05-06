# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Utility classes and functions for PyRMTK.'''

from __future__ import annotations

import logging
import os

from typing import TYPE_CHECKING, Final, TypeVar

if TYPE_CHECKING:
    from .types.file import ROBinaryFile

_logger: Final = logging.getLogger(__name__)


K = TypeVar('K')
V = TypeVar('V')


def is_power_of_two(v: int) -> bool:
    '''Return True if the integer is an exact power of two.'''
    if v <= 0:
        return False

    return (v & (v - 1)) == 0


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


def file_size(file: ROBinaryFile) -> int:
    '''Determine the size of a file.'''
    cur = file.tell()
    size = file.seek(0, os.SEEK_END)
    file.seek(cur)
    return size


__all__ = (
    'bytes_to_iec',
    'file_size',
)
