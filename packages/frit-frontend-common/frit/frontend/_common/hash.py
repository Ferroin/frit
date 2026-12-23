# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Whole-file hashes shared by the frontends.'''

from typing import TYPE_CHECKING

lazy from frit.core.rom.hash import hash_stream
lazy from frit.core.util import open_shared

if TYPE_CHECKING:
    from pathlib import Path


def hash_file(path: Path, algorithm: str) -> str:
    '''Return the lowercase hexadecimal digest of the file bytes.'''
    with open_shared(path) as stream:
        return hash_stream(stream, algorithm)
