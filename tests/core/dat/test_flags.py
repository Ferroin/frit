# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the classification of the entries of ROM databases.'''

from typing import TYPE_CHECKING

import pytest

from frit.core.dat.flags import EntryFlag, entry_flags
from frit.core.dat.types import DatabaseEntry
lazy from frit.core.dat.filter import entry_matches
lazy from frit.core.dat.flags import DEVICE_PATTERN, VERIFIED_PATTERN, flag_pattern

if TYPE_CHECKING:
    from frit.core.types.info import InfoProp

F = EntryFlag


def test_flag_order() -> None:
    '''The flags MUST be ordered as igir orders the columns of its reports.'''
    assert tuple(F) == (
        F.BIOS, F.RETAIL, F.UNLICENSED, F.DEBUG, F.DEMO, F.BETA, F.SAMPLE, F.PROTOTYPE, F.PROGRAM, F.AFTERMARKET, F.HOMEBREW, F.BAD,
    )


@pytest.mark.parametrize('name, expected', (
    ('Game (USA)', {F.RETAIL}),
    ('Game (USA) (Rev 1)', {F.RETAIL}),
    ('[BIOS] Console (USA) (v1.1)', {F.BIOS, F.RETAIL}),
    ('Game (USA) (Unl)', {F.UNLICENSED, F.RETAIL}),
    ('Game (Japan) (Debug Version)', {F.DEBUG}),
    ('Game (USA) (Demo)', {F.DEMO}),
    ('Game (Europe) (Demo 2)', {F.DEMO}),
    ('Game (USA) (Kiosk)', {F.DEMO}),
    ('Game (USA) (Preview)', {F.DEMO}),
    ('Game (Japan) (Taikenban)', {F.DEMO}),
    ('Game - Trial Edition (USA)', {F.DEMO}),
    ('Game (USA) (Beta)', {F.BETA}),
    ('Game (USA) (Beta 3)', {F.BETA}),
    ('Game (Japan) (Sample)', {F.SAMPLE}),
    ('Game (Japan) (Tentou Sample)', {F.SAMPLE}),
    ('Game (USA) (Proto)', {F.PROTOTYPE}),
    ('Game (USA) (Proto 2)', {F.PROTOTYPE}),
    ('Game (USA) (2001-01-01) (Proto)', {F.PROTOTYPE}),
    ('Game (USA) (Program)', {F.PROGRAM}),
    ('Game (Japan) (Test Program)', {F.PROGRAM}),
    ('Controller Check Program (USA)', {F.PROGRAM}),
    ('Game (World) (Aftermarket) (Unl)', {F.AFTERMARKET, F.UNLICENSED}),
    ('Game (World) (Homebrew)', {F.HOMEBREW}),
    ('Game (U) [b1]', {F.BAD}),
    ('Game (U) [b]', {F.BAD}),
    ('Game (U) [c]', {F.BAD}),
    ('Game (U) [x]', {F.BAD}),
    ('Game (U) [c][!]', {F.RETAIL}),
    ('Game (U) [b1][!]', {F.BAD}),
    ('Game (U) [!]', {F.RETAIL}),
    ('Game (USA) (Alpha)', set()),
    ('Game (U) [cr]', set()),
    ('Game (U) [cr1]', set()),
    ('Game (U) [cr Group]', set()),
    ('Game (USA) (Enhancement Chip)', set()),
    ('Game (U) [f1]', set()),
    ('Game (U) [MIA]', set()),
    ('Game (U) [o2]', set()),
    ('Game (U) [!p]', set()),
    ('Game (USA) (Pirate)', set()),
    ('Game (U) [p1]', set()),
    ('Game (J) [T+Eng1.0]', set()),
    ('Game (J) [T-Eng]', set()),
    ('Game (U) (Bung)', set()),
    ('Game (U) [bf]', set()),
    ('Game (USA) (Hack)', set()),
    ('Game (U) [hI]', set()),
    ('Game (U) [h1C]', set()),
    ('Game (U) [t1]', set()),
))
def test_name_flags(name: str, expected: set[EntryFlag]) -> None:
    '''Flags MUST be determined from the naming conventions of the name of the entry as igir does.'''
    assert entry_flags(DatabaseEntry(name=name)) == expected


