# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Integration tests for the read-only ARJ, CAB, and XAR plugins.'''

from importlib import import_module
from typing import TYPE_CHECKING, Final
lazy import bz2
lazy import hashlib
lazy import subprocess
lazy import sys
lazy import zlib

lazy from concurrent.futures import ThreadPoolExecutor
lazy from io import BytesIO
lazy from struct import pack

import pytest

from tests.helpers import requires_native
lazy from frit.core.file.node import Archive, ArchiveMemberFile, WritableArchive, get_node
lazy from frit.core.registry import CONTAINER_REGISTRY
lazy from frit.core.types.format import FormatMatch

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


_FIRST: Final = b'one file\n'
_SECOND: Final = b'another file\n' * 32


def _arj() -> bytes:
    # Main and local file headers from Robert Jung's ARJ Technical Information.
    # https://github.com/FarGroup/FarManager/blob/master/plugins/multiarc/arc.doc/arj.txt
    def header(fields: bytes, name: bytes) -> bytes:
        basic = fields + name + b'\0\0'
        return pack('<HH', 0xEA60, len(basic)) + basic + pack('<IH', zlib.crc32(basic), 0)

    main = pack('<8B4I3H', 30, 3, 1, 0, 0, 0, 2, 0, 0, 0, 0, 0, 0, 0, 0)
    archive = header(main, b'archive.arj')
    for name, data in ((b'first.bin', _FIRST), (b'other/second.bin', _SECOND)):
        local = pack('<8B4I3H', 30, 3, 1, 0, 0, 0, 0, 0, 0, len(data), len(data), zlib.crc32(data), 0, 0, 0)
        archive += header(local, name) + data
    return archive + pack('<HH', 0xEA60, 0)


def _cab() -> bytes:
    # [MS-CAB], sections 2.1 through 2.4. Both files share one MSZIP CFDATA block.
    # https://download.microsoft.com/download/4/D/A/4DA14F27-B4EF-4170-A6E6-5B1EF85B1BAA/%5BMS-CAB%5D.pdf
    first = pack('<IIHHHH', len(_FIRST), 0, 0, 0x0021, 0, 0) + b'first.bin\0'
    second = pack('<IIHHHH', len(_SECOND), len(_FIRST), 0, 0x0021, 0, 0) + b'other\\second.bin\0'
    data = _FIRST + _SECOND
    compressed = b'CK' + zlib.compress(data, wbits=-15)
    block = pack('<IHH', 0, len(compressed), len(data)) + compressed
    files_start = 36 + 8
    data_start = files_start + len(first) + len(second)
    header = pack('<4s5IBB5H', b'MSCF', 0, data_start + len(block), 0, files_start, 0, 3, 1, 1, 2, 0, 0, 0)
    folder = pack('<IHH', data_start, 1, 1)
    return header + folder + first + second + block


def _xar() -> bytes:
    # XAR header and TOC from the Apple xar implementation.
    # https://github.com/apple-oss-distributions/xar
    def file_xml(number: int, name: str, data: bytes, compressed: bytes, offset: int, method: str) -> str:
        checksum = hashlib.sha256(data).hexdigest()
        return (
            f'<file id="{number}"><name>{name}</name><type>file</type><data>'
            f'<length>{len(compressed)}</length><offset>{offset}</offset><size>{len(data)}</size>'
            f'<encoding style="application/x-{method}"/>'
            f'<extracted-checksum style="sha256">{checksum}</extracted-checksum></data></file>'
        )

    first = zlib.compress(_FIRST)
    second = bz2.compress(_SECOND)
    # A real member can have 7-Zip's synthetic TOC name.
    toc = (
        '<?xml version="1.0"?><xar><toc>'
        + file_xml(1, '[TOC].xml', _FIRST, first, 0, 'gzip')
        + '<file id="2"><name>other</name><type>directory</type>'
        + file_xml(3, 'second.bin', _SECOND, second, len(first), 'bzip2')
        + '</file></toc></xar>'
    ).encode()
    compressed_toc = zlib.compress(toc)
    return pack('>4sHHQQI', b'xar!', 28, 1, len(compressed_toc), len(toc), 0) + compressed_toc + first + second


