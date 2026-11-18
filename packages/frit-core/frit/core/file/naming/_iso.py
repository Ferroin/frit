# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Two-letter ISO country and language codes, as listed by pycountry.

   pycountry builds an object for every entry of a database the first time it is used, which for the roughly
   8000 ISO 639-3 languages takes far longer than the naming modules can afford at import time, when only the
   codes are needed. The codes are therefore read directly from the JSON databases pycountry ships, in the same
   order pycountry lists them.'''

import json

from pathlib import Path
from typing import TYPE_CHECKING

import pycountry

if TYPE_CHECKING:
    from typing import Final


def _alpha_2(standard: str) -> tuple[str, ...]:
    '''Return the two-letter codes of the entries of a pycountry database that have one, in order.'''
    entries = json.loads((Path(pycountry.DATABASE_DIR) / f'iso{standard}.json').read_bytes())[standard]
    return tuple(entry['alpha_2'] for entry in entries if 'alpha_2' in entry)


#: Two-letter (ISO 639-1) codes of the languages in ISO 639-3.
LANGUAGES: Final = _alpha_2('639-3')
#: Two-letter codes of the countries in ISO 3166-1.
COUNTRIES: Final = _alpha_2('3166-1')
#: Two-letter codes of the former countries in ISO 3166-3.
HISTORIC_COUNTRIES: Final = _alpha_2('3166-3')

__all__: Final = (
    'COUNTRIES',
    'HISTORIC_COUNTRIES',
    'LANGUAGES',
)
