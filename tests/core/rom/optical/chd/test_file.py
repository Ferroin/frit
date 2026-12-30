# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for CHD header, map, metadata, and hunk handling.

   Files are constructed by the builder helper following the layouts in
   MAME's src/lib/util/chd.cpp and chd.h, which was cross-checked against
   chdman 0.284. Parent references in v3/v4 maps are hunk numbers, while v5
   parent references are in units of the header's unit size.
'''

from typing import TYPE_CHECKING
lazy import struct
lazy import zlib

lazy from binascii import crc_hqx
lazy from compression import zstd
lazy from io import BytesIO

import pytest

from frit.core.rom.optical.chd.file import (
    CHDError,
    CHDFile,
    CHDHeaderV3,
    CHDHeaderV4,
    CHDHeaderV5,
    CHDLogicalFile,
    CHDMissingParentError,
    ChecksumType,
    HunkStorage,
    read_header,
    read_header_sha1,
)
lazy from frit.core.rom.optical.chd._native import NativeHunks

from .builder import LegacyHunk, V5Hunk, build_legacy, build_v5, build_v5_uncompressed, compressed_hunk, deflate, metadata_chain

pytestmark = pytest.mark.usefixtures('chd_backend')

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path
    from typing import BinaryIO, Final

HUNK: Final = 0x100
A: Final = b'A' * HUNK
B: Final = bytes(range(256))
PARENT_SHA1: Final = b'\x11' * 20
PARENT_MD5: Final = b'\x22' * 16


def legacy(version: int, hunks: Sequence[LegacyHunk], *, parent: CHDFile | None = None, flags: int = 0, compression: int = 1,
           metadata: Sequence[tuple[bytes, bytes]] = (), logical_bytes: int | None = None) -> CHDFile:
    data = build_legacy(
        version, hunk_bytes=HUNK, hunks=hunks, flags=flags, compression=compression, metadata=metadata, logical_bytes=logical_bytes,
        parent_sha1=PARENT_SHA1 if flags & 1 else bytes(20), parent_md5=PARENT_MD5 if flags & 1 and version == 3 else bytes(16),
    )
    return CHDFile(BytesIO(data), parent=parent)


def parent_chd(version: int = 3, data: bytes = B + A, md5: bytes = PARENT_MD5) -> CHDFile:
    '''A parent whose header carries the hashes that child files reference.'''
    built = bytearray(build_legacy(version, hunk_bytes=HUNK, hunks=[plain(data[i:i + HUNK]) for i in range(0, len(data), HUNK)]))
    if version == 3:
        built[0x2c:0x3c] = md5
        built[0x50:0x64] = PARENT_SHA1
    else:
        built[0x30:0x44] = PARENT_SHA1
    return CHDFile(BytesIO(bytes(built)))


def plain(data: bytes, crc: bool = True) -> LegacyHunk:
    return LegacyHunk(kind=2, data=data, crc=zlib.crc32(data) if crc else None, no_crc=not crc)


@pytest.mark.parametrize('version, header_type', [(3, CHDHeaderV3), (4, CHDHeaderV4)])
def test_legacy_hunk_types(version: int, header_type: type) -> None:
    hunks = [
        compressed_hunk(A),
        plain(B),
        LegacyHunk(kind=3, value=0x0102030405060708, crc=zlib.crc32(bytes(range(1, 9)) * 32)),
        LegacyHunk(kind=4, value=1, no_crc=True),
        LegacyHunk(kind=5, value=1, no_crc=True),
        plain(A, crc=False),
    ]
    chd = legacy(version, hunks, parent=parent_chd(version), flags=1, metadata=[(b'TEST', b'meta'), (b'MORE', b'data')])
    assert isinstance(chd.header, header_type)
    assert chd.header.version == version
    assert chd.header.has_parent
    assert chd.header.codecs == ('zlib',)
    assert [codec.TAG for codec in chd.codecs] == ['zlib']
    assert [entry.storage for entry in chd.hunk_map] == [
        HunkStorage.COMPRESSED, HunkStorage.UNCOMPRESSED, HunkStorage.MINI, HunkStorage.SELF, HunkStorage.PARENT, HunkStorage.UNCOMPRESSED,
    ]
    assert chd.hunk_map[4].offset == HUNK
    assert chd.hunk_map[5].checksum_type is ChecksumType.NONE
    assert [chd.read_hunk(i) for i in range(6)] == [A, B, bytes(range(1, 9)) * 32, B, A, A]
    assert chd.read_hunk(0) is chd.read_hunk(0)
    assert [(entry.tag, entry.flags, entry.data) for entry in chd.metadata] == [(b'TEST', 1, b'meta'), (b'MORE', 1, b'data')]
    assert [entry.data for entry in chd.find_metadata(b'MORE')] == [b'data']
    with pytest.raises(IndexError):
        chd.read_hunk(6)


def test_legacy_header_fields() -> None:
    v3 = legacy(3, [plain(A)]).header
    assert isinstance(v3, CHDHeaderV3)
    assert (v3.md5, v3.raw_sha1, v3.parent_sha1, v3.parent_md5, v3.has_parent) == (bytes(16), None, None, None, False)
    v4 = legacy(4, [plain(A)], compression=0).header
    assert (v4.md5, v4.raw_sha1, v4.codecs, v4.unit_bytes) == (None, bytes(20), (), HUNK)


def test_legacy_compression() -> None:
    with pytest.raises(ValueError, match='Unknown CHD compression type'):
        legacy(3, [plain(A)], compression=7)


@pytest.mark.parametrize('hunks, message', [
    ([LegacyHunk(kind=0)], 'entry type'),
    ([LegacyHunk(kind=6)], 'entry type'),
    ([LegacyHunk(kind=2, data=A, crc=0)], 'checksum'),
    ([LegacyHunk(kind=4, value=0)], 'self reference'),
    ([LegacyHunk(kind=4, value=5)], 'self reference'),
    ([LegacyHunk(kind=4, value=1), LegacyHunk(kind=4, value=0)], 'self reference'),
])
def test_legacy_invalid_hunks(hunks: list[LegacyHunk], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        chd = legacy(3, hunks)
        chd.read_hunk(0)


def test_compressed_hunk_without_codec() -> None:
    with pytest.raises(ValueError, match='codec'):
        legacy(4, [compressed_hunk(A)], compression=0)


def test_parent_validation() -> None:
    with pytest.raises(ValueError, match='requires a parent'):
        legacy(3, [plain(A)], flags=1)
    with pytest.raises(ValueError, match='does not match'):
        legacy(4, [plain(A)], flags=1, parent=legacy(4, [plain(A)]))
    with pytest.raises(ValueError, match='does not match'):
        legacy(3, [plain(A)], flags=1, parent=parent_chd(3, md5=bytes(16)))
    # A parent supplied for a CHD that does not need one is ignored.
    chd = legacy(3, [plain(A)], parent=parent_chd(3))
    assert chd.read_hunk(0) == A


def test_header_errors() -> None:
    with pytest.raises(ValueError, match='Not a CHD'):
        read_header(BytesIO(b'MComprHD'))
    with pytest.raises(ValueError, match='Not a CHD'):
        read_header(BytesIO(b'NotAChd!' + bytes(8)))
    with pytest.raises(NotImplementedError):
        read_header(BytesIO(b'MComprHD' + struct.pack('>II', 76, 2)))
    with pytest.raises(ValueError, match='length'):
        read_header(BytesIO(b'MComprHD' + struct.pack('>II', 120, 4)))
    with pytest.raises(OSError):
        read_header(BytesIO(b'MComprHD' + struct.pack('>II', 120, 3)))


@pytest.mark.parametrize(('case', 'matches'), (
    ('header only', True), ('missing parent', True), ('unknown codec', True),
    ('zero', False), ('truncated', False), ('invalid', False), ('unsupported version', False),
))
def test_read_header_sha1(case: str, matches: bool, get_test_data: Callable[[str], Path]) -> None:
    '''The header SHA-1 reader MUST preserve the cursor and work without decoding the CHD.'''
    header = bytearray(get_test_data('chd-raw.chd').read_bytes()[:124])
    if case == 'missing parent':
        header[104:124] = PARENT_SHA1
        with pytest.raises(ValueError, match='requires a parent'):
            CHDFile(BytesIO(header))
    elif case == 'unknown codec':
        header[16:20] = b'????'
        with pytest.raises(CHDError, match='Unknown CHD codec'):
            CHDFile(BytesIO(header))
    elif case == 'zero':
        header[84:104] = bytes(20)
    elif case == 'truncated':
        del header[-1]
    elif case == 'invalid':
        header[0] = 0
    elif case == 'unsupported version':
        header[15] = 2

    stream = BytesIO(header)
    stream.seek(9)
    expected = bytes.fromhex('6c96e06d b071f85d a8bb601b e46c1e67 974a65c5').hex() if matches else None
    assert read_header_sha1(stream) == expected
    assert stream.tell() == 9


def test_metadata_loop() -> None:
    data = bytearray(build_legacy(3, hunk_bytes=HUNK, hunks=[plain(A)], metadata=[(b'TEST', b'')]))
    offset = len(data) - 0x10
    data[offset + 8:offset + 0x10] = offset.to_bytes(8, 'big')
    with pytest.raises(ValueError, match='loop'):
        CHDFile(BytesIO(bytes(data)))


def v5(hunks: Sequence[V5Hunk], symbols: Sequence[int], *, codecs: Sequence[bytes] = (b'zlib',), parent: CHDFile | None = None,
       parent_sha1: bytes = bytes(20), map_crc: int | None = None, logical_bytes: int | None = None, unit_bytes: int = 0x80) -> CHDFile:
    data = build_v5(
        hunk_bytes=HUNK, unit_bytes=unit_bytes, codecs=codecs, symbols=symbols, hunks=hunks, parent_sha1=parent_sha1, map_crc=map_crc,
        logical_bytes=logical_bytes,
    )
    return CHDFile(BytesIO(data), parent=parent)


def zhunk(data: bytes, code: int = 0) -> V5Hunk:
    return V5Hunk(code=code, data=deflate(data), plain=data)


def test_chd_tuning_is_per_reader(monkeypatch: pytest.MonkeyPatch, chd_backend: str) -> None:
    from frit.core.rom.optical.chd.file import CHDTuning
    from frit.core.threads import get_max_threads, set_max_threads

    payload = build_v5(hunk_bytes=HUNK, unit_bytes=HUNK, codecs=(b'zlib',), symbols=(0, 0), hunks=(zhunk(A), zhunk(B)))
    default = CHDFile(BytesIO(payload))
    tuned = CHDFile(BytesIO(payload), tuning=CHDTuning(hunks_per_thread=1))
    requested: list[int] = []
    read_many = NativeHunks.read_many

    def record(reader: NativeHunks, indices: Sequence[int], threads: int) -> list[bytes | None]:
        requested.append(threads)
        return read_many(reader, indices, threads)

    monkeypatch.setattr(NativeHunks, 'read_many', record)
    previous = get_max_threads()
    set_max_threads(2)
    try:
        assert default.read_logical(0, 2 * HUNK) == tuned.read_logical(0, 2 * HUNK) == A + B
    finally:
        set_max_threads(previous)
    assert requested == ([1, 2] if chd_backend == 'libchdr' else [])


@pytest.mark.parametrize('options', ({'hash_window_bytes': 0}, {'hunks_per_thread': -1}, {'hunks_per_thread': True}))
def test_chd_tuning_requires_positive_integers(options: dict[str, int]) -> None:
    from frit.core.rom.optical.chd.file import CHDTuning

    with pytest.raises(ValueError, match='must be a positive integer'):
        CHDTuning(**options)


def test_v5_compressed_map() -> None:
    hunks = [
        zhunk(A),
        V5Hunk(code=4, data=B, plain=B),
        V5Hunk(code=5, value=1),
        V5Hunk(code=9, target=1),
        V5Hunk(code=10, target=2),
        V5Hunk(code=1, data=zstd.compress(B), plain=B),
    ] + [V5Hunk(code=10, target=3 + i) for i in range(20)]
    # RLE_LARGE with arguments 0, 0 repeats the last code for 2 + 16 more hunks after the current one.
    chd = v5(hunks, [0, 4, 5, 9, 10, 1, 10, 8, 0, 0], codecs=(b'zlib', b'zstd'))
    header = chd.header
    assert isinstance(header, CHDHeaderV5)
    assert header.codecs == ('zlib', 'zstd')
    assert (header.hunk_count, header.unit_bytes, header.md5, header.parent_sha1, header.has_parent) == (26, 0x80, None, None, False)
    assert chd.hunk_map[1].storage is HunkStorage.UNCOMPRESSED
    assert chd.hunk_map[5].codec == 1
    assert [entry.offset for entry in chd.hunk_map[2:5]] == [1, 1, 2]
    assert [entry.offset for entry in chd.hunk_map[6:]] == list(range(3, 23))
    assert [chd.read_hunk(i) for i in range(26)] == [A] + [B] * 25


def test_v5_four_codecs() -> None:
    chd = v5([zhunk(A, 3)], [3], codecs=(b'huff', b'flac', b'lzma', b'zlib'))
    assert chd.header.codecs == ('huff', 'flac', 'lzma', 'zlib')
    assert chd.read_hunk(0) == A


def test_v5_parent_codes() -> None:
    parent_data = bytes(range(256)) * 4
    parent = parent_chd(4, parent_data)
    hunks = [
        V5Hunk(code=6, value=1),
        V5Hunk(code=12, target=1),
        V5Hunk(code=13, target=3),
        V5Hunk(code=11, target=6),
        V5Hunk(code=6, value=0),
    ]
    chd = v5(hunks, [6, 12, 13, 11, 6], parent=parent, parent_sha1=PARENT_SHA1)
    assert chd.header.has_parent
    expected = [parent_data[unit * 0x80:unit * 0x80 + HUNK] for unit in (1, 1, 3, 6, 0)]
    assert [chd.read_hunk(i) for i in range(5)] == expected
    without = v5([V5Hunk(code=6, value=0)], [6])
    with pytest.raises(ValueError, match='without a parent'):
        without.read_hunk(0)


def test_parent_hunk_padding_and_bounds() -> None:
    built = bytearray(build_legacy(4, hunk_bytes=HUNK, hunks=[plain(B)], logical_bytes=HUNK // 2))
    built[0x30:0x44] = PARENT_SHA1
    parent = CHDFile(BytesIO(built))
    child = v5([V5Hunk(code=6, value=0), V5Hunk(code=6, value=1)], [6, 6], parent=parent, parent_sha1=PARENT_SHA1)

    assert parent.read_logical(0, HUNK) == B[:HUNK // 2]
    assert child.read_logical(0, HUNK) == B
    with pytest.raises(ValueError, match='beyond the parent image'):
        child.read_logical(HUNK, HUNK)


@pytest.mark.parametrize('hunks, symbols, kwargs, message', [
    ([zhunk(A)], [0], {'map_crc': 0}, 'Corrupt CHD map'),
    ([zhunk(A, 1)], [1], {}, 'undefined codec'),
    ([V5Hunk(code=14)], [14], {}, 'entry type'),
    ([zhunk(A)], [0], {'unit_bytes': 0}, 'unit size'),
    ([zhunk(A)], [0], {'unit_bytes': 0x60}, 'unit size'),
])
def test_v5_map_errors(hunks: list[V5Hunk], symbols: list[int], kwargs: dict[str, int], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        v5(hunks, symbols, map_crc=kwargs.get('map_crc'), unit_bytes=kwargs.get('unit_bytes', 0x80))


@pytest.mark.parametrize('overflow', ('length', 'offset'))
def test_v5_map_field_bounds(overflow: str) -> None:
    '''Both decoders MUST report unrepresentable map entries as ValueError.'''
    if overflow == 'length':
        data = build_v5(
            hunk_bytes=1 << 24, unit_bytes=HUNK, codecs=(b'zlib',),
            symbols=[4], hunks=[V5Hunk(code=4)],
        )
    else:
        image = bytearray(build_v5(
            hunk_bytes=HUNK, unit_bytes=HUNK, codecs=(b'zlib',),
            symbols=[0, 0], hunks=[zhunk(A), zhunk(B)],
        ))
        map_offset = int.from_bytes(image[40:48], 'big')
        image[map_offset + 4:map_offset + 10] = ((1 << 48) - 1).to_bytes(6, 'big')
        data = bytes(image)
    with pytest.raises(ValueError, match='CHD map entry length or offset'):
        CHDFile(BytesIO(data))

def test_v5_hunk_crc() -> None:
    chd = v5([V5Hunk(code=0, data=deflate(A), plain=A, crc=crc_hqx(A, 0xffff) ^ 1)], [0])
    with pytest.raises(ValueError, match='checksum'):
        chd.read_hunk(0)


def test_v5_uncompressed_map() -> None:
    chd = CHDFile(BytesIO(build_v5_uncompressed(hunk_bytes=0x400, blocks=[1, 0, 2], data=b'1' * 0x400 + b'2' * 0x400)))
    assert chd.header.codecs == ()
    assert [entry.storage for entry in chd.hunk_map] == [HunkStorage.UNCOMPRESSED, HunkStorage.UNALLOCATED, HunkStorage.UNCOMPRESSED]
    assert chd.read_logical(0x3fe, 0x404) == b'11' + bytes(0x400) + b'22'
    parent_data = bytearray(build_v5_uncompressed(hunk_bytes=0x400, blocks=[1, 2, 3], data=b'P' * 0xc00))
    parent_data[0x54:0x68] = PARENT_SHA1
    parent = CHDFile(BytesIO(bytes(parent_data)))
    child = CHDFile(BytesIO(build_v5_uncompressed(hunk_bytes=0x400, blocks=[0, 1, 0], data=b'C' * 0x400, parent_sha1=PARENT_SHA1)),
                    parent=parent)
    assert child.hunk_map[0].storage is HunkStorage.PARENT
    assert child.read_logical(0, 0xc00) == b'P' * 0x400 + b'C' * 0x400 + b'P' * 0x400


def is_open(view: CHDLogicalFile) -> bool:
    return not view.closed


def test_logical_file() -> None:
    chd = legacy(3, [plain(A), plain(B)], logical_bytes=HUNK + 10)
    assert chd.logical_bytes == HUNK + 10
    assert chd.read_logical(HUNK + 5, 100) == B[5:10]
    assert chd.read_logical(HUNK + 20, 100) == b''
    with CHDLogicalFile(chd, name='disc') as view:
        assert view.name == 'disc'
        assert view.chd is chd
        assert view.read(4) == b'AAAA'
        assert view.seek(-2, 1) == 2
        assert view.tell() == 2
        assert view.read() == A[2:] + B[:10]
        assert view.read() == b''
        assert view.seek(-3, 2) == HUNK + 7
        assert view.read(10) == B[7:10]
        assert view.seek(HUNK) == HUNK
        assert view.read(1) == B[:1]
        with pytest.raises(ValueError):
            view.seek(0, 3)
        with pytest.raises(ValueError):
            view.seek(-1)
        assert is_open(view)
    assert not is_open(view)
    for operation in (view.read, view.tell, lambda: view.seek(0)):
        with pytest.raises(ValueError, match='closed'):
            operation()


def test_metadata_chain_offsets() -> None:
    # The builder links entries by absolute offset; confirm reading follows them.
    entries = [(b'ONE ', b'1'), (b'TWO ', b'22')]
    chained = metadata_chain(0x200, entries)
    assert struct.unpack_from('>4sIQ', chained, 0) == (b'ONE ', 0x01000001, 0x211)


@pytest.mark.parametrize('chd_backend', ('python',), indirect=True)
def test_partial_reads(chd_fixture: Callable[[str], BinaryIO]) -> None:
    '''Partial reads skip regenerating CD parity, and complete reads are preferred once cached.'''
    chd = CHDFile(chd_fixture('raw-cdzl'))
    partial = chd.read_hunk(0, partial=True)

    assert chd.read_hunk(0, partial=True) is partial
    assert chd.read_logical(0, 16, partial=True) == partial[:16]

    full = chd.read_hunk(0)
    assert partial != full
    assert len(partial) == len(full)
    assert chd.read_hunk(0, partial=True) is full


@pytest.mark.parametrize('chd_backend', ('libchdr',), indirect=True)
def test_partial_reads_libchdr(chd_fixture: Callable[[str], BinaryIO]) -> None:
    '''libchdr always decodes complete hunks, so partial reads through it are complete and cached as such.'''
    chd = CHDFile(chd_fixture('raw-cdzl'))
    partial = chd.read_hunk(0, partial=True)

    assert chd.read_hunk(0) is partial

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(NativeHunks, 'open', classmethod(lambda *_args, **_kwargs: None))
        assert CHDFile(chd_fixture('raw-cdzl')).read_hunk(0) == partial


def test_self_references_share_partial_and_complete_hunks(chd_fixture: Callable[[str], BinaryIO], monkeypatch: pytest.MonkeyPatch) -> None:
    '''Aliases reuse partial data and promote it when a full read is requested.'''
    fixture = chd_fixture('raw-cdzl')
    original = CHDFile(fixture)
    entry = original.hunk_map[0]
    full = original.read_hunk(0)
    fixture.seek(entry.offset)
    compressed = fixture.read(entry.length)
    image = build_v5(
        hunk_bytes=len(full), unit_bytes=original.header.unit_bytes, codecs=(b'cdzl',), symbols=[0, 5, 5],
        hunks=[V5Hunk(code=0, data=compressed, plain=full), V5Hunk(code=5, value=0), V5Hunk(code=5, value=1)],
    )
    chd = CHDFile(BytesIO(image))
    # Exercise the Python codec even when a native reader opened the image, as when it cannot decode a hunk.
    monkeypatch.setattr(NativeHunks, 'read', lambda *_args: None)
    partial = chd.read_hunk(2, partial=True)
    assert partial != full
    assert chd.read_hunk(0, partial=True) is partial
    assert chd.read_hunk(1, partial=True) is partial
    assert chd.read_logical(len(full), 2 * len(full), partial=True) == partial * 2
    assert tuple(chd._partial_cache) == (0,)
    assert not chd._cache

    promoted = chd.read_hunk(1)
    assert promoted == full
    assert chd.read_hunk(2, partial=True) is promoted
    assert chd.read_hunk(0) is promoted
    assert tuple(chd._cache) == (0,)


@pytest.mark.parametrize('name', ('raw-cdzl', 'dvd-zlib'))
def test_map_cache(chd_fixture: Callable[[str], BinaryIO], name: str) -> None:
    '''Opening a CHD again reuses its decoded map, while other contents are decoded on their own.'''
    first = CHDFile(chd_fixture(name))

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(CHDHeaderV5, '_decode_map', lambda *_args: pytest.fail('map decoded again'))
        assert CHDFile(chd_fixture(name)).hunk_map is first.hunk_map


def test_map_cache_contents() -> None:
    '''Maps that differ only in contents are not confused by the cache.'''
    one = CHDFile(BytesIO(build_v5_uncompressed(hunk_bytes=0x400, blocks=[1, 0], data=b'1' * 0x400)))
    two = CHDFile(BytesIO(build_v5_uncompressed(hunk_bytes=0x400, blocks=[0, 1], data=b'1' * 0x400)))
    assert one.hunk_map[0].storage is HunkStorage.UNCOMPRESSED
    assert two.hunk_map[0].storage is HunkStorage.UNALLOCATED
    for legacy_version in (3, 4):
        assert legacy(legacy_version, [plain(A)]).hunk_map == legacy(legacy_version, [plain(A)]).hunk_map


def test_partial_parent_and_self_references() -> None:
    '''Partial reads through parent and self references return the same data.'''
    parent_data = bytes(range(256)) * 4
    hunks = [zhunk(A), V5Hunk(code=6, value=1), V5Hunk(code=9, target=0)]
    chd = v5(hunks, [0, 6, 9], parent=parent_chd(4, parent_data), parent_sha1=PARENT_SHA1)
    expected = [A, parent_data[0x80:0x80 + HUNK], A]

    assert [chd.read_hunk(i, partial=True) for i in range(3)] == expected
    assert [chd.read_hunk(i) for i in range(3)] == expected


def test_write_chd_respects_max_threads(monkeypatch: pytest.MonkeyPatch, chd_backend: str) -> None:
    '''write_chd MUST count the calling thread toward get_max_threads().'''
    from concurrent.futures import ThreadPoolExecutor
    from dataclasses import replace

    import frit.core.rom.optical.chd._native as native_module
    import frit.core.rom.optical.chd.file as chd_file

    from frit.core.rom.optical.chd.file import write_chd
    from frit.core.threads import get_max_threads, reserve_threads, set_max_threads

    recorded: list[int | None] = []
    orig_executor = ThreadPoolExecutor

    def tracking_executor(*, max_workers: int | None = None) -> ThreadPoolExecutor:
        recorded.append(max_workers)
        return orig_executor(max_workers=max_workers)

    monkeypatch.setattr(chd_file, 'ThreadPoolExecutor', tracking_executor)

    if chd_backend == 'libchdr':
        # The native writer compresses on the calling thread and `threads - 1` reserved ones, without an executor.
        loaded = native_module._load()
        assert loaded is not None
        native_write = loaded.write_chd

        def tracking_write(*args: object, threads: int, **kwargs: object) -> None:
            if threads > 1:
                recorded.append(threads - 1)
            native_write(*args, threads=threads, **kwargs)

        tracked = replace(loaded, write_chd=tracking_write)
        monkeypatch.setattr(native_module, '_load', lambda: tracked)

    previous = get_max_threads()
    payload = bytes(range(256)) * 16  # 4096 bytes = 4 hunks of 1024 bytes

    try:
        set_max_threads(1)
        out1 = BytesIO()
        write_chd(out1, BytesIO(payload), logical_bytes=len(payload), hunk_bytes=1024, unit_bytes=1024, codecs=('zlib',))
        assert recorded == []
        out1.seek(0)
        assert CHDFile(out1).read_hunk(0) == payload[:1024]

        set_max_threads(2)
        out2 = BytesIO()
        write_chd(out2, BytesIO(payload), logical_bytes=len(payload), hunk_bytes=1024, unit_bytes=1024, codecs=('zlib',))
        assert recorded == [1]
        out2.seek(0)
        assert CHDFile(out2).read_hunk(3) == payload[3072:4096]

        # Threads reserved by other callers MUST NOT be used, and the threads used MUST be returned afterwards.
        set_max_threads(4)

        with reserve_threads(2):
            write_chd(BytesIO(), BytesIO(payload), logical_bytes=len(payload), hunk_bytes=1024, unit_bytes=1024, codecs=('zlib',))

        assert recorded == [1, 1]

        with reserve_threads(3) as reservation:
            assert reservation.count == 3
    finally:
        set_max_threads(previous)


def test_chd_file_window_md5_and_writer_edge_cases() -> None:
    '''Cover _CHDWindow MD5 update, zero-thread reservation, codec ValueError fallback, and uncompressed CHD without metadata.'''
    from io import BytesIO

    from frit.core.rom.optical.chd.file import CHDFile, _compress_hunk, _LogicalHashScan, write_chd

    # 1. Uncompressed write_chd without metadata (metadata=()).
    out = BytesIO()
    write_chd(out, BytesIO(b'A' * 4096), logical_bytes=4096, hunk_bytes=2048, unit_bytes=2048, codecs=(), metadata=())
    out.seek(0)
    chd = CHDFile(out)
    assert chd.read_logical(0, 4096) == b'A' * 4096

    # 2. _compress_hunk falls back to uncompressed when codec.compress raises ValueError.
    class _FailingCodec:
        __slots__ = ()

        def compress(self: '_FailingCodec', data: bytes) -> bytes:
            raise ValueError('cannot compress')

    code, payload, _crc = _compress_hunk(b'hello', (_FailingCodec(),))  # type: ignore[arg-type]
    assert payload == b'hello'

    # 3. _CHDWindow with MD5 (v3-style) and with all threads already reserved.
    import hashlib

    from frit.core.threads import get_max_threads, reserve_threads, set_max_threads
    previous = get_max_threads()
    set_max_threads(1)
    try:
        with reserve_threads(1):
            win = _LogicalHashScan(chd)
            win._window_size = 2048
            win._md5 = hashlib.md5(usedforsecurity=False)
            assert win.read(0, 4096) == b'A' * 4096
            assert win._md5.digest() == hashlib.md5(b'A' * 4096, usedforsecurity=False).digest()
            win.close()
    finally:
        set_max_threads(previous)


@pytest.mark.parametrize('version', (3, 4))
def test_without_parent_legacy(version: int) -> None:
    '''A view without the parent MUST NOT read hunks from it, even if they were read before, and MUST NOT change the CHD.'''
    chd = legacy(version, (plain(A), LegacyHunk(kind=5, value=0), LegacyHunk(kind=4, value=1)), parent=parent_chd(version), flags=1)
    assert chd.read_logical(0, 3 * HUNK) == A + B + B

    view = chd.without_parent()
    assert view.without_parent() is view
    assert view.read_logical(0, HUNK) == A
    for index in (1, 2):
        with pytest.raises(CHDMissingParentError, match='without a parent'):
            view.read_hunk(index)
    assert chd.read_logical(0, 3 * HUNK) == A + B + B


def test_without_parent_v5(chd_backend: str) -> None:
    chd = v5((zhunk(A), V5Hunk(code=6, value=0)), (0, 6), parent=parent_chd(4), parent_sha1=PARENT_SHA1)
    assert chd.read_logical(0, 2 * HUNK) == A + B

    view = chd.without_parent()
    assert view.header is chd.header
    assert view.read_hunk(0) == A
    with pytest.raises(CHDMissingParentError):
        view.read_logical(0, 2 * HUNK)


def test_without_parent_v5_uncompressed() -> None:
    '''Hunks in the parent of a CHD with an uncompressed map are recorded as unallocated ones are.'''
    data = build_v5_uncompressed(hunk_bytes=HUNK, blocks=(0, 1), data=A, parent_sha1=PARENT_SHA1)
    chd = CHDFile(BytesIO(data), parent=parent_chd(4))
    assert chd.read_logical(0, 2 * HUNK) == B + A
    assert chd.without_parent().read_logical(0, 2 * HUNK) == bytes(HUNK) + A


def test_without_parent_none() -> None:
    chd = legacy(4, (plain(A),))
    assert chd.without_parent() is chd
