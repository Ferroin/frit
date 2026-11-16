# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.dat.match.

   Expected hash values are computed independently with hashlib and zlib.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'dataclasses',
    'frit.core.rom.base',
    'frit.core.types.frozen',
    'frit.dat.match',
    'frit.dat.types',
    'hashlib',
    'io',
    'pathlib',
    'pytest',
    'typing',
    'zlib',
)

import hashlib
import zlib

from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest

from frit.core.rom.base import ROMFile, ROMView, ROMViewRole
from frit.core.types.frozen import frozendict
from frit.dat.match import IDENTIFIERS, ItemMatch, MatchKind, MatchSubject, ROMMatcher, SubjectView, entry_kind, item_matches_view
from frit.dat.types import DatabaseEntry, DumpStatus, EntryItem, ItemKind

if TYPE_CHECKING:
    from typing import Final, Self

    from frit.core.rom.base import ROM

DATA: Final = b'frit test data'


@dataclass
class FakeROM:
    '''Stand-in for a ROM providing only what MatchSubject uses.'''
    views: tuple[ROMView, ...] = ()
    unreproducible: frozenset[str] = frozenset()
    hashes: dict[str, str] = field(default_factory=dict)
    path: Path = Path('game.bin')
    serial: object = None

    @property
    def match_views(self: Self) -> tuple[ROMView, ...]:
        return self.views

    @property
    def match_unreproducible(self: Self) -> frozenset[str]:
        return self.unreproducible


def view(data: bytes = DATA, *, name: str = 'game.bin', role: ROMViewRole = ROMViewRole.STORED) -> SubjectView:
    return SubjectView(ROMView(name=name, role=role, data=ROMFile(file=BytesIO(data), name=name), part='raw'))


def test_match_kind_order() -> None:
    '''Match kinds MUST be ordered from weakest to strongest.'''
    assert list(MatchKind) == sorted(MatchKind)
    assert MatchKind.NAME < MatchKind.IDENTIFIER < MatchKind.PARTIAL < MatchKind.DERIVED < MatchKind.EXACT


def test_subject_view() -> None:
    '''Subject views MUST expose their view and compute the hashes of its whole data once.'''
    subject = view(name='file.bin', role=ROMViewRole.DERIVED)
    subject.view.data.read(4)

    assert subject.name == 'file.bin'
    assert subject.role is ROMViewRole.DERIVED
    assert subject.size == len(DATA)
    assert subject.hashes == {
        'sha256': hashlib.sha256(DATA).hexdigest(),
        'sha1': hashlib.sha1(DATA, usedforsecurity=False).hexdigest(),
        'md5': hashlib.md5(DATA, usedforsecurity=False).hexdigest(),
        'crc32': f'{zlib.crc32(DATA):08x}',
    }
    assert subject.hashes is subject.hashes
    assert subject.info == {'name': 'file.bin', 'role': ROMViewRole.DERIVED, 'part': 'raw', 'size': len(DATA)}


def test_match_subject() -> None:
    '''Match subjects MUST wrap the views of the ROM and provide its usable identifiers and serial.'''
    rom = FakeROM(
        views=(view().view,),
        unreproducible=frozenset({'.cue'}),
        hashes={'retroachievements_hash': 'Not Supported', 'libretro_crc': 'ABC|serial'},
        serial='SLUS-00001',
    )
    subject = MatchSubject(cast('ROM', rom))

    assert subject.rom is cast('object', rom)
    assert tuple(v.view for v in subject.views) == rom.views
    assert subject.unreproducible == frozenset({'.cue'})
    assert subject.serial == 'SLUS-00001'
    assert subject.identifier('retroachievements_hash') is None
    assert subject.identifier('libretro_crc') == 'ABC|serial'

    rom.hashes['libretro_crc'] = 'changed'
    assert subject.identifier('libretro_crc') == 'ABC|serial'

    with pytest.raises(KeyError):
        subject.identifier('crc32')


@pytest.mark.parametrize('serial', (None, '', 7))
def test_match_subject_without_serial(serial: object) -> None:
    '''ROMs without a non-empty string serial number MUST have no serial.'''
    assert MatchSubject(cast('ROM', FakeROM(serial=serial))).serial is None


