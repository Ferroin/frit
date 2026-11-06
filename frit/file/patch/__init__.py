# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Patch support code for frit.file.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.file.node',
    'frit.file.patch.base',
    'frit.file.patch.exceptions',
    'frit.file.patch.reader',
    'frit.registry',
    'functools',
    'logging',
    'pathlib',
    'typing',
)

import logging

from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

from . import bps, bsdiff, ips, rup, ups, vcdiff
from .base import CreatablePatch, Patch
from .exceptions import ApplyFailed, InvalidPatch, InvalidSource, PatchError
from .reader import PatchLimits
from ..node import Node, get_node
from ...registry import PATCH_REGISTRY as REGISTRY

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import Final

    from .. import FileObjectInfo

_LOGGER: Final = logging.getLogger(__name__)


@lru_cache(maxsize=32)
def get_autopatches(path: Path | Node) -> Sequence[Node]:
    '''Get a list of patches to apply for automatic softpatching for a given path.'''
    ret = []

    if isinstance(path, Path):
        path = get_node(path)

    _LOGGER.info(f'Collecting autodetected patches for softpatching of {path.path}')

    for item in path.parent.children:
        if any(item.path.name.startswith(f'{path.path.stem}{x}') for x in REGISTRY.extensions):
            ret.append(item)

    return sorted(
        ret,
        key=lambda x: x.name.split('.')[-1],
    )


@lru_cache(maxsize=32)
def load_patch(path: Path | FileObjectInfo, cls: type[Patch]) -> Patch:
    '''Load a patch from a given path.

       This uses an LRU cache to avoid rebuilding Patch objects
       too frequently.'''
    return cls(path)


__all__: Final = (
    'ApplyFailed',
    'bps',
    'bsdiff',
    'CreatablePatch',
    'get_autopatches',
    'InvalidPatch',
    'InvalidSource',
    'ips',
    'load_patch',
    'Patch',
    'PatchError',
    'PatchLimits',
    'REGISTRY',
    'rup',
    'ups',
    'vcdiff',
)
