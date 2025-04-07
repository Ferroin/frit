# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Archive format handling code for PyRMTK.'''

from __future__ import annotations

import logging
import re

from pathlib import Path
from shutil import copyfileobj
from typing import TYPE_CHECKING, Final

import libarchive

from frozendict import frozendict

from ..exceptions import ROMFileException
from ..tempfile import SpooledChunkedTempFile

if TYPE_CHECKING:
    from ...types import ROBinaryFile

_logger: Final = logging.getLogger(__name__)

SUPPORTED_ARCHIVE_FORMATS: Final = frozenset({
    '.7z',
    '.zip',
    '.rar',
})

IGNORE_ARCHIVE_MEMBERS: Final = re.compile(
    r'''.*\.(?:
        (?:txt) |       # Various text files are common
        (?:nfo) |       # Common archive metadata format
        (?:[iub]ps) |   # Standard binary patch formats
        (?:xdelta)      # Less common binary patch format
        )''',
    re.VERBOSE | re.IGNORECASE,
)


def get_archive_fileobj(path: Path) -> tuple[Path, ROBinaryFile]:
    name_parts = path.name.split('#')
    archive_name: str | None = None

    if len(name_parts) > 1:
        archive_index = -1

        for idx, part in enumerate(name_parts):
            for suffix in SUPPORTED_ARCHIVE_FORMATS:
                if part.endswith(suffix.lower()):
                    archive_index = idx
                    break

        if archive_index > -1:
            archive_name = '#'.join(name_parts[0:archive_index + 1])
            rompath = '#'.join(name_parts[archive_index + 1:])

    if archive_name is not None:
        archive_path = path.with_name(archive_name)

        try:
            file = open(archive_path, 'rb')
            archive = libarchive.SeekableArchive(file)
        except Exception:
            _logger.exception(f'Failed to open archive file at {str(path)}. Is the file extension correct?')
            raise ROMFileException(f'Failed to open archive file at {str(path)}. Is the file extension correct?')
        else:
            try:
                archive.getentry(rompath)
            except Exception:
                raise ROMFileException(f'Failed to open archive member {rompath} in {str(archive_path)}')

            data = SpooledChunkedTempFile()
            cpath = path
            f = archive.readstream(rompath)
            copyfileobj(f, data, 1024 * 1024)
        finally:
            archive.close()
            file.close()
    elif path.suffix.lower() in SUPPORTED_ARCHIVE_FORMATS:
        try:
            file = open(path, 'rb')
            archive = libarchive.SeekableArchive(file)
        except Exception:
            _logger.exception(f'Failed to open archive file at {str(path)}. Is the file extension correct?')
            raise ROMFileException(f'Failed to open archive file at {str(path)}. Is the file extension correct?')
        else:
            members = [
                i for i in archive.iterpaths() if not IGNORE_ARCHIVE_MEMBERS.match(i)
            ]

            if len(members) == 1:
                p = Path(members[0])
                cpath = path.with_name('#'.join((path.name, str(p))))
                data = SpooledChunkedTempFile()
                f = archive.readstream(members[0])
                copyfileobj(f, data, 1024 * 1024)
            else:
                raise ROMFileException(f'Failed to identify ROM file name in archive {str(path)}.')
        finally:
            archive.close()
            file.close()
    else:
        raise ValueError

    return (cpath, data)


HANDLERS: Final = frozendict({
    x: get_archive_fileobj for x in SUPPORTED_ARCHIVE_FORMATS
})

__all__ = (
    'SUPPORTED_ARCHIVE_FORMATS',
    'HANDLERS',
    'get_archive_fileobj',
)
