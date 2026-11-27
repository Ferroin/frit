# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Read Microsoft CAB archive files using the optional 7-Zip engine.'''

from typing import TYPE_CHECKING, Final

from ._seven_zip import AVAILABLE, ReadOnlyNativeArchive
from ...types.format import PRIORITY_DIRECTORY

if TYPE_CHECKING:
    from collections.abc import Callable
    from contextlib import ExitStack
    from pathlib import Path
    from typing import BinaryIO


class Cabinet(
    ReadOnlyNativeArchive,
    name='Microsoft CAB archive',
    id='microsoft-cab',
    file_extensions=frozenset({'.cab'}),
    priority=PRIORITY_DIRECTORY,
):
    '''A read-only Microsoft CAB archive.'''

    __slots__ = ()
    _ARCHIVE_TYPE = 'cab'
    _SIGNATURE = b'MSCF'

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
            if not sibling.is_file():
                matches = [entry for entry in directory.iterdir() if entry.name.casefold() == name.casefold()]
                if len(matches) == 1:
                    sibling = matches[0]
            sibling = sibling.resolve()
            if sibling.parent != directory or sibling in seen or not sibling.is_file():
                raise OSError(f'Missing or invalid cabinet volume {name!r}')
            seen.add(sibling)
            return stack.enter_context(sibling.open('rb'))

        return open_volume


FORMATS: Final = (Cabinet,) if AVAILABLE else ()
