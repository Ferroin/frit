# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''libarchive archive format handling code for PyRMTK.'''

from __future__ import annotations

import logging

from pathlib import Path
from shutil import copyfileobj
from typing import TYPE_CHECKING, Final

import libarchive

from frozendict import frozendict

from .common import IGNORE_ARCHIVE_MEMBERS, get_archive_path
from ..exceptions import ROMFileException
from ..tempfile import SpooledChunkedTempFile

if TYPE_CHECKING:
    from ...types import ROBinaryFile

_logger: Final = logging.getLogger(__name__)

SUPPORTED_ARCHIVE_FORMATS: Final = frozenset({
    '.7z',
    '.rar',
})


def get_archive_fileobj(path: Path) -> tuple[Path, ROBinaryFile]:
    '''Handler for archive formats managed by libarchive.'''
    archive_name = get_archive_path(path, SUPPORTED_ARCHIVE_FORMATS)

    if archive_name is not None:
        archive_path = path.with_name(archive_name[0])
        rompath = archive_name[1]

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
    'get_archive_fileobj',
)
