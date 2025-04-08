# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''GZip compression handling for PyRMTK.'''

from __future__ import annotations

import gzip
import logging

from pathlib import Path
from typing import TYPE_CHECKING, Final

from frozendict import frozendict

from ..exceptions import ROMFileException

if TYPE_CHECKING:
    from ...types import ROBinaryFile

_logger: Final = logging.getLogger(__name__)


def get_gzip_fileobj(path: Path) -> tuple[Path, ROBinaryFile]:
    '''Handler for gzip compressed files.'''
    if path.suffix != '.gz':
        raise ROMFileException

    data = gzip.open(path, 'rb')

    return (path, data)


HANDLERS: Final = frozendict({
    '.gz': get_gzip_fileobj,
})

__all__ = (
    'get_gzip_fileobj',
)
