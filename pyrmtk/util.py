# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Utility classes and functions for PyRMTK.'''

from __future__ import annotations

import inspect
import logging
import os

from functools import lru_cache
from typing import TYPE_CHECKING, Any, Final, TypeGuard, TypeVar

if TYPE_CHECKING:
    from collections.abc import Callable

    from .types.file import ROBinaryFile

_logger: Final = logging.getLogger(__name__)

T = TypeVar('T')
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


def decode_bcd(data: bytes | int) -> int:
    '''Decode a sequence of packed BCD digits.'''
    ret = 0

    match data:
        case bytes():
            shift = 0
            value = 0

            while data:
                value += data[-1] << shift
                shift += 8
                data = data[:-1]

            data = value
        case int():
            pass
        case _:
            raise ValueError('Must be a bytes or int')

    mult = 1

    while data != 0:
        digit = data & 0xf

        if digit not in range(0, 10):
            raise ValueError(f'Invalid digit in {mult}s place')

        ret += (digit) * mult
        mult *= 10
        data = data >> 4

    return ret


def file_size(file: ROBinaryFile) -> int:
    '''Determine the size of a file.'''
    cur = file.tell()
    size = file.seek(0, os.SEEK_END)
    file.seek(cur)
    return size


@lru_cache(maxsize=256)
def get_sig(c: Callable) -> inspect.Signature:
    '''Get the signature of a function.

       This is identical to inspect.signature(c), except that it uses
       a LRU cache to avoid wasting time on repeated calls.'''
    return inspect.signature(c)


def is_n_adic(c: Callable, n: int) -> bool:
    '''Check that a function takes exactly `n` parameters.'''
    return len(get_sig(c).parameters) == n


def is_1_adic(c: Callable[..., T]) -> TypeGuard[Callable[[Any], T]]:
    '''Type guard to check that a function takes exactly 1 parameter.'''
    return is_n_adic(c, 1)


def is_4_adic(c: Callable[..., T]) -> TypeGuard[Callable[[Any, Any, Any, Any], T]]:
    '''Type guard to check that a function takes exactly 4 parameters.'''
    return is_n_adic(c, 4)


__all__ = (
    'is_power_of_two',
    'bytes_to_iec',
    'file_size',
    'get_sig',
    'is_n_adic',
    'is_1_adic',
    'is_4_adic',
)
