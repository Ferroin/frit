# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ZIP archive handling for PyRMTK.'''

from __future__ import annotations

import logging
import zipfile

from pathlib import Path
from typing import TYPE_CHECKING, Final, Self

from .base import BaseHandler, CanonicalPath, HandlerInfo

if TYPE_CHECKING:
    from ...types.file import ROBinaryFile

_logger: Final = logging.getLogger(__name__)


class ZipHandler(BaseHandler):
    '''File handler for ZIP archives.'''
    META = HandlerInfo(
        name='zip',
        archive=True,
        types={
            '.zip': 10,
        },
    )

    def __call__(self: Self, path: Path) -> tuple[CanonicalPath, ROBinaryFile] | None:
        match self.get_archive_path(path):
            case None:
                try:
                    with zipfile.ZipFile(path, 'r') as z:
                        member = self.select_archive_member(z.namelist())
                        sz = z.getinfo(member).file_size

                        with z.open(member, 'r') as f:
                            data = self.tempfile(f, sz)
                            cpath = self.get_canonical_path(path, member)
                except (zipfile.BadZipFile, OSError, IOError):
                    _logger.exception(f'Failed to open archive file at {str(path)}.')
                    return None
            case CanonicalPath(archive_path, member_name):
                try:
                    with zipfile.ZipFile(archive_path, 'r') as z:
                        sz = z.getinfo(str(member_name)).file_size

                        with z.open(str(member_name), 'r') as f:
                            data = self.tempfile(f, sz)

                    cpath = CanonicalPath(archive_path, member_name)
                except (zipfile.BadZipFile, OSError, IOError):
                    _logger.exception(f'Failed to open archive file at {str(path)}.')
                    return None
            case _:
                raise RuntimeError

        return (cpath, data)


__all__ = (
    'ZipHandler',
)
