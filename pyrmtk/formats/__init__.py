# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format handling for pyrmtk.

   This includes a number of convenience functions for handling format
   autodetection.

   Additionally, the FORMAT_MAP mapping provides a mapping of format
   IDs to ROM format classes.'''

from __future__ import annotations

from typing import TYPE_CHECKING, Final

from frozendict import frozendict

from . import atari, nintendo
from .autodetection import AutodetectionRegistry
from .base import BaseROM, FormatMatch

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

__formats: set[type[BaseROM]] = set()
__formats |= atari._formats
__formats |= nintendo._formats

__registry = AutodetectionRegistry()

for fmt in __formats:
    __registry.register(fmt)


def formats() -> frozenset[type[BaseROM]]:
    '''Return a set of all formats included as part of pyrmtk.'''
    return frozenset(__formats)


def autodetect_formats() -> frozenset[type[BaseROM]]:
    '''Return a set of all formats registered for autodetection.

       This will initially contain all the same formats as formats().'''
    return __registry.formats()


def register(fmt: type[BaseROM]) -> None:
    '''Register a format class for autodetection.'''
    __registry.register(fmt)


def unregister(fmt: type[BaseROM]) -> None:
    '''Unregister a format class for autodetection.'''
    __registry.unregister(fmt)


def detect_format(path: Path, *, formats: Sequence[str] = [], return_all: bool = False) -> list[tuple[type[BaseROM], FormatMatch]]:
    '''Run autodetection on a given path.

       This will create a ROMFile instance for the path and try the
       file_match() method of every registered format class on it,
       returning a list of tuples consisting of a format class and
       the FormatMatch value returned by the file_match method.

       Only formats with their ID listed in `formats` will be
       checked. If `formats` is empty (the default), then all
       registered formats will be checked.

       If `return_all` is the False (the default), the only the
       best matches will be returned. Otherwise, results from all
       registered formats will be returned.'''
    return __registry.detect_format(
        path=path,
        formats=formats,
        return_all=return_all,
    )


FORMAT_MAP: Final[frozendict[str, type[BaseROM]]] = frozendict({
    x.META.id: x for x in __formats
})


__all__ = (
    'atari',
    'nintendo',
    'FORMAT_MAP',
    'FormatMatch',
)
