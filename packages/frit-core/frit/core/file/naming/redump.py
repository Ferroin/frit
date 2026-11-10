# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Parsing code for filenames conforming to Redump's naming conventions.

   Due to the apparent lack of a formal public specification for
   Redump’s naming conventions, they have been inferred by inspection
   of a subset of the titles in Redump’s database, and thus some names
   may not be matched correctly.'''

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

REDUMP_REGION_TAGS: Final = (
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

_NON_WORLD_REGIONS: Final = '|'.join(tuple(filter(lambda x: (x != 'World'), REDUMP_REGION_TAGS)))
REGION_REGEX: Final = f'(?: \\((?P<region>World|(?:{_NON_WORLD_REGIONS})(?:, (?:{_NON_WORLD_REGIONS}))*)\\))'

REDUMP_LANGUAGE_TAGS: Final = tuple(x.alpha_2.capitalize() for x in pycountry.languages if hasattr(x, 'alpha_2'))
_LANG_TAGS: Final = '|'.join(REDUMP_LANGUAGE_TAGS)
LANG_REGEX: Final = f'(?: \\((?P<language>(?:{_LANG_TAGS})(?:,(?:{_LANG_TAGS}))*)\\))?'
MASTERING_CODE_REGEX: Final = r'[1-9][0-9]*[A-Z](?:, [1-9][0-9]*[A-Z])*'

REDUMP_REGEX: Final = re.compile(
    r'^(?P<title>.+?)' +                                                                    # Title
    REGION_REGEX +                                                                          # Region tag
    LANG_REGEX +                                                                            # Language tag
    r'(?: \(Disc (?P<disc_index>0?[1-9]|[1-9][0-9]|[A-Z])\))?' +                            # Disc index
    r'(?: \((?P<version>Rev [A-Z0-9]|v[0-9]\.[0-9]{2})\))?' +                               # Revision tag
    f'(?(disc_index)(?: \\((?P<supplementary_title>(?!{MASTERING_CODE_REGEX}).+?)\\))?)' +  # Supplementary title
    f'(?: \\((?P<mastering_codes>){MASTERING_CODE_REGEX}\\))?',                             # Mastering code
)


class ReDumpInfo(
    NameInfo,
    id='redump',
    priority=20,
    regex=REDUMP_REGEX,
):
    '''Class for parsed values from a Redump formatted name.'''
    __slots__ = ()

    def _process_fields(self: Self, fields: dict[str, str]) -> dict[str, NameInfoValue]:
        ret = cast(dict[str, NameInfoValue], fields)

        ret['region'] = tuple(fields['region'].split(', '))

        if 'mastering_codes' in fields:
            ret['mastering_codes'] = tuple(fields['mastering_codes'].split(', '))
        else:
            ret['mastering_codes'] = tuple()

        if 'language' in fields:
            ret['language'] = tuple(fields['language'].split(','))
        else:
            ret['language'] = tuple()

        return ret
