# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Native helpers for Dolphin disc image formats.'''

from typing import Final

lazy from ._dolphin import (
    CryptoError,
    DecodeError,
    crypto_implementations,
    deconstruct_wii_sectors,
    decrypt_nfs_blocks,
    decrypt_wii_sectors,
    pack_rvz,
    reconstruct_wii_sectors,
    unpack_purge,
    unpack_rvz,
)

__all__: Final = (
    'CryptoError',
    'DecodeError',
    'crypto_implementations',
    'deconstruct_wii_sectors',
    'decrypt_nfs_blocks',
    'decrypt_wii_sectors',
    'pack_rvz',
    'reconstruct_wii_sectors',
    'unpack_purge',
    'unpack_rvz',
)
