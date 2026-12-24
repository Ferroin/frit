# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Read Microsoft CAB archive files using the optional 7-Zip engine.

   Self-extracting cabinets are read by the read-only CabinetSFX class.'''

import struct

from typing import TYPE_CHECKING, Final, cast

from ._seven_zip import _NATIVE, AVAILABLE, ReadOnlyNativeArchive
from ._sfx import SFXArchive
from ...types.format import PRIORITY_DIRECTORY
lazy from ._sfx import OffsetFile, archive_offset, find_archive
lazy from ...util import note_read_errors, open_shared, record_path_dependency

if TYPE_CHECKING:
    from collections.abc import Callable
    from contextlib import AbstractContextManager, ExitStack
    from pathlib import Path
    from typing import BinaryIO

    from ...types.file import ROBinary

#: The marker at the start of every cabinet, which includes the first reserved field of the header.
_MARKER: Final = b'MSCF\0\0\0\0'
_HEADER: Final = struct.Struct('<8sIIIIBBHHH')


def _cabinet_header(data: memoryview) -> bool:
    '''Check a cabinet header at the start of `data` as CInArcInfo::Parse() in the 7-Zip CAB handler does.'''
    if len(data) < _HEADER.size:
        return False

    _, size, reserved, files_offset, reserved2, minor, major, _, _, flags = _HEADER.unpack_from(data)
    return not reserved and not reserved2 and (major, minor) == (1, 3) and flags <= 7 and 36 <= size and files_offset <= size


def _find_sfx(path: Path) -> int | None:
    '''Return the offset of the first cabinet in a self-extracting cabinet, if one is found.

       The 7-Zip CAB handler does not search for cabinets itself. Instead,
       like the 7-Zip archive opener, this tries to open a cabinet at each
       marker followed by a valid header within the first 8 MiB of the file,
       in order.'''
    if _NATIVE is None:
        return None

    for offset in find_archive(path, _MARKER, _cabinet_header):
        try:
            with OffsetFile(path, offset) as source:
                _NATIVE.members(source, archive_type='cab')
        except OSError:
            continue
        return offset

    return None


def _open_sfx(path: Path) -> AbstractContextManager[ROBinary]:
    if (offset := archive_offset(path, _find_sfx)) is None:
        raise OSError(f'No cabinet found in {path}')
    return cast('AbstractContextManager[ROBinary]', OffsetFile(path, offset))


class _CabinetReader(ReadOnlyNativeArchive, base=True):
    '''Read cabinets, including those that span several files.'''

    __slots__ = ()
    _ARCHIVE_TYPE = 'cab'
    _SIGNATURE = _MARKER[:4]

    @staticmethod
    def _volume_opener(path: Path, stack: ExitStack) -> Callable[[str], BinaryIO]:
        directory = path.parent.resolve()
        seen = {path.resolve()}

        def open_volume(name: str) -> BinaryIO:
            # Cabinet links are DOS filenames. Never let archive metadata select
            # a directory, drive, alternate stream, or link outside the set.
            if name in ('', '.', '..') or any(char in name for char in '/\\:\x00'):
                raise OSError(f'Invalid cabinet volume name {name!r}')
            sibling = directory / name
            record_path_dependency(sibling)
            if not sibling.is_file():
                record_path_dependency(directory)
                with note_read_errors():
                    matches = [entry for entry in directory.iterdir() if entry.name.casefold() == name.casefold()]
                if len(matches) == 1:
                    sibling = matches[0]
            sibling = sibling.resolve()
            if sibling.parent != directory or sibling in seen or not sibling.is_file():
                raise OSError(f'Missing or invalid cabinet volume {name!r}')
            record_path_dependency(sibling)
            seen.add(sibling)
            return stack.enter_context(open_shared(sibling))

        return open_volume


class Cabinet(
    _CabinetReader,
    name='Microsoft CAB archive',
    id='microsoft-cab',
    file_extensions=frozenset({'.cab'}),
    priority=PRIORITY_DIRECTORY,
):
    '''A read-only Microsoft CAB archive.'''

    __slots__ = ()

    @classmethod
    def _header_match(cls: type[Cabinet], source: ROBinary) -> bool:
        header = source.read(_HEADER.size)
        return (
            header.startswith(_MARKER)
            and _cabinet_header(memoryview(header))
            and source.seek(0, 2) >= int.from_bytes(header[8:12], 'little')
            and int.from_bytes(header[16:20], 'little') >= 36
        )


class CabinetSFX(
    SFXArchive, _CabinetReader,
    name='self-extracting Microsoft CAB archive',
    id='microsoft-cab-sfx',
    file_extensions=frozenset({'.exe'}),
    priority=PRIORITY_DIRECTORY,
):
    '''A read-only self-extracting Microsoft CAB archive.

       The file must start with a valid executable header, as described in
       frit.core.file.container._sfx, and the first cabinet is found as
       described for _find_sfx(). Any further cabinets it spans are separate
       files.'''

    __slots__ = ()
    _source = staticmethod(_open_sfx)

    @classmethod
    def _archive_match(cls: type[CabinetSFX], path: Path) -> bool:
        try:
            return archive_offset(path, _find_sfx) is not None
        except OSError:
            return False


FORMATS: Final = (Cabinet, CabinetSFX) if AVAILABLE else (Cabinet,)
