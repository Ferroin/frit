# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for xz streams produced independently by the standard library.

   Stream operations follow https://docs.python.org/3/library/lzma.html
'''

import lzma

from typing import TYPE_CHECKING, Final
lazy import zlib

lazy from io import BytesIO

import pytest

lazy from frit.core.file.container.xz import XZ
lazy from tests.helpers import require_symlinks

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


@pytest.mark.parametrize('payload', (b'', b'compressed payload\0\xff' * 100))
def test_read_create_write(payload: bytes, tmp_path: Path) -> None:
    '''Streams MUST read independent fixtures and write independently decodable output.'''
    source = tmp_path / 'source.xz'
    source.write_bytes(lzma.compress(payload))
    node = XZ(source)
    with node.open('r') as stream:
        assert stream.read() == payload
    assert XZ._structure_match(source)
    target = tmp_path / 'target.xz'
    result = XZ._create_from_stream(BytesIO(payload), target)
    assert isinstance(result, XZ)
    assert lzma.decompress(target.read_bytes()) == payload
    writable = tmp_path / 'writable.xz'
    with XZ(writable).open('w') as stream:
        stream.write(payload)
    assert lzma.decompress(writable.read_bytes()) == payload


def test_missing_source(tmp_path: Path) -> None:
    '''A nonexistent path MUST fail the structure check.'''
    assert not XZ._structure_match(tmp_path / 'missing.xz')


def test_invalid_compressed_stream(tmp_path: Path) -> None:
    '''A filename alone MUST NOT identify an invalid compressed stream.'''
    source = tmp_path / 'invalid.xz'
    source.write_bytes(b'invalid compressed data')
    assert not XZ._structure_match(source)


@pytest.mark.parametrize('kind', ('file', 'dangling'))
@pytest.mark.parametrize('method', ('create', 'open'))
def test_write_existing_destination(kind: str, method: str, tmp_path: Path) -> None:
    '''Writing MUST NOT replace an existing path or follow a dangling symbolic link.'''
    target = tmp_path / 'target'
    linked = tmp_path / 'linked'
    if kind == 'file':
        target.write_bytes(b'existing')
    else:
        require_symlinks(tmp_path)
        target.symlink_to(linked)

    with pytest.raises(FileExistsError):
        if method == 'create':
            XZ._create_from_stream(BytesIO(b'payload'), target)
        else:
            XZ(target).open('w').close()

    if kind == 'file':
        assert target.read_bytes() == b'existing'
    else:
        assert target.is_symlink()
        assert not linked.exists()


def test_name() -> None:
    '''The container MUST be named for the formats it handles.'''
    assert XZ.META.name == 'XZ/LZMA compressed file'


@pytest.mark.parametrize('suffix', ('.xz', '.lzma', '.LZMA'))
@pytest.mark.parametrize('method', ('create', 'open'))
def test_write_format(suffix: str, method: str, tmp_path: Path) -> None:
    '''Writers MUST produce the XZ format whatever the extension of the target.'''
    target = tmp_path / f'target{suffix}'
    if method == 'create':
        XZ._create_from_stream(BytesIO(b'payload'), target)
    else:
        with XZ(target).open('w') as stream:
            stream.write(b'payload')
    assert lzma.decompress(target.read_bytes(), format=lzma.FORMAT_XZ) == b'payload'


def test_read_legacy_lzma(tmp_path: Path) -> None:
    '''Legacy LZMA files MUST still be detected and read.'''
    source = tmp_path / 'source.lzma'
    source.write_bytes(lzma.compress(b'payload', format=lzma.FORMAT_ALONE))
    assert XZ._structure_match(source)
    with XZ(source).open('r') as stream:
        assert stream.read() == b'payload'


# The structure of XZ streams used below follows the XZ file format specification, version 1.2.1:
# https://tukaani.org/xz/xz-file-format.txt
_PAYLOAD: Final = bytes(range(0x100)) * 0x200


def _varint(value: int) -> bytes:
    '''Encode a multibyte integer as described in section 1.2 of the specification.'''
    ret = bytearray()
    while value >= 0x80:
        ret.append(value & 0x7F | 0x80)
        value >>= 7
    ret.append(value)
    return bytes(ret)


def _split(payload: bytes = _PAYLOAD) -> tuple[bytes, bytes, bytes]:
    '''Split a stream produced by lzma into its header, its blocks, and the body of its index.'''
    data = lzma.compress(payload, format=lzma.FORMAT_XZ)
    index_size = (int.from_bytes(data[-8:-4], 'little') + 1) * 4
    index = data[-12 - index_size:-12]
    # Drop the padding and CRC32 of the index, leaving the indicator, record count, and records.
    body = index[:-4].rstrip(b'\0') if index[1] else index[:2]
    return data[:12], data[12:-12 - index_size], body


def _stream(header: bytes, blocks: bytes, body: bytes, *, padding: bytes | None = None, flags: bytes | None = None) -> bytes:
    '''Assemble a stream from its parts, with a valid index CRC32, footer, and footer CRC32.'''
    index = body + (bytes(-len(body) % 4) if padding is None else padding)
    index += zlib.crc32(index).to_bytes(4, 'little')
    stored = (len(index) // 4 - 1).to_bytes(4, 'little') + (header[6:8] if flags is None else flags)
    return header + blocks + index + zlib.crc32(stored).to_bytes(4, 'little') + stored + b'YZ'


def _read(data: bytes) -> int:
    '''The amount of data the lzma module reads from a file.'''
    with lzma.open(BytesIO(data)) as stream:
        return len(stream.read())


@pytest.mark.parametrize('data', (
    pytest.param(lzma.compress(_PAYLOAD), id='single'),
    pytest.param(lzma.compress(b''), id='empty'),
    pytest.param(lzma.compress(_PAYLOAD) + lzma.compress(b'tail'), id='concatenated'),
    pytest.param(lzma.compress(_PAYLOAD, check=lzma.CHECK_NONE), id='no-check'),
    pytest.param(lzma.compress(_PAYLOAD, check=lzma.CHECK_SHA256), id='sha256'),
))
def test_recorded_size(data: bytes, tmp_path: Path) -> None:
    '''The size MUST be the sum of the uncompressed sizes in the indexes of every stream, as read by lzma.'''
    source = tmp_path / 'source.xz'
    source.write_bytes(data)
    assert XZ(source).recorded_size() == _read(data)


def test_recorded_size_reassembled() -> None:
    '''The test helpers MUST reassemble streams exactly, so that the variants below differ only as intended.'''
    assert _stream(*_split()) == lzma.compress(_PAYLOAD)
    assert _stream(*_split(b'')) == lzma.compress(b'')


def _variants() -> Iterator[tuple[str, bytes]]:
    header, blocks, body = _split()
    valid = _stream(header, blocks, body)
    records = body[2:]
    yield 'legacy-lzma', lzma.compress(_PAYLOAD, format=lzma.FORMAT_ALONE)
    yield 'too-short', header
    yield 'trailing-padding', valid + bytes(4)
    yield 'padding-between-streams', valid + bytes(4) + valid
    yield 'trailing-data', valid + b'junk'
    yield 'truncated', valid[:-4]
    yield 'footer-magic', valid[:-2] + b'ZY'
    yield 'footer-crc', valid[:-12] + bytes(4) + valid[-8:]
    stored = (len(valid) // 4).to_bytes(4, 'little') + header[6:8]
    yield 'index-before-start', valid[:-12] + zlib.crc32(stored).to_bytes(4, 'little') + stored + b'YZ'
    yield 'index-crc', valid[:-13] + bytes((valid[-13] ^ 1,)) + valid[-12:]
    yield 'index-indicator', _stream(header, blocks, b'\x01' + body[1:])
    yield 'missing-record', _stream(header, blocks, b'\x00\x7f' + records)
    yield 'non-minimal-integer', _stream(header, blocks, b'\x00\x81\x00' + records)
    yield 'overlong-integer', _stream(header, blocks, b'\x00' + b'\x80' * 9 + b'\x01' + records)
    yield 'index-padding-value', _stream(header, blocks, body, padding=b'\x01' * (-len(body) % 4 or 4))
    yield 'index-padding-size', _stream(header, blocks, body, padding=bytes(-len(body) % 4 + 4))
    yield 'blocks-before-start', _stream(header, blocks, b'\x00\x01' + _varint(len(blocks) + 0x40) + _varint(len(_PAYLOAD)))
    yield 'flags-mismatch', _stream(header, blocks, body, flags=b'\x00\x0a')
    yield 'header-crc', header[:8] + bytes(4) + valid[12:]


@pytest.mark.parametrize('data', tuple(pytest.param(data, id=name) for name, data in _variants()))
def test_recorded_size_unavailable(data: bytes, tmp_path: Path) -> None:
    '''No size MUST be returned for files that are not made up only of complete, undamaged XZ streams.'''
    source = tmp_path / 'source.xz'
    source.write_bytes(data)
    assert XZ(source).recorded_size() is None


def test_recorded_size_index_limit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Indexes larger than the limit MUST NOT be read.'''
    import frit.core.file.container.xz as module

    source = tmp_path / 'source.xz'
    source.write_bytes(lzma.compress(_PAYLOAD))
    monkeypatch.setattr(module, '_XZ_MAX_INDEX', 4)
    assert XZ(source).recorded_size() is None
