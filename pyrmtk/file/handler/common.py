# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Common types and definitions for pyrmtk.file.handler submodules.'''

from __future__ import annotations

import re

from pathlib import Path
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from collections.abc import Set

IGNORE_ARCHIVE_MEMBERS: Final = re.compile(
    r'''.*\.(?:
        (?:txt) |       # Various text files are common
        (?:nfo) |       # Common archive metadata format
        (?:[iub]ps) |   # Standard binary patch formats
        (?:xdelta)      # Less common binary patch format
        )''',
    re.VERBOSE | re.IGNORECASE,
)


def get_archive_path(path: Path, suffixes: Set[str]) -> tuple[str, str] | None:
    '''Split a canonical path for an archive file to the archive path and member path.'''
    name_parts = path.name.split('#')
    archive_name: str | None = None

    if len(name_parts) > 1:
        archive_index = -1

        for idx, part in enumerate(name_parts):
            for suffix in suffixes:
                if part.endswith(suffix.lower()):
                    archive_index = idx
                    break

        if archive_index > -1:
            archive_name = '#'.join(name_parts[0:archive_index + 1])
            rompath = '#'.join(name_parts[archive_index + 1:])
            return (archive_name, rompath)

    return None
