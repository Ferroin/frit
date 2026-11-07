# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''File access interface for frit.

   This provides a high-level interface intended to operate consistently
   with how most emulators would interact with the ROM files.'''


from __future__ import annotations

__lazy_modules__: Final = (
    'contextlib',
    'dataclasses',
    'frit.file.node',
    'frit.file.tempfile',
    'frit.types.cache',
    'frit.types.exceptions',
    'itertools',
    'logging',
    'pathlib',
    'threading',
    'typing',
)

import contextlib
import logging

from dataclasses import dataclass
from itertools import chain
from pathlib import Path
from threading import Condition, RLock
from typing import TYPE_CHECKING

import frit.file.tempfile as tempfile

from . import container, patch
from .node import FileBase, Node, get_node
from ..types.cache import Cache
from ..types.exceptions import InvalidPath, SoftPatchFailed

if TYPE_CHECKING:
    from collections.abc import Generator, Sequence
    from typing import Final, Self

    from ..types.file import ROBinaryFile

_LOGGER: Final = logging.getLogger(__name__)


@dataclass(kw_only=True, frozen=True, slots=True)
class FileObjectInfo:
    file: ROBinaryFile
    patches: Sequence[patch.Patch]
    unpatched_file: ROBinaryFile
    path: Path
    node: Node

    def __del__(self: Self) -> None:
        for p in self.patches:
            try:
                if not p.closed:
                    p.close()
            except OSError:
                pass

        try:
            if not self.unpatched_file.closed:
                self.unpatched_file.close()
        except OSError:
            pass


type _OpenFileKey = tuple[Path, tuple[str | Path | patch.Patch, ...], bool]
_OPEN_FILE_CACHE: Final[Cache[
    _OpenFileKey,
    FileObjectInfo,
]] = Cache(maxsize=32)
_OPEN_FILE_KEYS: Final[set[_OpenFileKey]] = set()
_OPEN_FILE_KEYS_LOCK: Final = Condition(RLock())


@contextlib.contextmanager
def __of_lock(key: _OpenFileKey) -> Generator[None, None, None]:
    with _OPEN_FILE_KEYS_LOCK:
        _OPEN_FILE_KEYS_LOCK.wait_for(lambda: key not in _OPEN_FILE_KEYS)
        _OPEN_FILE_KEYS.add(key)

    try:
        yield
    finally:
        with _OPEN_FILE_KEYS_LOCK:
            _OPEN_FILE_KEYS.remove(key)
            _OPEN_FILE_KEYS_LOCK.notify_all()


def open_file(
    filename: Path,
    /, *,
    patches: Sequence[str | Path | patch.Patch] = (),
    autopatch: bool = False,
) -> FileObjectInfo:
    '''Open a file, processing patches and containers as requested.

       This uses a small, thread-safe, internal LRU cache to avoid having
       to handle the processing overhead for frequently opened files.'''
    key = (
        filename,
        tuple(patches),
        autopatch,
    )

    with __of_lock(key):
        if key in _OPEN_FILE_CACHE:
            ret = _OPEN_FILE_CACHE[key]

            if not ret.file.closed:
                return ret

            del _OPEN_FILE_CACHE[key]

        node = get_node(filename)

        if isinstance(node, FileBase):
            file = node.open('r')
        else:
            raise InvalidPath

        applied_patches = []
        patched = file

        if autopatch:
            autopatches = patch.get_autopatches(node)
        else:
            autopatches = []

        if patches or autopatches:
            for p in chain(autopatches, patches):
                match p:
                    case str() | Path():
                        if isinstance(p, str):
                            p = Path(p)

                        foi = open_file(p, autopatch=False)

                        match patch.REGISTRY.detect_format(foi):
                            case []:
                                raise SoftPatchFailed(f'Could not determine format of {patch} patch file')
                            case [(fmt, _)]:
                                applied_patches.append(patch.load_patch(foi, fmt))
                            case _:
                                raise SoftPatchFailed(f'Multiple patch formats match {patch}')
                    case patch.Patch():
                        applied_patches.append(p)
                    case _:
                        raise SoftPatchFailed(f'Invalid patch specification: {patch}')

                new_data = tempfile.SpooledCompressedTempFile()
                _LOGGER.info(f'Softpatching {filename} with {applied_patches[-1].name}')
                applied_patches[-1].apply(patched, new_data)
                patched = new_data
                patched.seek(0)

            file.seek(0)

        ret = FileObjectInfo(
            file=patched,
            patches=tuple(applied_patches),
            unpatched_file=file,
            path=filename,
            node=node,
        )

        _OPEN_FILE_CACHE[key] = ret

        return ret


__all__: Final = (
    'container',
    'open_file',
    'patch',
    'tempfile',
)
