# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''File access interface for pyrmtk.

   This provides a high-level interface intended to operate consistently
   with how most emulators would interact with the ROM files.'''


from __future__ import annotations

import contextlib
import logging

from dataclasses import dataclass
from itertools import chain
from pathlib import Path
from threading import RLock
from typing import TYPE_CHECKING, Final, Self, cast

from . import container, patch, tempfile
from ..types.cache import Cache
from ..types.exceptions import SoftPatchFailed
from ..types.file import ROBinaryFile, WRBinary

if TYPE_CHECKING:
    from collections.abc import Generator, Sequence

_logger: Final = logging.getLogger(__name__)


@dataclass(kw_only=True, frozen=True, slots=True)
class FileObjectInfo:
    file: ROBinaryFile
    patches: Sequence[patch.Patch]
    unpatched_file: ROBinaryFile
    path: Path
    member: str | None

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


type _OPEN_FILE_KEY = tuple[Path, tuple[str | Path | patch.Patch, ...], bool, bool]
_OPEN_FILE_CACHE: Final[Cache[
    _OPEN_FILE_KEY,
    FileObjectInfo,
]] = Cache(maxsize=32)
_OPEN_FILE_KEYS: Final[set[_OPEN_FILE_KEY]] = set()
_OPEN_FILE_KEYS_LOCK: Final = RLock()


@contextlib.contextmanager
def __of_lock(key: _OPEN_FILE_KEY) -> Generator[None, None, None]:
    locked = False

    while not locked:
        with _OPEN_FILE_KEYS_LOCK:
            if key not in _OPEN_FILE_KEYS:
                _OPEN_FILE_KEYS.add(key)
                locked = True

    yield

    with _OPEN_FILE_KEYS_LOCK:
        _OPEN_FILE_KEYS.remove(key)


def open_file(
    filename: Path,
    /, *,
    patches: Sequence[str | Path | patch.Patch] = [],
    autopatch: bool = False,
    handle_containers: bool = True,
) -> FileObjectInfo:
    '''Open a file, processing patches and containers as requested.

       This uses a small, thread-safe, internal LRU cache to avoid having
       to handle the processing overhead for frequently opened files.'''
    key = (
        filename,
        tuple(patches),
        autopatch,
        handle_containers,
    )

    with __of_lock(key):
        if key in _OPEN_FILE_CACHE:
            ret = _OPEN_FILE_CACHE[key]

            if not ret.file.closed:
                return ret

            del _OPEN_FILE_CACHE[key]

        member: str | None = None

        if handle_containers:
            match container.REGISTRY.detect_format(filename):
                case [(C, _)]:
                    file: tempfile.SpooledCompressedTempFile | ROBinaryFile = tempfile.SpooledCompressedTempFile()
                    _cont = C(filename)

                    try:
                        member = _cont.name
                    except AttributeError:
                        file = filename.open('rb')
                    else:
                        _cont.extract(cast(WRBinary, file))
                        file.seek(0, 0)
                        filename = _cont.path
                case []:
                    file = filename.open('rb')
                case _:
                    raise ValueError(f'Multiple cotainer formats match {filename}')
        else:
            file = filename.open('rb')

        applied_patches = []
        patched = file

        if autopatch:
            autopatches = patch.get_autopatches(filename)
        else:
            autopatches = []

        if patches or autopatches:
            for p in chain(autopatches, patches):
                match p:
                    case str() | Path():
                        match patch.REGISTRY.detect_format(Path(p)):
                            case []:
                                raise SoftPatchFailed(f'Could not determine format of {patch} patch file')
                            case [(fmt, _)]:
                                applied_patches.append(patch.load_patch(Path(p), fmt))
                            case _:
                                raise SoftPatchFailed(f'Multiple patch formats match {patch}')
                    case patch.Patch():
                        applied_patches.append(p)
                    case _:
                        raise SoftPatchFailed(f'Invalid patch specification: {patch}')

                new_data = tempfile.SpooledCompressedTempFile()
                _logger.info(f'Softpatching {filename} with {applied_patches[-1].name}')
                applied_patches[-1].apply(patched, new_data)
                patched = new_data
                patched.seek(0)

            file.seek(0)

        ret = FileObjectInfo(
            file=patched,
            patches=applied_patches,
            unpatched_file=file,
            path=filename,
            member=member,
        )

        _OPEN_FILE_CACHE[key] = ret

        return ret


__all__ = (
    'container',
    'open_file',
    'patch',
    'tempfile',
)
