# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Container class for gzip-compressed files.'''

from __future__ import annotations

import gzip

from .base import SimpleCompressed


class GZip(
    SimpleCompressed,
    name='GZip compressed file',
    id='gzip',
    aliases=frozenset({
        'gz',
    }),
    file_extensions=frozenset({
        '.gz',
    }),
    module=gzip,
):
    '''Container class for handling of GZip compressed files.'''
