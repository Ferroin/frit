# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.dat.formats.libretro_rdb.

   Test files follow the layout written by `libretrodb_create()` in
   RetroArch's `libretro-db/libretrodb.c`: the magic `RARCHDB\\0`, the
   big-endian offset of the metadata, MessagePack map records terminated by
   a nil, and a metadata map holding `count`. Record fields follow the
   mappings in `libretro-db/c_converter.c`, which store `rom.name` as
   `rom_name`, `rom.size` as an unsigned `size`, `rom.crc`, `rom.md5`, and
   `rom.sha1` as binary values with the bytes in the order they are
   written in hexadecimal, and `serial` as a binary value.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.formats.sega.sms',
    'frit.core.types.format',
    'frit.dat.formats.libretro_rdb',
    'frit.dat.match',
    'frit.dat.registry',
    'hashlib',
    'frit.dat',
    'importlib',
    'pytest',
    'shutil',
    'sys',
    'typing',
    'zlib',
)

import hashlib
import sys
import zlib

from importlib import import_module, reload
from shutil import copyfile
from typing import TYPE_CHECKING, Protocol, cast

import pytest

from frit.core.formats.sega.sms import SMSModern
from frit.core.types.format import FormatMatch, InvalidFormat
from frit.dat import formats
from frit.dat.formats import libretro_rdb
from frit.dat.formats.libretro_rdb import LibretroRDB
from frit.dat.match import MatchKind
from frit.dat.registry import DATABASE_REGISTRY

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Final, Self


class _Packer(Protocol):
    def packb(self: Self, value: object, /) -> bytes: ...


MSGPACK: Final = cast('_Packer', import_module('msgpack'))

RECORD: Final = {
    'name': 'Game (World)',
    'description': 'Game (World)',
    'rom_name': 'Game (World).gb',
    'size': 32768,
    'crc': bytes.fromhex('0a1b2c3d'),
    'md5': bytes.fromhex('00112233445566778899aabbccddeeff'),
    'sha1': bytes.fromhex('0123456789abcdef0123456789abcdef01234567'),
    'serial': b'DMG-ABCE',
    'region': 'World',
    'releaseyear': 1990,
    'set_fp1': b'\x01\x02',
    'tags': ['ignored'],
}


def _rdb(*records: object, metadata: object = None, terminate: bool = True, raw_records: bytes = b'') -> bytes:
    body = b''.join(MSGPACK.packb(record) for record in records) + raw_records + (MSGPACK.packb(None) if terminate else b'')
    offset = 0x10 + len(body) if metadata is not None else 0
    return libretro_rdb.MAGIC + offset.to_bytes(8, 'big') + body + (MSGPACK.packb(metadata) if metadata is not None else b'')


def _write(path: Path, data: bytes) -> Path:
    path.write_bytes(data)
    return path


def test_metadata() -> None:
    '''The format MUST be registered with the specified ID and extension.'''
    assert LibretroRDB.META.id == 'libretro-rdb'
    assert LibretroRDB.META.file_extensions == {'.rdb'}
    assert DATABASE_REGISTRY['libretro-rdb'] is LibretroRDB


def test_load(tmp_path: Path) -> None:
    '''Records MUST be read as entries with one file, keeping other simple fields as extra data.'''
    data = _rdb(RECORD, {'name': 'No ROM'}, {'rom_name': 'only.bin', 'size': True}, metadata={'count': 3})
    path = _write(tmp_path / 'Nintendo - Game Boy.rdb', data)
    database = LibretroRDB(path)

    assert database.name == 'Nintendo - Game Boy'
    assert database.metadata.extra == {'count': 3}
    assert len(database) == 3

    game, bare, nameless = database
    assert game.name == 'Game (World)'
    assert game.description == 'Game (World)'
    assert game.serials == frozenset({'DMG-ABCE'})
    assert game.extra == {'region': 'World', 'releaseyear': 1990, 'set_fp1': b'\x01\x02'}
    assert len(game.items) == 1
    assert game.items[0].name == 'Game (World).gb'
    assert game.items[0].size == 32768
    assert game.items[0].serial == 'DMG-ABCE'
    assert game.items[0].hashes == {
        'crc32': '0a1b2c3d',
        'md5': '00112233445566778899aabbccddeeff',
        'sha1': '0123456789abcdef0123456789abcdef01234567',
        'libretro_crc': '0a1b2c3d|crc',
    }
    assert bare.items == ()
    assert nameless.name == 'only.bin'
    assert nameless.items[0].size is None


