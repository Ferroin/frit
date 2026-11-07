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
from pathlib import Path, PurePath
from typing import TYPE_CHECKING

from . import bps, bsdiff, ips, rup, ups, vcdiff
from .base import CreatablePatch, Patch
from .exceptions import ApplyFailed, InvalidPatch, InvalidSource, PatchError
from .reader import PatchLimits
from ..node import Archive, ArchiveMemberBase, CompressedFile, Node, get_node
from ...registry import PATCH_REGISTRY as REGISTRY

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Final

    from .. import FileObjectInfo
    from ...types.file import ROBinaryFile, RWBinaryFile

_LOGGER: Final = logging.getLogger(__name__)


# Softpatch extensions in the order they are tried for each slot. The first
# four mirror RetroArch (tasks/task_patch.c); frit's other formats follow.
_AUTOPATCH_FORMATS: Final = (
    ('.ips', ips.IPSPatch),
    ('.bps', bps.BPSPatch),
    ('.ups', ups.UPSPatch),
    ('.xdelta', vcdiff.VCDIFFPatch),
    ('.xdelta3', vcdiff.VCDIFFPatch),
    ('.vcd', vcdiff.VCDIFFPatch),
    ('.vcdiff', vcdiff.VCDIFFPatch),
    ('.bsdiff', bsdiff.BSDiffPatch),
    ('.bdf', bsdiff.BSDiffPatch),
    ('.rup', rup.RUPPatch),
)

# The unnumbered slot, followed by numbered slots 1 to 9, as in RetroArch.
_AUTOPATCH_SLOTS: Final = 10


def _strip_extension(name: str) -> str:
    '''Remove the last extension, keeping names whose only dot is the first character.'''
    dot = name.rfind('.')
    return name[:dot] if dot > 0 else name


def _autopatch_base(node: Node) -> Path | None:
    '''Return the path that softpatch names are built from, or None if there is no content.

       Archive members use the member name next to the archive, and
       compressed files use the name of the uncompressed file.'''
    match node:
        case Archive():
            if node.default_member is None:
                return None

            directory, name = node.path.parent, PurePath(node.default_member).name
        case ArchiveMemberBase():
            directory, name = node.archive.path.parent, PurePath(node.member_path).name
        case CompressedFile():
            directory, name = node.path.parent, node.path.stem
        case _:
            directory, name = node.path.parent, node.path.name

    return directory / _strip_extension(name)


def autopatch_candidates(path: Path | Node) -> tuple[tuple[tuple[Path, type[Patch]], ...], ...]:
    '''Return existing softpatch files for each slot, in lookup order.

       Slot 0 uses `<base><extension>`, and slots 1 to 9 append the slot
       number, such as `<base>.ips1`. Each slot lists the existing files in
       extension precedence order with the patch type their extension
       implies. The result ends at the first slot without any existing file.'''
    node = get_node(path) if isinstance(path, Path) else path
    base = _autopatch_base(node)

    if base is None:
        return ()

    _LOGGER.info(f'Collecting autodetected patches for softpatching of {node.path}')
    ret = []

    for slot in range(_AUTOPATCH_SLOTS):
        suffix = str(slot) if slot else ''
        candidates = tuple(filter(
            lambda x: x[0].is_file(),
            ((base.with_name(f'{base.name}{extension}{suffix}'), patch_type) for extension, patch_type in _AUTOPATCH_FORMATS),
        ))

        if not candidates:
            break

        ret.append(candidates)

    return tuple(ret)


def get_autopatches(path: Path | Node) -> tuple[Path, ...]:
    '''Get the preferred softpatch file for each slot, in application order.

       A preferred file that fails to load or apply is skipped in favor of
       the next file in its slot by apply_autopatches().'''
    return tuple(slot[0][0] for slot in autopatch_candidates(path))


def apply_autopatches(
    path: Path | Node,
    source: ROBinaryFile,
    new_target: Callable[[], RWBinaryFile],
) -> tuple[tuple[Patch, ...], ROBinaryFile]:
    '''Apply automatically detected softpatches to a source stream.

       For each slot, the first file that loads and applies successfully
       is used, and application stops at the first slot where no file
       applies. Each patch applies to the output of the previous one,
       written to a stream created by `new_target`. Returns the applied
       patches and the final stream, which is `source` if none applied.'''
    applied: list[Patch] = []
    current: ROBinaryFile = source

    for slot in autopatch_candidates(path):
        for candidate, patch_type in slot:
            target = new_target()

            try:
                loaded = patch_type(candidate)
            except (PatchError, OSError, ValueError) as error:
                _LOGGER.warning(f'Skipping softpatch {candidate}: {error!r}')
                target.close()
                continue

            try:
                current.seek(0)
                loaded.apply(current, target)
            except (PatchError, OSError, ValueError) as error:
                _LOGGER.warning(f'Skipping softpatch {candidate}: {error!r}')
                target.close()
                loaded.close()
                continue

            _LOGGER.info(f'Softpatching {path} with {candidate}')
            target.seek(0)
            applied.append(loaded)

            if current is not source:
                current.close()

            current = target
            break
        else:
            break

    return tuple(applied), current


@lru_cache(maxsize=32)
def load_patch(path: Path | FileObjectInfo, cls: type[Patch]) -> Patch:
    '''Load a patch from a given path.

       This uses an LRU cache to avoid rebuilding Patch objects
       too frequently.'''
    return cls(path)


__all__: Final = (
    'ApplyFailed',
    'apply_autopatches',
    'autopatch_candidates',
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
