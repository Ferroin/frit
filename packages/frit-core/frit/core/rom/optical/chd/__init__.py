# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Read MAME CHD (Compressed Hunks of Data) files and write V5 CHDs.

   Python implements the reader and writer. The optional Rust extension
   accelerates hunk decompression, map decoding, and V5 writing.
'''

from typing import TYPE_CHECKING

lazy from .file import CHDError

if TYPE_CHECKING:
    from typing import Final

__all__: Final = (
    'CHDError',
)
