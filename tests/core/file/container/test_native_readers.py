# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Integration tests for the read-only ARJ, CAB, and XAR plugins.'''

from importlib import import_module
from struct import pack
from typing import TYPE_CHECKING, Final
lazy import bz2
lazy import hashlib
lazy import subprocess
lazy import sys
lazy import zlib

lazy from concurrent.futures import ThreadPoolExecutor
lazy from io import BytesIO
lazy from types import SimpleNamespace
lazy from unittest.mock import Mock

import pytest

from tests.helpers import executable_stub, requires_native
lazy from frit.core.file.exceptions import ContainerError
lazy from frit.core.file.node import Archive, ArchiveMemberFile, WritableArchive, get_node
lazy from frit.core.registry import CONTAINER_REGISTRY
lazy from frit.core.rom.hash import RecordedDigest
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


@requires_native('seven_zip')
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
        assert node.member_digests(first) == {'crc32': RecordedDigest(type='crc32', value=f'{zlib.crc32(_FIRST):08x}')}
    else:
        assert node.member_digests(first) == {}

    renamed = path.with_suffix('.bin')
    path.rename(renamed)
    assert CONTAINER_REGISTRY.detect_format(renamed, formats=(format_id,), ignore_extensions=True) == [
        (archive_type, FormatMatch.STRUCTURE_MATCH),
    ]


def _read(archive: Archive, member: str) -> bytes:
    with archive.open_member(member) as stream:
        assert stream.tell() == 0
        return stream.read()


@requires_native('seven_zip')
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


@requires_native('seven_zip')
def test_arj_crc(tmp_path: Path) -> None:
    path = tmp_path / 'archive.arj'
    path.write_bytes(_arj().replace(_FIRST, _FIRST[::-1]))
    archive = get_node(path)
    assert isinstance(archive, Archive)
    assert not archive.member_hashes('first.bin')['crc32'].valid
    assert archive.member_digests('first.bin') == {'crc32': RecordedDigest(type='crc32', value=f'{zlib.crc32(_FIRST):08x}')}
    assert archive.read_member_prefixes(('first.bin',), 2) is None
    import frit.native.seven_zip as engine
    with pytest.raises(ContainerError) as raised:
        archive.open_member('first.bin')
    assert type(raised.value.__cause__) is engine.ChecksumError


@requires_native('seven_zip')
def test_wrong_engine_format() -> None:
    engine = import_module('frit.native.seven_zip')
    with pytest.raises(ValueError, match='Unknown archive type'):
        engine.members(BytesIO(_arj()), archive_type='unknown')
    with pytest.raises(engine.ArchiveError, match='list'):
        engine.members(BytesIO(_arj()), archive_type='cab')
    with pytest.raises(engine.ArchiveError, match='extract'):
        engine.extract(BytesIO(_xar()), {3: BytesIO()}, archive_type='xar')


def test_without_native(tmp_path: Path) -> None:
    '''Plain archives MUST be detected without the native engine.'''
    from py7zr import SevenZipFile

    path = tmp_path / 'archive.7z'
    with SevenZipFile(path, 'w') as archive:
        archive.writestr(b'content', 'member')
    for name, build in (('arj', _arj), ('microsoft-cab', _cab), ('xar', _xar)):
        archive_path = tmp_path / name
        archive_path.write_bytes(build())
    result = subprocess.run((
        sys.executable, '-c',
        'import sys; sys.modules["frit.native.seven_zip._seven_zip"] = None; '
        'from frit.core.registry import CONTAINER_REGISTRY; '
        'assert {"arj-sfx", "microsoft-cab-sfx"}.isdisjoint(CONTAINER_REGISTRY.formats); '
        'from frit.core.types.format import FormatMatch; '
        'from pathlib import Path; '
        'from frit.core.file.node import File, get_node; '
        'from frit.core.file.container.seven_zip import FORMATS; '
        'assert tuple(CONTAINER_REGISTRY.formats[key] for key in ("7z", "7z-sfx")) == FORMATS; '
        'path = Path(sys.argv[1]); '
        'assert isinstance(get_node(path), FORMATS[0]); '
        'assert all(type(get_node(path, skip_container_formats=(key,))) is File for key in ("7z", "7-zip", "7zip"))'
        '\nfor name in ("arj", "microsoft-cab", "xar"):\n'
        '    archive = path.with_name(name)\n'
        '    fmt = CONTAINER_REGISTRY[name]\n'
        '    assert fmt.file_match(archive, ignore_extensions=True) is FormatMatch.STRUCTURE_MATCH\n'
        '    archive.write_bytes(archive.read_bytes()[:7])\n'
        '    assert not fmt.check_structure(archive)\n',
        str(path),
    ), capture_output=True, text=True, check=False, timeout=15)
    assert result.returncode == 0, result.stderr


