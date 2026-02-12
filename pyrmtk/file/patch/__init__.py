# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Patch support code for pyrmtk.file.'''

from __future__ import annotations

import logging

from functools import lru_cache
from typing import TYPE_CHECKING, Final

from . import bps, ips, ups
from .base import CreatablePatch, Patch
from .exceptions import ApplyFailed, InvalidPatch, InvalidSource, PatchError
from ..node import Node, get_node
from ...registry import PATCH_REGISTRY as REGISTRY

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from .. import FileObjectInfo

_logger: Final = logging.getLogger(__name__)


@lru_cache(maxsize=32)
def get_autopatches(path: Path | Node) -> Sequence[str]:
    '''Get a list of patches to apply for automatic softpatching for a givne path.'''
    ret = []

    if isinstance(path, Path):
        path = get_node(path)

    _logger.info(f'Collecting autodetected patches for softpatching of {path.path}')

    for item in path.parent.children:
        if any(item.path.name.startswith(f'{item.path.stem}{x}') for x in REGISTRY.extensions):
            ret.append(str(item))

    return sorted(
        ret,
        key=lambda x: x.split('.')[-1],
    )


@lru_cache(maxsize=32)
def load_patch(path: Path | FileObjectInfo, cls: type[Patch]) -> Patch:
    '''Load a patch from a given path.

       This uses an LRU cache to avoid rebuilding Patch objects
       too frequently.'''
    return cls(path)


__all__ = (
    'ApplyFailed',
    'bps',
    'CreatablePatch',
    'get_autopatches',
    'InvalidPatch',
    'InvalidSource',
    'ips',
    'load_patch',
    'Patch',
    'PatchError',
    'REGISTRY',
    'ups',
)
