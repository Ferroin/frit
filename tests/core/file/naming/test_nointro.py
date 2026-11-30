# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.file.naming.nointro.

   Naming examples follow sections 3.1 through 3.11 of the official 2007-10-30 convention:
   https://datomatic.no-intro.org/stuff/The%20Official%20No-Intro%20Convention%20(20071030).pdf
'''

from typing import TYPE_CHECKING

import pytest

lazy from frit.core.file.naming.nointro import NoIntroInfo

if TYPE_CHECKING:
    from typing import Final

_NO_INTRO_FIXED_FIELDS: Final = {
    'region',
    'language',
    'development_status',
    'bios_image',
    'unlicensed',
    'bad_dump',
}
_NO_INTRO_REQUIRED_FIELDS: Final = {
    'title',
    'region',
}


@pytest.mark.parametrize('n, f', (
    (
        'Legend of No-Intro, The (World)',
        _NO_INTRO_REQUIRED_FIELDS,
    ),
    (
        'Legend of No-Intro, The (Europe)',
        _NO_INTRO_REQUIRED_FIELDS,
    ),
    (
        'Legend of No-Intro, The (Japan)',
        _NO_INTRO_REQUIRED_FIELDS,
    ),
    (
        'Legend of No-Intro, The (USA)',
        _NO_INTRO_REQUIRED_FIELDS,
    ),
    (
        'Legend of No-Intro, The (Asia)',
        _NO_INTRO_REQUIRED_FIELDS,
    ),
    (
        'Legend of No-Intro, The (USA, Europe)',
        _NO_INTRO_REQUIRED_FIELDS,
    ),
    (
        'Legend of No-Intro, The (Sweden)',
        _NO_INTRO_REQUIRED_FIELDS,
    ),
    (
        'Legend of No-Intro, The (Europe) (Fr,De)',
        _NO_INTRO_REQUIRED_FIELDS | {
            'language',
        },
    ),
    (
        'Legend of No-Intro, The (Japan) (En,Ja)',
        _NO_INTRO_REQUIRED_FIELDS | {
            'language',
        },
    ),
    (
        'Legend of No-Intro, The (Europe) (En,Fr,De,Es,It)',
        _NO_INTRO_REQUIRED_FIELDS | {
            'language',
        },
    ),
    (
        'Legend of No-Intro, The (Japan) (Rev 1)',
        _NO_INTRO_REQUIRED_FIELDS | {
            'version',
        },
    ),
    (
        'Legend of No-Intro, The (Japan) (Rev A)',
        _NO_INTRO_REQUIRED_FIELDS | {
            'version',
        },
    ),
    (
        'Legend of No-Intro, The (Japan) (v1.01)',
        _NO_INTRO_REQUIRED_FIELDS | {
            'version',
        },
    ),
    (
        '[BIOS] ColecoVision (USA, Europe)',
        _NO_INTRO_REQUIRED_FIELDS | {
            'bios_image',
        },
    ),
    (
        'Legend of No-Intro, The (World) (Beta)',
        _NO_INTRO_REQUIRED_FIELDS | {
            'development_status',
        },
    ),
    (
        'Legend of No-Intro, The (World) (Proto2)',
        _NO_INTRO_REQUIRED_FIELDS | {
            'development_status',
        },
    ),
    (
        'Legend of No-Intro, The (World) (Rumble Version)',
        _NO_INTRO_REQUIRED_FIELDS | {
            'additional',
        },
    ),
    (
        'Legend of No-Intro, The (World) (Doritos Promo) (NP)',
        _NO_INTRO_REQUIRED_FIELDS | {
            'additional',
            'special1',
        },
    ),
    (
        'Legend of No-Intro, The (World) (Rumble Version) (ST) (NP)',
        _NO_INTRO_REQUIRED_FIELDS | {
            'additional',
            'special1',
            'special2',
        },
    ),
    (
        'Legend of No-Intro, The (World) (Unl)',
        _NO_INTRO_REQUIRED_FIELDS | {
            'unlicensed',
        },
    ),
    (
        'Legend of No-Intro, The (World) (Rumble Version) (Unl) [b]',
        _NO_INTRO_REQUIRED_FIELDS | {
            'additional',
            'unlicensed',
            'bad_dump',
        },
    ),
    (
        'Legend of No-Intro, The (World) [b]',
        _NO_INTRO_REQUIRED_FIELDS | {
            'bad_dump',
        },
    ),
))
def test_valid_no_intro_names(n: str, f: set[str]) -> None:
    '''Test parsing of valid No-Intro names.'''
    info = NoIntroInfo(n)

    assert len(info) == len(f | _NO_INTRO_FIXED_FIELDS)

    for field in _NO_INTRO_FIXED_FIELDS:
        assert field in info

    for field in f:
        assert field in info
        assert info[field], f'Field {field} is not valid'


def test_no_intro_additional_and_special_tags() -> None:
    '''Optional additional and special tags MUST be captured left-to-right without swallowing `(Unl)`.'''
    single = NoIntroInfo('Legend of No-Intro, The (USA) (Virtual Console)')
    assert single['additional'] == 'Virtual Console'
    assert 'special1' not in single
    assert 'special2' not in single
    assert single['unlicensed'] is False

    two = NoIntroInfo('Legend of No-Intro, The (USA) (Rumble Version) (NP) (Unl)')
    assert two['additional'] == 'Rumble Version'
    assert two['special1'] == 'NP'
    assert 'special2' not in two
    assert two['unlicensed'] is True

    three = NoIntroInfo('Legend of No-Intro, The (USA) (Rumble Version) (ST) (NP) (Unl) [b]')
    assert three['additional'] == 'Rumble Version'
    assert three['special1'] == 'ST'
    assert three['special2'] == 'NP'
    assert three['unlicensed'] is True
    assert three['bad_dump'] is True


@pytest.mark.parametrize('name', (
    'Legend of No-Intro, The (World) trailing',
    'Legend of No-Intro, The (World) [c]',
    'Legend of No-Intro, The (World) (One) (Two) (Three) (Four)',
    'Legend of No-Intro, The (World) (Unl) (Extra)',
))
def test_invalid_no_intro_names(name: str) -> None:
    '''Names with unparsed trailing text or more than three free-text tags MUST raise ValueError.'''
    with pytest.raises(ValueError, match='Name does not match required format'):
        NoIntroInfo(name)
