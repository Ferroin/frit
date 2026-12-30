# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Final fallback for files without a recognized ROM format.'''

from typing import TYPE_CHECKING, Final, Self
lazy from pathlib import Path

from ..platform import Platform
from ...rom.base import FileSizeConstraint, ROMMedia
from ...rom.flat import FlatROM
from ...rom.hash import DeferredHash, LibRetroCRC, RANotSupported
from ...types.format import PRIORITY_LAST_RESORT
lazy from ...file.node import Archive, FileBase, get_node, has_member_path
lazy from ...types.format import FormatMatch

if TYPE_CHECKING:
    from collections.abc import Collection
    from typing import Any

    from ...file import FileObjectInfo
    from ...rom.base import ROM

# Extensions of the files that extension_to_file_type() in RetroArch (tasks/task_database.c) selects for which
# task_database_iterate_start() never uses the CRC32 of the file as it is stored.
_NO_CRC_EXTENSIONS: Final = frozenset({
    # Archives, of which only the members are identified.
    '.7z', '.apk', '.bz2', '.rar', '.zip', '.zst',
    # Images identified by the CRC32 of a track if they have no serial number.
    '.chd', '.cue', '.gdi',
    # Images only identified by serial number.
    '.ciso', '.iso', '.rvz', '.wbfs', '.wia', '.wua', '.wud', '.wux', '.xiso', '.zar',
    # Packages recorded without a CRC32.
    '.lutro',
})


class LibRetroRawID(
    DeferredHash,
    name='CRC32 of the file, if RetroArch identifies it by that',
):
    '''Deferred hash for the libretro playlist ID of a file with an unknown format.

       RetroArch's database scanner picks how to identify a file from its extension alone. The value is that of
       frit.core.rom.hash.LibRetroCRC, unless RetroArch never uses the CRC32 of files with the extension, such as
       archives and disc images. It is then `Not Supported`, even if RetroArch would find a serial number in the file.

       RetroArch looks for a serial number in files with the extensions `.3ds`, `.cci`, `.cxi`, `.pbp`, `.pkg`, `.vpk`,
       `.xcp`, and `.xex` before it uses their CRC32, and records no ID for some `.pkg` files. This is not replicated, so
       the CRC32 is also given for those.'''
    __slots__ = (
        '__value',
    )

    def __init__(self: Self) -> None:
        self.__value = 'Not Supported'

    def update(self: Self, rom: ROM) -> None:
        if rom.path.suffix.lower() in _NO_CRC_EXTENSIONS:
            self.__value = 'Not Supported'
            return

        crc = LibRetroCRC()
        crc.update(rom)
        self.__value = crc.value

    @property
    def value(self: Self) -> str:
        return self.__value


class UnknownRaw(
    FlatROM,
    id='unknown-raw',
    name='Unrecognized file',
    platform=Platform.UNKNOWN,
    media_types=(ROMMedia.DIGITAL_FILE,),
    any_extension=True,
    ra_hash=RANotSupported,
    lr_crc=LibRetroRawID,
    fallback=True,
    priority=PRIORITY_LAST_RESORT,
    file_size=FileSizeConstraint(minimum=0),
):
    '''Expose a file as raw bytes for hashing and softpatching.'''
    __slots__ = ()

    @classmethod
    def _primary_member(cls: type[UnknownRaw], archive: Archive) -> str | None:
        members = tuple(member for member in archive.members if not member.endswith('/'))
        return members[0] if len(members) == 1 and has_member_path(members[0]) else None

    @classmethod
    def _match_format(
        cls: type[UnknownRaw],
        file: Path | FileObjectInfo,
        *args: Any,
        skip_container_formats: Collection[str] = (),
        **kwargs: Any,
    ) -> FormatMatch:
        node = get_node(file, skip_container_formats=skip_container_formats) if isinstance(file, Path) else file.node
        if isinstance(node, Archive):
            return FormatMatch.POSSIBLE_MATCH if cls._primary_member(node) is not None else FormatMatch.UNDETECTABLE

        return FormatMatch.POSSIBLE_MATCH if isinstance(node, FileBase) else FormatMatch.INVALID


FORMATS: Final = (UnknownRaw,)
