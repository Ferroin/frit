# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Patch support code for pyrmtk.file.'''

from __future__ import annotations

import logging

from typing import TYPE_CHECKING, Final

from . import bps, ips, ups
from .base import Patch
from .exceptions import ApplyFailed, InvalidPatch, InvalidSource, PatchError
from .registry import REGISTRY

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

_logger: Final = logging.getLogger(__name__)


def get_autopatches(path: Path) -> Sequence[str]:
    '''Get a list of patches to apply for automatic softpatching for a givne path.'''
    ret = []
    patch_name = path.stem

    _logger.info(f'Collecting autodetected patches for softpatching of {path}')

    for extension in sorted(REGISTRY.extensions):
        for item in sorted(
            [
                x for x in path.parent.glob(f'{patch_name}{extension}*')
            ],
            key=lambda x: x.suffix,
        ):
            _logger.info(f'Found patch {item}')
            ret.append(str(item))

    return ret


__all__ = (
    'ApplyFailed',
    'bps',
    'InvalidPatch',
    'InvalidSource',
    'ips',
    'Patch',
    'PatchError',
    'REGISTRY',
    'ups',
)
