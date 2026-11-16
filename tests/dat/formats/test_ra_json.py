# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.dat.formats.ra_json.

   The snapshot layout is defined by frit, as documented in
   frit.dat.retroachievements.snapshot. The RetroAchievements hash of a
   Master System ROM is the MD5 of the whole file, as computed by rcheevos.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.formats.sega.sms',
    'frit.core.types.format',
    'frit.dat.collection',
    'frit.dat.formats.ra_json',
    'frit.dat.match',
    'frit.dat.registry',
    'frit.dat.retroachievements.api',
    'frit.dat.retroachievements.snapshot',
    'frit.dat.types',
    'hashlib',
    'pytest',
    'shutil',
    'typing',
)

import hashlib

from shutil import copyfile
from typing import TYPE_CHECKING

import pytest

from frit.core.formats.sega.sms import SMSModern
from frit.core.types.format import FormatMatch, InvalidFormat
from frit.dat.collection import DatabaseCollection
from frit.dat.formats.ra_json import RetroAchievementsSnapshot
from frit.dat.match import MatchKind
from frit.dat.registry import DATABASE_REGISTRY
from frit.dat.retroachievements.api import Console, Game, GameHash
from frit.dat.retroachievements.snapshot import Snapshot, write_snapshot
from frit.dat.types import SupportStatus

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Final


def _snapshot(md5: str = 'aa') -> Snapshot:
    return Snapshot(
        console=Console(id=11, name='Master System'),
        created='2026-01-01T00:00:00+00:00',
        games=(
            Game(id=1, title='Game', console_id=11, achievements=2, hashes=(GameHash(md5=md5, name='Game.sms'),)),
            Game(id=2, title='Patched', console_id=11, achievements=2, hashes=(GameHash(md5=md5, patch_url='https://example.invalid/p.zip'),)),
        ),
    )


def test_metadata() -> None:
    '''The format MUST be registered with the specified ID and extension.'''
    assert RetroAchievementsSnapshot.META.id == 'frit-ra-json'
    assert RetroAchievementsSnapshot.META.file_extensions == {'.json'}
    assert DATABASE_REGISTRY['frit-ra-json'] is RetroAchievementsSnapshot


def test_load(tmp_path: Path) -> None:
    '''Compressed snapshot files MUST load as databases of the games of the console.'''
    path = write_snapshot(_snapshot(), tmp_path)
    database = RetroAchievementsSnapshot(path)

    assert database.snapshot == _snapshot()
    assert database.console == Console(id=11, name='Master System')
    assert database.name == 'RetroAchievements - Master System'
    assert database.metadata.date == '2026-01-01T00:00:00+00:00'
    assert database.metadata.extra == {'console_id': 11, 'created': '2026-01-01T00:00:00+00:00'}
    assert database.games == _snapshot().games
    assert [entry.name for entry in database] == ['Game', 'Patched']
    assert database[0].identifiers == {'game_id': '1'}


def test_detection(tmp_path: Path) -> None:
    '''Snapshots MUST be detected by their format field, compressed or not.'''
    compressed = write_snapshot(_snapshot(), tmp_path)
    plain = tmp_path / 'plain.json'
    plain.write_bytes(_snapshot().to_json())
    other = tmp_path / 'other.json'
    other.write_text('{"format":"something else"}')
    renamed = tmp_path / 'snapshot.bin'
    renamed.write_bytes(_snapshot().to_json())

    assert RetroAchievementsSnapshot.file_match(compressed) is FormatMatch.FULL_MATCH
    assert RetroAchievementsSnapshot.file_match(plain) is FormatMatch.FULL_MATCH
    assert RetroAchievementsSnapshot.file_match(renamed) is FormatMatch.STRUCTURE_MATCH
    assert RetroAchievementsSnapshot.file_match(other) is FormatMatch.BAD_STRUCTURE


def test_invalid(tmp_path: Path) -> None:
    '''Snapshot files that do not follow the layout MUST be rejected when loaded.'''
    path = tmp_path / 'bad.json'
    path.write_text('{"format":"frit-ra-json","version":2}')

    with pytest.raises(InvalidFormat):
        RetroAchievementsSnapshot(path)


def test_match(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''ROMs MUST match the games in scanned snapshots by their RetroAchievements hash.'''
    rom_path = tmp_path / 'game.sms'
    copyfile(get_test_data('synthetic.sms'), rom_path)
    snapshots = tmp_path / 'ra'
    snapshots.mkdir()
    write_snapshot(_snapshot(hashlib.md5(rom_path.read_bytes(), usedforsecurity=False).hexdigest()), snapshots)
    collection = DatabaseCollection.scan(snapshots)
    matches = collection.match(SMSModern(rom_path))

    assert [type(database) for database in collection] == [RetroAchievementsSnapshot]
    assert [(m.entry.name, m.kind, m.support) for m in matches] == [
        ('Game', MatchKind.IDENTIFIER, SupportStatus.SUPPORTED),
        ('Patched', MatchKind.IDENTIFIER, SupportStatus.UNSUPPORTED),
    ]
    assert matches[0].details['hash_name'] == 'Game.sms'
    assert matches[1].details['patch_required'] is True
