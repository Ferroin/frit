# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: LGPL-2.1-or-later

'''Read and write archives using the official 7-Zip archive engine.'''

from typing import Final

lazy from ._metadata import Member, WriteMember
lazy from ._volumes import open_source
lazy from ._seven_zip import ArchiveError, ChecksumError, extract, members, write

__all__: Final = ('ArchiveError', 'ChecksumError', 'Member', 'WriteMember', 'extract', 'members', 'open_source', 'write')
