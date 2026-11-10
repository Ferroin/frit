# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Parsing code for filenames conforming to the No-Intro Naming Convention.

   This is based on the version of the No-Intro Naming Convention published on 2007-10-30, found at
   https://datomatic.no-intro.org/stuff/The%20Official%20No-Intro%20Convention%20(20071030).pdf online. It differs
   from that published standard in the following ways:

   - Sorting of regions and languages is not enforced.
   - Certain combinations of regions that are technically disallowed by the standard are accepted.
   - All ISO 639-1 language codes are accepted, not just those listed in the standard.
   - The optional numerical component of a development status flag may optionally be separated from the status
     name itself by a space (thus both "(Beta2)" and "(Beta 2)" are accepted). The PDF linked above does not include
     spaces in its examples, but other documentation and a vast majority of actual database entries do.
   - In the absence of an ‘Additional’ tag, the ‘Special’ tag will be parsed as an ‘Additional’
     tag. There is not actually any way to properly determine based on filename alone which case is intended
     if only one of these tags is present, and this behavior favors the more common case in the databases (the
     presence of an ‘Additional’ tag but not a ‘Special’ tag).'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.file.naming._base',
    'pycountry',
    're',
    'typing',
)

import re

from typing import Final, Self, cast

import pycountry

from ._base import NameInfo, NameInfoValue

NO_INTRO_REGION_TAGS: Final = (
    'World',
    'Japan',
    'USA',
    'Europe',
    'Asia',
    'Australia',
    'Brazil',
    'Canada',
    'China',
    'France',
    'Germany',
    'Hong Kong',
    'Italy',
    'Korea',
    'Netherlands',
    'Spain',
    'Sweden',
)

_NON_WORLD_REGIONS: Final = '|'.join(tuple(filter(lambda x: (x != 'World'), NO_INTRO_REGION_TAGS)))
REGION_REGEX: Final = f'(?: \\((?P<region>World|(?:{_NON_WORLD_REGIONS})(?:, (?:{_NON_WORLD_REGIONS}))*)\\))'

NO_INTRO_LANGUAGE_TAGS: Final = tuple(x.alpha_2.capitalize() for x in pycountry.languages if hasattr(x, 'alpha_2'))
_LANG_TAGS: Final = '|'.join(NO_INTRO_LANGUAGE_TAGS)
LANG_REGEX: Final = f'(?: \\((?P<language>(?:{_LANG_TAGS})(?:,(?:{_LANG_TAGS}))*)\\))?'

_VALID_CHARS: Final = r"[a-zA-Z0-9$!#%'+,-.;=@[\]^_{}~ ]"
NO_INTRO_REGEX: Final = re.compile(
    r'^(?:(?P<bios_image>\[BIOS\]) )?' +                                       # BIOS flag
    f'(?P<title>{_VALID_CHARS}+)' +                                            # Title
    REGION_REGEX +                                                             # Region tag
    LANG_REGEX +                                                               # Language tag
    r'(?: \((?P<version>Rev [A-Z0-9]|v[0-9]\.[0-9]{2})\))?' +                  # Revision tag
    r'(?: \((?P<development_status>(?:Beta|Proto|Sample)(?: ?[0-9]+)?)\))?' +  # Commercial status tag
    f'(?: \\((?P<additional>{_VALID_CHARS}+)\\))??' +                          # Additional tag
    f'(?: \\((?P<special1>{_VALID_CHARS}+)\\))??' +                            # Special tag 1
    f'(?: \\((?P<special2>{_VALID_CHARS}+)\\))??' +                            # Special tag 2
    r'(?: \((?P<unlicensed>Unl)\))?' +                                         # Unlicensed flag
    r'(?: (?P<bad_dump>\[b\]))?',                                              # Bad dump flag
)


class NoIntroInfo(
    NameInfo,
    id='no-intro',
    regex=NO_INTRO_REGEX,
):
    '''Class for parsed values from a No-Intro formatted name.'''
    __slots__ = ()

    def _process_fields(self: Self, fields: dict[str, str]) -> dict[str, NameInfoValue]:
        ret = cast(dict[str, NameInfoValue], fields)

        ret['bios_image'] = 'bios_image' in fields
        ret['unlicensed'] = 'unlicensed' in fields
        ret['bad_dump'] = 'bad_dump' in fields
        ret['region'] = tuple(fields['region'].split(', '))

        if 'language' in fields:
            ret['language'] = tuple(fields['language'].split(','))
        else:
            ret['language'] = tuple()

        if 'development_status' not in fields:
            ret['development_status'] = 'Production'

        return ret