def test_identifiers() -> None:
    '''The identifiers MUST use the names used by frit.core.'''
    assert IDENTIFIERS == ('retroachievements_hash', 'libretro_crc')


@pytest.mark.parametrize('item, expected', (
    (EntryItem(name='a', size=len(DATA), hashes=frozendict({'crc32': f'{zlib.crc32(DATA):08x}'})), frozenset({'crc32'})),
    (EntryItem(name='a', hashes=frozendict({
        'crc32': f'{zlib.crc32(DATA):08x}', 'md5': hashlib.md5(DATA, usedforsecurity=False).hexdigest(),
    })), frozenset({'crc32', 'md5'})),
    (EntryItem(name='a', size=1, hashes=frozendict({'crc32': f'{zlib.crc32(DATA):08x}'})), None),
    (EntryItem(name='a', hashes=frozendict({'crc32': f'{zlib.crc32(DATA):08x}', 'sha1': '0' * 40})), None),
    (EntryItem(name='a', size=len(DATA)), None),
    (EntryItem(name='a', hashes=frozendict({'retroachievements_hash': '0' * 32})), None),
))
def test_item_matches_view(item: EntryItem, expected: frozenset[str] | None) -> None:
    '''Files MUST match only if their size and every recorded file hash match, and at least one hash is recorded.'''
    assert item_matches_view(item, view()) == expected


def _matches(entry: DatabaseEntry, *pairs: tuple[int, SubjectView | None]) -> tuple[ItemMatch, ...]:
    return tuple(ItemMatch(item=entry.items[i], view=v, matched=frozenset({'crc32'})) for i, v in pairs)


def test_entry_kind() -> None:
    '''Entries MUST be EXACT, DERIVED, or PARTIAL depending on which files matched and how.'''
    stored = view()
    derived = view(role=ROMViewRole.DERIVED)
    entry = DatabaseEntry(name='Game', items=(
        EntryItem(name='game.cue'),
        EntryItem(name='game.bin'),
        EntryItem(name='missing.bin', dump_status=DumpStatus.NODUMP),
        EntryItem(name='sample.wav', kind=ItemKind.SAMPLE),
    ))

    assert entry_kind(entry, (), frozenset()) is None
    assert entry_kind(entry, _matches(entry, (0, None)), frozenset()) is None
    assert entry_kind(entry, _matches(entry, (0, stored), (1, stored)), frozenset()) is MatchKind.EXACT
    assert entry_kind(entry, _matches(entry, (0, stored), (1, derived)), frozenset()) is MatchKind.DERIVED
    assert entry_kind(entry, _matches(entry, (1, stored)), frozenset()) is MatchKind.PARTIAL
    assert entry_kind(entry, _matches(entry, (1, stored)), frozenset({'.cue'})) is MatchKind.DERIVED
    assert entry_kind(entry, _matches(entry, (1, derived)), frozenset({'.cue'})) is MatchKind.DERIVED
    assert entry_kind(entry, _matches(entry, (0, stored)), frozenset({'.cue'})) is MatchKind.PARTIAL


def test_item_match_info() -> None:
    '''The info of a file match MUST describe the file, the view, and the matched hashes.'''
    item = EntryItem(name='a')
    v = view()

    assert ItemMatch(item=item, view=v, matched=frozenset({'crc32'})).info == {
        'item': item.info, 'view': v.info, 'matched': frozenset({'crc32'}),
    }
    assert ItemMatch(item=item, view=None, matched=frozenset()).info['view'] is None


def test_rom_matcher_match() -> None:
    '''ROMMatcher.match() MUST match a MatchSubject for the ROM with the given minimum.'''
    calls = []

    class Matcher(ROMMatcher):
        def match_subject(self: Self, subject: MatchSubject, /, *, minimum: MatchKind = MatchKind.IDENTIFIER) -> tuple[()]:
            calls.append((subject.rom, minimum))
            return ()

    rom = cast('ROM', FakeROM())

    assert Matcher().match(rom) == ()
    assert Matcher().match(rom, minimum=MatchKind.NAME) == ()
    assert calls == [(rom, MatchKind.IDENTIFIER), (rom, MatchKind.NAME)]
