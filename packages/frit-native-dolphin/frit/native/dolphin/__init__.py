# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Native helpers for Dolphin disc image formats.'''

from typing import Final

lazy from ._dolphin import (CryptoError, DecodeError, decrypt_nfs_blocks, decrypt_wii_sectors, reconstruct_wii_sectors, unpack_purge,
                            unpack_rvz)

__all__: Final = (
    'CryptoError',
    'DecodeError',
    'decrypt_nfs_blocks',
    'decrypt_wii_sectors',
    'reconstruct_wii_sectors',
    'unpack_purge',
    'unpack_rvz',
)
