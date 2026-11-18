# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.file.naming._iso.'''

import pycountry

from frit.core.file.naming._iso import COUNTRIES, HISTORIC_COUNTRIES, LANGUAGES


def test_codes_match_pycountry() -> None:
    '''The codes MUST be exactly those pycountry lists, in the same order.'''
    assert LANGUAGES == tuple(x.alpha_2 for x in pycountry.languages if hasattr(x, 'alpha_2'))
    assert COUNTRIES == tuple(x.alpha_2 for x in pycountry.countries)
    assert HISTORIC_COUNTRIES == tuple(x.alpha_2 for x in pycountry.historic_countries)
    assert 'en' in LANGUAGES
    assert 'US' in COUNTRIES