def _arj_volume(number: int, *, continues: bool, parts: tuple[tuple[bytes, bytes, int, int], ...]) -> bytes:
    # The main header's volume flag and local header's continuation flags are
    # documented in Robert Jung's ARJ Technical Information (see _arj).
    def header(fields: bytes, name: bytes) -> bytes:
        basic = fields + name + b'\0\0'
        return pack('<HH', 0xea60, len(basic)) + basic + pack('<IH', zlib.crc32(basic), 0)

    main = pack('<8B4I3H', 30, 3, 1, 0, 4 if continues else 0, 0, 2, 0, 0, 0, 0, 0, 0, 0, 0)
    name = b'archive.arj' if not number else f'archive.a{number:02d}'.encode()
    archive = header(main, name)
    for name, data, flags, offset in parts:
        extra = pack('<I', offset) if flags & 8 else b''
        local = pack('<8B4I3H', 30 + len(extra), 3, 1, 0, flags, 0, 0, 0, 0, len(data), len(data), zlib.crc32(data), 0, 0, 0)
        archive += header(local + extra, name) + data
    return archive + pack('<HH', 0xea60, 0)


@requires_native('seven_zip')
@pytest.mark.parametrize('extensions', (('.arj', '.a01', '.A02'), ('.000', '.001', '.002')))
def test_split_arj(tmp_path: Path, extensions: tuple[str, str, str]) -> None:
    first, middle, last = (tmp_path / f'archive{extension}' for extension in extensions)
    chunks = (_SECOND[:83], _SECOND[83:192], _SECOND[192:])
    first.write_bytes(_arj_volume(0, continues=True, parts=((b'first.bin', _FIRST, 0, 0), (b'split.bin', chunks[0], 4, 0))))
    middle.write_bytes(_arj_volume(1, continues=True, parts=((b'split.bin', chunks[1], 12, 83),)))
    last.write_bytes(_arj_volume(2, continues=False, parts=((b'split.bin', chunks[2], 8, 192), (b'last.bin', _FIRST, 0, 0))))
    archive = get_node(first)
    assert isinstance(archive, Archive)
    assert archive.members == ('first.bin', 'split.bin', 'last.bin')
    assert _read(archive, 'split.bin') == _SECOND
    assert archive.read_member_prefixes(('last.bin', 'split.bin'), 100) == {'split.bin': _SECOND[:100], 'last.bin': _FIRST}
    checksum = archive.member_hashes('split.bin')['crc32']
    assert checksum.valid
    assert checksum.value == f'{zlib.crc32(_SECOND):08x}'
    assert archive.member_digests('split.bin') == {'crc32': RecordedDigest(type='crc32', value=checksum.value)}
    middle.unlink()
    assert not type(archive).check_structure(first)
    with pytest.raises(FileNotFoundError):
        type(archive)(first)


