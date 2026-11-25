# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Native helpers for Error Code Modeler v1 images.'''

from typing import Final

lazy from ._ecm import decode_batch

__all__: Final = ('decode_batch',)
