# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''zstd compression handling for PyRMTK.'''

from __future__ import annotations

import logging

from pathlib import Path
from shutil import copyfileobj
from typing import TYPE_CHECKING, Final

import pyzstd

from frozendict import frozendict

from ..exceptions import ROMFileException
from ..tempfile import SpooledChunkedTempFile

if TYPE_CHECKING:
    from ...types import ROBinaryFile

_logger: Final = logging.getLogger(__name__)


def get_zstd_fileobj(path: Path) -> tuple[Path, ROBinaryFile]:
    '''Handler for zstd compressed files.'''
    if path.suffix not in {'.zst', '.zstd'}:
        raise ROMFileException

    data = SpooledChunkedTempFile()

    with pyzstd.open(path, 'rb') as f:
        copyfileobj(f, data)

    return (path, data)


HANDLERS: Final = frozendict({
    '.zst': get_zstd_fileobj,
    '.zstd': get_zstd_fileobj,
})

__all__ = (
    'get_zstd_fileobj',
)
