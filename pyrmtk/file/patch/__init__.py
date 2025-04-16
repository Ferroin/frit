# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Patch support code for pyrmtk.file.'''

from __future__ import annotations

from typing import TYPE_CHECKING, Final

from frozendict import frozendict

from . import bps, ips, ups
from .base import Patch
from .exceptions import ApplyFailed, InvalidPatch, InvalidSource, PatchError
from .registry import REGISTRY

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from ...types.format import FormatMatch


def formats() -> frozenset[type[Patch]]:
    '''Return a set of all formats registered for autodetection.'''
    return REGISTRY.formats()


def detect_format(path: Path, *, formats: Sequence[str] = [], return_all: bool = False) -> list[tuple[type[Patch], FormatMatch]]:
    '''Run patch format autodetection on a given path.

       This will try the file_match() method of every registered format
       class on it, returning a list of tuples consisting of a format
       class and the FormatMatch value returned by the file_match method.

       Only formats with their ID listed in `formats` will be checked. If
       `formats` is empty (the default), then all registered formats
       will be checked.

       If `return_all` is the False (the default), the only the best
       matches will be returned. Otherwise, results from all registered
       formats will be returned.'''
    return REGISTRY.detect_format(
        path=path,
        formats=formats,
        return_all=return_all,
    )


FORMAT_MAP: Final[frozendict[str, type[Patch]]] = frozendict({
    x.META.id: x for x in REGISTRY.formats()
})

__all__ = (
    'bps',
    'ips',
    'ups',
    'Patch',
    'ApplyFailed',
    'InvalidPatch',
    'InvalidSource',
    'PatchError',
)
