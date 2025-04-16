# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''libarchive archive format handling code for PyRMTK.'''

from __future__ import annotations

import logging

from pathlib import Path
from typing import TYPE_CHECKING, Final, Self

from .base import BaseHandler, HandlerInfo, UnsupportedHandler
from ..exceptions import ROMFileException

if TYPE_CHECKING:
    from ...types.file import ROBinaryFile

_logger: Final = logging.getLogger(__name__)


class LibarchiveHandler(BaseHandler):
    '''Handler for archive formats managed by libarchive.

       This (obviously) depends on libarchive. If libarchive is
       not available, instantiating the handler will raise an
       pyrmtk.file.handler.base.UnsupportedHandler exception.'''
    INFO = HandlerInfo(
        name='libarchive',
        archive=True,
        types={
            '.7z': 20,
            '.lha': 20,
            '.lzh': 20,
            '.rar': 20,
            '.xar': 20,
            '.zip': 20,
        },
    )

    def __init__(self: Self) -> None:
        try:
            import libarchive
        except ImportError:
            raise UnsupportedHandler

        self.__libarchive = libarchive

    def __call__(self: Self, path: Path) -> tuple[Path, ROBinaryFile] | None:
        match self.get_archive_path(path):
            case None:
                try:
                    file = path.open('rb')
                    archive = self.__libarchive.SeekableArchive(file)
                except Exception:
                    _logger.exception(f'Failed to open archive file at {str(path)}. Is the file extension correct?')
                    return None
                else:
                    member = self.select_archive_member(archive.iterpaths())
                    rs = archive.readstream(member)
                    data = self.tempfile(rs, rs.size)
                    cpath = self.get_canonical_path(path, member)
                finally:
                    archive.close()
                    file.close()
            case (archive_path, member_name):
                try:
                    file = archive_path.open('rb')
                    archive = self.__libarchive.SeekableArchive(file)
                except Exception:
                    _logger.exception(f'Failed to open archive file at {str(path)}. Is the file extension correct?')
                    return None
                else:
                    try:
                        archive.getentry(member_name)
                    except Exception:
                        raise ROMFileException(f'Failed to open archive member {member_name} in {str(archive_path)}')

                    rs = archive.readstream(member)
                    data = self.tempfile(rs, rs.size)
                    cpath = path
                finally:
                    archive.close()
                    file.close()
            case _:
                raise RuntimeError

        return (cpath, data)


__all__ = (
    'LibarchiveHandler',
)
