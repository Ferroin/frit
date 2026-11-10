# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Parsing code for filenames conforming to the TOSEC Naming Convention.

   This covers almost the entirety of version five of the TOSEC Naming Convention, with the following caveats:

   - Instead of limiting country codes to those officially listed in the standard, all ISO 3166-1 _and_ ISO 3166-3
     codes are accepted (as well as the special EU code that TOSEC uses for Europe).
   - Instead of limiting language codes to those officially listed in the standard, all ISO 639-1 language codes
     are accepted.
   - Date processing is relatively naive and will also match a number of invalid date formats.
   - Multi Image Sets are not supported, only the first image of the set will have its flags parsed.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.file.naming._base',
    'frit.core.types.frozen',
    'pycountry',
    're',
    'typing',
)

import re

from typing import Final, Self, cast

import pycountry

from ._base import NameInfo, NameInfoValue
from ...types.frozen import frozendict

TOSEC_VIDEO_TAGS: Final = (
    'CGA',
    'EGA',
    'HGC',
    'MCGA',
    'MDA',
    'NTSC',
    'NTSC-PAL',
    'PAL',
    'PAL-60',
    'PAL-NTSC',
    'SVGA',
    'VGA',
    'XGA',
)
TOSEC_SYSTEM_TAGS: Final = (
    '\\+2',
    '\\+2a',
    '\\+3',
    '130XE',
    'A1000',
    'A1200',
    'A1200-A4000',
    'A2000',
    'A2000-A3000',
    'A2024',
    'A2500-A3000UX',
    'A3000',
    'A4000',
    'A4000T',
    'A500',
    'A500\\+',
    'A500-A1000-A2000',
    'A500-A1000-A2000-CDTV',
    'A500-A1200',
    'A500-A1200-A2000-A4000',
    'A500-A2000',
    'A500-A600-A2000',
    'A570',
    'A600',
    'A600HD',
    'AGA',
    'AGA-CD32',
    'Aladdin Deck Enhancer',
    'CD32',
    'CDTV',
    'Computrainer',
    'Doctor PC Jr\\.',
    'ECS',
    'ECS-AGA',
    'Executive',
    'Mega ST',
    'Mega-STE',
    'OCS',
    'OCS-AGA',
    'ORCH80',
    'Osbourne 1',
    'PIANO90',
    'PlayChoice-10',
    'Plus4',
    'Primo-A',
    'Primo-A64',
    'Primo-B',
    'Primo-B64',
    'Pro-Primo',
    'ST',
    'STE',
    'STE-Falcon',
    'TT',
    'TURBO-R GT',
    'TURBO-R ST',
    'VS DualSystem',
    'VS UniSystem',
)
TOSEC_COUNTRY_TAGS: Final = frozenset({
    x.alpha_2 for x in pycountry.countries
} | {
    x.alpha_2 for x in pycountry.historic_countries
} | {
    'EU',
})
TOSEC_LANGUAGE_TAGS: Final = tuple(x.alpha_2 for x in pycountry.languages if hasattr(x, 'alpha_2'))
TOSEC_COPYRIGHT_TAGS: Final = frozendict({
    'CW': 'Cardware',
    'CW-R': 'Cardware, Registered',
    'FW': 'Freeware',
    'GW': 'Giftware',
    'GW-R': 'Giftware, Registered',
    'LW': 'Licenceware',
    'PD': 'Public Domain',
    'SW': 'Shareware',
    'SW-R': 'Shareware, Registered',
})
TOSEC_FLAGS: Final = frozendict({
    'cr': 'cracked',
    'f': 'fixed',
    'h': 'hacked',
    'm': 'modified',
    'p': 'pirated',
    't': 'trained',
    'tr': 'translated',
    'o': 'overdump',
    'u': 'underdump',
    'v': 'virus',
    'b': 'bad_dump',
    'a': 'alternate',
    '!': 'verified_dump',
})

