# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Reading and writing of the PARAM.SFO parameter files of PlayStation Portable discs and PBP packages.'''

import struct

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Final


_SFO_HEADER: Final = struct.Struct('<4s4I')
_SFO_ENTRY: Final = struct.Struct('<HHIII')


def parse_sfo(data: bytes) -> frozendict[str, str | int | bytes]:
    '''Parse PARAM.SFO strings, unsigned integers, and binary values.

       Values use the 0x0204, 0x0404, and 0x0004 types respectively. Unknown types and malformed tables,
       offsets, lengths, strings, or duplicate keys raise ValueError. Reserved value padding is not returned.'''
    if len(data) < _SFO_HEADER.size:
        raise ValueError('Truncated PARAM.SFO header')

    magic, version, keys, values, count = _SFO_HEADER.unpack_from(data)

    if magic != b'\0PSF' or version != 0x101:
        raise ValueError('Invalid PARAM.SFO header')

    if not _SFO_HEADER.size + count * _SFO_ENTRY.size <= keys <= values <= len(data):
        raise ValueError('Invalid PARAM.SFO tables')

    result: dict[str, str | int | bytes] = {}

    for index in range(count):
        key_offset, kind, length, capacity, value_offset = _SFO_ENTRY.unpack_from(data, _SFO_HEADER.size + index * _SFO_ENTRY.size)
        start = keys + key_offset
        end = data.find(b'\0', start, values)

        if start >= values or end <= start:
            raise ValueError('Invalid PARAM.SFO key')

        key = data[start:end].decode('utf-8')
        start = values + value_offset

        if length > capacity or start + capacity > len(data):
            raise ValueError('Invalid PARAM.SFO value extent')

        value = data[start:start + length]

        if kind == 0x0204:
            if not value.endswith(b'\0'):
                raise ValueError('Unterminated PARAM.SFO string')
            decoded: str | int | bytes = value.split(b'\0', 1)[0].decode('utf-8')
        elif kind == 0x0404:
            if length != 4:
                raise ValueError('Invalid PARAM.SFO integer size')
            decoded = int.from_bytes(value, 'little')
        elif kind == 0x0004:
            decoded = value
        else:
            raise ValueError(f'Unsupported PARAM.SFO type: {kind:#x}')

        if key in result:
            raise ValueError('Duplicate PARAM.SFO key')

        result[key] = decoded

    return frozendict(result)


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
