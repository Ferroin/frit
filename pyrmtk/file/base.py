# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Core file handling code.'''

from __future__ import annotations

import logging
import os
import re

from io import BufferedReader
from pathlib import Path
from tempfile import SpooledTemporaryFile
from typing import TYPE_CHECKING, BinaryIO, Final, Self

import libarchive

from frozendict import frozendict

from ..exceptions import PyRMTKException

if TYPE_CHECKING:
    from types import TracebackType

_logger: Final = logging.getLogger(__name__)

SUPPORTED_ARCHIVE_FORMATS: Final = frozenset({
    '.7z',
    '.zip',
    '.rar',
})

IGNORE_ARCHIVE_MEMBERS: Final = re.compile(r'(?i).*\.(?:(?:txt)|(?:nfo))')

ARCHIVE_DISK_THRESHOLD: Final = 67108864  # 64 MiB

NAME_TAGS_REGEX: Final = re.compile(r'((?:\(.*?\))|(?:\[.*?\]))')

REGION_NAME_MAP: Final = frozendict({
    '(World)': 'World',
    '(W)': 'World',
    '(USA)': 'USA',
    '(U)': 'USA',
    '[U]': 'USA',
    '(Europe)': 'Europe',
    '(E)': 'Europe',
    '[E]': 'Europe',
    '(Japan)': 'Japan',
    '(J)': 'Japan',
    '[J]': 'Japan',
    '(Asia)': 'Asia',
    '(A)': 'Asia',
    '[A]': 'Asia',
    '(Australia)': 'Australia',
    '(Brazil)': 'Brazil',
    '(Canada)': 'Canada',
    '(China)': 'China',
    '(France)': 'France',
    '(Germany)': 'Germany',
    '(Hong Kong)': 'Hong Kong',
    '(Italy)': 'Italy',
    '(Korea)': 'Korea',
    '(Netherlands)': 'Netherlands',
    '(Russia)': 'Russia',
    '(Spain)': 'Spain',
    '(Sweden)': 'Sweden',
    '(Japan, USA)': 'Japan, USA',
    '(USA, Japan)': 'Japan, USA',
    '(JU)': 'Japan, USA',
    '(Japan, Europe)': 'Japan, Europe',
    '(Europe, Japan)': 'Japan, Europe',
    '(JE)': 'Japan, Europe',
    '(USA, Europe)': 'USA, Europe',
    '(Europe, USA)': 'USA, Europe',
    '(UE)': 'USA, Europe',
})


class ROMFileException(PyRMTKException):
    '''Class for exceptions rasied by ROM file handling code.'''
    pass


