# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.dat.formats.libretro_rdb.

   Test files follow the layout written by `libretrodb_create()` in
   RetroArch's `libretro-db/libretrodb.c`: the magic `RARCHDB\\0`, the
   big-endian offset of the metadata, MessagePack map records terminated by
   a nil, and a metadata map holding `count`. Record fields follow the
   mappings in `libretro-db/c_converter.c`, which store `rom.name` as
   `rom_name`, `rom.size` as an unsigned `size`, `rom.crc`, `rom.md5`, and
   `rom.sha1` as binary values with the bytes in the order they are
   written in hexadecimal, and `serial` as a binary value.'''

from importlib import import_module
from types import SimpleNamespace
from typing import TYPE_CHECKING, ClassVar, Protocol, cast
lazy import hashlib
lazy import zlib

lazy from pathlib import Path
lazy from shutil import copyfile

import pytest

from frit.core.dat.formats import libretro_rdb
from frit.core.dat.registry import DATABASE_REGISTRY
from tests.helpers import UNDERIVED_META, IdentifierROM, ViewHashes
lazy from frit.core.dat.diskcache import DiskCache
lazy from frit.core.dat.formats.libretro_rdb import LibretroRDB
lazy from frit.core.dat.match import MatchKind, MatchSubject
lazy from frit.core.formats.sega.sms import SMSModern
lazy from frit.core.types.format import FormatMatch, InvalidFormat

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Final, Self

    from frit.core.rom.base import ROM, ROMView


class _Packer(Protocol):
    __slots__ = ()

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
        'md5': '00112233445566778899aabbccddeeff',  # pragma: allowlist secret
        'sha1': '0123456789abcdef0123456789abcdef01234567',  # pragma: allowlist secret
        'libretro_crc': '0a1b2c3d|crc',
        'libretro_serial': 'dmg-abce|serial',
    }
    assert bare.items == ()
    assert nameless.name == 'only.bin'
    assert nameless.items[0].size is None


def test_serial_only(tmp_path: Path) -> None:
    '''Records with a serial number and no hashes MUST have a file with its libretro ID, without requiring files of any size to be hashed.'''
    database = LibretroRDB(_write(tmp_path / 'test.rdb', _rdb(
        {'name': 'Serial', 'serial': b'SLUS-00001'},
        {'name': 'Text', 'rom_name': 'text.cue', 'serial': ' SLUS-00002 '},
        {'name': 'Blank', 'serial': b' '},
    )))
    serial, text, blank = database

    assert [(item.name, item.hashes) for item in serial.items] == [('Serial', {'libretro_serial': 'slus-00001|serial'})]
    assert [(item.name, item.hashes) for item in text.items] == [('text.cue', {'libretro_serial': 'slus-00002|serial'})]
    assert blank.items == ()
    assert database.recorded_hashes == {'libretro_serial'}
    assert not database._index.unsized


def test_without_metadata(tmp_path: Path) -> None:
    '''Files with a metadata offset of zero MUST have no metadata.'''
    database = LibretroRDB(_write(tmp_path / 'test.rdb', _rdb(RECORD)))

    assert database.metadata.extra == {}
    assert len(database) == 1
    assert LibretroRDB(_write(tmp_path / 'boolean.rdb', _rdb(metadata={'count': True}))).metadata.extra == {}
    assert LibretroRDB(_write(tmp_path / 'other.rdb', _rdb(metadata=['not', 'a', 'map']))).metadata.extra == {}


@pytest.mark.parametrize('data', (
    _rdb(RECORD, terminate=False),
    _rdb(['not', 'a', 'map']),
    _rdb({1: 'integer key'}),
    _rdb(raw_records=b'\xc1'),
    _rdb(raw_records=b'\x81\x90\xc0'),
))
def test_invalid_records(data: bytes, tmp_path: Path) -> None:
    '''Malformed records MUST be rejected when the entries are read.'''
    database = LibretroRDB(_write(tmp_path / 'test.rdb', data))

    with pytest.raises(InvalidFormat):
        len(database)


@pytest.mark.parametrize('metadata', (b'\xc1', b'\x81\x90\xc0'))
def test_invalid_metadata(metadata: bytes, tmp_path: Path) -> None:
    '''Malformed metadata MUST be rejected when the file is loaded.'''
    data = libretro_rdb.MAGIC + (0x11).to_bytes(8, 'big') + MSGPACK.packb(None) + metadata

    with pytest.raises(InvalidFormat):
        LibretroRDB(_write(tmp_path / 'test.rdb', data))


def test_detection(tmp_path: Path) -> None:
    '''Files MUST be detected by their magic and header.'''
    assert LibretroRDB.file_match(_write(tmp_path / 'test.rdb', _rdb(RECORD))) is FormatMatch.FULL_MATCH
    assert LibretroRDB.file_match(_write(tmp_path / 'test.bin', _rdb(RECORD))) is FormatMatch.STRUCTURE_MATCH
    assert LibretroRDB.file_match(_write(tmp_path / 'short.rdb', libretro_rdb.MAGIC)) is FormatMatch.BAD_STRUCTURE
    assert LibretroRDB.file_match(_write(tmp_path / 'other.rdb', b'RARCHDBX' + bytes(8))) is FormatMatch.BAD_STRUCTURE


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


class _IdentifiedROM:
    '''Stand-in for a ROM with a libretro ID, and a plain serial number that no record has.'''
    __slots__ = ('hashes', 'match_unreproducible', 'match_views', 'path', 'serial')
    META: ClassVar[SimpleNamespace] = UNDERIVED_META

    def __init__(self: Self, identifier: str) -> None:
        self.hashes = ViewHashes({'retroachievements_hash': '', 'libretro_crc': identifier})
        self.match_unreproducible: frozenset[str] = frozenset()
        self.match_views: tuple[ROMView, ...] = ()
        self.path = Path('disc.rvz')
        self.serial = 'GTSE'


@pytest.mark.parametrize('records, identifier, expected', (
    (('Both', 'CRC', 'Serial'), 'DL-DOL-GTSE-USA|serial', ('Both', 'Serial')),
    (('Both', 'CRC', 'Serial'), 'dl-dol-gtse-usa|serial', ('Both', 'Serial')),
    (('Both', 'CRC', 'Serial'), '0A1B2C3D|crc', ('Both', 'CRC')),
    (('Both', 'CRC', 'Serial'), 'DL-DOL-GTSE-EUR|serial', ()),
    # The kind of the ID is part of it.
    (('Both', 'CRC', 'Serial'), '0A1B2C3D|serial', ()),
    (('Serial',), 'DL-DOL-GTSE-USA|serial', ('Serial',)),
    (('CRC',), 'DL-DOL-GTSE-USA|serial', ()),
    (('Both', 'CRC', 'Serial'), 'Not Supported', ()),
))
def test_match_libretro_id(records: tuple[str, ...], identifier: str, expected: tuple[str, ...], tmp_path: Path) -> None:
    '''ROMs MUST match records by a libretro ID based on either their CRC32 or their serial number, also in the cache.'''
    crc = bytes.fromhex('0a1b2c3d')
    fields: dict[str, dict[str, object]] = {
        'Both': {'crc': crc, 'size': 1, 'serial': b'DL-DOL-GTSE-USA'},
        'CRC': {'crc': crc, 'size': 1},
        'Serial': {'serial': b'DL-DOL-GTSE-USA'},
    }
    path = _write(tmp_path / 'test.rdb', _rdb(*({'name': name, **fields[name]} for name in records)))
    database = LibretroRDB(path)
    disk = DiskCache(tmp_path / 'cache')
    disk.store(database)
    cached = disk.load_cached(((path, LibretroRDB),))[0]
    subject = MatchSubject(cast('ROM', _IdentifiedROM(identifier)))

    for matches in (database.match_subject(subject), cached.match_subject(subject), *cached.match_subjects((subject, subject))):
        assert [match.entry.name for match in matches] == list(expected)

        for match in matches:
            assert match.kind is MatchKind.IDENTIFIER
            assert match.identifiers == {'libretro_crc'}
            assert [(item.view, item.matched) for item in match.items] == [(None, {'libretro_crc'})]


@pytest.mark.parametrize('name', ('CRC', 'Serial'))
def test_match_derived_libretro_id(name: str, tmp_path: Path) -> None:
    '''The derived libretro ID of a ROM MUST match the same fields of records as a libretro ID, also in the cache.'''
    path = _write(tmp_path / 'test.rdb', _rdb(
        {'name': 'CRC', 'crc': bytes.fromhex('0a1b2c3d'), 'size': 1}, {'name': 'Serial', 'serial': b'DL-DOL-GTSE-USA'},
    ))
    database = LibretroRDB(path)
    disk = DiskCache(tmp_path / 'cache')
    disk.store(database)
    cached = disk.load_cached(((path, LibretroRDB),))[0]
    derived_id = {'CRC': '0A1B2C3D|crc', 'Serial': 'DL-DOL-GTSE-USA|serial'}[name]
    subject = MatchSubject(cast('ROM', IdentifierROM('FFFFFFFF|crc', derived_id, derived_first=False, path=Path('disc.gcz'))))

    for matches in (database.match_subject(subject), cached.match_subject(subject), *cached.match_subjects((subject, subject))):
        assert [(match.entry.name, match.kind, match.identifiers) for match in matches] == [
            (name, MatchKind.DERIVED_IDENTIFIER, {'libretro_derived_id'}),
        ]
