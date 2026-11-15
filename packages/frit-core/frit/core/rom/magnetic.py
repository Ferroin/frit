# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Classes and image loaders for magnetic-media ROMs.

   This covers ROMs for both floppy disk media and cassette/tape media.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'dataclasses',
    'enum',
    'frit.core.rom.base',
    'frit.core.rom.flat',
    'typing',
)

from dataclasses import dataclass
from enum import StrEnum, unique
from typing import TYPE_CHECKING, Any, ClassVar, Final, Never

from .base import FileSizeConstraint, ROMConverter
from .flat import FlatROM, _FlatROMMeta

if TYPE_CHECKING:
    from .hash import DeferredHash, FullHash
    from .header.core import FixedHeader, VariableHeader


@unique
class MagneticMedia(StrEnum):
    '''Enumeration of known magnetic media types.

       This is specifically about the _physical_ media type. Logical types are intended to be implicit in the particular ROM format.

       Values are user-facing descriptions of the associated media types.'''
    FLOPPY_8 = '8-Inch Floppy Disk'
    FLOPPY_525 = '5.25-Inch Floppy Disk'
    FLOPPY_35 = '3.5-Inch Floppy Disk'
    FLOPPY_3 = '3-Inch Floppy Disk'
    QUICK_DISK = 'Mitsumi QuickDisk'
    FILE_WARE = 'Apple FileWare Disk'
    COMPACT_CASSETTE = 'Compact Cassette Tape'
    N64DD = 'Nintendo 64DD Disk'
    HARD_DISK = 'Hard Disk'


@dataclass(kw_only=True, frozen=True, slots=True)
class _MagneticROMMeta(_FlatROMMeta):
    '''Dataclass providing information about a MagneticROM format.

       `name` is a user-friendly name for the format. This should include
       the name of the platform the ROM is for.

       `id` is a unique ID for the format type. The ID may only contain
       lowercase ASCII characters, the ASCII digits 0-9, '-', '_', or
       '.', and the first character must be a letter or digit.

       Format IDs should be kept terse but descriptive. If there is a
       de-facto standard abbreviation for the platform name the ROM is
       for, that should be included in the format name. If more than
       one format exists for a platform, all formats for that platform
       should share a common prefix.

       `aliases` is an optional frozenset of format ID aliases that
       should map to this format. Aliases have the same restrictions
       that format IDs do.

       `file_extensions` is a frozenset of file extensions that are
       used for the ROM format. If the format is a multi-file format,
       then only the extensions for the primary file should be listed
       (for example, for optical media formats that support bin/cue,
       only 'cue' should be listed).

       `platform` is a string describing the platform the ROM is for.

       `media_types` is a tuple of strings describing the media types
       supported for this ROM format. MagneticMedia instances should be
       used when possible.

       `supports_softpatching` is a boolean indicating whether the format
       supports soft patching.

       `converter` is an optional frit.core.rom.base.ROMConverter instance
       describing how to convert other formats to this format.

       `multi_file` is a boolean indicating whether a ROM in this format
       may consist of more than one file. It defaults to False.

       `multi_image` is a boolean indicating whether a ROM in this format
       is expected to potentially be one part of a set of ROMs, such as
       a single floppy disk image for a game consisting of multiple
       disks. Defaults to False.

       `description` is an optional, user-facing description of the ROM
       format. For platforms that include multiple ROM formats, this
       should explain what makes this format different (and possibly
       why it exists).

       `ra_hash` is a DeferredHash or FullHash subclass that implements the
       RetroAchievements hash for the ROM format.

       `lr_crc` is a DeferredHash or FullHash subclass that implements the libretro
       'crc32' ID for the ROM format.'''
    supports_softpatching: bool = True


class MagneticROM(
    FlatROM,
    meta=_MagneticROMMeta,
    base=True,
):
    '''Base class for magnetic media ROMs.

       Provides the same named parts as FlatROM, except that the `data` part should be a ROMFilesystem instance if the format actually contains
       a filesystem that gets parsed.

       Subclasses must provide the following properties in addition to those required by the FlatROM base class:

       - `media`: Indicates the detected media type of the ROM.'''
    __slots__ = ()

    META: ClassVar[_MagneticROMMeta]

    @classmethod
    def __init_subclass__(
        cls: type[MagneticROM],
        /, *,
        meta: type[_MagneticROMMeta],
        media_types: tuple[str, ...] = (),
        base: bool = False,
        name: str | None = None,
        id: str | None = None,
        aliases: frozenset[str] = frozenset(),
        file_extensions: frozenset[str] = frozenset(),
        platform: str | None = None,
        ra_hash: type[DeferredHash | FullHash] | None = None,
        lr_crc: type[DeferredHash | FullHash] | None = None,
        file_size: FileSizeConstraint = FileSizeConstraint(),
        headers: tuple[type[FixedHeader | VariableHeader], ...] | tuple[Never] = tuple(),
        converter: ROMConverter | None = None,
        supports_softpatching: bool = True,
        multi_file: bool = False,
        multi_image: bool = False,
        **kwargs: Any,
    ) -> None:
        super().__init_subclass__(
            meta=meta,
            base=base,
            name=name,
            id=id,
            aliases=aliases,
            file_extensions=file_extensions,
            platform=platform,
            ra_hash=ra_hash,
            lr_crc=lr_crc,
            converter=converter,
            media_types=media_types,
            file_size=file_size,
            headers=headers,
            supports_softpatching=supports_softpatching,
            multi_file=multi_file,
            multi_image=multi_image,
            **kwargs,
        )
