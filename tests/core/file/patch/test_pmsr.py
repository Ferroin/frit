# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for detecting Paper Mario Star Rod patches.

The layout follows rom-patcher-js/modules/RomPatcher.format.pmsr.js in https://github.com/marcrobledo/RomPatcher.js, as
the original specification is no longer available.
'''

from types import SimpleNamespace
from typing import TYPE_CHECKING, cast
lazy from pathlib import Path

import pytest

lazy from frit.core.file.patch import REGISTRY, UnreadablePatch, load_patch
lazy from frit.core.file.patch.pmsr import StarRodFormat
lazy from frit.core.types.format import FormatMatch
lazy from tests.helpers import LockCheckedStream

if TYPE_CHECKING:
    from frit.core.file import FileObjectInfo


def record(offset: int, data: bytes) -> bytes:
    return offset.to_bytes(4, 'big') + len(data).to_bytes(4, 'big') + data


def pmsr_patch(*records: bytes, count: int | None = None) -> bytes:
    return b'PMSR' + (len(records) if count is None else count).to_bytes(4, 'big') + b''.join(records)


def write(tmp_path: Path, name: str, data: bytes) -> Path:
    path = tmp_path / name
    path.write_bytes(data)
    return path


@pytest.mark.parametrize('data', (
    pmsr_patch(),
    pmsr_patch(record(0x1000, b'abc')),
    pmsr_patch(record(0x1000, b'abc'), record(0x2800000, b'')),
    pmsr_patch(record(0x1000, b'abc')) + b'trailing',
))
def test_valid(data: bytes, tmp_path: Path) -> None:
    '''Valid patches MUST match by structure, and fully with the .mod extension.'''
    assert StarRodFormat.file_match(write(tmp_path, 'patch.mod', data)) == FormatMatch.FULL_MATCH
    assert StarRodFormat.file_match(write(tmp_path, 'patch.bin', data)) == FormatMatch.STRUCTURE_MATCH
    assert StarRodFormat.file_match(tmp_path / 'patch.mod', ignore_extensions=True) == FormatMatch.STRUCTURE_MATCH


@pytest.mark.parametrize('data', (
    b'PMSR\0\0\0',
    b'PMSX' + pmsr_patch()[4:],
    pmsr_patch(record(0x1000, b'abc'))[:-1],
    pmsr_patch(record(0x1000, b'abc'), count=2) + bytes(4),
    pmsr_patch(record(0x1000, b'abc'), count=2) + bytes(5),
    pmsr_patch(record(0x1000, b'abc'), count=2) + bytes(4) + (5).to_bytes(4, 'big') + b'abcd',
    pmsr_patch(count=0xffffffff),
))
def test_invalid(data: bytes, tmp_path: Path) -> None:
    '''Files that do not have the structure MUST NOT match, even with the .mod extension.'''
    assert StarRodFormat.file_match(write(tmp_path, 'patch.mod', data)) == FormatMatch.BAD_STRUCTURE
    assert StarRodFormat.file_match(write(tmp_path, 'patch.bin', data)) == FormatMatch.NO_MATCH


def test_file_object_info() -> None:
    '''Detection MUST read shared streams only while holding their stream_lock(), and restore their position.'''
    data = pmsr_patch(record(0x1000, b'abc'))
    stream = LockCheckedStream(data)
    stream.seek(2, 2)
    info = cast('FileObjectInfo', SimpleNamespace(file=stream, path=Path('patch.mod')))
    assert StarRodFormat.file_match(info) == FormatMatch.FULL_MATCH
    assert stream.tell() == len(data) + 2


def test_detect(tmp_path: Path) -> None:
    '''Patches MUST be detected, and MUST NOT be loadable.'''
    path = write(tmp_path, 'patch.mod', pmsr_patch(record(0x1000, b'abc')))
    detected = REGISTRY.detect_format(path)
    assert [(x.META.id, y) for x, y in detected] == [('pmsr', FormatMatch.FULL_MATCH)]

    with pytest.raises(UnreadablePatch, match='Paper Mario Star Rod Patch files can be detected but not read'):
        load_patch(path, detected[0][0])
