# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Regression tests for decoded input size limits.'''

import bz2
import gzip
import lzma
import tarfile
import zipfile

from compression import zstd
from io import BytesIO
from typing import TYPE_CHECKING

import pytest

from frit.core.file.container.bzip2 import Bzip2
from frit.core.file.container.gzip import GZip
from frit.core.file.container.tar import TAR
from frit.core.file.container.xz import XZ
from frit.core.file.container.zip import Zip
from frit.core.file.container.zstd import Zstd
from frit.core.file.expansion import ExpansionLimitError, get_max_expanded_size, open_shared_decoder, set_max_expanded_size
from frit.core.verify import verify_container

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path
    from typing import BinaryIO

    from frit.core.file.node import CompressedFile


@pytest.fixture(autouse=True)
def restore_expansion_limit() -> Iterator[None]:
    '''Restore the process setting after exercises with small limits.'''
    previous = get_max_expanded_size()
    try:
        yield
    finally:
        set_max_expanded_size(previous)


@pytest.mark.parametrize(('container', 'compress'), (
    (Bzip2, bz2.compress), (GZip, gzip.compress), (XZ, lzma.compress), (Zstd, zstd.compress),
))
def test_stream_expansion_limit(
    tmp_path: Path, container: type[CompressedFile], compress: Callable[[bytes], bytes],
) -> None:
    '''The exact limit is accepted, and a larger stream fails both reading and verification.'''
    path = tmp_path / 'stream'
    payload = b'x' * 32
    path.write_bytes(compress(payload))
    node = container(path)
    set_max_expanded_size(len(payload))
    with node.open_sequential() as stream:
        assert stream.read() == payload
        assert stream.read(1) == b''
    assert verify_container(node)['passed']

    set_max_expanded_size(len(payload) - 1)
    with node.open_sequential() as stream:
        assert stream.read(16) == payload[:16]
        with pytest.raises(ExpansionLimitError, match='31 bytes'):
            stream.read()
    assert not verify_container(node)['passed']


def test_gzip_combined_members(tmp_path: Path) -> None:
    '''Concatenated members share one limit in both stream and checksum readers.'''
    path = tmp_path / 'data.gz'
    path.write_bytes(gzip.compress(b'a' * 16) + gzip.compress(b'b' * 16))
    set_max_expanded_size(20)
    node = GZip(path)
    with node.open_sequential() as stream, pytest.raises(ExpansionLimitError):
        stream.read()
    assert not verify_container(node)['passed']


def test_zip_member_limit(tmp_path: Path) -> None:
    '''ZIP limits are per compressed member and are honored by integrity scans.'''
    path = tmp_path / 'archive.zip'
    with zipfile.ZipFile(path, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('a', b'a' * 32)
        archive.writestr('b', b'b' * 32)
        archive.writestr('c', b'c' * 33)
    node = Zip(path)
    set_max_expanded_size(32)
    for name in ('a', 'b'):
        with node.open_member(name) as stream:
            assert stream.read() == name.encode() * 32
    with pytest.raises(ExpansionLimitError):
        node.open_member('c')
    assert not verify_container(node)['passed']
    set_max_expanded_size(None)
    assert verify_container(node)['passed']


def test_tar_catalog_limit(tmp_path: Path) -> None:
    '''A compressed TAR cannot bypass the stream limit by seeking over a payload while listing members.'''
    path = tmp_path / 'archive.tar.gz'
    with tarfile.open(path, 'w:gz') as archive:
        entry = tarfile.TarInfo('a')
        entry.size = 2048
        archive.addfile(entry, BytesIO(bytes(entry.size)))
    set_max_expanded_size(1024)
    with pytest.raises(ExpansionLimitError):
        TAR(path)


@pytest.mark.parametrize(('compress', 'decompress'), (
    (bz2.compress, bz2.open), (gzip.compress, gzip.open), (lzma.compress, lzma.open), (zstd.compress, zstd.open),
))
def test_open_shared_decoder(
    tmp_path: Path, compress: Callable[[bytes], bytes], decompress: Callable[..., BinaryIO],
) -> None:
    '''open_shared_decoder() MUST decode the file, which stays readable while it is replaced, and close it with the
       reader.'''
    from frit.core.util import replace_file

    path = tmp_path / 'data'
    path.write_bytes(compress(b'data'))
    (replacement := tmp_path / 'new').write_bytes(b'')
    opened: list[BinaryIO] = []

    def decoder(file: BinaryIO) -> BinaryIO:
        opened.append(file)
        return decompress(file, 'rb')

    reader = open_shared_decoder(path, decoder)
    replace_file(replacement, path)
    assert reader.read() == b'data'
    assert reader.name == str(path)
    reader.close()
    assert reader.closed and opened[0].closed


def test_open_shared_decoder_failure(tmp_path: Path) -> None:
    '''open_shared_decoder() MUST close the file when the decoder fails.'''
    (path := tmp_path / 'data').write_bytes(b'data')
    opened: list[BinaryIO] = []

    def decoder(file: BinaryIO) -> BinaryIO:
        opened.append(file)
        raise ValueError('bad data')

    with pytest.raises(ValueError, match='bad data'):
        open_shared_decoder(path, decoder)
    assert opened[0].closed


def test_expansion_limit_and_seek_edge_cases() -> None:
    '''Negative limits and invalid seek whence values MUST raise ValueError, and unlimited seek delegates directly.'''
    from io import BytesIO

    from frit.core.file.expansion import LimitedExpansionReader, get_max_expanded_size, set_max_expanded_size

    with pytest.raises(ValueError, match='nonnegative'):
        set_max_expanded_size(-1)

    previous = get_max_expanded_size()
    try:
        set_max_expanded_size(None)
        with LimitedExpansionReader(BytesIO(b'abcdef')) as reader:
            assert reader.seek(3) == 3
            assert reader.read(2) == b'de'

        set_max_expanded_size(10)
        with LimitedExpansionReader(BytesIO(b'abcdef')) as reader:
            with pytest.raises(ValueError, match='Invalid whence'):
                reader.seek(0, 99)
    finally:
        set_max_expanded_size(previous)

