# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Builder for synthetic ISZ v1 images following the EZB specification and libMirage's table encoding, shared between test modules.'''

from typing import TYPE_CHECKING
lazy import bz2
lazy import struct
lazy import zlib

lazy from itertools import cycle

lazy from tests.upstream_ids import check_libretro_id, libretro_crc

if TYPE_CHECKING:
    from pathlib import Path

    from frit.core.rom.base import ROM


def mask(data: bytes) -> bytes:
    '''Obfuscate the chunk or segment table of an ISZ image.'''
    return bytes(value ^ (255 ^ key) for value, key in zip(data, cycle(b'IsZ!')))


def build_isz(data: bytes, *, split: bool = False, plain: bool = False, encryption: int = 0, sector: int = 2048) -> tuple[bytes, bytes]:
    '''Build an ISZ image of a disc with blocks of one sector, returning its file and its continuation file, which is empty unless `split`.'''
    blocks = tuple(data[offset:offset + sector] for offset in range(0, len(data), sector))
    entries = bytearray()
    stored = []
    for index, block in enumerate(blocks):
        if plain:
            stored.append(block)
            continue
        if index == 0:
            flag, payload = 2, zlib.compress(block)
        elif index == 1:
            flag, payload = 3, b'IsZ' + bz2.compress(block)[3:]
        elif not any(block):
            flag, payload = 0, b''
        else:
            flag, payload = 1, block
        entries += ((flag << 22) | (len(payload) or sector)).to_bytes(3, 'little')
        stored.append(payload)
    segment_offset = 64 if split else 0
    index_offset = 64 + (72 if split else 0)
    data_offset = index_offset + len(entries)
    payload = b''.join(stored)
    table = b''
    continuation = b''
    if split:
        left = len(stored[1]) // 2
        cut = len(stored[0]) + len(stored[1]) - left
        continuation = payload[cut:]
        table = (
            struct.pack('<QIIII', data_offset + cut, 2, 0, data_offset, left)
            + struct.pack('<QIIII', len(continuation), len(blocks) - 2, 2, left, 0)
            + bytes(24)
        )
        payload = payload[:cut]
    header = struct.pack(
        '<4sBBIHI B QII BB III x', b'IsZ!', 64, 1, 42, sector, len(blocks), encryption, 0,
        len(blocks), sector, 3, 0, 0 if plain else index_offset, segment_offset, data_offset,
    )
    return header.ljust(64, b'\0') + mask(table) + mask(bytes(entries)) + payload, continuation


def check_isz_libretro_id(
    fmt: type[ROM], directory: Path, data: bytes, *, serial: str | None, name: str = 'libretro',
) -> None:
    '''Check the libretro IDs of a split ISZ image of a disc holding `data`, read as `fmt`.

       RetroArch's database scanner does not decode ISZ images, as extension_to_file_type() in tasks/task_database.c does
       not list their extension. The ID MUST be the CRC32 of the scanned file, without the other files of a split image.

       The derived ID is the one RetroArch records for the disc in a format it does read. `serial` is the serial number it
       detects, with the disc suffix given by `name`, which it only finds in full 2352-byte sectors for most CDs. It is None
       if RetroArch falls back to the CRC32 of the data track.'''
    primary, continuation = build_isz(data, split=True)
    path = directory / f'{name}.isz'
    path.write_bytes(primary)
    (directory / f'{name}.i01').write_bytes(continuation)
    rom = fmt(path)
    check_libretro_id(rom, libretro_crc(primary))
    assert rom.hashes['libretro_derived_id'] == (libretro_crc(data) if serial is None else f'{serial}|serial')
    assert rom.libretro_derived_id_first
