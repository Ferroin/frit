# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Native parsing of XML and FDAT DAT entries.'''

from typing import Final

lazy from ._dat import DatFDATError, DatXMLError, parse_fdat, parse_xml

__all__: Final = (
    'DatFDATError',
    'DatXMLError',
    'parse_fdat',
    'parse_xml',
)