VALID_CHARACTERS: Final = r'[^/\\?:*"<>|]'
_COUNTRY_REGEX: Final = '|'.join(TOSEC_COUNTRY_TAGS)
_LANG_REGEX: Final = '|'.join(TOSEC_LANGUAGE_TAGS)
TOSEC_REGEX: Final = re.compile(
    f'^(?P<title>{VALID_CHARACTERS}+?)' +                                                          # ROM title
    r'(?: (?P<version>Rev [0-9a-zA-Z]+|v[0-9]+\.[0-9]+[a-z]?|v[1-9][0-9]*))?' +                    # ROM version
    r'(?: \((?P<demo>demo(?:-(?:kiosk|playable|rolling|slideshow))?)\))?' +                        # Demo flag
    r'(?: \((?P<date>[1-9][0-9][0-9x][0-9x](?:-[0-2][1-9])?(?:-[0-3][1-9x])?)\))' +                # Date
    f'\\((?P<publisher>{VALID_CHARACTERS}+?)\\)' +                                                 # Publisher
    f'(?:\\((?P<system>{"|".join(TOSEC_SYSTEM_TAGS)})\\))?' +                                      # System tag
    f'(?:\\((?P<video>{"|".join(TOSEC_VIDEO_TAGS)})\\))?' +                                        # Video flag
    f'(?:\\((?P<country>(?:{_COUNTRY_REGEX})(?:-(?:{_COUNTRY_REGEX}))*)\\))?' +                    # Country tag
    f'(?:\\((?P<language>(?:{_LANG_REGEX})(?:-(?:{_LANG_REGEX}))?|M[0-9]+)\\))?' +                 # Language tag
    f'(?:\\((?P<copyright_status>{"|".join(TOSEC_COPYRIGHT_TAGS.keys())})\\))?' +                  # Copyright status tag
    r'(?:\((?P<development_status>alpha|beta|preview|pre-release|proto)\))?' +                     # Development status tag
    f'(?:\\((?P<media>(?:Dis[ck]|File|Part|Side|Tape) {VALID_CHARACTERS}*?)\\))?' +                # Media flag
    f'(?:\\((?P<label>{VALID_CHARACTERS}+?)\\))?' +                                                # Media label
    f'(?:\\[(?P<cracked>cr(?:[1-9][0-9]*)?(?: {VALID_CHARACTERS}+?)?)\\])?' +                      # Cracked flag
    f'(?:\\[(?P<fixed>f(?:[1-9][0-9]*)?(?: {VALID_CHARACTERS}+?)?)\\])?' +                         # Fixed flag
    f'(?:\\[(?P<hacked>h(?:[1-9][0-9]*)?(?: {VALID_CHARACTERS}+?)?)\\])?' +                        # Hacked flag
    f'(?:\\[(?P<modified>m(?:[1-9][0-9]*)?(?: {VALID_CHARACTERS}+?)?)\\])?' +                      # Modified flag
    f'(?:\\[(?P<pirated>p(?:[1-9][0-9]*)?(?: {VALID_CHARACTERS}+?)?)\\])?' +                       # Pirated flag
    f'(?:\\[(?P<trained>t(?:[1-9][0-9]*)?(?: {VALID_CHARACTERS}+?)?)\\])?' +                       # Trained flag
    f'(?:\\[(?P<translated>tr(?:[1-9][0-9]*)?(?: (?:{_LANG_REGEX}){VALID_CHARACTERS}*?)?)\\])?' +  # Translated flag
    r'(?:\[(?P<overdump>o(?:[1-9][0-9]*)?)\])?' +                                                  # Overdump flag
    r'(?:\[(?P<underdump>u(?:[1-9][0-9]*)?)\])?' +                                                 # Underdump flag
    f'(?:\\[(?P<virus>v(?:[1-9][0-9]*)?(?: {VALID_CHARACTERS}+?)?)\\])?' +                         # Virus flag
    f'(?:\\[(?P<bad_dump>b(?:[1-9][0-9]*)?(?: {VALID_CHARACTERS}+?)?)\\])?' +                      # Bad dump flag
    f'(?:\\[(?P<alternate>a(?:[1-9][0-9]*)?(?: {VALID_CHARACTERS}+?)?)\\])?' +                     # Alternate version flag
    r'(?:\[(?P<verified_dump>!)\])?',                                                              # Verified dump flag
)


class TOSECInfo(
    NameInfo,
    id='tosec',
    regex=TOSEC_REGEX,
):
    '''Class for parsed values for a TOSEC formatted name.'''
    __slots__ = ()

    def _process_fields(self: Self, fields: dict[str, str]) -> dict[str, NameInfoValue]:
        ret = cast(dict[str, NameInfoValue], fields)

        if 'country' in fields:
            ret['country'] = tuple(fields['country'].split('-'))
        else:
            ret['country'] = tuple()

        if (lang := fields.get('language', None)) is not None:
            if lang.startswith('M'):
                ret['language'] = f'{lang[1:]} languages'
            else:
                ret['language'] = tuple(lang.split('-'))
        else:
            ret['language'] = tuple()

        for flag, name in TOSEC_FLAGS.items():
            if (value := fields.get(name, None)) is None:
                ret[name] = False
            else:
                parts = value.split(' ', maxsplit=1)

                if len(parts) == 1:
                    ret[name] = True
                else:
                    ret[name] = parts[1]

        return ret
