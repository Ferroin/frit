# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Container class for bzip2-compressed files.'''

from __future__ import annotations

import bz2

from .base import SimpleCompressed


class BZip2(
    SimpleCompressed,
    name='BZip2 compressed file',
    id='bzip2',
    aliases=frozenset({
        'bz',
    }),
    file_extensions=frozenset({
        '.bz',
    }),
    module=bz2,
):
    '''Container class for handling of GZip compressed files.'''
