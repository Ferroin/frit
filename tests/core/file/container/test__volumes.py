# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for contiguous volume discovery and the split archive stream contract.'''

from typing import TYPE_CHECKING

import pytest

lazy from frit.core.file.container._volumes import VolumeFile, numbered_paths

if TYPE_CHECKING:
    from pathlib import Path


def test_volume_stream(tmp_path: Path) -> None:
    first = tmp_path / 'archive.001'
    second = tmp_path / 'archive.002'
    first.write_bytes(b'abc')
    second.write_bytes(b'def')
    (tmp_path / 'archive.004').write_bytes(b'ignored after a gap')
    paths = numbered_paths(first)
    assert paths == (first, second)

    with VolumeFile(paths) as stream:
        assert stream.readable()
        assert stream.starts == (0, 3)
        assert stream.seek(2) == 2
        assert stream.read(2) == b'cd'
        assert stream.tell() == 4
        stream.replace_tail(5, b'XYZ')
        assert stream.seek(-4, 2) == 4
        assert stream.read(None) == b'eXYZ'
        assert stream.read(0) == b''
        with pytest.raises(ValueError, match='Invalid whence'):
            stream.seek(0, 99)
        with pytest.raises(OSError, match='before its start'):
            stream.seek(-1)

    with pytest.raises(ValueError, match='closed'):
        stream.seek(0)
    with pytest.raises(ValueError, match='closed'):
        stream.read()


def test_truncated_volume(tmp_path: Path) -> None:
    path = tmp_path / 'archive.001'
    path.write_bytes(b'abc')
    with VolumeFile((path,)) as stream:
        path.write_bytes(b'a')
        with pytest.raises(OSError, match='volume was truncated'):
            stream.read()
