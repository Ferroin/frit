# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''File extraction from documented Spectrum catalogs, FATs and sector layouts.'''

from typing import TYPE_CHECKING
from zlib import crc32

import pytest

from frit.core.registry import FORMAT_REGISTRY
from frit.core.rom.base import ROMFSFile, ROMFSImage
from frit.core.rom.fs.access import resolve_path

if TYPE_CHECKING:
    from pathlib import Path

_PAYLOAD = b'Spectrum test'


def _le(value: int, size: int = 2) -> bytes:
    return value.to_bytes(size, 'little')


def _trd() -> bytes:
    disk = bytearray(40 * 4096)
    disk[:16] = b'EXAMPLE C' + _le(0x8000) + _le(len(_PAYLOAD)) + b'\x01\0\x01'
    disk[0x8e3] = 0x19
    disk[0x8e7] = 0x10
    disk[4096:4096 + len(_PAYLOAD)] = _PAYLOAD
    return bytes(disk)


def _scl() -> bytes:
    disk = _trd()
    data = b'SINCLAIR\x01' + disk[:14] + disk[4096:4352]
    return data + _le(sum(data), 4)


def _mgt(*, alternating: bool, cyclic: bool = False) -> bytes:
    disk = bytearray(819200)
    disk[0:15] = b'\x04EXAMPLE   \0\x01\x80\x01'
    disk[211] = 3
    disk[212:214] = _le(len(_PAYLOAD))
    start = 5120 if alternating else 409600
    disk[start:start + 9] = b'\x03' + _le(len(_PAYLOAD)) + bytes(6)
    disk[start + 9:start + 9 + len(_PAYLOAD)] = _PAYLOAD
    if cyclic:
        disk[start + 510:start + 512] = b'\x80\x01'
    return bytes(disk)


def _mdos(tracks: int) -> bytes:
    disk = bytearray(tracks * 2 * 9 * 512)
    disk[204:208] = b'SDOS'
    directory = 7 * 512
    disk[directory:directory + 19] = b'BEXAMPLE\0\0\0' + _le(len(_PAYLOAD)) + bytes(4) + _le(16)
    fat = 512 + 16 * 3 // 2
    disk[fat:fat + 2] = _le(0xe00 + len(_PAYLOAD))
    disk[8192:8192 + len(_PAYLOAD)] = _PAYLOAD
    return bytes(disk)


def _opus() -> bytes:
    disk = bytearray(184320)
    disk[:5] = b'\x18\x05\x28\x12\x40'
    disk[256:272] = b'\xff\0\0\0\x06\0TEST DISK '
    disk[272:288] = _le(len(_PAYLOAD) - 1) + _le(7) + _le(7) + b'EXAMPLE   '
    disk[288:304] = b'\0\0\xcf\x02\xff\xffEND       '
    disk[2048:2048 + len(_PAYLOAD)] = _PAYLOAD
    return bytes(disk)


def _mdr() -> bytes:
    disk = bytearray(5430)
    disk[:15] = b'\x01\x01\0\0TEST DISK \0'
    disk[15:30] = b'\x02\0' + _le(len(_PAYLOAD)) + b'EXAMPLE   \0'
    disk[30:30 + len(_PAYLOAD)] = _PAYLOAD
    return bytes(disk)


def _fdi() -> bytes:
    disk = _trd()
    table = bytearray()
    for track in range(40):
        table.extend(_le(track * 4096, 4) + b'\0\0\x10')
        for sector in reversed(range(1, 17)):
            table.extend(bytes((track, 0, sector, 1, 0)) + _le((sector - 1) * 256))
    return b'FDI\0\x28\0\x01\0\0\0' + _le(14 + len(table)) + b'\0\0' + table + disk


