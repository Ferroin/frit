# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Regression tests for GZip construction, creation, and extraction.'''

import gzip

from typing import TYPE_CHECKING
lazy import zlib

lazy from io import BytesIO
lazy from zipfile import ZipFile

import pytest

lazy from frit.core.file.container.gzip import GZip
lazy from frit.core.file.container.zip import Zip
lazy from frit.core.file.node import Directory, File, Node, get_node
lazy from tests.helpers import require_symlinks

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final, Self

PAYLOAD: Final = b'compressed payload\0\xff' * 100


@pytest.fixture
def gzip_file(tmp_path: Path) -> GZip:
    '''Use the standard library to produce the source gzip stream.'''
    path = tmp_path / 'source.bin.gz'
    path.write_bytes(gzip.compress(PAYLOAD))
    return GZip(path)


def test_read_gzip(gzip_file: GZip) -> None:
    '''GZip MUST be instantiable and expose the uncompressed bytes.'''
    with gzip_file.open('r') as source:
        assert source.read() == PAYLOAD


@pytest.mark.parametrize('source_kind', ('path', 'file', 'gzip', 'archive'))
@pytest.mark.parametrize('payload', (b'', PAYLOAD))
def test_create_gzip(source_kind: str, payload: bytes, tmp_path: Path) -> None:
    '''GZip creation MUST handle each documented source and produce valid gzip data.'''
    source_path = tmp_path / 'source.bin'
    source_path.write_bytes(payload)
    source: Path | Node = source_path

    match source_kind:
        case 'file':
            source = File(source_path)
        case 'gzip':
            source_path = tmp_path / 'source.bin.gz'
            source_path.write_bytes(gzip.compress(payload))
            source = GZip(source_path)
        case 'archive':
            source_path = tmp_path / 'source.zip'

            with ZipFile(source_path, 'w') as archive:
                archive.writestr('nested/source.bin', payload)

            source = Zip(source_path)

    target = tmp_path / 'target.gz'
    result = GZip.create(source, target)

    assert isinstance(result, GZip)
    assert result.path == target
    assert gzip.decompress(target.read_bytes()) == payload


@pytest.mark.parametrize('members', ((), ('first.bin', 'second.bin')))
def test_reject_ambiguous_archive(members: tuple[str, ...], tmp_path: Path) -> None:
    '''An archive MUST contain exactly one member to become a gzip stream.'''
    source_path = tmp_path / 'source.zip'

    with ZipFile(source_path, 'w') as archive:
        for member in members:
            archive.writestr(member, PAYLOAD)

    target = tmp_path / 'target.gz'

    with pytest.raises(ValueError, match='exactly one member'):
        GZip.create(Zip(source_path), target)

    assert not target.exists()


def test_reject_directory(tmp_path: Path) -> None:
    '''Unsupported node sources MUST fail clearly before creating a gzip stream.'''
    target = tmp_path / 'target.gz'

    with pytest.raises(ValueError, match='Unsupported source'):
        GZip.create(Directory(tmp_path), target)

    assert not target.exists()


@pytest.mark.parametrize('target_kind', ('path', 'file', 'directory', 'directory_node', 'stream'))
def test_extract_gzip(gzip_file: GZip, target_kind: str, tmp_path: Path) -> None:
    '''Extraction MUST support paths, nodes, directories, and caller-owned streams.'''
    path = tmp_path / 'nested' / 'target.bin'
    target: Path | Node | BytesIO = path

    match target_kind:
        case 'file':
            target = File(path)
        case 'directory' | 'directory_node':
            directory = tmp_path / 'output'
            directory.mkdir()
            path = directory / 'source.bin'
            target = Directory(directory) if target_kind == 'directory_node' else directory
        case 'stream':
            target = BytesIO()

    gzip_file.extract(target)

    if isinstance(target, BytesIO):
        assert not target.closed
        assert target.getvalue() == PAYLOAD
    else:
        assert path.read_bytes() == PAYLOAD


def test_extract_all(gzip_file: GZip, tmp_path: Path) -> None:
    '''extract_all MUST delegate to the compressed file's extraction behavior.'''
    target = tmp_path / 'output.bin'

    gzip_file.extract_all(target)

    assert target.read_bytes() == PAYLOAD


def test_extract_preserves_existing_file(gzip_file: GZip, tmp_path: Path) -> None:
    '''Extraction MUST reject an existing file without changing its contents.'''
    target = tmp_path / 'existing.bin'
    target.write_bytes(b'existing')

    with pytest.raises(FileExistsError):
        gzip_file.extract(target)

    assert target.read_bytes() == b'existing'


def test_extract_preserves_existing_directory_member(gzip_file: GZip, tmp_path: Path) -> None:
    '''Extracting into a directory MUST not overwrite an existing output member.'''
    directory = tmp_path / 'output'
    directory.mkdir()
    target = directory / 'source.bin'
    target.write_bytes(b'existing')

    with pytest.raises(FileExistsError):
        gzip_file.extract(directory)

    assert target.read_bytes() == b'existing'


def test_gzip_to_archive(gzip_file: GZip, tmp_path: Path) -> None:
    '''A gzip source MUST work with the existing archive creation dispatch.'''
    target = tmp_path / 'target.zip'

    Zip.create(gzip_file, target)

    with ZipFile(target) as archive:
        assert archive.namelist() == ['source.bin']
        assert archive.read('source.bin') == PAYLOAD


def test_gzip_detection(gzip_file: GZip) -> None:
    '''Container detection MUST be able to instantiate a recognized gzip file.'''
    assert isinstance(get_node(gzip_file.path), GZip)


