# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''File name parsing logic for frit.

   When `REGISTRY.parse_name()` is called without an explicit format, every registered format is tried and the match with the most parsed
   fields is used. Formats are tried in ascending priority order, and ties are resolved in favor of the format tried first. Redump has a
   lower priority value (20) than No-Intro and TOSEC (both the default of 50), so a name that is valid under both the Redump and No-Intro
   conventions and parses to the same number of fields under each, such as `Legend of No-Intro, The (USA)`, is reported as a Redump name.
   Callers that know the naming convention in use should pass it explicitly as the `fmt` argument.'''

__lazy_modules__: Final = (
    'frit.core.file.naming._base',
    'typing',
)

from typing import Final

from . import nointro, redump, tosec
from ._base import _REGISTRY as REGISTRY

__all__: Final = (
    'REGISTRY',
    'nointro',
    'redump',
    'tosec',
)
