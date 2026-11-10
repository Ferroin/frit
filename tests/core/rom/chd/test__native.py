# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.rom.chd._native, and for its use by CHDFile.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.rom.chd._native',
    'frit.core.rom.chd.file',
    'io',
    'pytest',
    'sys',
    'typing',
)

import sys

from io import BytesIO
from typing import TYPE_CHECKING

import pytest

import frit.core.rom.chd._native as native_module

from frit.core.rom.chd._native import NativeHunks
from frit.core.rom.chd.file import CHDFile, HunkStorage

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import BinaryIO, Final


def open_native(file: BinaryIO, *, hunk_bytes: int = 0x1000, parent: NativeHunks | None = None, has_parent: bool = False) -> NativeHunks | None:
    return NativeHunks.open(file, hunk_bytes=hunk_bytes, hunk_count=32, parent=parent, has_parent=has_parent)


def test_unavailable(chd_fixture: Callable[[str], BinaryIO], monkeypatch: pytest.MonkeyPatch) -> None:
    '''Without frit.native.chd, nothing MUST be opened, and CHDFile MUST still read hunks.'''
    monkeypatch.setitem(sys.modules, 'frit.native.chd', None)
    native_module._load.cache_clear()

    try:
        assert open_native(chd_fixture('dvd-zlib')) is None
        chd = CHDFile(chd_fixture('dvd-zlib'))
        assert chd._native is None
        assert len(chd.read_hunk(0)) == 0x1000
    finally:
        native_module._load.cache_clear()


def test_open(chd_fixture: Callable[[str], BinaryIO]) -> None:
    '''Files MUST only be opened when libchdr can read them and agrees with the parsed header.'''
    assert open_native(chd_fixture('dvd-zlib')) is not None
    assert open_native(chd_fixture('dvd-zlib'), hunk_bytes=0x800) is None
    assert open_native(BytesIO(bytes(0x1000))) is None


def test_parent(chd_fixture: Callable[[str], BinaryIO]) -> None:
    '''A CHD with a parent MUST only be opened along with its parent, and a parent MUST be ignored otherwise.'''
    parent = open_native(chd_fixture('dvd-parent'))
    assert parent is not None

    assert open_native(chd_fixture('dvd-child'), has_parent=True) is None
    assert open_native(chd_fixture('dvd-child'), parent=parent, has_parent=True) is not None
    assert open_native(chd_fixture('dvd-zlib'), parent=parent) is not None

    child = CHDFile(chd_fixture('dvd-child'), parent=CHDFile(chd_fixture('dvd-parent')))
    assert child._native is not None


def test_undecodable_hunk(chd_fixture: Callable[[str], BinaryIO]) -> None:
    '''A hunk libchdr cannot decode MUST be left to the Python codecs, which report the error.'''
    data = bytearray(chd_fixture('dvd-zlib').read())
    reference = CHDFile(BytesIO(bytes(data)))
    index = next(i for i, entry in enumerate(reference.hunk_map) if entry.storage is HunkStorage.COMPRESSED)
    entry = reference.hunk_map[index]
    data[entry.offset:entry.offset + entry.length] = bytes(entry.length)
    chd = CHDFile(BytesIO(bytes(data)))

    assert chd._native is not None
    assert chd._native.read(index) is None

    with pytest.raises(ValueError):
        chd.read_hunk(index)


def test_unverified_hunk(chd_fixture: Callable[[str], BinaryIO], monkeypatch: pytest.MonkeyPatch) -> None:
    '''Data from libchdr that fails verification MUST be discarded in favor of the Python codecs.'''
    reference = CHDFile(chd_fixture('dvd-zlib'))
    index = next(i for i, entry in enumerate(reference.hunk_map) if entry.storage is HunkStorage.COMPRESSED)
    expected = reference.read_hunk(index)
    calls: list[int] = []

    def wrong(_self: NativeHunks, hunk: int) -> bytes:
        calls.append(hunk)
        return bytes(len(expected))

    monkeypatch.setattr(NativeHunks, 'read', wrong)
    chd = CHDFile(chd_fixture('dvd-zlib'))

    assert chd.read_hunk(index) == expected
    assert calls == [index]
