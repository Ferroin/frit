# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.file.naming.nointro'''

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from frit.file.naming.nointro import NoIntroInfo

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
        'Legend of No-Intro, The (Japan) (En)',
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
        'Legend of No-Intro, The (Europe) (En,De,Es,Fr,It)',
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
        'Legend of No-Intro, The (World) (Proto 2)',
        _NO_INTRO_REQUIRED_FIELDS | {
            'development_status',
        },
    ),
    (
        'Legend of No-Intro, The (World) (Unl)',
        _NO_INTRO_REQUIRED_FIELDS | {
            'unlicensed',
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
