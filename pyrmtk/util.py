# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Utility classes and functions for PyRMTK.'''

from __future__ import annotations

import inspect
import logging
import os
import warnings

from functools import lru_cache
from typing import TYPE_CHECKING, Any, Final, TypeGuard

if TYPE_CHECKING:
    from collections.abc import Callable

    from .types.file import ROBinaryFile, RWBinaryFile

_logger: Final = logging.getLogger(__name__)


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


def is_1_adic[T](c: Callable[..., T]) -> TypeGuard[Callable[[Any], T]]:
    '''Type guard to check that a function takes exactly 1 parameter.'''
    return is_n_adic(c, 1)


def is_2_adic[T](c: Callable[..., T]) -> TypeGuard[Callable[[Any, Any], T]]:
    '''Type guard to check that a function takes exactly 2 parameters.'''
    return is_n_adic(c, 2)


def is_3_adic[T](c: Callable[..., T]) -> TypeGuard[Callable[[Any, Any, Any], T]]:
    '''Type guard to check that a function takes exactly 3 parameters.'''
    return is_n_adic(c, 3)


def copy_file_data(
    source: ROBinaryFile,
    target: RWBinaryFile,
    /, *,
    source_offset: int = 0,
    target_offset: int = 0,
    buffer_size: int = -1,
    transform: Callable[[bytes], bytes] | None = None,
) -> None:
    '''Copy data from source to target.

       Copy data from source starting at source_offset up to the end
       of the file to target starting at target_offset. The copy will
       be done using a buffer with a size of buffer_size. Each buffer
       will be modified using the specified transform function prior to
       being written out.

       If buffer_size is -1, a sane default will be used.

       If the either stream is not seekable, then the respective offset
       will be ignored.'''
    if buffer_size == -1:
        if transform is not None:
            buffer_size = 128 * 1024
        else:
            buffer_size = 1024 * 1024
    elif buffer_size < 0:
        raise ValueError('Buffer size must be at least 1.')

    if source_offset < 0 or target_offset < 0:
        raise ValueError('Offsets must be at least 0.')

    if hasattr(source, 'seek'):
        scur = source.tell()
        src_sz = source.seek(0, os.SEEK_END)

        if source_offset > src_sz:
            source.seek(scur, os.SEEK_SET)
            raise ValueError('Offset is beyond end of source file')

        source.seek(source_offset, os.SEEK_SET)
    elif source_offset != 0:
        warnings.warn(
            'Non-zero source offset specified for non-seekable source stream.',
            RuntimeWarning,
            stacklevel=2,
        )

    if hasattr(target, 'seek'):
        tcur = target.tell()
        target.seek(target_offset, os.SEEK_SET)
    elif target_offset != 0:
        warnings.warn(
            'Non-zero target offset specified for non-seekable target stream.',
            RuntimeWarning,
            stacklevel=2,
        )

    while buf := source.read(buffer_size):
        if transform is not None:
            buf = transform(buf)

        target.write(buf)

    if hasattr(source, 'seek'):
        source.seek(scur, os.SEEK_SET)

    if hasattr(target, 'seek'):
        target.seek(tcur, os.SEEK_SET)


__all__ = (
    'bytes_to_iec',
    'copy_file_data',
    'decode_bcd',
    'file_size',
    'get_sig',
    'is_1_adic',
    'is_2_adic',
    'is_3_adic',
    'is_n_adic',
    'is_power_of_two',
)