@pytest.mark.parametrize('name', (
    'Game (U) [C]',
    'Game (U) [F1]',
    'Game (U) [O1]',
    'Game (U) [P1]',
    'Game (U) [t-Eng]',
    'Game (U) [T1]',
    'Game (U) [B1]',
))
def test_case_sensitive_markers(name: str) -> None:
    '''Bracketed GoodTools markers MUST only be recognized in the case the convention uses.'''
    assert entry_flags(DatabaseEntry(name=name)) == {F.RETAIL}


@pytest.mark.parametrize('category, extra, expected', (
    ('Demos', {}, {F.DEMO}),
    ('Preproduction', {}, {F.PROTOTYPE}),
    ('Applications', {}, {F.PROGRAM}),
    ('Games', {'category': ('Demos', 'Preproduction')}, {F.DEMO, F.PROTOTYPE}),
    (None, {'category': 'applications'}, {F.PROGRAM}),
    ('Games', {}, {F.RETAIL}),
))
def test_category_flags(category: str | None, extra: dict[str, InfoProp], expected: set[EntryFlag]) -> None:
    '''The categories of the entry, from its category or its extra data, MUST be matched ignoring case.'''
    assert entry_flags(DatabaseEntry(name='Game (USA)', category=category, extra=frozendict(extra))) == expected


@pytest.mark.parametrize('extra, expected', (
    ({'isbios': 'yes'}, {F.BIOS, F.RETAIL}),
    ({'isbios': 'no'}, {F.RETAIL}),
    ({'manufacturer': 'bootleg (Some Company)'}, set()),
    ({'manufacturer': ('Some Company', 'Hack')}, set()),
    ({'manufacturer': 'Some Company'}, {F.RETAIL}),
    ({'manufacturer': frozendict({'text': 'bootleg'})}, {F.RETAIL}),
))
def test_extra_flags(extra: dict[str, InfoProp], expected: set[EntryFlag]) -> None:
    '''The `isbios` attribute and the manufacturer recorded for the entry MUST be used.'''
    assert entry_flags(DatabaseEntry(name='game', extra=frozendict(extra))) == expected


@pytest.mark.parametrize('entry', (
    DatabaseEntry(name='Game (USA)'),
    DatabaseEntry(name='[BIOS] Console (USA) (v1.1)'),
    DatabaseEntry(name='Game (USA) (Unl)'),
    DatabaseEntry(name='Game (USA) (Demo)'),
    DatabaseEntry(name='Game (USA) (Beta)'),
    DatabaseEntry(name='Game (U) [c]'),
    DatabaseEntry(name='Game (U) [c][!]'),
    DatabaseEntry(name='Game (U) [!p]'),
    DatabaseEntry(name='Game (USA) (Hack)'),
    DatabaseEntry(name='Game (USA)', category='Preproduction'),
    DatabaseEntry(name='Game (USA)', extra=frozendict({'category': 'Applications'})),
    DatabaseEntry(name='game', extra=frozendict({'isbios': 'yes'})),
    DatabaseEntry(name='game', extra=frozendict({'manufacturer': 'bootleg'})),
))
def test_flag_patterns(entry: DatabaseEntry) -> None:
    '''The pattern of each flag MUST match exactly the entries that have the flag.'''
    flags = entry_flags(entry)
    assert {flag for flag in EntryFlag if entry_matches(flag_pattern(flag), entry)} == flags


def test_device_and_verified_patterns() -> None:
    '''MAME devices MUST be found from their `isdevice` attribute, and verified dumps from `[!]` in their name.'''
    assert entry_matches(DEVICE_PATTERN, DatabaseEntry(name='dev', extra=frozendict({'isdevice': 'yes'})))
    assert not entry_matches(DEVICE_PATTERN, DatabaseEntry(name='dev', extra=frozendict({'isdevice': 'no'})))
    assert not entry_matches(DEVICE_PATTERN, DatabaseEntry(name='dev'))
    assert entry_matches(VERIFIED_PATTERN, DatabaseEntry(name='Game (U) [!]'))
    assert not entry_matches(VERIFIED_PATTERN, DatabaseEntry(name='Game (U) [!p]'))
