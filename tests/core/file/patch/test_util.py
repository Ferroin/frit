# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.file.patch.util'''

from typing import TYPE_CHECKING
lazy from io import BytesIO

import pytest

from frit.core.types.format import FormatMatch
lazy from frit.core.file import open_file
lazy from frit.core.file.patch.util import combine_match, diff_runs, patch_stream, read_padded, read_patch_data
lazy from tests.helpers import assert_stream_lock_held

if TYPE_CHECKING:
    from pathlib import Path


def test_read_patch_data_path(tmp_path: Path) -> None:
    '''Paths are read completely.'''
    path = tmp_path / 'patch.bin'
    path.write_bytes(b'patch data')
    assert read_patch_data(path) == b'patch data'


def test_read_patch_data_file_info(tmp_path: Path) -> None:
    '''FileObjectInfo streams are read from the start and their position is restored.'''
    path = tmp_path / 'patch.bin'
    path.write_bytes(b'patch data')
    info = open_file(path)
    info.file.seek(6)
    assert read_patch_data(info) == b'patch data'
    assert info.file.tell() == 6


@pytest.mark.parametrize('structure, ext_match, expected', (
    (True, FormatMatch.EXTENSION_MATCH, FormatMatch.FULL_MATCH),
    (True, FormatMatch.NO_MATCH, FormatMatch.STRUCTURE_MATCH),
    (False, FormatMatch.EXTENSION_MATCH, FormatMatch.BAD_STRUCTURE),
    (False, FormatMatch.NO_MATCH, FormatMatch.NO_MATCH),
))
def test_combine_match(structure: bool, ext_match: FormatMatch, expected: FormatMatch) -> None:
    '''Structure and extension matches MUST combine as for other patch formats.'''
    assert combine_match(structure, ext_match) == expected


def test_patch_stream_path(tmp_path: Path) -> None:
    '''Paths are opened for the duration and closed afterwards.'''
    path = tmp_path / 'patch.bin'
    path.write_bytes(b'patch data')

    with patch_stream(path) as stream:
        assert stream.read() == b'patch data'

    with pytest.raises(ValueError):
        stream.read()


def test_patch_stream_file_info(tmp_path: Path) -> None:
    '''FileObjectInfo streams are used while holding their stream_lock(), and their position is restored.'''
    path = tmp_path / 'patch.bin'
    path.write_bytes(b'patch data')
    info = open_file(path)
    info.file.seek(6)

    with patch_stream(info) as stream:
        assert_stream_lock_held(stream)
        stream.seek(0)
        assert stream.read() == b'patch data'

    assert info.file.tell() == 6


def _expected_runs(source: bytes, target: bytes, length: int) -> list[range]:
    '''Reference implementation comparing one byte at a time.'''
    runs: list[range] = []
    start = None

    for idx in range(length + 1):
        a = source[idx] if idx < len(source) else 0
        b = target[idx] if idx < len(target) else 0

        if idx < length and a != b:
            start = idx if start is None else start
        elif start is not None:
            runs.append(range(start, idx))
            start = None

    return runs


@pytest.mark.parametrize('source, target', (
    (b'abcdefgh', b'abcdefgh'),
    (b'abcdefgh', b'abcXefgh'),
    (b'abcdefgh', b'abcDEFgh'),
    (b'abcdefgh', b'ABCDEFGH'),
    (b'abcdefgh', b'Abcdefgh'),
    (b'abcdefgh', b'abcdefgH'),
    (b'abcdefgh', b'abXdeXgh'),
    (b'abcdefgh', b'abcdXXXXXXXX'),
    (b'abcdefgh', b'abc'),
    (b'', b'\0\0x\0'),
    (b'abcd', b'abcd\0\0'),
))
@pytest.mark.parametrize('block_size', (1, 3, 4, 64))
def test_diff_runs(source: bytes, target: bytes, block_size: int) -> None:
    '''Differing ranges MUST be maximal regardless of block boundaries, reading past either end as zero.'''
    length = max(len(source), len(target))
    runs = list(diff_runs(BytesIO(source), len(source), BytesIO(target), len(target), length, block_size=block_size))
    assert runs == _expected_runs(source, target, length)



@pytest.mark.parametrize('source, target', (
    (b'abcdefgh', b'abcdefgh'),
    (b'abcdefgh', b'abXdeXgh'),
    (b'abcdefgh', b'ABCDEFGH'),
    (b'abcdefgh', b'abcdXXXXXXXX'),
))
@pytest.mark.parametrize('block_size', (1, 3, 64))
def test_diff_runs_progress(source: bytes, target: bytes, block_size: int) -> None:
    '''Progress MUST only report offsets before which every differing range has been yielded.'''
    length = max(len(source), len(target))
    expected = _expected_runs(source, target, length)
    yielded: list[range] = []
    reports: list[int] = []

    def progress(position: int) -> None:
        assert all(run in yielded for run in expected if run.start < position)
        reports.append(position)

    runs = diff_runs(BytesIO(source), len(source), BytesIO(target), len(target), length, block_size=block_size, progress=progress)
    yielded.extend(runs)
    assert yielded == expected
    assert reports == sorted(reports)
    assert (reports[-1] if reports else length) <= length
    if not expected or expected[-1].stop < length:
        assert reports[-1] == length

def test_read_padded() -> None:
    '''Reads MUST be padded with zeros past the given size.'''
    data = BytesIO(b'abc')
    assert read_padded(data, 3, 1, 4) == b'bc\0\0'
    assert read_padded(data, 3, 5, 2) == b'\0\0'
