# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''bzip2 compression handling for PyRMTK.'''

from __future__ import annotations

import bz2
import logging

from pathlib import Path
from typing import TYPE_CHECKING, Final

from frozendict import frozendict

from ..exceptions import ROMFileException

if TYPE_CHECKING:
    from ...types import ROBinaryFile

_logger: Final = logging.getLogger(__name__)


def get_bzip2_fileobj(path: Path) -> tuple[Path, ROBinaryFile]:
    '''Handler for bzip2 compressed files.'''
    if path.suffix != '.bz2':
        raise ROMFileException

    data = bz2.open(path, 'rb')

    return (path, data)


HANDLERS: Final = frozendict({
    '.bz2': get_bzip2_fileobj,
})

__all__ = (
    'get_bzip2_fileobj',
)
