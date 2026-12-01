# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Parsing code for filenames conforming to the TOSEC Naming Convention.

   This covers almost the entirety of version five of the TOSEC Naming Convention, with the following caveats:

   - Instead of limiting country codes to those officially listed in the standard, all ISO 3166-1 _and_ ISO 3166-3
     codes are accepted (as well as the special EU code that TOSEC uses for Europe).
   - Instead of limiting language codes to those officially listed in the standard, all ISO 639-1 language codes
     are accepted.
   - Date processing is pattern-based and will also match calendar-invalid dates such as February 30.
   - Multi Image Sets are not supported; names with trailing global flags do not match, and other multi-image names leave
     earlier entries in `title` and parse only the last image's fields.'''

import re

lazy from typing import Final, Self, cast

from ._base import NameInfo, NameInfoValue
from ._iso import COUNTRIES, HISTORIC_COUNTRIES, LANGUAGES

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
    'Osborne 1',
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
TOSEC_COUNTRY_TAGS: Final = frozenset({*COUNTRIES, *HISTORIC_COUNTRIES, 'EU'})
TOSEC_LANGUAGE_TAGS: Final = LANGUAGES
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
_PAREN_CHARS: Final = r'[^/\\?:*"<>|()]'
_BRACKET_CHARS: Final = r'[^/\\?:*"<>|\[\]]'
_DATE_REGEX: Final = r'[1-9][0-9][0-9x][0-9x](?:-(?:0[1-9x]|1[0-2x]|xx)(?:-(?:0[1-9x]|[12][0-9x]|3[01x]|xx))?)?'
_COUNTRY_REGEX: Final = '|'.join(TOSEC_COUNTRY_TAGS)
_LANG_REGEX: Final = '|'.join(TOSEC_LANGUAGE_TAGS)
TOSEC_REGEX: Final = re.compile(
    f'^(?P<title>{VALID_CHARACTERS}+?)' +                                                         # ROM title
    r'(?: (?P<version>Rev [0-9a-zA-Z]+|v[0-9]+\.[0-9]+[a-z]?|v[1-9][0-9]*))?' +                   # ROM version
    r'(?: \((?P<demo>demo(?:-(?:kiosk|playable|rolling|slideshow))?)\))?' +                       # Demo flag
    f'(?: \\((?P<date>{_DATE_REGEX})\\))' +                                                       # Date
    f'\\((?P<publisher>{_PAREN_CHARS}+)\\)' +                                                     # Publisher
    f'(?:\\((?P<system>{"|".join(TOSEC_SYSTEM_TAGS)})\\))?' +                                     # System tag
    f'(?:\\((?P<video>{"|".join(TOSEC_VIDEO_TAGS)})\\))?' +                                       # Video flag
    f'(?:\\((?P<country>(?:{_COUNTRY_REGEX})(?:-(?:{_COUNTRY_REGEX}))*)\\))?' +                   # Country tag
    f'(?:\\((?P<language>(?:{_LANG_REGEX})(?:-(?:{_LANG_REGEX}))?|M[0-9]+)\\))?' +                # Language tag
    f'(?:\\((?P<copyright_status>{"|".join(TOSEC_COPYRIGHT_TAGS.keys())})\\))?' +                 # Copyright status tag
    r'(?:\((?P<development_status>alpha|beta|preview|pre-release|proto)\))?' +                    # Development status tag
    f'(?:\\((?P<media>(?:Dis[ck]|File|Part|Side|Tape) {_PAREN_CHARS}*)\\))?' +                    # Media flag
    f'(?:\\((?P<label>{_PAREN_CHARS}+)\\))?' +                                                    # Media label
    f'(?:\\[(?P<cracked>cr(?:[1-9][0-9]*)?(?: {_BRACKET_CHARS}+)?)\\])?' +                        # Cracked flag
    f'(?:\\[(?P<fixed>f(?:[1-9][0-9]*)?(?: {_BRACKET_CHARS}+)?)\\])?' +                           # Fixed flag
    f'(?:\\[(?P<hacked>h(?:[1-9][0-9]*)?(?: {_BRACKET_CHARS}+)?)\\])?' +                          # Hacked flag
    f'(?:\\[(?P<modified>m(?:[1-9][0-9]*)?(?: {_BRACKET_CHARS}+)?)\\])?' +                        # Modified flag
    f'(?:\\[(?P<pirated>p(?:[1-9][0-9]*)?(?: {_BRACKET_CHARS}+)?)\\])?' +                         # Pirated flag
    f'(?:\\[(?P<trained>t(?:[1-9][0-9]*)?(?: {_BRACKET_CHARS}+)?)\\])?' +                         # Trained flag
    f'(?:\\[(?P<translated>tr(?:[1-9][0-9]*)?(?: (?:{_LANG_REGEX}){_BRACKET_CHARS}*)?)\\])?' +    # Translated flag
    r'(?:\[(?P<overdump>o(?:[1-9][0-9]*)?)\])?' +                                                 # Overdump flag
    r'(?:\[(?P<underdump>u(?:[1-9][0-9]*)?)\])?' +                                                # Underdump flag
    f'(?:\\[(?P<virus>v(?:[1-9][0-9]*)?(?: {_BRACKET_CHARS}+)?)\\])?' +                           # Virus flag
    f'(?:\\[(?P<bad_dump>b(?:[1-9][0-9]*)?(?: {_BRACKET_CHARS}+)?)\\])?' +                        # Bad dump flag
    f'(?:\\[(?P<alternate>a(?:[1-9][0-9]*)?(?: {_BRACKET_CHARS}+)?)\\])?' +                       # Alternate version flag
    r'(?:\[(?P<verified_dump>!)\])?\Z',                                                           # Verified dump flag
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


FORMATS: Final = (TOSECInfo,)

__all__: Final = (
    'FORMATS',
    'TOSECInfo',
    'TOSEC_COPYRIGHT_TAGS',
    'TOSEC_COUNTRY_TAGS',
    'TOSEC_FLAGS',
    'TOSEC_LANGUAGE_TAGS',
    'TOSEC_REGEX',
    'TOSEC_SYSTEM_TAGS',
    'TOSEC_VIDEO_TAGS',
    'VALID_CHARACTERS',
)