def test_invalid_compressed_stream(tmp_path: Path) -> None:
    '''A filename alone MUST NOT identify an invalid compressed stream.'''
    source = tmp_path / 'invalid.gzip'
    source.write_bytes(b'invalid compressed data')
    assert not GZip._structure_match(source)


def test_missing_stream(tmp_path: Path) -> None:
    '''Structure checks MUST reject missing input files.'''
    assert not GZip._structure_match(tmp_path / 'missing.gz')


def test_extract_dangling_symlink(gzip_file: GZip, tmp_path: Path) -> None:
    '''Extraction MUST reject a dangling symbolic link without creating its target.'''
    target = tmp_path / 'link'
    linked = tmp_path / 'linked'
    require_symlinks(tmp_path)
    target.symlink_to(linked)

    with pytest.raises(FileExistsError) as error:
        gzip_file.extract(target)

    assert error.value.filename == str(target)
    assert not linked.exists()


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
            GZip._create_from_stream(BytesIO(b'payload'), target)
        else:
            GZip(target).open('w').close()

    if kind == 'file':
        assert target.read_bytes() == b'existing'
    else:
        assert target.is_symlink()
        assert not linked.exists()


@pytest.mark.parametrize('seekable', (False, True))
def test_create_from_current_position(tmp_path: Path, seekable: bool) -> None:
    '''Creation copies from the current source cursor, including on sequential streams.'''
    class Sequential(BytesIO):
        __slots__ = ()

        def tell(self: Self) -> int:
            raise OSError('not seekable')

        def seek(self: Self, offset: int, whence: int = 0, /) -> int:
            raise OSError('not seekable')

    source = BytesIO(b'prefixpayload') if seekable else Sequential(b'prefixpayload')
    assert source.read(6) == b'prefix'
    compressed = GZip._create_from_stream(source, tmp_path / 'result.gz')
    with compressed.open('r') as stream:
        assert stream.read() == b'payload'
    assert source.read() == b''


def _member(payload: bytes, *, flags: int = 0, extra: bytes = b'', name: bytes = b'', comment: bytes = b'',
            header_crc: int | None = None, crc: int | None = None) -> bytes:
    '''Build a GZip member as described in RFC 1952, section 2.3.'''
    header = b'\x1f\x8b\x08' + bytes((flags,)) + bytes(4) + b'\x00\xff'
    if flags & 4:
        header += len(extra).to_bytes(2, 'little') + extra
    if flags & 8:
        header += name + b'\0'
    if flags & 16:
        header += comment + b'\0'
    if flags & 2:
        header += (zlib.crc32(header) & 0xFFFF if header_crc is None else header_crc).to_bytes(2, 'little')
    compressor = zlib.compressobj(wbits=-15)
    body = compressor.compress(payload) + compressor.flush()
    trailer = (zlib.crc32(payload) if crc is None else crc).to_bytes(4, 'little') + len(payload).to_bytes(4, 'little')
    return header + body + trailer


def _hashes(tmp_path: Path, data: bytes) -> dict[str, tuple[str, str, bool | None]]:
    path = tmp_path / 'test.gz'
    path.write_bytes(data)
    return {name: (value.type, value.value, value.valid) for name, value in GZip(path)._verification_hashes().items()}


@pytest.mark.parametrize('valid', (True, False))
def test_optional_header_fields(tmp_path: Path, valid: bool) -> None:
    '''FEXTRA, FNAME, and FCOMMENT MUST be skipped, and FHCRC MUST cover every header byte before it.'''
    member = _member(PAYLOAD, flags=2 | 4 | 8 | 16, extra=b'AB\x02\x00xy', name=b'name.bin', comment=b'comment')
    damaged = bytearray(member)
    if not valid:
        damaged[0x1e] ^= 0xFF
    hashes = _hashes(tmp_path, bytes(damaged))
    assert hashes['member01:header_crc16'][2] is valid
    assert hashes['member01:crc32'] == ('crc32', f'{zlib.crc32(PAYLOAD):08x}', True)
    assert hashes['member01:size'] == ('size', str(len(PAYLOAD)), True)


def test_multiple_members_and_padding(tmp_path: Path) -> None:
    '''Every member MUST be checked, ignoring zero padding between members.'''
    large = bytes(0x20_0000)
    data = _member(large) + bytes(3) + _member(b'second', crc=0)
    hashes = _hashes(tmp_path, data)
    assert hashes['member01:crc32'][2] is True
    assert hashes['member01:size'] == ('size', str(len(large)), True)
    assert hashes['member02:crc32'] == ('crc32', '00000000', False)
    path = tmp_path / 'test.gz'
    assert {name: value.valid for name, value in GZip(path).recorded_hashes().items()} == {
        'member01:crc32': True, 'member02:crc32': False,
    }


@pytest.mark.parametrize(('data', 'error', 'message'), (
    (b'', gzip.BadGzipFile, 'Missing GZip member'),
    (b'\x1f\x8b\x08\x20' + bytes(6), gzip.BadGzipFile, 'Invalid GZip member header'),
    (b'\x1f\x8b\x07\x00' + bytes(6), gzip.BadGzipFile, 'Invalid GZip member header'),
    (b'\x1f\x8b\x08\x00' + bytes(6) + b'\x02', EOFError, 'Truncated GZIP member'),
))
def test_invalid_members(tmp_path: Path, data: bytes, error: type[Exception], message: str) -> None:
    with pytest.raises(error, match=message):
        _hashes(tmp_path, data)
