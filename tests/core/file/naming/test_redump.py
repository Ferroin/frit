# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.file.naming.redump.

   Disc numbering follows the Redump General Guide:
   https://wiki.redump.info/General_Moderation_Guide#Disc_number
   Undocumented mastering-code syntax is tested as a compatibility behavior.
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.file.naming.redump',
    'pytest',
    'typing',
)

from typing import TYPE_CHECKING

import pytest

from frit.core.file.naming.redump import ReDumpInfo

if TYPE_CHECKING:
    from typing import Final

_REDUMP_FIXED_FIELDS: Final = {
    'region',
    'language',
    'mastering_codes',
}
_REDUMP_REQUIRED_FIELDS: Final = {
    'title',
    'region',
}


@pytest.mark.parametrize('n, f', (
    (
        'Legend of ReDump, The (World)',
        _REDUMP_REQUIRED_FIELDS,
    ),
    (
        'Legend of ReDump, The (Europe)',
        _REDUMP_REQUIRED_FIELDS,
    ),
    (
        'Legend of ReDump, The (Japan)',
        _REDUMP_REQUIRED_FIELDS,
    ),
    (
        'Legend of ReDump, The (USA)',
        _REDUMP_REQUIRED_FIELDS,
    ),
    (
        'Legend of ReDump, The (Asia)',
        _REDUMP_REQUIRED_FIELDS,
    ),
    (
        'Legend of ReDump, The (USA, Europe)',
        _REDUMP_REQUIRED_FIELDS,
    ),
    (
        'Legend of ReDump, The (Sweden)',
        _REDUMP_REQUIRED_FIELDS,
    ),
    (
        'Legend of ReDump, The (Japan) (En)',
        _REDUMP_REQUIRED_FIELDS | {
            'language',
        },
    ),
    (
        'Legend of ReDump, The (Japan) (En,Ja)',
        _REDUMP_REQUIRED_FIELDS | {
            'language',
        },
    ),
    (
        'Legend of ReDump, The (Europe) (En,De,Es,Fr,It)',
        _REDUMP_REQUIRED_FIELDS | {
            'language',
        },
    ),
    (
        'Legend of ReDump, The (World) (Disc 1)',
        _REDUMP_REQUIRED_FIELDS | {
            'disc_index',
        },
    ),
    (
        'Legend of ReDump, The (World) (Disc 2)',
        _REDUMP_REQUIRED_FIELDS | {
            'disc_index',
        },
    ),
    (
        'Legend of ReDump, The (World) (Disc 01)',
        _REDUMP_REQUIRED_FIELDS | {
            'disc_index',
        },
    ),
    (
        'Legend of ReDump, The (World) (Disc 10)',
        _REDUMP_REQUIRED_FIELDS | {
            'disc_index',
        },
    ),
    (
        'Legend of ReDump, The (Japan) (Rev 1)',
        _REDUMP_REQUIRED_FIELDS | {
            'version',
        },
    ),
    (
        'Legend of ReDump, The (Japan) (Rev A)',
        _REDUMP_REQUIRED_FIELDS | {
            'version',
        },
    ),
    (
        'Legend of ReDump, The (Japan) (v1.01)',
        _REDUMP_REQUIRED_FIELDS | {
            'version',
        },
    ),
    (
        'Legend of ReDump, The (World) (Disc 2) (Bonus Disc)',
        _REDUMP_REQUIRED_FIELDS | {
            'disc_index',
            'supplementary_title',
        },
    ),
    (
        'Legend of Redump, The (World) (1M)',
        _REDUMP_REQUIRED_FIELDS | {
            'mastering_codes',
        },
    ),
    (
        'Legend of ReDump, The (World) (Disc 2) (Bonus Disc) (11S)',
        _REDUMP_REQUIRED_FIELDS | {
            'disc_index',
            'supplementary_title',
            'mastering_codes',
        },
    ),
    (
        'Legend of ReDump, The (World) (2B, 3B, 5B)',
        _REDUMP_REQUIRED_FIELDS | {
            'mastering_codes',
        },
    ),
))
def test_valid_redump_names(n: str, f: set[str]) -> None:
    '''Test parsing of valid ReDump names.'''
    info = ReDumpInfo(n)

    assert len(info) == len(f | _REDUMP_FIXED_FIELDS)

    for field in _REDUMP_FIXED_FIELDS:
        assert field in info

    for field in f:
        assert field in info
        assert info[field], f'Field {field} is not valid'
