# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: ISC

'''Read LHA, LArc, and PMarc archives using lhasa.'''

from typing import Final

lazy from ._lhasa import ArchiveError, extract, is_archive, members, read_prefixes

__all__: Final = ('ArchiveError', 'extract', 'is_archive', 'members', 'read_prefixes')
