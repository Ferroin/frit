# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Native parsing of XML DAT entries.'''

from typing import Final

lazy from ._dat import DatXMLError, parse_xml

__all__: Final = (
    'DatXMLError',
    'parse_xml',
)
