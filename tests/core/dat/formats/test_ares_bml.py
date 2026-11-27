# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for ares BML, based on the ares BML parser and mia/Database game databases.

   See https://github.com/ares-emulator/ares/tree/master/mia/Database and
   https://github.com/ares-emulator/ares/blob/master/nall/nall/string/markup/bml.hpp.
   Test manifests use synthetic names and hashes.
'''

from typing import TYPE_CHECKING
lazy import hashlib
lazy import zlib

import pytest

from frit.core.dat.formats.ares_bml import AresBMLPerROM, AresBMLWholeROM
lazy from frit.core.dat.match import MatchKind
lazy from frit.core.dat.registry import DATABASE_REGISTRY
lazy from frit.core.dat.types import DatabaseMetadata, DumpStatus, EntryItem
lazy from frit.core.formats.sega.sms import SMSModern
lazy from frit.core.types.format import FormatMatch, InvalidFormat

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Final

WHOLE_ROM: Final = f'''\
// Cartridge list
database
  revision: 2026-01-01

game
  sha256: {'AB' * 32}
  name: Test Cartridge
  title: テスト
  region: NTSC
  revision: 1.1
  board: TEST
    memory type=ROM
      size: 0x5000
      name: Nested chip name
    memory type=RAM size=0x2000

database revision=2026-02-01
game title="Second Game" sha256={'cd' * 32} // an inline comment
  id: TEST-2
  serial: SAMPLE-2
  label
    : Second
    : label
'''

PER_ROM: Final = f'''\
database
  revision: 2026-02-01
  romset: 0.001 (example)
  drivers: example/game.cpp
game
  name: test_game
  title: Test Arcade Game
  parent: parent_set
  board: example/game
  type: game
  bios
    name: BIOS option
    rom: bios.bin
  maincpu
    size: 24
    rom
      name: first.bin
      size: 0x4
      crc: 1234ABCD
      sha1: {'AB' * 20}
      status: baddump
    rom type=continue size=8
    rom type=fill size=4
    rom type=reload size=4
    rom name=missing.bin status=nodump size=8
  graphics
    rom name="second chip.bin" crc=12345678
