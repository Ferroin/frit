# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Final fallback for files without a recognized ROM format.'''

from typing import TYPE_CHECKING
lazy from pathlib import Path

from ..platform import Platform
from ...rom.base import FileSizeConstraint, ROMMedia
from ...rom.flat import FlatROM
from ...rom.hash import RANotSupported
from ...types.format import PRIORITY_LAST_RESORT
lazy from ...file.node import Archive, FileBase, get_node, has_member_path
lazy from ...types.format import FormatMatch

if TYPE_CHECKING:
    from collections.abc import Collection
    from typing import Any, Final

    from ...file import FileObjectInfo


class UnknownRaw(
    FlatROM,
    id='unknown-raw',
    name='Unrecognized file',
    platform=Platform.UNKNOWN,
    media_types=(ROMMedia.DIGITAL_FILE,),
    any_extension=True,
    ra_hash=RANotSupported,
    lr_crc=RANotSupported,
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
