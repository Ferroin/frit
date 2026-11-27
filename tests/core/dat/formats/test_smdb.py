# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.dat.formats.smdb.

   The layout follows the description of SMDB files in the README of the
   Hardware Target Game Database
   (https://github.com/frederic-mahe/Hardware-Target-Game-Database): one
   line per file, with six tab-separated columns holding the SHA-256 hash,
   the folder and file name with `/` between directories, the SHA-1, MD5,
   and CRC32 hashes, and the size in bytes, which is not present in all
   SMDB files. The README does not describe files without the SHA-1, MD5,
   and CRC32 columns, empty lines, or line endings; the tests for those
   follow the implementation, which accepts them as the reader in the
   project's `htgdb/smdb.py` does.'''

from typing import TYPE_CHECKING
lazy import gzip
lazy import hashlib
lazy import zlib

lazy from shutil import copyfile

import pytest

from frit.core.dat.registry import DATABASE_REGISTRY
lazy from frit.core.dat.formats.smdb import SMDB
lazy from frit.core.dat.match import MatchKind
lazy from frit.core.dat.types import DatabaseMetadata
lazy from frit.core.formats.sega.sms import SMSModern
lazy from frit.core.types.format import FormatMatch, InvalidFormat

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Final

SHA256: Final = '00112233445566778899aabbccddeeff00112233445566778899aabbccddeeff'  # pragma: allowlist secret
SHA1: Final = '0123456789abcdef0123456789abcdef01234567'  # pragma: allowlist secret
MD5: Final = '00112233445566778899aabbccddeeff'  # pragma: allowlist secret
CRC32: Final = '0a1b2c3d'

SMDB_TEXT: Final = (
    f'{SHA256.upper()}\tSystem/1 World - A-Z/Game (World).bin\t{SHA1}\t{MD5}\t{CRC32.upper()}\n'
    f'{SHA256}\tSystem/2 Translations/Game (World) [T-En].bin\t{SHA1}\t{MD5}\t{CRC32}\t4\n'
    f'{SHA256}\tTop Level.rom\n'
)


def _write(path: Path, text: str = SMDB_TEXT, encoding: str = 'utf-8') -> Path:
    path.write_bytes(text.encode(encoding))
    return path


def test_metadata(tmp_path: Path) -> None:
    '''The format MUST be registered with the specified ID and extensions, and SMDB files MUST have no metadata.'''
    database = SMDB(_write(tmp_path / 'System SMDB.txt'))

    assert SMDB.META.id == 'htgdb-smdb'
    assert SMDB.META.file_extensions == {'.txt'}
    assert DATABASE_REGISTRY['htgdb-smdb'] is SMDB
    assert DATABASE_REGISTRY['everdrive-smdb'] is SMDB
    assert database.name == 'System SMDB'
    assert database.metadata == DatabaseMetadata()


def test_entries(tmp_path: Path) -> None:
    '''Each line MUST be one entry with one file, named after its path, with the hashes and size given for it.'''
    first, second, third = SMDB(_write(tmp_path / 'test.txt'))

    assert (first.name, first.category) == ('Game (World)', 'System/1 World - A-Z')
    assert first.items[0].name == 'System/1 World - A-Z/Game (World).bin'
    assert first.items[0].size is None
    assert first.items[0].hashes == {'sha256': SHA256, 'sha1': SHA1, 'md5': MD5, 'crc32': CRC32}

    assert (second.name, second.category) == ('Game (World) [T-En]', 'System/2 Translations')
    assert second.items[0].size == 4
    assert second.items[0].hashes == first.items[0].hashes

    assert (third.name, third.category) == ('Top Level', None)
    assert third.items[0].name == 'Top Level.rom'
    assert third.items[0].hashes == {'sha256': SHA256}


def test_line_endings(tmp_path: Path) -> None:
    '''CRLF line endings, a byte order mark, a missing final newline, and empty lines MUST be accepted.'''
    text = '﻿' + SMDB_TEXT.replace('\n', '\r\n').replace('\r\n', '\r\n\r\n', 1).removesuffix('\r\n')
    database = SMDB(_write(tmp_path / 'test.txt', text))

    assert [entry.items[0].name for entry in database] == [entry.items[0].name for entry in SMDB(_write(tmp_path / 'lf.txt'))]


def test_empty_fields(tmp_path: Path) -> None:
    '''Empty hash and size fields MUST be treated as missing.'''
    (entry,) = SMDB(_write(tmp_path / 'test.txt', f'{SHA256}\tgame.bin\t\t{MD5}\t\t\n'))

    assert entry.items[0].hashes == {'sha256': SHA256, 'md5': MD5}
    assert entry.items[0].size is None


def test_latin1(tmp_path: Path) -> None:
    '''Files that are not valid UTF-8 MUST be read as Latin-1.'''
    (entry,) = SMDB(_write(tmp_path / 'test.txt', f'{SHA256}\tSystem/Gäme.bin\n', 'latin-1'))

    assert entry.items[0].name == 'System/Gäme.bin'


def test_detection(tmp_path: Path) -> None:
    '''Files MUST be detected by their first line.'''
    compressed = tmp_path / 'test.txt.gz'
    compressed.write_bytes(gzip.compress(SMDB_TEXT.encode('utf-8')))

    assert SMDB.file_match(_write(tmp_path / 'test.txt')) is FormatMatch.FULL_MATCH
    assert SMDB.file_match(_write(tmp_path / 'test.smdb')) is FormatMatch.STRUCTURE_MATCH
    assert SMDB.file_match(_write(tmp_path / 'one.txt', f'{SHA256}\tgame.bin')) is FormatMatch.FULL_MATCH
    assert SMDB.file_match(_write(tmp_path / 'bom.txt', f'﻿{SHA256}\tgame.bin\r\n')) is FormatMatch.FULL_MATCH
    assert SMDB.file_match(compressed) is FormatMatch.FULL_MATCH
    assert DATABASE_REGISTRY.best_format(tmp_path / 'test.txt') is SMDB

    for text in (
        '',
        'game ( name x )',
        f'{SHA256}\n',
        f'{SHA256}\t\n',
        f'{SHA256[:-1]}\tgame.bin\n',
        f'{SHA256}\tgame.bin\t{SHA1[:-1]}\n',
        f'{SHA256}\tgame.bin\t{SHA1}\t{MD5}\t{CRC32}\tsize\n',
        f'{SHA256}\tgame.bin\t{SHA1}\t{MD5}\t{CRC32}\t4\textra\n',
        f'\n{SMDB_TEXT}',
    ):
        assert SMDB.file_match(_write(tmp_path / 'other.txt', text)) is FormatMatch.BAD_STRUCTURE, text


def test_truncated_first_line(tmp_path: Path) -> None:
    '''Files whose first line does not fit in the probed data MUST NOT be detected.'''
    path = _write(tmp_path / 'test.txt', f'{SHA256}\t{"a" * SMDB.PROBE_SIZE}.bin\n')

    assert SMDB.file_match(path) is FormatMatch.BAD_STRUCTURE


@pytest.mark.parametrize('line', (
    f'{SHA256}',
    f'{SHA256}\t',
    f'{SHA256[:-1]}g\tgame.bin',
    f'{SHA256}\tgame.bin\t{SHA1}0',
    f'{SHA256}\tgame.bin\t{SHA1}\t{MD5[:-1]}',
    f'{SHA256}\tgame.bin\t{SHA1}\t{MD5}\t{CRC32}\tbig',
    f'{SHA256}\tgame.bin\t{SHA1}\t{MD5}\t{CRC32}\t４',
    f'{SHA256}\tgame.bin\t{SHA1}\t{MD5}\t{CRC32}\t4\textra',
    '\tgame.bin',
))
def test_invalid_entries(line: str, tmp_path: Path) -> None:
    '''Malformed lines MUST be rejected when the entries are read.'''
    database = SMDB(_write(tmp_path / 'test.txt', f'{SMDB_TEXT}{line}\n'))

    with pytest.raises(InvalidFormat, match='line 4'):
        len(database)


def test_match(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''ROMs MUST match the entries of an SMDB file by their data.'''
    rom_path = tmp_path / 'game.sms'
    copyfile(get_test_data('synthetic.sms'), rom_path)
    data = rom_path.read_bytes()
    database = SMDB(_write(tmp_path / 'test.txt', '\t'.join((
        hashlib.sha256(data).hexdigest(),
        'Sega Master System/Game.sms',
        hashlib.sha1(data, usedforsecurity=False).hexdigest(),
        hashlib.md5(data, usedforsecurity=False).hexdigest(),
        f'{zlib.crc32(data):08x}',
        str(len(data)),
    )) + '\n'))

    assert [(match.entry.name, match.kind) for match in database.match(SMSModern(rom_path))] == [('Game', MatchKind.EXACT)]