@requires_native('seven_zip')
def test_arj_large_volume_digest(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The CRC32 of a member MUST be available if a part of it after the first has 2 GiB or more.'''
    size = 2 ** 31
    block = bytes(2 ** 24)
    second, expected = 0, zlib.crc32(_FIRST)
    for _ in range(size // len(block)):
        second, expected = zlib.crc32(block, second), zlib.crc32(block, expected)
    path = tmp_path / 'archive.arj'
    path.write_bytes(_arj())
    archive_type = CONTAINER_REGISTRY['arj']
    parts = tuple(
        (path, 0, SimpleNamespace(crc32=checksum, size=length)) for checksum, length in ((zlib.crc32(_FIRST), len(_FIRST)), (second, size))
    )
    monkeypatch.setattr(archive_type, '_catalog', lambda self, path, password: {'split.bin': parts})
    archive = archive_type(path)
    assert isinstance(archive, Archive)
    assert archive.member_digests('split.bin') == {'crc32': RecordedDigest(type='crc32', value=f'{expected:08x}')}


def _cab_volume(index: int, compressed: bytes, unpacked_size: int, link: bytes) -> bytes:
    # MS-CAB serializes the previous or next cabinet and disk names after CFHEADER.
    # A split CFDATA block reports zero uncompressed bytes until its last piece.
    folder_index = 0xfffd if index else 0xfffe
    entry = pack('<IIHHHH', len(_SECOND), 0, folder_index, 0x0021, 0, 0) + b'split.bin\0'
    block = pack('<IHH', 0, len(compressed), unpacked_size) + compressed
    files_start = 36 + len(link) + 8
    data_start = files_start + len(entry)
    flags = 1 if index else 2
    header = pack('<4s5IBB5H', b'MSCF', 0, data_start + len(block), 0, files_start, 0, 3, 1, 1, 1, flags, 53, index)
    return header + link + pack('<IHH', data_start, 1, 1) + entry + block


@requires_native('seven_zip')
def test_split_cab(tmp_path: Path) -> None:
    first = tmp_path / 'disk1.cab'
    last = tmp_path / 'disk2.CAB'
    compressed = b'CK' + zlib.compress(_SECOND, wbits=-15)
    first.write_bytes(_cab_volume(0, compressed[:8], 0, b'disk2.cab\0disk 2\0'))
    last.write_bytes(_cab_volume(1, compressed[8:], len(_SECOND), b'disk1.cab\0disk 1\0'))

    for path in (first, last):
        archive = get_node(path)
        assert isinstance(archive, Archive)
        assert archive.members == ('split.bin',)
        assert _read(archive, 'split.bin') == _SECOND

    last.unlink()
    archive_type = CONTAINER_REGISTRY['microsoft-cab']
    assert not archive_type.check_structure(first)
    with pytest.raises(OSError, match='Missing or invalid cabinet volume'):
        archive_type(first)


@requires_native('seven_zip')
def test_cab_volume_path_is_local(tmp_path: Path) -> None:
    first = tmp_path / 'disk1.cab'
    first.write_bytes(_cab_volume(0, b'CK', 0, b'../disk2.cab\0disk 2\0'))
    archive_type = CONTAINER_REGISTRY['microsoft-cab']
    assert not archive_type.check_structure(first)
    with pytest.raises(OSError, match='Invalid cabinet volume name'):
        archive_type(first)


def _cab_header(offset: int, value: bytes) -> bytes:
    '''Return the header of the cabinet from _cab() with the bytes at `offset` replaced.'''
    header = bytearray(_cab()[:0x24])
    header[offset:offset + len(value)] = value
    return bytes(header)


@pytest.mark.parametrize(('header', 'expected'), (
    pytest.param(_cab_header(0, b'MSCF'), True, id='valid'),
    pytest.param(_cab_header(0, b'MSCF')[:0x1F], False, id='truncated'),
    pytest.param(_cab_header(0x0C, b'\1'), False, id='reserved'),
    pytest.param(_cab_header(0x14, b'\1'), False, id='reserved-2'),
    pytest.param(_cab_header(0x18, b'\4'), False, id='minor-version'),
    pytest.param(_cab_header(0x19, b'\2'), False, id='major-version'),
    pytest.param(_cab_header(0x1E, b'\x08'), False, id='flags'),
    pytest.param(_cab_header(0x08, pack('<I', 0x23)), False, id='size'),
    pytest.param(_cab_header(0x10, pack('<I', 0x10000)), False, id='files-offset'),
))
def test_cab_sfx_header(header: bytes, expected: bool) -> None:
    '''Cabinet headers MUST be checked as CInArcInfo::Parse() in the 7-Zip CAB handler does.'''
    from frit.core.file.container.cab import _cabinet_header

    assert _cabinet_header(memoryview(header)) is expected


@requires_native('seven_zip')
@pytest.mark.parametrize('kind', ('dos', 'pe', 'pe64'))
def test_cab_sfx(kind: str, tmp_path: Path) -> None:
    '''Self-extracting cabinets MUST be read from the first marker with a valid header at which a cabinet opens.'''
    from frit.core.file.container.cab import CabinetSFX

    path = tmp_path / 'setup.exe'
    # One decoy marker has an invalid header, and the other a valid header that the cabinet does not follow.
    path.write_bytes(executable_stub(kind) + _cab_header(0x18, b'\4') + _cab_header(0, b'MSCF') + _cab())
    assert CONTAINER_REGISTRY.detect_format(path) == [(CabinetSFX, FormatMatch.FULL_MATCH)]
    node = get_node(path)
    assert type(node) is CabinetSFX
    assert not isinstance(node, WritableArchive)
    assert set(node.file_members) == {'first.bin', 'other/second.bin'}
    assert node.read_member_prefixes(('first.bin',), 3) == {'first.bin': _FIRST[:3]}
    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(_read, node, name) for name in ('other/second.bin', 'first.bin')]
        assert [future.result() for future in futures] == [_SECOND, _FIRST]


@requires_native('seven_zip')
def test_cab_sfx_spanned(tmp_path: Path) -> None:
    '''A self-extracting cabinet MUST be able to continue in the next cabinet file.'''
    from frit.core.file.container.cab import CabinetSFX

    compressed = b'CK' + zlib.compress(_SECOND, wbits=-15)
    path = tmp_path / 'setup.exe'
    path.write_bytes(executable_stub() + _cab_volume(0, compressed[:8], 0, b'disk2.cab\0disk 2\0'))
    (tmp_path / 'disk2.cab').write_bytes(_cab_volume(1, compressed[8:], len(_SECOND), b'disk1.cab\0disk 1\0'))
    archive = get_node(path)
    assert isinstance(archive, CabinetSFX)
    assert _read(archive, 'split.bin') == _SECOND


@requires_native('seven_zip')
def test_cab_sfx_no_cabinet(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Executables MUST NOT match without a cabinet that opens, nor cabinets without a stub.'''
    import frit.core.file.container.cab as cab

    path = tmp_path / 'setup.exe'
    path.write_bytes(executable_stub() + _cab_header(0, b'MSCF'))
    assert cab.CabinetSFX.file_match(path) is FormatMatch.NO_MATCH
    with pytest.raises(OSError, match='No cabinet'):
        cab.CabinetSFX(path)
    plain = tmp_path / 'archive.cab'
    plain.write_bytes(_cab())
    assert cab.CabinetSFX.file_match(plain, ignore_extensions=True) is FormatMatch.NO_MATCH
    assert not cab.CabinetSFX.check_structure(tmp_path / 'missing.exe')
    monkeypatch.setattr(cab, 'archive_offset', Mock(side_effect=OSError('failed')))
    assert not cab.CabinetSFX.check_structure(path)
    monkeypatch.undo()
    # Without the engine, no cabinet can be opened.
    path.write_bytes(executable_stub() + _cab())
    monkeypatch.setattr(cab, '_NATIVE', None)
    assert cab._find_sfx(path) is None


def _arj_main(offset: int, value: bytes) -> bytes:
    '''Return the archive from _arj() with the bytes at `offset` of its main header replaced, keeping its CRC.'''
    data = bytearray(_arj())
    data[offset:offset + len(value)] = value
    return bytes(data)


@pytest.mark.parametrize(('data', 'expected'), (
    pytest.param(_arj(), True, id='valid'),
    pytest.param(_arj()[:0x21], False, id='truncated'),
    pytest.param(_arj()[:0x30], True, id='crc-not-present'),
    pytest.param(_arj_main(0, b'\x60\xeb'), False, id='signature'),
    pytest.param(_arj_main(2, pack('<H', 29)), False, id='block-too-small'),
    pytest.param(_arj_main(2, pack('<H', 2601)), False, id='block-too-large'),
    pytest.param(_arj_main(4, b'\x1d'), False, id='header-too-small'),
    pytest.param(_arj_main(4, b'\xff'), False, id='header-past-block'),
    pytest.param(_arj_main(0x0A, b'\1'), False, id='not-main-header'),
    pytest.param(_arj_main(0x20, b'\x09'), False, id='encryption-version'),
    pytest.param(_arj_main(0x0B, b'\1'), False, id='crc'),
))
def test_arj_sfx_header(data: bytes, expected: bool) -> None:
    '''ARJ main headers MUST be checked as IsArc_Arj() in the 7-Zip ARJ handler does.'''
    from frit.core.file.container.arj import _main_header

    assert _main_header(memoryview(data)) is expected


@requires_native('seven_zip')
@pytest.mark.parametrize('kind', ('dos', 'pe', 'elf64'))
def test_arj_sfx(kind: str, tmp_path: Path) -> None:
    '''Self-extracting ARJ archives MUST be read from the first valid main header at which an archive opens.'''
    from frit.core.file.container.arj import ARJSFX

    path = tmp_path / 'setup.exe'
    # One decoy has a main header with a bad CRC, and the other a valid main header with no file headers after it.
    main = _arj()[:_arj().index(b'archive.arj') + 0x10]
    path.write_bytes(executable_stub(kind) + _arj_main(0x0B, b'\1')[:0x40] + main + _arj())
    assert CONTAINER_REGISTRY.detect_format(path) == [(ARJSFX, FormatMatch.FULL_MATCH)]
    node = get_node(path)
    assert type(node) is ARJSFX
    assert not isinstance(node, WritableArchive)
    assert set(node.file_members) == {'first.bin', 'other/second.bin'}
    assert _read(node, 'other/second.bin') == _SECOND
    assert node.member_hashes('first.bin')['crc32'].valid


@requires_native('seven_zip')
def test_arj_sfx_split(tmp_path: Path) -> None:
    '''A self-extracting ARJ archive MUST be able to continue in further volumes.'''
    from frit.core.file.container.arj import ARJSFX

    path = tmp_path / 'archive.exe'
    chunks = (_SECOND[:83], _SECOND[83:])
    path.write_bytes(executable_stub() + _arj_volume(0, continues=True, parts=((b'split.bin', chunks[0], 4, 0),)))
    (tmp_path / 'archive.a01').write_bytes(_arj_volume(1, continues=False, parts=((b'split.bin', chunks[1], 8, 83),)))
    archive = get_node(path)
    assert isinstance(archive, ARJSFX)
    assert _read(archive, 'split.bin') == _SECOND
    (tmp_path / 'archive.a01').unlink()
    assert not ARJSFX.check_structure(path)


@requires_native('seven_zip')
def test_arj_sfx_no_archive(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Executables MUST NOT match without an ARJ archive that opens, nor archives without a stub.'''
    import frit.core.file.container.arj as arj

    path = tmp_path / 'setup.exe'
    path.write_bytes(executable_stub() + _arj()[:0x40])
    assert arj.ARJSFX.file_match(path) is FormatMatch.NO_MATCH
    with pytest.raises(OSError):
        arj.ARJSFX(path)
    # A main header cut off by the end of the file passes the header check, but the engine cannot open it.
    path.write_bytes(executable_stub() + _arj()[:0x30])
    with pytest.raises(OSError, match='No ARJ archive'):
        arj.ARJSFX(path)
    plain = tmp_path / 'archive.arj'
    plain.write_bytes(_arj())
    assert arj.ARJSFX.file_match(plain, ignore_extensions=True) is FormatMatch.NO_MATCH
    path.write_bytes(executable_stub() + _arj())
    monkeypatch.setattr(arj, '_NATIVE', None)
    assert arj._find_sfx(path) is None
