# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Synthetic Commodore 8-bit media shared between test modules.

   CRT images follow the CRT chapter of the VICE file formats specification: a
   64-byte header (16-byte signature, big-endian header length, version, and
   hardware type, the EXROM and GAME lines, a subtype, 5 reserved bytes, and a
   32-byte name), followed by CHIP packets with 16-byte big-endian headers.'''

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence


def chip(data: bytes, *, address: int = 0x8000, bank: int = 0, chip_type: int = 0, length: int | None = None) -> bytes:
    '''Build a CHIP packet holding `data`.'''
    if length is None:
        length = 0x10 + len(data)
    return (
        b'CHIP'
        + length.to_bytes(4, 'big')
        + chip_type.to_bytes(2, 'big')
        + bank.to_bytes(2, 'big')
        + address.to_bytes(2, 'big')
        + len(data).to_bytes(2, 'big')
        + data
    )


def crt(
    signature: bytes,
    chips: Sequence[bytes],
    *,
    hardware_type: int = 0,
    exrom: int = 0,
    game: int = 1,
    name: bytes = b'TEST CART',
    version: int = 0x0100,
    header_length: int = 0x40,
    subtype: int = 0,
) -> bytes:
    '''Build a CRT image with the given 16-byte signature and CHIP packets.'''
    header = (
        signature
        + header_length.to_bytes(4, 'big')
        + version.to_bytes(2, 'big')
        + hardware_type.to_bytes(2, 'big')
        + bytes((exrom, game, subtype))
        + bytes(5)
        + name.ljust(0x20, b'\0')
    )
    return header + b''.join(chips)


def rom_data(size: int, *, signature: bytes = b'', offset: int = 0) -> bytes:
    '''Build `size` bytes of patterned ROM data with `signature` at `offset`.'''
    data = bytearray((i * 7 + 3) & 0xff for i in range(size))
    data[offset:offset + len(signature)] = signature
    return bytes(data)
