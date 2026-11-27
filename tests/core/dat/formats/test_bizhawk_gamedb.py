# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.dat.formats.bizhawk_gamedb.

   BizHawk has no written description of its game database format, so
   these tests follow the reader in BizHawk itself, in
   `src/BizHawk.Emulation.Common/Database/Database.cs`
   (https://github.com/TASEmulators/BizHawk): lines are read with
   `StreamReader.ReadLine()`, so they may end with LF, CR, or CRLF; lines
   starting with `;` are comments, lines starting with `#` are directives,
   of which `#include` and `#includeuser` (matched as prefixes, ignoring
   case, with the rest of the line after leading whitespace naming the
   file) read another file at that point, and lines holding only
   whitespace are ignored. A missing file included with `#include` is
   reported, while one included with `#includeuser`, or from a file that
   was, is skipped silently. Records are kept in a dictionary keyed by
   their hash, with any prefix up to a colon removed and in uppercase, so
   each record replaces any earlier record with the same hash. Other lines
   are records of
   tab-separated fields: the hash, with any prefix up to a colon removed,
   the status letter, the name, the system ID, an unused field, the
   metadata, the region, and the forced core. The status letters `B` and
   `V` are bad dumps, `T` translated, `O` overdumps, `I` BIOS files, `D`
   homebrew, `H` hacks, and `U` unknown, and any other value is a good
   dump. BizHawk looks ROMs up by their SHA-1, MD5, and CRC32 hashes, and
   uses its own hashes for PlayStation discs (`DiscHasher.cs`) and
   Nintendo 3DS ROMs (`N3DSHasher.cs`).

   BizHawk accepts records with a hash of any form, and does not report
   records with fewer than four fields; the tests rejecting these follow
   the implementation. BizHawk reads included files from the directory of
   its bundled or user databases, and recurses without limit into files
   that include themselves; the tests reading them from the directory of
   the database, rejecting names leading out of it, rejecting files that
   include themselves, and checking the order of the entries follow the
   implementation.'''

from typing import TYPE_CHECKING
lazy import gzip
lazy import hashlib
lazy import logging
lazy import zlib

lazy from shutil import copyfile
lazy from zipfile import ZipFile

import pytest

from frit.core.dat.registry import DATABASE_REGISTRY
from frit.core.dat.types import DatabaseMetadata, DumpStatus
lazy from frit.core.dat.formats.bizhawk_gamedb import BizHawkGameDB
lazy from frit.core.dat.formats.smdb import SMDB
lazy from frit.core.dat.match import MatchKind
lazy from frit.core.formats.sega.sms import SMSModern
lazy from frit.core.types.format import FormatMatch, InvalidFormat
lazy from frit.core.util import path_fingerprint

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Final

SHA1: Final = '0123456789abcdef0123456789abcdef01234567'  # pragma: allowlist secret
MD5: Final = '00112233445566778899aabbccddeeff'  # pragma: allowlist secret
CRC32: Final = '0a1b2c3d'

GAMEDB_TEXT: Final = (
    '; ************ Test System ************\n'
    '#includeuser gamedb_user.txt\n'
    '\n'
    f'sha1:{SHA1.upper()}\t\tSample Game (World)\tSYS\t\tboard=TEST;PAL=true\n'
    f'MD5:{MD5}\tB\tSample Game (World) [b]\tSYS\n'
    f'{CRC32.upper()}\tH\tSample Game (World) [h]\tSYS\tSports\tmode=1\tEurope\tTestCore\textra\n'
)


def _write(path: Path, text: str = GAMEDB_TEXT, encoding: str = 'utf-8') -> Path:
    path.write_bytes(text.encode(encoding))
    return path


def test_metadata(tmp_path: Path) -> None:
    '''The format MUST be registered with the specified ID and extensions, and game databases MUST have no metadata.'''
    database = BizHawkGameDB(_write(tmp_path / 'gamedb_test.txt'))

    assert BizHawkGameDB.META.id == 'bizhawk-gamedb'
    assert BizHawkGameDB.META.file_extensions == {'.txt'}
    assert DATABASE_REGISTRY['bizhawk-gamedb'] is BizHawkGameDB
    assert database.name == 'gamedb_test'
    assert database.metadata == DatabaseMetadata()


def test_entries(tmp_path: Path) -> None:
    '''Each record MUST be one entry with one file, named after the record, with its hash, status, and fields.'''
    first, second, third = BizHawkGameDB(_write(tmp_path / 'test.txt'))

    assert first.name == 'Sample Game (World)'
    assert first.items[0].name == 'Sample Game (World)'
    assert first.items[0].size is None
    assert first.items[0].hashes == {'sha1': SHA1}
    assert first.items[0].dump_status is DumpStatus.GOOD
    assert first.identifiers == {}
    assert first.extra == {'system': 'SYS', 'status': 'good', 'metadata': 'board=TEST;PAL=true'}

    assert second.items[0].hashes == {'md5': MD5}
    assert second.items[0].dump_status is DumpStatus.BAD
    assert second.extra == {'system': 'SYS', 'status': 'bad'}

    assert third.items[0].hashes == {'crc32': CRC32}
    assert third.items[0].dump_status is DumpStatus.GOOD
    assert third.extra == {
        'system': 'SYS',
        'status': 'hack',
        'notes': 'Sports',
        'metadata': 'mode=1',
        'region': 'Europe',
        'core': 'TestCore',
    }


@pytest.mark.parametrize(('letter', 'status', 'dump_status'), (
    ('B', 'bad', DumpStatus.BAD),
    ('V', 'bad', DumpStatus.BAD),
    ('T', 'translated', DumpStatus.GOOD),
    ('O', 'overdump', DumpStatus.GOOD),
    ('I', 'bios', DumpStatus.GOOD),
    ('D', 'homebrew', DumpStatus.GOOD),
    ('H', 'hack', DumpStatus.GOOD),
    ('U', 'unknown', DumpStatus.GOOD),
    (' U ', 'unknown', DumpStatus.GOOD),
    ('', 'good', DumpStatus.GOOD),
    (' ', 'good', DumpStatus.GOOD),
    ('G', 'good', DumpStatus.GOOD),
    ('!', 'good', DumpStatus.GOOD),
    ('b', 'good', DumpStatus.GOOD),
))
def test_statuses(letter: str, status: str, dump_status: DumpStatus, tmp_path: Path) -> None:
    '''Status letters MUST be mapped as BizHawk does, ignoring surrounding whitespace, and any other value MUST be a good dump.'''
    (entry,) = BizHawkGameDB(_write(tmp_path / 'test.txt', f'{SHA1}\t{letter}\tGame\tSYS\n'))

    assert entry.extra['status'] == status
    assert entry.items[0].dump_status is dump_status


@pytest.mark.parametrize(('system', 'value'), (('PSX', CRC32), ('3DS', MD5)))
def test_custom_hashes(system: str, value: str, tmp_path: Path) -> None:
    '''Hashes of systems that BizHawk hashes its own way MUST be recorded as an identifier, not as a hash of the file.'''
    (entry,) = BizHawkGameDB(_write(tmp_path / 'test.txt', f'{value.upper()}\t\tGame\t{system}\n'))

    assert entry.items[0].hashes == {}
    assert entry.identifiers == {'bizhawk_hash': value}
    assert entry.extra['system'] == system


def test_ignored_lines(tmp_path: Path) -> None:
    '''Comments, directives, and lines holding only whitespace MUST be ignored, with CR, LF, and CRLF line endings.'''
    text = (
        '﻿;comment\r'
        '#includeuser gamedb_user.txt\r\n'
        '#anything\n'
        ' \t \r\n'
        f'{SHA1}\t\tGame\tSYS'
    )

    assert [entry.name for entry in BizHawkGameDB(_write(tmp_path / 'test.txt', text))] == ['Game']


def test_invalid_utf8(tmp_path: Path) -> None:
    '''Invalid UTF-8 sequences MUST be replaced.'''
    path = tmp_path / 'test.txt'
    path.write_bytes(f'{SHA1}\t\tG'.encode() + b'\xff' + b'me\tSYS\n')

    assert BizHawkGameDB(path)[0].name == 'G�me'


def test_detection(tmp_path: Path) -> None:
    '''Files MUST be detected by their first record, or by an include in a file without records.'''
    compressed = tmp_path / 'test.txt.gz'
    compressed.write_bytes(gzip.compress(GAMEDB_TEXT.encode('utf-8')))

    assert BizHawkGameDB.file_match(_write(tmp_path / 'test.txt')) is FormatMatch.FULL_MATCH
    assert BizHawkGameDB.file_match(_write(tmp_path / 'test.db')) is FormatMatch.STRUCTURE_MATCH
    assert BizHawkGameDB.file_match(_write(tmp_path / 'one.txt', f'{CRC32}\t\tGame\tSYS')) is FormatMatch.FULL_MATCH
    assert BizHawkGameDB.file_match(_write(tmp_path / 'inc.txt', ';x\r\n#INCLUDE a.txt\r\n')) is FormatMatch.FULL_MATCH
    assert BizHawkGameDB.file_match(compressed) is FormatMatch.FULL_MATCH
    assert DATABASE_REGISTRY.best_format(tmp_path / 'test.txt') is BizHawkGameDB

    for text in (
        '',
        '; only a comment\n',
        'game ( name x )',
        f'{"0" * 64}\tgame.bin\n',
        'machine\nother\n',
        f'{SHA1}\t\tGame\n',
        f'{SHA1}\t\t\tSYS\n',
        f'{SHA1}\t\tGame\t\n',
        f'{SHA1[:-1]}\t\tGame\tSYS\n',
        f'{SHA1[:-1]}g\t\tGame\tSYS\n',
        f'md5:{SHA1}\t\tGame\tSYS\n',
        f':{SHA1}\t\tGame\tSYS\n',
        f'#include a.txt\n{SHA1}\tGame\tSYS\n',
    ):
        assert BizHawkGameDB.file_match(_write(tmp_path / 'other.txt', text)) is FormatMatch.BAD_STRUCTURE, text


def test_truncated_head(tmp_path: Path) -> None:
    '''Records and files without records that do not fit in the probed data MUST NOT be detected.'''
    record = _write(tmp_path / 'record.txt', f'{SHA1}\t\t{"a" * BizHawkGameDB.PROBE_SIZE}\tSYS\n')
    include = _write(tmp_path / 'include.txt', '#include a.txt\n' + ';\n' * BizHawkGameDB.PROBE_SIZE)

    assert BizHawkGameDB.file_match(record) is FormatMatch.BAD_STRUCTURE
    assert BizHawkGameDB.file_match(include) is FormatMatch.BAD_STRUCTURE


@pytest.mark.parametrize('line', (
    f'{SHA1}\t\tGame',
    f'{SHA1}',
    f'{SHA1[:-1]}\t\tGame\tSYS',
    f'{SHA1[:-1]}g\t\tGame\tSYS',
    f'crc32:{MD5}\t\tGame\tSYS',
    f'{SHA1}\t\t\tSYS',
    f'{SHA1}\t\tGame\t',
    ' \tGame',
))
def test_invalid_entries(line: str, tmp_path: Path) -> None:
    '''Malformed records MUST be rejected when the entries are read.'''
    database = BizHawkGameDB(_write(tmp_path / 'test.txt', f'{GAMEDB_TEXT}{line}\n'))

    with pytest.raises(InvalidFormat, match='line 7'):
        len(database)


def test_match(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''ROMs MUST match entries by the SHA-1, MD5, or CRC32 hash of their data, but not by a custom hash.'''
    rom_path = tmp_path / 'game.sms'
    copyfile(get_test_data('synthetic.sms'), rom_path)
    data = rom_path.read_bytes()
    database = BizHawkGameDB(_write(tmp_path / 'test.txt', (
        f'sha1:{hashlib.sha1(data, usedforsecurity=False).hexdigest()}\t\tBy SHA-1\tSMS\n'
        f'{hashlib.md5(data, usedforsecurity=False).hexdigest().upper()}\t\tBy MD5\tSMS\n'
        f'{zlib.crc32(data):08X}\t\tBy CRC32\tSMS\n'
    )))
    custom = BizHawkGameDB(_write(tmp_path / 'custom.txt', f'{zlib.crc32(data):08X}\t\tCustom\tPSX\n'))

    assert [(match.entry.name, match.kind, match.weak) for match in database.match(SMSModern(rom_path))] == [
        ('By SHA-1', MatchKind.EXACT, False),
        ('By MD5', MatchKind.EXACT, False),
        ('By CRC32', MatchKind.EXACT, True),
    ]
    assert custom.match(SMSModern(rom_path)) == ()


def test_includes(tmp_path: Path) -> None:
    '''Included files MUST be read where they are included, from the directory of the database, and listed as dependencies.'''
    (tmp_path / 'sub').mkdir()
    _write(tmp_path / 'gamedb_a.txt', f'{MD5}\t\tFrom A\tSYS\n#include sub/gamedb_b.txt\n')
    # Includes are relative to the directory of the database, not of the including file.
    _write(tmp_path / 'sub' / 'gamedb_b.txt', f'#INCLUDE   gamedb_c.txt\n{CRC32}\t\tFrom B\tSYS\n')
    _write(tmp_path / 'gamedb_c.txt', f'{SHA1}\t\tFrom C\tSYS\n')
    expected = tuple((path, path_fingerprint(path)) for path in (
        tmp_path / 'gamedb_a.txt', tmp_path / 'sub' / 'gamedb_b.txt', tmp_path / 'gamedb_c.txt',
    ))
    database = BizHawkGameDB(_write(tmp_path / 'gamedb.txt', f'#define x\n#include gamedb_a.txt\n{MD5[:-1]}0\t\tRoot\tSYS\n'))

    assert [entry.name for entry in database] == ['From A', 'From C', 'From B', 'Root']
    assert database.dependencies == expected


def test_last_record_kept(tmp_path: Path) -> None:
    '''Only the last record for each hash MUST be kept, regardless of its prefix and case, in the order of these records.'''
    _write(tmp_path / 'gamedb_a.txt', f'{SHA1.upper()}\t\tSecond\tSYS\n{CRC32}\t\tCustom\tPSX\n')
    database = BizHawkGameDB(_write(tmp_path / 'gamedb.txt', (
        f'sha1:{SHA1}\t\tFirst\tSYS\n'
        f'{MD5}\t\tKept\tSYS\n'
        f'{CRC32.upper()}\t\tReplaced by custom\tSYS\n'
        '#include gamedb_a.txt\n'
        f'Sha1:{SHA1}\tB\tThird\tSYS\n'
    )))

    assert [entry.name for entry in database] == ['Kept', 'Custom', 'Third']
    assert database[2].items[0].dump_status is DumpStatus.BAD


def test_include_prefix(tmp_path: Path) -> None:
    '''Directives MUST be matched as prefixes, as BizHawk does, so the file name may follow them directly.'''
    _write(tmp_path / '1.txt', f'{SHA1}\t\tA\tSYS\n')
    _write(tmp_path / '2.txt', f'{MD5}\t\tB\tSYS\n')

    assert [entry.name for entry in BizHawkGameDB(_write(tmp_path / 'gamedb.txt', '#include1.txt\n#IncludeUser2.txt\n'))] == ['A', 'B']


def test_missing_includes(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    '''Missing files MUST be skipped, with a warning only for `#include` outside of files included with `#includeuser`.'''
    _write(tmp_path / 'gamedb_user.txt', f'#include missing_from_user.txt\n{SHA1}\t\tUser\tSYS\n')
    database = BizHawkGameDB(_write(tmp_path / 'gamedb.txt', (
        '#includeuser missing_user.txt\n'
        '#includeuser gamedb_user.txt\n'
        '#include missing.txt\n'
        f'{MD5}\t\tRoot\tSYS\n'
    )))

    with caplog.at_level(logging.DEBUG, logger='frit.core.dat.formats.bizhawk_gamedb'):
        assert [entry.name for entry in database] == ['User', 'Root']

    warnings = [record.getMessage() for record in caplog.records if record.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert 'missing.txt included on line 3' in warnings[0]
    assert [path.name for path, _ in database.dependencies] == [
        'missing_user.txt', 'gamedb_user.txt', 'missing_from_user.txt', 'missing.txt',
    ]


def test_includes_in_archive(tmp_path: Path) -> None:
    '''Included files MUST be read from the archive holding the database.'''
    archive = tmp_path / 'gamedb.zip'

    with ZipFile(archive, 'w') as zf:
        zf.writestr('db/gamedb.txt', '#include gamedb_a.txt\n')
        zf.writestr('db/gamedb_a.txt', f'{SHA1}\t\tIn archive\tSYS\n')

    database = BizHawkGameDB(archive / 'db' / 'gamedb.txt')

    assert [entry.name for entry in database] == ['In archive']
    assert database.dependencies == ((archive / 'db' / 'gamedb_a.txt', path_fingerprint(archive)),)


@pytest.mark.parametrize('name', ('../gamedb_a.txt', '/gamedb_a.txt', 'C:gamedb_a.txt', 'sub//gamedb_a.txt', './gamedb_a.txt', ''))
def test_invalid_include_names(name: str, tmp_path: Path) -> None:
    '''Included files MUST be named by a path below the directory of the database.'''
    database = BizHawkGameDB(_write(tmp_path / 'gamedb.txt', f'{SHA1}\t\tGame\tSYS\n#include {name}\n'))

    with pytest.raises(InvalidFormat, match='Invalid included file .* on line 2'):
        len(database)


def test_recursive_includes(tmp_path: Path) -> None:
    '''Including a file that is already being read MUST be rejected, but a file MAY be included more than once otherwise.'''
    _write(tmp_path / 'gamedb_a.txt', f'{SHA1}\t\tA\tSYS\n')
    _write(tmp_path / 'gamedb_b.txt', '#include gamedb.txt\n')
    twice = BizHawkGameDB(_write(tmp_path / 'twice.txt', f'#include gamedb_a.txt\n{SHA1}\t\tRoot\tSYS\n#include gamedb_a.txt\n'))
    cycle = BizHawkGameDB(_write(tmp_path / 'gamedb.txt', '#include gamedb_b.txt\n'))
    itself = BizHawkGameDB(_write(tmp_path / 'itself.txt', '#include itself.txt\n'))

    assert [entry.name for entry in twice] == ['A']

    for database in (cycle, itself):
        with pytest.raises(InvalidFormat, match='included by itself'):
            len(database)


def test_invalid_included_record(tmp_path: Path) -> None:
    '''Malformed records in included files MUST be rejected, naming the included file.'''
    _write(tmp_path / 'gamedb_a.txt', ';\nbad\n')
    database = BizHawkGameDB(_write(tmp_path / 'gamedb.txt', '#include gamedb_a.txt\n'))

    with pytest.raises(InvalidFormat, match='line 2 of .*gamedb_a.txt'):
        len(database)


def test_no_dependencies(tmp_path: Path) -> None:
    '''Databases read from a single file MUST have no dependencies.'''
    assert BizHawkGameDB(_write(tmp_path / 'gamedb.txt', f'{SHA1}\t\tGame\tSYS\n')).dependencies == ()
    assert SMDB(_write(tmp_path / 'smdb.txt', f'{"0" * 64}\tgame.bin\n')).dependencies == ()
