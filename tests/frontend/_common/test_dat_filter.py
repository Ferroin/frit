# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for building filters for DAT entries from the values of the ROM filtering options of igir.'''

from typing import TYPE_CHECKING

import pytest

from frit.core.dat.types import DatabaseEntry
from frit.frontend._common.dat_filter import KINDS, build_filter, dat_only_filters

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Final

    from frit.core.dat.filter import EntryFilter


_NAMES: Final = (
    'Game (USA)',
    'Game (USA) [!]',
    'Game (Japan) (En)',
    'Game (Europe) (Fr,De)',
    'Game (USA) (Beta)',
    'Game (USA) (Demo)',
    '[BIOS] Console (Japan)',
    'Game (U) [b1]',
    'Game (USA) (Hack)',
)


def test_dat_only_filters() -> None:
    '''Exactly those given filters that need more than a name MUST be returned.'''
    assert dat_only_filters() == ()
    assert dat_only_filters(no=[kind for kind in KINDS if kind != 'device'], only=['bios']) == ()
    assert dat_only_filters(filter_category_regex=['Games'], no=['device', 'bios']) == ('filter_category_regex', 'no_device')
    assert dat_only_filters(only=['device']) == ('only_device',)


def test_empty() -> None:
    '''Without any options, the filter MUST keep everything.'''
    assert not build_filter()


@pytest.mark.parametrize('make, expected', (
    (lambda: build_filter(filter_regex=['/^game/i']), [n for n in _NAMES if n.startswith('Game')]),
    (lambda: build_filter(filter_regex=['Beta', 'Demo']), ['Game (USA) (Beta)', 'Game (USA) (Demo)']),
    # A value is one regular expression, so a verbose one may span several lines.
    (lambda: build_filter(filter_regex=['/Beta  # betas\n | Demo/x']), ['Game (USA) (Beta)', 'Game (USA) (Demo)']),
    (lambda: build_filter(filter_regex=['Beta\nDemo']), []),
    (
        lambda: build_filter(filter_regex_exclude=['USA', 'U\\)']),
        ['Game (Japan) (En)', 'Game (Europe) (Fr,De)', '[BIOS] Console (Japan)'],
    ),
    (lambda: build_filter(filter_language=['en,ja', '']), [n for n in _NAMES if n != 'Game (Europe) (Fr,De)']),
    (
        lambda: build_filter(filter_region=['eur', 'JPN']),
        ['Game (Japan) (En)', 'Game (Europe) (Fr,De)', '[BIOS] Console (Japan)'],
    ),
    (lambda: build_filter(filter_region=['USA'], filter_language=['FR']), []),
    (
        lambda: build_filter(only_retail=True),
        ['Game (USA)', 'Game (USA) [!]', 'Game (Japan) (En)', 'Game (Europe) (Fr,De)', '[BIOS] Console (Japan)'],
    ),
    (lambda: build_filter(no=['beta', 'demo', 'bios']), [n for n in _NAMES if not any(k in n for k in ('Beta', 'Demo', 'BIOS'))]),
    (lambda: build_filter(only=['bios']), ['[BIOS] Console (Japan)']),
    (lambda: build_filter(only=['bad']), ['Game (U) [b1]']),
    (lambda: build_filter(no=['unverified']), ['Game (USA) [!]']),
    (lambda: build_filter(only=['unverified']), [n for n in _NAMES if n != 'Game (USA) [!]']),
))
def test_options(make: Callable[[], EntryFilter], expected: list[str]) -> None:
    '''Each option MUST select the entries igir selects with it, and options MUST combine with a logical and.'''
    entry_filter = make()
    assert [name for name in _NAMES if entry_filter(DatabaseEntry(name=name))] == expected


def test_category_and_device() -> None:
    '''Categories MUST be matched with `filter_category_regex`, and devices found from their `isdevice` attribute.'''
    games = DatabaseEntry(name='a', category='Games')
    device = DatabaseEntry(name='b', extra=frozendict({'isdevice': 'yes'}))
    assert build_filter(filter_category_regex=['^Games$'])(games)
    assert not build_filter(filter_category_regex=['^Games$'])(device)
    assert not build_filter(no=['device'])(device)
    assert build_filter(no=['device'])(games)
    assert build_filter(only=['device'])(device)


def test_kinds() -> None:
    '''Every kind of release igir filters on MUST be supported.'''
    assert KINDS == (
        'bios', 'device', 'unlicensed', 'debug', 'demo', 'beta', 'sample', 'prototype', 'program', 'aftermarket', 'homebrew',
        'unverified', 'bad',
    )
    for kind in KINDS:
        assert build_filter(no=[kind]).exclude or build_filter(no=[kind]).include
        assert build_filter(only=[kind])


@pytest.mark.parametrize('make, message', (
    (lambda: build_filter(no=['bios'], only=['bios', 'demo'], filter_regex=['x']), 'both excluded and required: bios'),
    (lambda: build_filter(no=['nothing']), 'Unknown kinds of releases: nothing'),
    (lambda: build_filter(filter_regex=['(']), 'Invalid regular expression'),
    (lambda: build_filter(filter_region=['XX']), 'Unknown region code XX'),
    (lambda: build_filter(filter_language=['XX']), 'Unknown language code XX'),
))
def test_errors(make: Callable[[], EntryFilter], message: str) -> None:
    '''Invalid values MUST raise ValueError.'''
    with pytest.raises(ValueError, match=message):
        make()
