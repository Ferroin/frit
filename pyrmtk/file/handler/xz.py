# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''XZ compression handling for PyRMTK.'''

from __future__ import annotations

import logging
import lzma

from pathlib import Path
from typing import TYPE_CHECKING, Final

from frozendict import frozendict

from ..exceptions import ROMFileException

if TYPE_CHECKING:
    from ...types import ROBinaryFile

_logger: Final = logging.getLogger(__name__)


def get_xz_fileobj(path: Path) -> tuple[Path, ROBinaryFile]:
    '''Handler for xz compressed files.'''
    if path.suffix not in {'.xz', '.lzma'}:
        raise ROMFileException

    data = lzma.open(path, 'rb')

    return (path, data)


HANDLERS: Final = frozendict({
    '.lzma': get_xz_fileobj,
    '.xz': get_xz_fileobj,
})

__all__ = (
    'get_xz_fileobj',
)
