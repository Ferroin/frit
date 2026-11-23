# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Patch encoders and formats shared between patch test modules.'''

lazy import bz2

lazy from hashlib import md5

lazy from frit.core.file.patch.base import PatchFormat


def detection_only_format(id: str = 'detect', extension: str = '.det') -> type[PatchFormat]:
    '''Define a patch format that is detected by its file extension, but cannot be read.'''
    class DetectionOnlyFormat(PatchFormat, name='Detection-only patch', id=id, file_extensions=frozenset({extension})):
        __slots__ = ()

    return DetectionOnlyFormat


def bsdiff_number(value: int) -> bytes:
    return (abs(value) | (int(value < 0) << 63)).to_bytes(8, 'little')


def bsdiff_encode(controls: tuple[tuple[int, int, int], ...], diff: bytes, extra: bytes, size: int) -> bytes:
    control = bz2.compress(b''.join(bsdiff_number(value) for triple in controls for value in triple))
    delta = bz2.compress(diff)
    sizes = bsdiff_number(len(control)) + bsdiff_number(len(delta)) + bsdiff_number(size)
    return b'BSDIFF40' + sizes + control + delta + bz2.compress(extra)


def rup_number(value: int) -> bytes:
    size = (value.bit_length() + 7) // 8
    return bytes((size,)) + value.to_bytes(size, 'little')


def rup_header(encoding: int = 1) -> bytes:
    return b'NINJA2' + bytes((encoding,)) + b'Author'.ljust(84, b'\0') + b'1.0'.ljust(11, b'\0') + bytes(872) + b'a\\nb'.ljust(1074, b'\0')


def rup_entry(source: bytes, target: bytes, name: bytes = b'', kind: int = 0) -> bytes:
    result = b'\x01' + rup_number(len(name)) + name + bytes((kind,)) + rup_number(len(source)) + rup_number(len(target))
    result += md5(source, usedforsecurity=False).digest() + md5(target, usedforsecurity=False).digest()
    common = min(len(source), len(target))
    if len(source) != len(target):
        overflow = source[common:] if len(source) > len(target) else target[common:]
        result += (b'M' if len(source) > len(target) else b'A') + rup_number(len(overflow)) + bytes(byte ^ 255 for byte in overflow)
    xor = bytes(left ^ right for left, right in zip(source[:common], target[:common], strict=True))
    return result + b'\x02' + rup_number(0) + rup_number(common) + xor
