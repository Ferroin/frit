# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for copying seekable and non-seekable binary streams.'''

from __future__ import annotations

from io import BytesIO, UnsupportedOperation
from typing import TYPE_CHECKING, cast
from zipfile import ZipFile

import pytest

from frit.util import copy_file_data

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Self

    from frit.types.file import ROBinary, WRBinary


class _Nonseekable(BytesIO):
    __slots__ = ()

    def tell(self: Self) -> int:
        raise UnsupportedOperation('not seekable')

    def seek(self: Self, offset: int, whence: int = 0) -> int:
        raise UnsupportedOperation('not seekable')


class _Reader:
    __slots__ = ('stream',)

    def __init__(self: Self, data: bytes) -> None:
        self.stream = BytesIO(data)

    def read(self: Self, size: int = -1) -> bytes:
        return self.stream.read(size)


class _Writer:
    __slots__ = ('stream',)

    def __init__(self: Self) -> None:
        self.stream = BytesIO()

    def write(self: Self, data: bytes) -> int:
        return self.stream.write(data)


@pytest.mark.parametrize('source_type', (_Reader, _Nonseekable))
@pytest.mark.parametrize('target_type', (_Writer, _Nonseekable))
def test_nonseekable_copy(
    source_type: type[_Reader] | type[_Nonseekable], target_type: type[_Writer] | type[_Nonseekable],
) -> None:
    '''Copying MUST support streams with absent or unsupported positioning methods.'''
    source = source_type(b'contents')
    target = target_type()

    copy_file_data(cast('ROBinary', source), target, buffer_size=2)

    stream = target.stream if isinstance(target, _Writer) else target
    assert stream.getvalue() == b'contents'


def test_zip_write_stream(tmp_path: Path) -> None:
    '''A ZIP member write stream MUST accept data without seek/tell errors.'''
    path = tmp_path / 'target.zip'

    with ZipFile(path, 'w') as archive:
        with archive.open('member', 'w') as target:
            copy_file_data(BytesIO(b'contents'), target)

    with ZipFile(path) as archive:
        assert archive.read('member') == b'contents'


@pytest.mark.parametrize('transform', (False, True))
def test_seekable_copy(transform: bool) -> None:
    '''Offsets and saved stream positions MUST be preserved with default buffering.'''
    source = BytesIO(b'abcdef')
    target = BytesIO(b'12345678')
    source.seek(4)
    target.seek(3)

    copy_file_data(source, target, source_offset=2, target_offset=1, transform=bytes.upper if transform else None)

    assert source.tell() == 4
    assert target.tell() == 3
    assert target.getvalue() == (b'1CDEF678' if transform else b'1cdef678')


@pytest.mark.parametrize('source_offset, target_offset', ((-1, 0), (0, -1)))
def test_negative_offsets(source_offset: int, target_offset: int) -> None:
    '''Negative offsets MUST be rejected.'''
    with pytest.raises(ValueError, match='Offsets must be at least 0'):
        copy_file_data(BytesIO(), BytesIO(), source_offset=source_offset, target_offset=target_offset)


def test_invalid_buffer_size() -> None:
    '''Negative explicit buffer sizes MUST be rejected.'''
    with pytest.raises(ValueError, match='Buffer size must be at least 1'):
        copy_file_data(BytesIO(), BytesIO(), buffer_size=-2)


def test_source_offset_past_end() -> None:
    '''An invalid source offset MUST restore the original source position.'''
    source = BytesIO(b'abc')
    source.seek(1)

    with pytest.raises(ValueError, match='Offset is beyond end of source file'):
        copy_file_data(source, BytesIO(), source_offset=4)

    assert source.tell() == 1


@pytest.mark.parametrize('source_offset, target_offset, message', (
    (1, 0, 'Non-zero source offset'),
    (0, 1, 'Non-zero target offset'),
))
def test_nonseekable_offsets(source_offset: int, target_offset: int, message: str) -> None:
    '''Nonzero offsets on non-seekable streams MUST warn and copy the remaining data.'''
    target = _Writer()

    with pytest.warns(RuntimeWarning, match=message):
        copy_file_data(
            cast('ROBinary', _Reader(b'abc')), cast('WRBinary', target),
            source_offset=source_offset, target_offset=target_offset,
        )

    assert target.stream.getvalue() == b'abc'
