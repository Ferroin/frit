# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ZIP archive handling for PyRMTK.'''

from __future__ import annotations

import logging
import zipfile

from pathlib import Path
from typing import TYPE_CHECKING, Final

from frozendict import frozendict

from .common import IGNORE_ARCHIVE_MEMBERS, get_archive_path
from ..exceptions import ROMFileException

if TYPE_CHECKING:
    from ...types import ROBinaryFile

_logger: Final = logging.getLogger(__name__)


def get_zip_fileobj(path: Path) -> tuple[Path, ROBinaryFile]:
    '''Handler for ZIP archives.'''
    archive_name = get_archive_path(path, {'.zip'})

    if archive_name is not None:
        archive_path = path.with_name(archive_name[0])
        rompath = archive_name[1]

        try:
            z = zipfile.ZipFile(archive_path)
            data = z.open(rompath, 'r')
            cpath = path
        except (zipfile.BadZipFile, OSError, IOError):
            _logger.exception(f'Failed to open archive file at {str(path)}.')
            raise ROMFileException(f'Failed to open archive file at {str(path)}.')
        finally:
            z.close()
    else:
        try:
            z = zipfile.ZipFile(path)
        except (zipfile.BadZipFile, OSError, IOError):
            _logger.exception(f'Failed to open archive file at {str(path)}.')
            raise ROMFileException(f'Failed to open archive file at {str(path)}.')
        else:
            members = [
                x for x in z.namelist() if not IGNORE_ARCHIVE_MEMBERS.match(x)
            ]

            if len(members) == 1:
                data = z.open(members[0], 'r')
                cpath = path.with_name('#'.join((path.name, members[0])))
            else:
                raise ROMFileException(f'Failed to identify ROM file name in archive {str(path)}.')
        finally:
            z.close()

    return (cpath, data)


HANDLERS: Final = frozendict({
    '.zip': get_zip_fileobj,
})

__all__ = (
    'get_zip_fileobj',
)
