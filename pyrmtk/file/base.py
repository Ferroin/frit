# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Core file handling code.'''

from __future__ import annotations

import logging
import os
import re

from functools import lru_cache
from itertools import chain
from pathlib import Path
from typing import TYPE_CHECKING, Final, Self

from frozendict import frozendict

from .container import REGISTRY as ContainerRegistry, CanonicalPath
from .exceptions import ROMFileException
from .patch import REGISTRY as PatchRegistry, Patch, get_autopatches
from .tempfile import SpooledCompressedTempFile
from ..types.file import ROBinaryFile, ROFileBase

if TYPE_CHECKING:
    from collections.abc import Sequence

_logger: Final = logging.getLogger(__name__)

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


class ROMFile(ROFileBase):
    '''Read-only IO wrapper for ROM files.

       ROMFile provides a file-like read-only random access interface
       for ROM files, with the following additional functionality:

       - Automatic handling of common archive and compression formats.
       - Support for manual handling of archives in a manner similar
         to libretro.
       - Manual softpatching support.
       - Automatic softpatching using the same logic as libretro.
       - Additional properties are provided for quick access to
         information that is commonly needed with ROM files.

       The automatic archive handling is done using the
       pyrmtk.file.handler package. This does extension-based matching
       (instead of relying on file contents), so it generally requires
       the file to have the correct extension.

       When an archive is detected, instead of opening it as the ROM file,
       it’s contents are scanned to try to find a ROM file to load. This
       currently is done by simply assuming that a single archive member
       is the file to load, and ignoring the existence of any archive
       members with path names that are obviously not ROM files.

       Manual archive handling involves the user explicitly specifying
       the path within the archive, separated from the path to the archive
       with a single `#` character (this was chosen to mirror libretro's
       behavior, though it means that such paths must be quoted in most
       command line environments). For example, to access a file called
       `rom.bin` in an archive called `archive.zip`, you would specify
       `archive.zip#rom.bin` as the path.

       When dealing with files inside archives, a temporary file is used
       to cache the file data (without this, the data could only be read
       once and the archive would have to be kept open).i

       Manual softpatching involves passing a list of patches to the
       constructor via the `patches` argument. Path and str instances
       in this list are treated as paths to patches and will use format
       autodetection to figure out what types of patches they are. This
       argument also accepts Patch instances directly, in which case
       they will be used to construct new patch instances for the ROMFile
       using the Patch.with_source() class method. Patches will be
       applied to the ROM file in the order in which they are specified
       in this argument.

       Automatic softpatching is controlled by the `autopatch` parameter
       and is disabled by default. When enabled, it will search for
       patch files in reocgnized formats alongside the ROM file, sort
       them lexically by extension, and then apply them to the ROM file
       in the same manner as with manually specified patches. Manual
       patches are applied _after_ any patches detected by automatic
       softpatching.

       Note that creating a ROMFile instance is potentially very
       computationally expensive, so you should prefer to reuse existing
       instances when possible.'''
    def __init__(
        self: Self,
        path: str | Path,
        patches: Sequence[str | Path | Patch] = [],
        autopatch: bool = False,
    ) -> None:
        match path:
            case Path():
                pass
            case str():
                path = Path(path)
            case _:
                raise TypeError

        _logger.info(f'Opening ROM file at {path}')

        self.__path = path
        self.__cpath: CanonicalPath = CanonicalPath(path)
        self.__container: None | str = None
        self.__size: None | int = None
        self.__title: None | str = None
        self.__tags: None | tuple[str, ...] = None
        self.__patches: list[Patch] = []
        self.__region: None | str = None

        match ContainerRegistry.detect_format(self.__path):
            case []:
                self.__data: ROBinaryFile = self.__path.open(mode='rb')
                self.__extension = self.__path.suffix
                self.__name = self.__path.stem
            case [(container, _)]:
                self.__data = container(self.__path)
                self.__cpath = self.__data.canonical_path

                if not self.__cpath.full:
                    raise RuntimeError

                assert self.__cpath.member is not None

                self.__extension = self.__cpath.member.suffix
                self.__name = self.__cpath.member.stem
                self.__container = container.META.name
            case _:
                raise ROMFileException(f'Multiple container formats match {self.__path}')

        self.__data.seek(0)
        self.__base_data = self.__data

        if autopatch:
            autopatches = get_autopatches(self.__cpath.archive)
        else:
            autopatches = []

        if patches or autopatches:
            for patch in chain(autopatches, patches):
                match patch:
                    case str() | Path():
                        match PatchRegistry.detect_format(Path(patch)):
                            case []:
                                raise ROMFileException(f'Could not determine format of {patch} patch file')
                            case [(fmt, _)]:
                                self.__patches.append(fmt(
                                    Path(patch),
                                ))
                            case _:
                                raise ROMFileException(f'Multiple patch formats match {patch}')
                    case Patch():
                        self.__patches.append(patch)
                    case _:
                        raise ROMFileException(f'Invalid patch specification: {patch}')

                new_data = SpooledCompressedTempFile()
                _logger.info(f'Softpatching {path} with {self.__patches[-1].name}')
                self.__patches[-1].apply(self.__data, new_data)
                self.__data = new_data
                self.__data.seek(0)

            self.__base_data.seek(0)

    @property
    def patches(self: Self) -> Sequence[Patch]:
        '''A sequence of Patch objects that have been applied to the ROMFile instance.'''
        return tuple(self.__patches)

    @property
    def file(self: Self) -> ROMFile:
        '''A ROMFile instance representing the unmodified ROM file.

           If there are no patches applied to the ROMFile instance,
           then this will return the instance directly. Otherwise, it
           will return a newly constructed ROMFile instance with the
           patches removed.'''
        if not self.__patches:
            return self

        return self.__class__(self.__path, [], False)

    def close(self: Self) -> None:
        pass

    @property
    def closed(self: Self) -> bool:
        return False

    def seek(self: Self, offset: int, whence: int = os.SEEK_SET, /) -> int:
        if not self.closed:
            return self.__data.seek(offset, whence)
        else:
            raise ValueError('seek of closed file')

    def tell(self: Self) -> int:
        if not self.closed:
            return self.__data.tell()
        else:
            raise ValueError('tell of closed file')

    def read(self: Self, size: int | None = -1, /) -> bytes:
        if not self.closed:
            if size is None:
                size = -1

            return self.__data.read(size)
        else:
            raise ValueError('read of closed file')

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
    def canonical_path(self: Self) -> CanonicalPath:
        '''The path that uniquely identifies the ROM file.'''
        return self.__cpath


@lru_cache(maxsize=8, typed=True)
def get_romfile(
    path: Path,
    patches: Sequence[Path] = [],
    autopatch: bool = False,
) -> ROMFile:
    '''Get a ROMFile instance for the given parameters.

       This uses an LRU cache to avoid recreating ROMFile instances when
       possible, as creating a ROMFile can be very expensive.

       However, it also (intentionally) only supports a subset of the
       ROMFile arguments for performance reasons.'''
    return ROMFile(
        path=path,
        patches=patches,
        autopatch=autopatch,
    )


__all__ = (
    'ROMFile',
    'get_romfile',
)