def _udi() -> bytes:
    disk = _trd()
    body = bytearray()
    for track in range(40):
        data = bytearray()
        clocks = bytearray()
        for sector in range(16):
            data.extend(b'\xa1\xa1\xa1\xfe' + bytes((track, 0, sector + 1, 1)) + bytes(2))
            data.extend(b'\xa1\xa1\xa1\xfb')
            offset = track * 4096 + sector * 256
            data.extend(disk[offset:offset + 256] + bytes(2))
        clocks.extend(bytes((len(data) + 7) // 8))
        for pos in range(0, len(data), 272):
            for index in (*range(pos, pos + 3), *range(pos + 10, pos + 13)):
                clocks[index // 8] |= 1 << (index % 8)
        body.extend(b'\0' + _le(len(data)) + data + clocks)
    image = b'UDI!' + _le(16 + len(body), 4) + b'\0\x27\0\0' + bytes(4) + body
    return image + _le(crc32(image, 0xffffffff), 4)


def _td0() -> bytes:
    disk = _trd()
    image = bytearray(bytes.fromhex('54440000150003000001902c'))
    for track in range(40):
        image.extend(bytes((16, track, 0, 0)))
        for sector in range(16):
            offset = track * 4096 + sector * 256
            payload = disk[offset:offset + 256]
            encoded = b'\x01\x80\0\0\0' if not any(payload) else b'\0' + payload
            image.extend(bytes((track, 0, sector + 1, 1, 0, 0)) + _le(len(encoded)) + encoded)
    return bytes(image) + b'\xff'


def _hdf() -> bytes:
    header = bytearray(b'RS-IDE\x1a\x10\0\x80\0' + bytes(117))
    header[34:36] = _le(16)
    disk = bytearray(5 * 8192)
    disk[:17] = b'PLUSIDEDOS      \x01'
    disk[32:40] = b'\x05\0\x01\x10\x10\0\x01\0'
    disk[64:92] = b'TEST            \x03\x01\0\0\x04\0\0' + _le(63, 4) + b'\0'
    disk[64 + 34] = 3
    disk[64 + 37:64 + 41] = _le(31) + _le(31)
    disk[8192:9216] = b'\xe5' * 1024
    disk[8192:8224] = b'\0EXAMPLE BIN\0\0\0\x01\x01' + bytes(15)
    disk[9216:9216 + len(_PAYLOAD)] = _PAYLOAD
    return bytes(header + disk)


@pytest.mark.parametrize(('suffix', 'image', 'entry', 'size'), (
    ('scl', _scl(), 'EXAMPLE.C', len(_PAYLOAD)),
    ('trd', _trd(), 'EXAMPLE.C', len(_PAYLOAD)),
    ('mgt', _mgt(alternating=True), 'EXAMPLE', len(_PAYLOAD)),
    ('img', _mgt(alternating=False), 'EXAMPLE', len(_PAYLOAD)),
    ('sad', b"Aley's disk backup\x02\x50\x0a\x08" + _mgt(alternating=False), 'EXAMPLE', len(_PAYLOAD)),
    ('d40', _mdos(40), 'EXAMPLE.B', len(_PAYLOAD)),
    ('d80', _mdos(80), 'EXAMPLE.B', len(_PAYLOAD)),
    ('opd', _opus(), 'EXAMPLE', len(_PAYLOAD)),
    ('mdr', _mdr(), 'EXAMPLE', len(_PAYLOAD)),
    ('fdi', _fdi(), 'EXAMPLE.C', len(_PAYLOAD)),
    ('udi', _udi(), 'EXAMPLE.C', len(_PAYLOAD)),
    ('td0', _td0(), 'EXAMPLE.C', len(_PAYLOAD)),
    ('hdf', _hdf(), 'EXAMPLE.BIN', 128),
), ids=('scl', 'trd', 'mgt', 'img', 'sad', 'd40', 'd80', 'opd', 'mdr', 'fdi', 'udi', 'td0', 'hdf'))
def test_extract_spectrum_file(tmp_path: Path, suffix: str, image: bytes, entry: str, size: int) -> None:
    '''The public filesystem path exposes seekable files without changing the ROM bytes.'''
    path = tmp_path / f'example.{suffix}'
    path.write_bytes(image)
    fmt = FORMAT_REGISTRY.formats[f'sinclair-zx-spectrum-{suffix}']
    rom = fmt(path)
    assert isinstance(rom['fs0'], ROMFSImage)
    _, node = resolve_path(rom, f'fs0/{entry}')
    assert isinstance(node, ROMFSFile)
    assert node.size == size
    assert node.read(len(_PAYLOAD)) == _PAYLOAD
    assert node.seek(2) == 2
    assert node.read(5) == _PAYLOAD[2:7]
    assert rom['raw'].read() == image


def test_mgt_cyclic_file_is_omitted(tmp_path: Path) -> None:
    '''A corrupt sector chain exposes no file and preserves access to the image.'''
    path = tmp_path / 'example.mgt'
    path.write_bytes(_mgt(alternating=True, cyclic=True))
    rom = FORMAT_REGISTRY.formats['sinclair-zx-spectrum-mgt'](path)
    fs = rom['fs0']
    assert isinstance(fs, ROMFSImage)
    assert not fs.children


def test_unrecognized_sad_keeps_rom_data(tmp_path: Path) -> None:
    '''Unrecognized geometry has no filesystem view.'''
    path = tmp_path / 'example.sad'
    image = b"Aley's disk backup\x01\x01\x01\x02" + bytes(128)
    path.write_bytes(image)
    rom = FORMAT_REGISTRY.formats['sinclair-zx-spectrum-sad'](path)
    assert 'fs0' not in rom
    assert rom['data'].read() == image