@requires_native('7z')
@pytest.mark.parametrize(('format_id', 'extension', 'build', 'first'), (
    ('arj', '.ARJ', _arj, 'first.bin'),
    ('microsoft-cab', '.cab', _cab, 'first.bin'),
    ('xar', '.xar', _xar, '[TOC].xml'),
    ('xar', '.pkg', _xar, '[TOC].xml'),
    ('xar', '.xip', _xar, '[TOC].xml'),
))
def test_archive(
    tmp_path: Path, format_id: str, extension: str, build: Callable[[], bytes], first: str,
) -> None:
    '''The normal container API MUST detect and read files from each archive type.'''
    path = tmp_path / f'archive{extension}'
    path.write_bytes(build())
    archive_type = CONTAINER_REGISTRY[format_id]
    assert (archive_type, FormatMatch.FULL_MATCH) in CONTAINER_REGISTRY.detect_format(path)
    assert archive_type.check_structure(path)
    assert CONTAINER_REGISTRY.detect_format(path, formats=(format_id,), skip_formats=(format_id,)) == []
    node = get_node(path)
    assert isinstance(node, Archive)
    assert type(node) is archive_type
    assert not isinstance(node, WritableArchive)
    second = next(name for name in node.file_members if name.endswith('second.bin'))
    assert set(node.file_members) == {first, second}
    if format_id == 'xar':
        assert 'other/' in node.members
        with node.open_member('other/') as stream:
            assert stream.read() == b''
    assert node.read_member_prefixes((first, second), 3) == {first: _FIRST[:3], second: _SECOND[:3]}
    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(_read, node, name) for name in (second, first)]
        assert [future.result() for future in futures] == [_SECOND, _FIRST]
    member = get_node(path / 'other' / 'second.bin')
    assert isinstance(member, ArchiveMemberFile)
    target = tmp_path / 'extracted'
    node.extract_all(target)
    assert (target / first).read_bytes() == _FIRST
    assert (target / 'other' / 'second.bin').read_bytes() == _SECOND
    if format_id == 'arj':
        assert node.member_hashes(first)['crc32'].valid

    renamed = path.with_suffix('.bin')
    path.rename(renamed)
    assert CONTAINER_REGISTRY.detect_format(renamed, formats=(format_id,), ignore_extensions=True) == [
        (archive_type, FormatMatch.STRUCTURE_MATCH),
    ]


def _read(archive: Archive, member: str) -> bytes:
    with archive.open_member(member) as stream:
        assert stream.tell() == 0
        return stream.read()


@requires_native('7z')
@pytest.mark.parametrize(('format_id', 'extension', 'signature'), (
    ('arj', 'arj', b'\x60\xea'),
    ('microsoft-cab', 'cab', b'MSCF'),
    ('xar', 'pkg', b'xar!'),
))
def test_incomplete_archive(tmp_path: Path, format_id: str, extension: str, signature: bytes) -> None:
    '''A matching extension or signature alone MUST NOT identify an archive.'''
    path = tmp_path / f'broken.{extension}'
    for contents in (b'not an archive', signature):
        path.write_bytes(contents)
        assert CONTAINER_REGISTRY.detect_format(path, formats=(format_id,)) == []


@requires_native('7z')
def test_arj_crc(tmp_path: Path) -> None:
    path = tmp_path / 'archive.arj'
    path.write_bytes(_arj().replace(_FIRST, _FIRST[::-1]))
    archive = get_node(path)
    assert isinstance(archive, Archive)
    assert not archive.member_hashes('first.bin')['crc32'].valid
    assert archive.read_member_prefixes(('first.bin',), 2) is None
    engine = import_module('frit.native.7z')
    with pytest.raises(engine.ChecksumError):
        archive.open_member('first.bin')


@requires_native('7z')
def test_wrong_engine_format() -> None:
    engine = import_module('frit.native.7z')
    with pytest.raises(ValueError, match='Unknown archive type'):
        engine.members(BytesIO(_arj()), archive_type='unknown')
    with pytest.raises(engine.ArchiveError, match='list'):
        engine.members(BytesIO(_arj()), archive_type='cab')
    with pytest.raises(engine.ArchiveError, match='extract'):
        engine.extract(BytesIO(_xar()), {3: BytesIO()}, archive_type='xar')


def test_without_native() -> None:
    '''The read-only formats MUST be omitted when the native engine is unavailable.'''
    result = subprocess.run((
        sys.executable, '-c',
        'import sys; sys.modules["frit.native.7z._seven_zip"] = None; '
        'from frit.core.registry import CONTAINER_REGISTRY; '
        'assert {"arj", "microsoft-cab", "xar"}.isdisjoint(CONTAINER_REGISTRY.formats); '
        'assert "7z-py7zr" in CONTAINER_REGISTRY.formats',
    ), capture_output=True, text=True, check=False, timeout=15)
    assert result.returncode == 0, result.stderr