class ROMFile(BufferedReader):
    '''Read-only IO wrapper for ROM files.

       ROMFile provides a file-like read-only random access interface
       for ROM files, with the following additional functionality:

       - Automatic handling of common archive formats using libarchive.
       - Additional properties are provided for quick access to
         information that is commonly needed with ROM files.

       The automatic archive handling uses (case-insensitive) file
       extensions to detect archives (treating any file with an extension
       in SUPPORTED_ARCHIVE_FORMATS as an archive), but lets libarchive
       itself handle the format detection. This is done to ensure that
       ISO files are _not_ managed by this (ISO ROM files need their
       own special handling).

       When an archive is detected, instead of opening it as the ROM
       file, it’s contents are scanned to try to find a ROM file to
       load. This currently is done by simply assuming that a single
       archive member is the file to load, and ignoring the existence
       of any archive members with path names that match the regular
       expressions in IGNORE_ARCHIVE_MEMBERS.

       When dealing with files inside archives, a
       tempfile.SpooledTemporaryFile is used to cache the file data
       (without this, the data could only be read once and the archive
       would have to be kept open.'''
    def __init__(self: Self, path: str | Path):
        match path:
            case Path():
                pass
            case str():
                path = Path(path)
            case _:
                raise TypeError

        self.__path = path
        self.__cpath = path
        self.__data: None | SpooledTemporaryFile[bytes] | BinaryIO = None
        self.__name = ''
        self.__extension = ''
        self.__size: None | int = None
        self.__title: None | str = None
        self.__tags: None | tuple[str, ...] = None
        self.__region: None | str = None

        name_parts = self.path.name.split('#')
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
            archive_path = self.path.with_name(archive_name)

            try:
                file = open(archive_path, 'rb')
                archive = libarchive.SeekableArchive(file)
            except Exception:
                _logger.exception(f'Failed to open archive file at {str(self.path)}. Is the file extension correct?')
                raise ROMFileException(f'Failed to open archive file at {str(self.path)}. Is the file extension correct?')
            else:
                try:
                    archive.getentry(rompath)
                except Exception:
                    raise ROMFileException(f'Failed to open archive member {rompath} in {str(archive_path)}')

                p = Path(rompath)
                self.__name = p.stem
                self.__extension = p.suffix
                self.__data = SpooledTemporaryFile(
                    max_size=ARCHIVE_DISK_THRESHOLD,
                    mode='w+b',
                )
                archive.readpath(rompath, self.__data)
            finally:
                archive.close()
                file.close()
        elif self.path.suffix.lower() in SUPPORTED_ARCHIVE_FORMATS:
            try:
                file = open(self.__path, 'rb')
                archive = libarchive.SeekableArchive(file)
            except Exception:
                _logger.exception(f'Failed to open archive file at {str(self.path)}. Is the file extension correct?')
                raise ROMFileException(f'Failed to open archive file at {str(self.path)}. Is the file extension correct?')
            else:
                members = [
                    i for i in archive.iterpaths() if not IGNORE_ARCHIVE_MEMBERS.match(i)
                ]

                if len(members) == 1:
                    p = Path(members[0])
                    self.__name = p.stem
                    self.__extension = p.suffix
                    self.__cpath = self.path.with_name('#'.join((self.path.name, str(p))))
                    self.__data = SpooledTemporaryFile(
                        max_size=ARCHIVE_DISK_THRESHOLD,
                        mode='w+b',
                    )
                    archive.readpath(members[0], self.__data)
                else:
                    raise ROMFileException(f'Failed to identify ROM file name in archive {str(self.path)}.')
            finally:
                archive.close()
                file.close()
        else:
            self.__data = self.__path.open(mode='rb')
            self.__extension = self.__path.suffix
            self.__name = self.__path.stem

        self.__data.seek(0)

    def __enter__(self: Self) -> Self:
        if self.__data is not None:
            self.__data.__enter__()

        return self

    def __exit__(self: Self, _exc_type: type | None, _exc_value: BaseException | None, _traceback: TracebackType | None) -> None:
        self.close()

    @property
    def _file(self: Self) -> SpooledTemporaryFile[bytes] | BinaryIO:
        '''The underlying file object managed by the ROMFile instance.

           This is exposed solely for testing purposes and should not
           be used by application code.

           Writes to this file object may not show up correctly when
           reading the ROMFile object.'''
        if self.__data is not None:
            return self.__data
        else:
            raise ROMFileException('ROMFile is already closed.')

    def close(self: Self) -> None:
        if self.__data is not None:
            self.__data.close()
            self.__data = None

    @property
    def closed(self: Self) -> bool:
        return self.__data is None

    def fileno(self: Self) -> int:
        raise OSError

    def isatty(self: Self) -> bool:
        return False

    def readable(self: Self) -> bool:
        return True

    def writable(self: Self) -> bool:
        return False

    def seek(self: Self, offset: int, whence: int = os.SEEK_SET, /) -> int:
        if self.__data is not None:
            return self.__data.seek(offset, whence)
        else:
            raise ValueError('seek of closed file')

    def seekable(self: Self) -> bool:
        return True

    def tell(self: Self) -> int:
        if self.__data is not None:
            return self.__data.tell()
        else:
            raise ValueError('tell of closed file')

    def peek(self: Self, size: int | None = 0, /) -> bytes:
        if self.__data is not None:
            if size is None:
                size = -1

            data = self.__data.read(size)

            self.__data.seek(-len(data), os.SEEK_CUR)

            return data
        else:
            raise ValueError('read of closed file')

    def read(self: Self, size: int | None = -1, /) -> bytes:
        if self.__data is not None:
            if size is None:
                size = -1

            return self.__data.read(size)
        else:
            raise ValueError('read of closed file')

    def read1(self: Self, size: int | None = -1, /) -> bytes:
        return self.read(size)

    @property
    def size(self: Self) -> int:
        '''The size of the ROM file in bytes.

           This property is computed on first use.'''
        if self.__size is None:
            cur = self.tell()
            self.seek(0, os.SEEK_END)
            self.__size = self.tell()
            self.seek(cur, os.SEEK_SET)

        return self.__size

    @property
    def name(self: Self) -> str:
        '''The name of the ROM file.

           For non-archive files, this will be the file name without
           the final extension.

           For archive files, this will be the file name of the ROM file
           member of the archive without the final extension.'''
        return self.__name

    @property
    def title(self: Self) -> str:
        '''The title of the ROM file.

           This is computed from the name of the ROM file by removing
           all parts of the name that are between `()` or `[]` and
           then trimming any whitespace. For all standard ROM naming
           conventions, this gives the title of the game or software
           that the ROM contains unless that also includes parenthesis
           or brackets.

           This property is computed on first use.'''
        if self.__title is None:
            self.__title = NAME_TAGS_REGEX.sub('', self.name).strip()

        return self.__title

    @property
    def tags(self: Self) -> tuple[str, ...]:
        '''The tags in the ROM file’s filename.

           These are the parts between `()` or `[]` usually found at
           the end of the filename which are used to indicate things
           like release years, revisions, and regions.

           The individual tags in this property include the `()` or
           `[]` surrounding the tag (the choice of one or the other is
           often significant).

           The order of tags in this property will match the order they
           were listed in the filename.

           If there were no tags, this will return an empty tuple.

           This property is computed on first use.'''
        if self.__tags is None:
            self.__tags = tuple(NAME_TAGS_REGEX.findall(self.name))

        return self.__tags

    @property
    def region(self: Self) -> str:
        '''The ROM region detected from the tags.

           ROMs named using many standard naming conventions will have
           a region tag as their first tag indicating what region the
           ROM is from.

           If the ROM has at least one tag, and the first tag is a
           recognized region tag (currently, region tags as defined by
           the No-Intro naming convention are recognized, plus a few
           less common specific tags), it will be returned here using
           the region name that would be used for the No-Intro naming
           convention.

           This notably means that this may list more than one region
           in a comma separated list.

           The matching here is not exhaustive for single regions,
           but should cover more than 99% of ROMs for most users.

           The exact string ‘Unknown’ will be returned if the region
           could not be determined.

           This property is computed on first use, and uses the tags
           property as part of being computed.'''
        if self.__region is None:
            if self.tags:
                self.__region = REGION_NAME_MAP.get(self.tags[0], 'Unknown')
            else:
                self.__region = 'Unknown'

        return self.__region

    @property
    def extension(self: Self) -> str:
        '''The file extension of the ROM file.

           For non-archive files, this will be the final extension of
           the file name.

           For archive files, this will be the the final extension of
           the ROM file within the archive.

           If the ROM file has no extension this will be an empty string.'''
        return self.__extension

    @property
    def path(self: Self) -> Path:
        '''The path used to open the ROM file.'''
        return self.__path

    @property
    def canonical_path(self: Self) -> Path:
        '''The path that uniquely identifies the ROM file.'''
        return self.__cpath


__all__ = (
    'SUPPORTED_ARCHIVE_FORMATS',
    'IGNORE_ARCHIVE_MEMBERS',
    'ARCHIVE_DISK_THRESHOLD',
    'ROMFileException',
    'ROMFile',
)
