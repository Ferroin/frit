# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Native codecs for FRIT binary structures.'''

from typing import Final

# Import the extension immediately so callers can detect an unavailable binary.
from ._struct import byte_order_transform, pack_compound, unpack_beats_integer, unpack_compound

__all__: Final = ('byte_order_transform', 'pack_compound', 'unpack_beats_integer', 'unpack_compound')
