# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.file.naming.tosec.

   Examples follow the Single Image Sets sections of the published TOSEC Naming Convention:
   https://www.tosecdev.org/tosec-naming-convention
'''

from typing import TYPE_CHECKING

import pytest

lazy from frit.core.file.naming.tosec import TOSECInfo

if TYPE_CHECKING:
    from typing import Final

_TOSEC_FIXED_FIELDS: Final = {
    'country',
    'language',
    'cracked',
    'fixed',
    'hacked',
    'modified',
    'pirated',
    'trained',
    'translated',
    'overdump',
    'underdump',
    'virus',
    'bad_dump',
    'alternate',
    'verified_dump',
}
_TOSEC_REQUIRED_FIELDS: Final = {
    'title',
    'date',
    'publisher',
}


@pytest.mark.parametrize('n, f', (
    (
        'Legend of TOSEC, The (1986)(Devstudio)',
        _TOSEC_REQUIRED_FIELDS,
    ),
    (
        'Legend of TOSEC, The v1.0 (1986)(Devstudio)',
        _TOSEC_REQUIRED_FIELDS | {
            'version',
        },
    ),
    (
        'Legend of TOSEC, The v1.03b (1986)(Devstudio)',
        _TOSEC_REQUIRED_FIELDS | {
            'version',
        },
    ),
    (
        'Legend of TOSEC, The Rev 1 (1986)(Devstudio)',
        _TOSEC_REQUIRED_FIELDS | {
            'version',
        },
    ),
    (
        'Legend of TOSEC, The v20000101 (1986)(Devstudio)',
        _TOSEC_REQUIRED_FIELDS | {
            'version',
        },
    ),
    (
        'Legend of TOSEC, The (demo) (1986)(Devstudio)',
        _TOSEC_REQUIRED_FIELDS | {
            'demo',
        },
    ),
    (
        'Legend of TOSEC, The (19xx)(Devstudio)',
        _TOSEC_REQUIRED_FIELDS,
    ),
    (
        'Legend of TOSEC, The (200x)(Devstudio)',
        _TOSEC_REQUIRED_FIELDS,
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)',
        _TOSEC_REQUIRED_FIELDS,
    ),
    (
        'Legend of TOSEC, The (199x)(Devstudio)',
        _TOSEC_REQUIRED_FIELDS,
    ),
    (
        'Legend of TOSEC, The (2001-01)(Devstudio)',
        _TOSEC_REQUIRED_FIELDS,
    ),
    (
        'Legend of TOSEC, The (1986-06-21)(Devstudio)',
        _TOSEC_REQUIRED_FIELDS,
    ),
    (
        'Legend of TOSEC, The (19xx-12)(Devstudio)',
        _TOSEC_REQUIRED_FIELDS,
    ),
    (
        'Legend of TOSEC, The (19xx-12-25)(Devstudio)',
        _TOSEC_REQUIRED_FIELDS,
    ),
    (
        'Legend of TOSEC, The (19xx-12-2x)(Devstudio)',
        _TOSEC_REQUIRED_FIELDS,
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)',
        _TOSEC_REQUIRED_FIELDS,
    ),
    (
        'Legend of TOSEC, The (1986)(-)',
        _TOSEC_REQUIRED_FIELDS,
    ),
    (
        'Legend of TOSEC, The (1986)(Ultrafast Software)',
        _TOSEC_REQUIRED_FIELDS,
    ),
    (
        'Legend of TOSEC, The (1987)(U.S. Gold)',
        _TOSEC_REQUIRED_FIELDS,
    ),
    (
        'Legend of TOSEC, The (1988)(Delphine - U.S. Gold)',
        _TOSEC_REQUIRED_FIELDS,
    ),
    (
        'Legend of TOSEC, The (2001)(Smith, Robert)',
        _TOSEC_REQUIRED_FIELDS,
    ),
    (
        'Legend of TOSEC, The (2001)(Smith, R.)',
        _TOSEC_REQUIRED_FIELDS,
    ),
    (
        'Legend of TOSEC, The (2001)(Smith, R. - White, P.S.)',
        _TOSEC_REQUIRED_FIELDS,
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(A500)',
        _TOSEC_REQUIRED_FIELDS | {
            'system',
        },
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(PAL)',
        _TOSEC_REQUIRED_FIELDS | {
            'video',
        },
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(NTSC)',
        _TOSEC_REQUIRED_FIELDS | {
            'video',
        },
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(US)',
        _TOSEC_REQUIRED_FIELDS | {
            'country',
        },
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(JP)',
        _TOSEC_REQUIRED_FIELDS | {
            'country',
        },
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(DE)',
        _TOSEC_REQUIRED_FIELDS | {
            'country',
        },
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(EU)',
        _TOSEC_REQUIRED_FIELDS | {
            'country',
        },
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(DE-FR)',
        _TOSEC_REQUIRED_FIELDS | {
            'country',
        },
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(pt)',
        _TOSEC_REQUIRED_FIELDS | {
            'language',
        },
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(JP)(en)',
        _TOSEC_REQUIRED_FIELDS | {
            'country',
            'language',
        },
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(en-fr)',
        _TOSEC_REQUIRED_FIELDS | {
            'language',
        },
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(es-de)',
        _TOSEC_REQUIRED_FIELDS | {
            'language',
        },
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(M3)',
        _TOSEC_REQUIRED_FIELDS | {
            'language',
        },
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(M4)',
        _TOSEC_REQUIRED_FIELDS | {
            'language',
        },
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(PD)',
        _TOSEC_REQUIRED_FIELDS | {
            'copyright_status',
        },
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(FR)(SW)',
        _TOSEC_REQUIRED_FIELDS | {
            'country',
            'copyright_status',
        },
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(US)(beta)',
        _TOSEC_REQUIRED_FIELDS | {
            'country',
            'development_status',
        },
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(US)(proto)',
        _TOSEC_REQUIRED_FIELDS | {
            'country',
            'development_status',
        },
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(US)(File 1 of 2)',
        _TOSEC_REQUIRED_FIELDS | {
            'country',
            'media',
        },
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(US)(File 2 of 2)',
        _TOSEC_REQUIRED_FIELDS | {
            'country',
            'media',
        },
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(US)(Disc 1 of 6)',
        _TOSEC_REQUIRED_FIELDS | {
            'country',
            'media',
        },
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(US)(Disk 06 of 13)',
        _TOSEC_REQUIRED_FIELDS | {
            'country',
            'media',
        },
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(US)(Side A)',
        _TOSEC_REQUIRED_FIELDS | {
            'country',
            'media',
        },
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(US)(Side B)',
        _TOSEC_REQUIRED_FIELDS | {
            'country',
            'media',
        },
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(US)(Tape 2 of 2 Side B)',
        _TOSEC_REQUIRED_FIELDS | {
            'country',
            'media',
        },
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(US)(Side 1 of 2)',
        _TOSEC_REQUIRED_FIELDS | {
            'country',
            'media',
        },
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(US)(Part 1-2 of 3)',
        _TOSEC_REQUIRED_FIELDS | {
            'country',
            'media',
        },
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(Disk 3 of 3)(Character Disk)',
        _TOSEC_REQUIRED_FIELDS | {
            'media',
            'label',
        },
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(US)(Disk 1 of 2)(Program)',
        _TOSEC_REQUIRED_FIELDS | {
            'country',
            'media',
            'label',
        },
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(US)(Disk 2 of 2)(Data)',
        _TOSEC_REQUIRED_FIELDS | {
            'country',
            'media',
            'label',
        },
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(US)(Disk 2 of 2)(Disk B)',
        _TOSEC_REQUIRED_FIELDS | {
            'country',
            'media',
            'label',
        },
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(US)(Bonus Disc)',
        _TOSEC_REQUIRED_FIELDS | {
            'country',
            'label',
        },
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(US)[a]',
        _TOSEC_REQUIRED_FIELDS | {
            'country',
            'alternate',
        },
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(US)[a2]',
        _TOSEC_REQUIRED_FIELDS | {
            'country',
            'alternate',
        },
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(US)[a3]',
        _TOSEC_REQUIRED_FIELDS | {
            'country',
            'alternate',
        },
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(US)[a4]',
        _TOSEC_REQUIRED_FIELDS | {
            'country',
            'alternate',
        },
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(US)[b]',
        _TOSEC_REQUIRED_FIELDS | {
            'country',
            'bad_dump',
        },
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(US)[b2]',
        _TOSEC_REQUIRED_FIELDS | {
            'country',
            'bad_dump',
        },
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(US)[b3]',
        _TOSEC_REQUIRED_FIELDS | {
            'country',
            'bad_dump',
        },
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(US)[cr]',
        _TOSEC_REQUIRED_FIELDS | {
            'country',
            'cracked',
        },
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(US)[cr2]',
        _TOSEC_REQUIRED_FIELDS | {
            'country',
            'cracked',
        },
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(US)[cr TRSi]',
        _TOSEC_REQUIRED_FIELDS | {
            'country',
            'cracked',
        },
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(US)[f]',
        _TOSEC_REQUIRED_FIELDS | {
            'country',
            'fixed',
        },
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(US)[f NTSC]',
        _TOSEC_REQUIRED_FIELDS | {
            'country',
            'fixed',
        },
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(US)[h]',
        _TOSEC_REQUIRED_FIELDS | {
            'country',
            'hacked',
        },
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(US)[h Fairlight]',
        _TOSEC_REQUIRED_FIELDS | {
            'country',
            'hacked',
        },
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(US)[h PDX - TRSi]',
        _TOSEC_REQUIRED_FIELDS | {
            'country',
            'hacked',
        },
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(US)[m]',
        _TOSEC_REQUIRED_FIELDS | {
            'country',
            'modified',
        },
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(US)[m save game]',
        _TOSEC_REQUIRED_FIELDS | {
            'country',
            'modified',
        },
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(US)[o]',
        _TOSEC_REQUIRED_FIELDS | {
            'country',
            'overdump',
        },
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(US)[o1]',
        _TOSEC_REQUIRED_FIELDS | {
            'country',
            'overdump',
        },
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(US)[o2]',
        _TOSEC_REQUIRED_FIELDS | {
            'country',
            'overdump',
        },
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(US)[p]',
        _TOSEC_REQUIRED_FIELDS | {
            'country',
            'pirated',
        },
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(US)[t]',
        _TOSEC_REQUIRED_FIELDS | {
            'country',
            'trained',
        },
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(US)[tr de-partial someguy]',
        _TOSEC_REQUIRED_FIELDS | {
            'country',
            'translated',
        },
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(US)[tr fr]',
        _TOSEC_REQUIRED_FIELDS | {
            'country',
            'translated',
        },
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(US)[u]',
        _TOSEC_REQUIRED_FIELDS | {
            'country',
            'underdump',
        },
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(US)[v]',
        _TOSEC_REQUIRED_FIELDS | {
            'country',
            'virus',
        },
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(US)[!]',
        _TOSEC_REQUIRED_FIELDS | {
            'country',
            'verified_dump',
        },
    ),
    (
        'Legend of TOSEC, The (2001-10)(Devstudio)',
        _TOSEC_REQUIRED_FIELDS,
    ),
    (
        'Legend of TOSEC, The (1986-10-10)(Devstudio)',
        _TOSEC_REQUIRED_FIELDS,
    ),
    (
        'Legend of TOSEC, The (1986-10-20)(Devstudio)',
        _TOSEC_REQUIRED_FIELDS,
    ),
    (
        'Legend of TOSEC, The (1986-10-30)(Devstudio)',
        _TOSEC_REQUIRED_FIELDS,
    ),
    (
        'Legend of TOSEC, The (1986-10-31)(Devstudio)',
        _TOSEC_REQUIRED_FIELDS,
    ),
    (
        'Legend of TOSEC, The (2000-01-0x)(Devstudio)',
        _TOSEC_REQUIRED_FIELDS,
    ),
    (
        'Legend of TOSEC, The (19xx-0x)(Devstudio)',
        _TOSEC_REQUIRED_FIELDS,
    ),
    (
        'Legend of TOSEC, The (19xx-1x)(Devstudio)',
        _TOSEC_REQUIRED_FIELDS,
    ),
    (
        'Legend of TOSEC, The (19xx-xx-xx)(Devstudio)',
        _TOSEC_REQUIRED_FIELDS,
    ),
    (
        'Legend of TOSEC, The (19xx-12-3x)(Devstudio)',
        _TOSEC_REQUIRED_FIELDS,
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(Osborne 1)',
        _TOSEC_REQUIRED_FIELDS | {
            'system',
        },
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(Osbourne 1)',
        _TOSEC_REQUIRED_FIELDS | {
            'system',
        },
    ),
    (
        'Legend of TOSEC, The (1986)(Devstudio)(US)[cr PDX][h TRSi]',
        _TOSEC_REQUIRED_FIELDS | {
            'country',
            'cracked',
            'hacked',
        },
    ),
))
def test_valid_tosec_names(n: str, f: set[str]) -> None:
    '''Test parsing of valid TOSEC names.'''
    info = TOSECInfo(n)

    assert len(info) == len(f | _TOSEC_FIXED_FIELDS)

    for field in _TOSEC_FIXED_FIELDS:
        assert field in info

    for field in f:
        assert field in info
        assert info[field], f'Field {field} is not valid'


def test_tosec_dates_and_osborne_system_tags() -> None:
    '''TOSEC date and Osborne system fields MUST preserve their exact parsed text.'''
    oct_info = TOSECInfo('Legend of TOSEC, The (1986-10-30)(Devstudio)(Osborne 1)')
    assert oct_info['date'] == '1986-10-30'
    assert oct_info['system'] == 'Osborne 1'

    legacy_info = TOSECInfo('Legend of TOSEC, The (2000-01-0x)(Devstudio)(Osbourne 1)')
    assert legacy_info['date'] == '2000-01-0x'
    assert legacy_info['system'] == 'Osbourne 1'


@pytest.mark.parametrize('name', (
    'Legend of TOSEC, The (1986-00)(Devstudio)',
    'Legend of TOSEC, The (1986-13)(Devstudio)',
    'Legend of TOSEC, The (1986-21)(Devstudio)',
    'Legend of TOSEC, The (1986-29)(Devstudio)',
    'Legend of TOSEC, The (1986-25)(Devstudio)',
    'Legend of TOSEC, The (1986-06-00)(Devstudio)',
    'Legend of TOSEC, The (1986-06-32)(Devstudio)',
    'Legend of TOSEC, The (1986-06-39)(Devstudio)',
    'Legend of TOSEC, The (1986)(Devstudio) trailing',
    'Legend of TOSEC, The (1986)(Devstudio)(Disk 1 of 2)(Program)(Extra)',
    'Legend of TOSEC, The (1986)(Devstudio)[!][extra]',
    'Legend of TOSEC, The (1986)(Devstudio) & Second Title (1986)(Devstudio) - [!]',
))
def test_invalid_tosec_names(name: str) -> None:
    '''Names with invalid month/day ranges or unparsed trailing text MUST raise ValueError.'''
    with pytest.raises(ValueError, match='Name does not match required format'):
        TOSECInfo(name)