def test_without_metadata(tmp_path: Path) -> None:
    '''Files with a metadata offset of zero MUST have no metadata.'''
    database = LibretroRDB(_write(tmp_path / 'test.rdb', _rdb(RECORD)))

    assert database.metadata.extra == {}
    assert len(database) == 1
    assert LibretroRDB(_write(tmp_path / 'other.rdb', _rdb(metadata=['not', 'a', 'map']))).metadata.extra == {}


@pytest.mark.parametrize('data', (
    _rdb(RECORD, terminate=False),
    _rdb(['not', 'a', 'map']),
    _rdb({1: 'integer key'}),
    _rdb(raw_records=b'\xc1'),
))
def test_invalid_records(data: bytes, tmp_path: Path) -> None:
    '''Malformed records MUST be rejected when the entries are read.'''
    database = LibretroRDB(_write(tmp_path / 'test.rdb', data))

    with pytest.raises(InvalidFormat):
        len(database)


def test_invalid_metadata(tmp_path: Path) -> None:
    '''Malformed metadata MUST be rejected when the file is loaded.'''
    data = libretro_rdb.MAGIC + (0x11).to_bytes(8, 'big') + MSGPACK.packb(None) + b'\xc1'

    with pytest.raises(InvalidFormat):
        LibretroRDB(_write(tmp_path / 'test.rdb', data))


def test_detection(tmp_path: Path) -> None:
    '''Files MUST be detected by their magic and header.'''
    assert LibretroRDB.file_match(_write(tmp_path / 'test.rdb', _rdb(RECORD))) is FormatMatch.FULL_MATCH
    assert LibretroRDB.file_match(_write(tmp_path / 'test.bin', _rdb(RECORD))) is FormatMatch.STRUCTURE_MATCH
    assert LibretroRDB.file_match(_write(tmp_path / 'short.rdb', libretro_rdb.MAGIC)) is FormatMatch.BAD_STRUCTURE
    assert LibretroRDB.file_match(_write(tmp_path / 'other.rdb', b'RARCHDBX' + bytes(8))) is FormatMatch.BAD_STRUCTURE


def test_without_msgpack(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Without msgpack, the format MUST NOT be defined or imported by the formats package.'''
    try:
        with monkeypatch.context() as patch:
            patch.setitem(sys.modules, 'msgpack', None)
            patch.delitem(sys.modules, 'frit.dat.formats.libretro_rdb')
            patch.delattr(formats, 'libretro_rdb')

            with pytest.raises(ImportError):
                import_module('frit.dat.formats.libretro_rdb')

            reload(formats)

            assert getattr(formats, 'LIBRETRO_RDB_AVAILABLE') is False
            assert not hasattr(formats, 'libretro_rdb')
    finally:
        reload(formats)

    assert getattr(formats, 'LIBRETRO_RDB_AVAILABLE') is True
    assert getattr(formats, 'libretro_rdb') is libretro_rdb


def test_match(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''ROMs MUST match records by their data and by their libretro CRC.'''
    rom_path = tmp_path / 'game.sms'
    copyfile(get_test_data('synthetic.sms'), rom_path)
    data = rom_path.read_bytes()
    crc = zlib.crc32(data).to_bytes(4, 'big')
    database = LibretroRDB(_write(tmp_path / 'test.rdb', _rdb(
        {'name': 'By data', 'crc': crc, 'sha1': hashlib.sha1(data, usedforsecurity=False).digest(), 'size': len(data)},
        {'name': 'By CRC only', 'crc': crc, 'size': len(data) + 1},
    )))
    matches = database.match(SMSModern(rom_path))

    assert [(match.entry.name, match.kind, match.identifiers) for match in matches] == [
        ('By data', MatchKind.EXACT, frozenset({'libretro_crc'})),
        ('By CRC only', MatchKind.IDENTIFIER, frozenset({'libretro_crc'})),
    ]
