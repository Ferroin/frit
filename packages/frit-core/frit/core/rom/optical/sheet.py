# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Reading the names of the files that a disc image descriptor refers to.

   The names are read from the descriptor alone, so they are also available
   for images that cannot be loaded because some of their files are missing.'''

from typing import TYPE_CHECKING, Final
lazy from pathlib import PurePath

lazy from .base import MAX_CUE_SIZE
lazy from .cue import cue_file_names
lazy from .gdi import gdi_file_names
lazy from .mds import mds_file_names
lazy from .toc import toc_file_names
lazy from ...types.format import InvalidFormat

if TYPE_CHECKING:
    from ...file import FileObjectInfo

NAMED_EXTENSIONS: Final = frozenset({'.ccd', '.cue', '.gdi', '.mds', '.toc'})
'''The extensions, in lower case, of the descriptors that referenced_names() reads.'''


def referenced_names(file: FileObjectInfo) -> tuple[str, ...]:
    '''Return the names of the files that a disc image descriptor opened by frit.core.file.open_file() refers to.

       The kind of descriptor is chosen by the extension of the file, or of the file in it if it is compressed, which
       MUST be one of NAMED_EXTENSIONS. The files are neither opened nor looked for, and the names are those written in
       the descriptor, without duplicates. CUE, GDI, and TOC files are read as UTF-8, or as Latin-1 if they are not valid
       UTF-8, and may be no larger than frit.core.rom.optical.base.MAX_CUE_SIZE. CCD files do not name their files, so the
       names are those that follow from the name of the CCD file, whatever it contains.

       Raises InvalidFormat if the names cannot be read.'''
    name = file.node.file_name
    extension = PurePath(name).suffix.lower()

    if extension == '.ccd':
        stem = PurePath(name).stem
        return f'{stem}.img', f'{stem}.sub'

    try:
        if extension == '.mds':
            return mds_file_names(file.file, name=name)

        readers = {'.cue': cue_file_names, '.gdi': gdi_file_names, '.toc': toc_file_names}

        if extension not in readers:
            raise ValueError(f'{extension or "This"} is not the extension of a disc image descriptor')

        if file.file.seek(0, 2) > MAX_CUE_SIZE:
            raise ValueError('File is too large to be a disc image descriptor')

        try:
            return readers[extension](file.file)
        except UnicodeDecodeError:
            return readers[extension](file.file, encoding='latin-1')
    except (NotImplementedError, ValueError) as exc:
        raise InvalidFormat(f'Cannot read the names of the files that {name} refers to: {exc}') from exc
    finally:
        file.file.seek(0)