game name=parent_set title="Parent Set" type=bios
'''


def _write(path: Path, text: str) -> Path:
    path.write_text(text, encoding='utf-8')
    return path


def test_whole_rom(tmp_path: Path) -> None:
    database = AresBMLWholeROM(_write(tmp_path / 'Cartridges.bml', WHOLE_ROM))
    first, second = database

    assert database.name == 'Cartridges'
    assert database.metadata == DatabaseMetadata(version='2026-01-01')
    assert first.name == 'Test Cartridge'
    assert first.description == 'テスト'
    assert first.extra == {'region': 'NTSC', 'revision': '1.1', 'board': 'TEST'}
    assert first.items == (EntryItem(name=first.name, hashes=frozendict(sha256='ab' * 32)),)
    assert second.name == 'Second Game'
    assert second.serials == {'SAMPLE-2'}
    assert second.identifiers == {'id': 'TEST-2'}
    assert second.extra == {'label': 'Second\nlabel'}


def test_per_rom(tmp_path: Path) -> None:
    database = AresBMLPerROM(_write(tmp_path / 'Arcade.bml', PER_ROM))
    game, parent = database
    first, missing, second = game.items

    assert database.metadata == DatabaseMetadata(
        version='2026-02-01', extra=frozendict(romset='0.001 (example)', drivers='example/game.cpp'),
    )
    assert (game.name, game.description, game.parent) == ('test_game', 'Test Arcade Game', 'parent_set')
    assert first == EntryItem(
        name='first.bin', size=12, hashes=frozendict(crc32='1234abcd', sha1='ab' * 20), dump_status=DumpStatus.BAD,
    )
    assert missing == EntryItem(name='missing.bin', size=8, dump_status=DumpStatus.NODUMP)
    assert second == EntryItem(name='second chip.bin', hashes=frozendict(crc32='12345678'))
    assert not parent.items


@pytest.mark.parametrize(('text', 'expected', 'other'), (
    (WHOLE_ROM, AresBMLWholeROM, AresBMLPerROM),
    (PER_ROM, AresBMLPerROM, AresBMLWholeROM),
    ('game name=arcade\n\trom name=chip.bin size=4', AresBMLPerROM, AresBMLWholeROM),
    (f'game\n\ttitle: Test\n\tsha256: {"ab" * 32}', AresBMLWholeROM, AresBMLPerROM),
))
def test_detection(
    text: str, expected: type[AresBMLPerROM] | type[AresBMLWholeROM], other: type[AresBMLPerROM] | type[AresBMLWholeROM],
    tmp_path: Path,
) -> None:
    path = tmp_path / 'test.bml'
    path.write_bytes(('\ufeff' + text.replace('\n', '\r\n').rstrip('\r\n')).encode())
    assert DATABASE_REGISTRY[expected.META.id] is expected
    assert DATABASE_REGISTRY.best_format(path) is expected
    assert expected.file_match(path) is FormatMatch.FULL_MATCH
    assert other.file_match(path) is FormatMatch.BAD_STRUCTURE
    assert expected.file_match(_write(tmp_path / 'test.txt', text)) is FormatMatch.STRUCTURE_MATCH


def test_detect_large_arcade_game(tmp_path: Path) -> None:
    header = 'database romset=example\ngame name=arcade board=example\n'
    body = f'  note: {"x" * AresBMLPerROM.PROBE_SIZE}\n  maincpu\n    rom name=chip.bin size=4\n'
    path = _write(tmp_path / 'Arcade.bml', header + body)

    assert DATABASE_REGISTRY.best_format(path) is AresBMLPerROM
    assert AresBMLPerROM(path)[0].items == (EntryItem(name='chip.bin', size=4),)


@pytest.mark.parametrize('contents', (
    b'', b'game ( name example )', b'settings\n  video\n    driver: None', b'board: EXAMPLE\n  memory type=ROM',
    b'game\n  name: Bad hash\n  sha256: xyz', b'game\n  name: Broken UTF-8\xff', b'  game',
))
def test_unrecognized(contents: bytes, tmp_path: Path) -> None:
    path = tmp_path / 'not-a-manifest.bml'
    path.write_bytes(contents)

    assert AresBMLWholeROM.file_match(path) is FormatMatch.BAD_STRUCTURE
    assert AresBMLPerROM.file_match(path) is FormatMatch.BAD_STRUCTURE


@pytest.mark.parametrize(('format_class', 'text', 'invalid', 'message'), (
    (AresBMLWholeROM, WHOLE_ROM, 'game name=Bad sha256=bad', 'Invalid SHA-256'),
    (AresBMLWholeROM, WHOLE_ROM, 'game region=NTSC', 'Missing name and title'),
    (AresBMLPerROM, PER_ROM, 'game name=extra\n  rom name=chip.bin crc=abcd', 'Invalid crc32'),
    (AresBMLPerROM, PER_ROM, 'game name=extra\n  rom name=chip.bin size=-1', 'Invalid ares ROM size'),
))
def test_invalid_entry(
    format_class: type[AresBMLPerROM] | type[AresBMLWholeROM], text: str, invalid: str, message: str, tmp_path: Path,
) -> None:
    database = format_class(_write(tmp_path / 'broken.bml', text + '\n' + '//' * 2200 + '\n' + invalid))

    with pytest.raises(InvalidFormat, match=message):
        len(database)


def test_match_rom(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    rom = get_test_data('synthetic.sms')
    data = rom.read_bytes()
    sha256 = hashlib.sha256(data).hexdigest()
    sha1 = hashlib.sha1(data, usedforsecurity=False).hexdigest()
    crc32 = f'{zlib.crc32(data):08x}'
    whole = AresBMLWholeROM(_write(tmp_path / 'cart.bml', f'game name=cartridge sha256={sha256}\n'))
    per_rom = AresBMLPerROM(_write(tmp_path / 'arcade.bml', (
        f'game name=arcade\n  maincpu\n    rom name=chip.bin sha1={sha1} crc={crc32} size={len(data) // 2}\n'
        f'    rom type=continue size={len(data) // 2}\n'
    )))

    assert [(match.entry.name, match.kind) for match in whole.match(SMSModern(rom))] == [('cartridge', MatchKind.EXACT)]
    assert [(match.entry.name, match.kind) for match in per_rom.match(SMSModern(rom))] == [('arcade', MatchKind.EXACT)]
