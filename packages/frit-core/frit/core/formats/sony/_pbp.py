# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Shared PBP and PARAM.SFO handling for the PlayStation and PSP formats.'''

import struct

from typing import TYPE_CHECKING
lazy import hashlib
lazy import zlib

from ...rom.base import ROM, ROMFile
from ...rom.hash import DeferredHash
lazy from ...rom.optical.base import libretro_disc_suffix
lazy from ...rom.optical.block import read_at

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import BinaryIO, Final, Self

    from ...types.file import ROBinary

_HEADER: Final = struct.Struct('<4sI8I')
_SECTION_NAMES: Final = ('PARAM.SFO', 'ICON0.PNG', 'ICON1.PMF', 'PIC0.PNG', 'PIC1.PNG', 'SND0.AT3', 'DATA.PSP', 'DATA.PSAR')
_SFO_HEADER: Final = struct.Struct('<4s4I')
_SFO_ENTRY: Final = struct.Struct('<HHIII')


def write_pbp_header(output: BinaryIO, sfo: bytes) -> None:
    '''Write a PBP header with `sfo` as `PARAM.SFO` and `DATA.PSAR` immediately following.'''
    psar_offset = _HEADER.size + len(sfo)
    output.write(_HEADER.pack(b'\0PBP', 0x10000, _HEADER.size, *((psar_offset,) * 7)))
    output.write(sfo)


def build_sfo(entries: Mapping[str, str | int]) -> bytes:
    '''Encode a `PARAM.SFO` table from string (`0x0204`) and unsigned integer (`0x0404`) entries.'''
    items = sorted(entries.items())
    keys = bytearray()
    values = bytearray()
    table = bytearray()

    for key, value in items:
        key_offset = len(keys)
        keys += key.encode('utf-8') + b'\0'
        value_offset = len(values)
        if isinstance(value, int):
            kind, length, capacity = 0x0404, 4, 4
            values += value.to_bytes(4, 'little')
        else:
            encoded = value.encode('utf-8') + b'\0'
            kind = 0x0204
            length = len(encoded)
            capacity = (length + 3) & ~3
            values += encoded.ljust(capacity, b'\0')
        table += _SFO_ENTRY.pack(key_offset, kind, length, capacity, value_offset)

    keys_offset = _SFO_HEADER.size + len(table)
    key_padding = (-len(keys)) & 3
    values_offset = keys_offset + len(keys) + key_padding
    header = _SFO_HEADER.pack(b'\0PSF', 0x101, keys_offset, values_offset, len(items))
    return header + bytes(table) + bytes(keys) + bytes(key_padding) + bytes(values)


def sections(file: ROBinary) -> tuple[ROMFile, ...]:
    '''Read the eight PBP section offsets, following PPSSPP Core/ELF/PBPReader.cpp.'''
    size = file.seek(0, 2)
    magic, _, *offsets = _HEADER.unpack(read_at(file, 0, _HEADER.size))
    if magic != b'\0PBP' or offsets[0] < _HEADER.size or offsets[-1] > size or offsets != sorted(offsets):
        raise ValueError('Invalid PBP header or section offsets')

    return tuple(
        ROMFile(file=file, name=name, start=start, size=end - start)
        for name, start, end in zip(_SECTION_NAMES, offsets, (*offsets[1:], size), strict=True)
    )


class RAPSPPBPHash(DeferredHash, name='MD5 of the first 64 MiB of the PBP'):
    '''rcheevos rc_hash_psp() hashes PBP files using rc_hash_whole_file().'''
    __slots__ = ('_value',)

    def __init__(self: Self) -> None:
        self._value = ''

    def update(self: Self, rom: ROM) -> None:
        raw = rom['raw']
        raw.seek(0)
        digest = hashlib.md5(usedforsecurity=False)
        remaining = min(raw.size, 64 * 1024 * 1024)
        while remaining:
            chunk = raw.read(min(remaining, 0x10_0000))
            if not chunk:
                self._value = 'Hashing failed: truncated PBP'
                return
            digest.update(chunk)
            remaining -= len(chunk)
        self._value = digest.hexdigest()

    @property
    def value(self: Self) -> str:
        return self._value


class LibRetroPBP(DeferredHash, name='PBP serial or CRC32'):
    '''RetroArch scans the package PARAM.SFO and falls back to CRC32 of the PBP.'''
    __slots__ = ('_value',)

    def __init__(self: Self) -> None:
        self._value = ''

    def update(self: Self, rom: ROM) -> None:
        from .psp import parse_sfo

        raw = rom['raw']
        sfo = sections(raw)[0]
        parameters = frozendict()
        if 0 < sfo.size <= 0x1_0000:
            try:
                parameters = parse_sfo(sfo.read())
            except ValueError:
                pass

        for key, value in parameters.items():
            if key in ('DISC_ID', 'TITLE_ID') and isinstance(value, str) and len(value) >= 9:
                serial = ''.join(f'{value[:4]}-{value[4:9]}'.split())
                self._value = f'{serial}{libretro_disc_suffix(str(rom.path))}|serial'
                return

        crc = 0
        raw.seek(0)
        while block := raw.read(0x10_0000):
            crc = zlib.crc32(block, crc)
        self._value = f'{crc:08X}|crc'

    @property
    def value(self: Self) -> str:
        return self._value
