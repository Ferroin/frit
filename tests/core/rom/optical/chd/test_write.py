# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for CHD v5 write support, codecs, and native/pure-Python parity.'''

from hashlib import shake_256
from io import BytesIO
from typing import TYPE_CHECKING

import pytest

from frit.core.rom.optical.chd import _bitstream, _flac, _native, ecc
from frit.core.rom.optical.chd.cd import CHDCD, write_cd_chd
from frit.core.rom.optical.chd.codec import CD_FRAME_SIZE, HuffmanCodec, get_codec
from frit.core.rom.optical.chd.dvd import CHDDVD, write_dvd_chd
from frit.core.rom.optical.chd.file import CHDFile, CHDTuning, HunkStorage, MetadataEntry, write_chd
from frit.core.rom.optical.cue import HIGH_DENSITY_LBA, CUETrack, CUETrackType
from frit.core.threads import get_max_threads, set_max_threads

if TYPE_CHECKING:
    from collections.abc import Iterator

# The writer and the codecs MUST give the same results with and without frit.native.chd.
pytestmark = pytest.mark.usefixtures('chd_backend')


@pytest.fixture
def without_native(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    '''Force pure-Python paths by disabling frit.native.chd.'''
    monkeypatch.setattr(_native, '_load', lambda: None)
    yield


def test_huff_encode_roundtrip(without_native: None) -> None:
    '''Huffman encoding MUST round-trip with HuffmanDecoder for empty, constant, and varied data.'''
    codec = HuffmanCodec(4096)
    for sample in (b'', b'\x00' * 128, bytes(range(256)) * 4, bytes((i * 13) & 0xff for i in range(4096))):
        encoded = _bitstream.encode_huff(sample)
        assert codec.decompress(encoded, len(sample)) == sample

    # Trigger max-bits scaling on a skewed distribution (> 16 bits in unbounded tree).
    freqs = [1 << i for i in range(20)]
    skewed = b''.join(bytes((sym,)) * f for sym, f in enumerate(freqs))
    encoded = _bitstream.encode_huff(skewed)
    assert codec.decompress(encoded, len(skewed)) == skewed

    bits = _bitstream.BitWriter()
    bits.write(0, 0)
    assert bits.tobytes() == b''


def test_strip_cd_ecc_parity(without_native: None) -> None:
    '''Pure-Python strip_cd_ecc MUST match regenerate_many for Mode 1 and Mode 2 sectors.'''
    mode1 = bytearray(2352)
    mode1[15] = 1
    mode1[16:2064] = b'A' * 2048
    mode2 = bytearray(2352)
    mode2[12:16] = b'\x01\x02\x03\x02'
    mode2[16:2064] = b'B' * 2048
    ecc.regenerate_many((mode1, mode2))
    bad = bytearray(2352)
    raw = bytes(mode1) + bytes(mode2) + bytes(bad)

    stripped, bitmap = ecc.strip_cd_ecc(raw)
    assert bitmap == b'\x03'
    assert stripped[:12] == bytes(12)
    assert stripped[0x81c:0x930] == bytes(0x930 - 0x81c)
    assert stripped[2352 + 12:2352 + 16] == b'\x01\x02\x03\x02'
    assert stripped[2352 * 2:] == bytes(bad)

    with pytest.raises(ValueError, match='2352-byte'):
        ecc.strip_cd_ecc(b'short')


def test_flac_encode_roundtrip() -> None:
    '''The FLAC encoder MUST round-trip 16-bit stereo PCM in either byte order.'''
    pcm = b'\x00\x00\x00\x00' * 256 + bytes((i * 19) & 0xff for i in range(1024))
    for big_endian in (False, True):
        encoded = _flac.encode(pcm, big_endian=big_endian)
        decoded, consumed = _flac.decode(encoded, len(pcm) // 4, big_endian=big_endian)
        assert decoded == pcm
        assert consumed == len(encoded)


@pytest.mark.parametrize('tag', ('zlib', 'zstd', 'lzma', 'huff', 'flac'))
def test_dvd_codecs_roundtrip(tag: str) -> None:
    '''All DVD codecs MUST compress and decompress identically.'''
    codec = get_codec(tag, 4096)
    data = (b'DVD test payload! ' * 300)[:4096]
    compressed = codec.compress(data)
    assert codec.decompress(compressed, 4096) == data


@pytest.mark.parametrize('tag', ('cdzl', 'cdzs', 'cdlz', 'cdfl'))
def test_cd_codecs_roundtrip(tag: str) -> None:
    '''All CD codecs MUST compress and decompress identically.'''
    hunk_bytes = 4 * CD_FRAME_SIZE
    codec = get_codec(tag, hunk_bytes)
    sector = bytearray(2352)
    sector[15] = 1
    sector[16:2064] = b'C' * 2048
    ecc.regenerate(sector)
    data = (bytes(sector) + bytes(96)) * 4
    compressed = codec.compress(data)
    assert codec.decompress(compressed, hunk_bytes) == data


def test_write_chd_uncompressed_and_compressed() -> None:
    '''write_chd MUST support uncompressed, compressed, deduplicated, and multi-threaded writes.'''
    block = (b'Block data 12345' * 256)[:4096]
    data = block + bytes(4096) + block * 4 + b'tail' * 256
    buf = BytesIO()
    write_chd(
        buf,
        BytesIO(data),
        logical_bytes=len(data),
        hunk_bytes=4096,
        unit_bytes=2048,
        codecs=(),
        metadata=(MetadataEntry(tag=b'DVD ', flags=1, data=b'\x00'),),
    )
    buf.seek(0)
    chd = CHDFile(buf)
    assert chd.read_logical(0, len(data)) == data
    assert chd.hunk_map[1].storage is HunkStorage.UNALLOCATED

    prev_threads = get_max_threads()
    set_max_threads(2)
    try:
        buf_comp = BytesIO()
        write_chd(
            buf_comp,
            BytesIO(data),
            logical_bytes=len(data),
            hunk_bytes=4096,
            unit_bytes=2048,
            codecs=('lzma', 'zlib', 'huff', 'flac'),
            metadata=(MetadataEntry(tag=b'DVD ', flags=1, data=b'\x00'),),
        )
    finally:
        set_max_threads(prev_threads)

    buf_comp.seek(0)
    chd_comp = CHDFile(buf_comp)
    assert chd_comp.read_logical(0, len(data)) == data
    assert any(entry.storage is HunkStorage.SELF for entry in chd_comp.hunk_map)


def test_write_chd_python_fallback(without_native: None) -> None:
    '''CHD writing MUST produce valid CHDs even when frit.native.chd is unavailable.'''
    data = (b'Python fallback!' * 512)[:8192]
    buf = BytesIO()
    write_dvd_chd(buf, BytesIO(data), logical_bytes=len(data), hunk_bytes=4096, codecs=('huff', 'zlib'))
    buf.seek(0)
    chd = CHDDVD(CHDFile(buf))
    assert chd.read() == data


def test_write_cd_and_gd_chd() -> None:
    '''write_cd_chd MUST support multi-track CDs, pregaps, postgaps, and GD-ROMs.'''
    t1 = CUETrack(BytesIO(b'\x01' * (5 * 2048)), start=0, size=5 * 2048, number=1, track_type=CUETrackType.MODE1_2048)
    raw_audio = b'\x12\x34' * (3 * 588 * 2)
    t2 = CUETrack(
        BytesIO(raw_audio), start=2 * 2352, size=2352, number=2, track_type=CUETrackType.AUDIO, stored_pregap=2, postgap=1,
    )
    buf = BytesIO()
    write_cd_chd(buf, (t1, t2), (0, 7), hunk_bytes=4 * CD_FRAME_SIZE, codecs=('cdzl',))
    buf.seek(0)
    cd = CHDCD(CHDFile(buf))
    assert cd.lbas == (0, 7)
    assert cd.tracks[0].read() == b'\x01' * (5 * 2048)
    assert cd.tracks[1].read() == raw_audio[2 * 2352:]

    gd1 = CUETrack(BytesIO(b'\x02' * (4 * 2352)), start=0, size=4 * 2352, number=1, track_type=CUETrackType.MODE1_2352)
    gd2 = CUETrack(BytesIO(b'\x03' * (4 * 2352)), start=0, size=4 * 2352, number=2, track_type=CUETrackType.MODE1_2352)
    gd_buf = BytesIO()
    write_cd_chd(gd_buf, (gd1, gd2), (0, HIGH_DENSITY_LBA), gd_rom=True, hunk_bytes=4 * CD_FRAME_SIZE, codecs=('cdzs',))
    gd_buf.seek(0)
    gd_cd = CHDCD(CHDFile(gd_buf))
    assert gd_cd.gd_rom
    assert gd_cd.lbas == (0, HIGH_DENSITY_LBA)


@pytest.mark.parametrize(('track_type', 'expected'), (
    (CUETrackType.CDI_2336, CUETrackType.MODE2_2336),
    (CUETrackType.CDI_2352, CUETrackType.MODE2_2352),
))
def test_write_cd_i_chd(track_type: CUETrackType, expected: CUETrackType) -> None:
    '''CD-i tracks MUST be stored as Mode 2 tracks with the same sector size, as chdman stores `CDI/2352` tracks.'''
    size = 4 * track_type.sector_size
    data = bytes(range(256)) * (size // 256) + bytes(size % 256)
    track = CUETrack(BytesIO(data), start=0, size=size, number=1, track_type=track_type)
    buf = BytesIO()
    write_cd_chd(buf, (track,), (0,), hunk_bytes=4 * CD_FRAME_SIZE, codecs=('cdzl',))
    buf.seek(0)
    cd = CHDCD(CHDFile(buf))
    assert cd.tracks[0].track_type is expected
    assert cd.tracks[0].read() == data


def test_write_chd_validation_errors() -> None:
    '''Invalid write_chd, write_dvd_chd, and write_cd_chd parameters MUST raise ValueError.'''
    with pytest.raises(ValueError, match='positive'):
        write_chd(BytesIO(), BytesIO(), logical_bytes=0, hunk_bytes=4096, unit_bytes=2048)
    with pytest.raises(ValueError, match='hunk or unit'):
        write_chd(BytesIO(), BytesIO(b'x'), logical_bytes=1, hunk_bytes=4096, unit_bytes=2000)
    with pytest.raises(ValueError, match='at most four'):
        write_chd(BytesIO(), BytesIO(b'x' * 4096), logical_bytes=4096, hunk_bytes=4096, unit_bytes=2048, codecs=('zlib',) * 5)
    with pytest.raises(ValueError, match='2048-byte'):
        write_dvd_chd(BytesIO(), BytesIO(b'x'), logical_bytes=1)
    with pytest.raises(ValueError, match='multiple of 2048'):
        write_dvd_chd(BytesIO(), BytesIO(bytes(2048)), logical_bytes=2048, hunk_bytes=2049)
    with pytest.raises(ValueError, match='CD-specific'):
        write_dvd_chd(BytesIO(), BytesIO(bytes(2048)), logical_bytes=2048, codecs=('cdzl',))
    with pytest.raises(ValueError, match='multiple of 2448'):
        write_cd_chd(BytesIO(), (), (), hunk_bytes=2048)
    with pytest.raises(ValueError, match='between 1 and 99'):
        write_cd_chd(BytesIO(), (), ())


def test_write_chd_rejects_avhuff() -> None:
    output = BytesIO()
    with pytest.raises(NotImplementedError, match='A/V Huffman encoding is not supported'):
        write_chd(output, BytesIO(bytes(2048)), logical_bytes=2048, hunk_bytes=2048, unit_bytes=2048, codecs=('avhu',))
    assert output.getvalue() == b''


def test_write_cd_chd_subchannel() -> None:
    '''The `subchannel` of tracks MUST be stored as RW_RAW subcode after the sector data, padded to 2352 bytes, of each
       frame, including frames of stored pregaps; truncated subchannel data MUST raise ValueError.'''
    sub1 = bytes(range(96)) * 2
    sub2 = bytes(range(96, 192)) * 3
    t1 = CUETrack(BytesIO(b'\x01' * (2 * 2048)), start=0, size=2 * 2048, number=1, track_type=CUETrackType.MODE1_2048,
                  subchannel=BytesIO(sub1))
    audio = b'\x12\x34' * (3 * 588 * 2)
    t2 = CUETrack(BytesIO(audio), start=2352, size=2 * 2352, number=2, track_type=CUETrackType.AUDIO, stored_pregap=1,
                  subchannel=BytesIO(sub2))
    buf = BytesIO()
    write_cd_chd(buf, (t1, t2), (0, 3), hunk_bytes=4 * CD_FRAME_SIZE, codecs=('cdzl',))
    buf.seek(0)
    cd = CHDCD(CHDFile(buf))
    assert [track.subcode for track in cd.track_info] == ['RW_RAW', 'RW_RAW']
    assert cd.tracks[0].read() == b'\x01' * (2 * 2048)
    assert [track.subchannel.read() for track in cd.tracks if track.subchannel is not None] == [sub1, sub2]

    t1.subchannel = BytesIO(sub1[:96])
    with pytest.raises(ValueError, match='Truncated'):
        write_cd_chd(BytesIO(), (t1,), (0,), hunk_bytes=4 * CD_FRAME_SIZE, codecs=('cdzl',))


def test_write_chd_short_source() -> None:
    '''A source that ends before `logical_bytes` MUST raise the same OSError with either backend.'''
    with pytest.raises(OSError, match='Unexpected end of source stream'):
        write_chd(BytesIO(), BytesIO(bytes(4096)), logical_bytes=8192, hunk_bytes=4096, unit_bytes=2048, codecs=('zlib',))


def test_write_chd_large_hunks(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Hunks larger than frit.native.chd accepts MUST be written by the Python writer.'''
    monkeypatch.setattr(_native, '_MAX_NATIVE_HUNK_BYTES', 2048)
    data = bytes(range(256)) * 32
    buf = BytesIO()
    write_chd(buf, BytesIO(data), logical_bytes=len(data), hunk_bytes=4096, unit_bytes=2048, codecs=('zlib',))
    buf.seek(0)
    assert CHDFile(buf).read_logical(0, len(data)) == data


def test_chd_roundtrips_nonsequential_self_references_and_hash_windows() -> None:
    hunk_size = 4096
    first = b'A' * hunk_size
    raw = shake_256(b'CHD fixture').digest(hunk_size)
    third = b'C' * hunk_size
    fourth = b'D' * hunk_size
    data = first + raw + third + fourth + first + fourth
    output = BytesIO()
    write_chd(
        output, BytesIO(data), logical_bytes=len(data), hunk_bytes=hunk_size, unit_bytes=2048, codecs=('zlib',),
    )
    reader = CHDFile(output, tuning=CHDTuning(hash_window_bytes=hunk_size))
    assert [entry.storage for entry in reader.hunk_map] == [
        HunkStorage.COMPRESSED, HunkStorage.UNCOMPRESSED, HunkStorage.COMPRESSED,
        HunkStorage.COMPRESSED, HunkStorage.SELF, HunkStorage.SELF,
    ]
    assert [entry.offset for entry in reader.hunk_map[-2:]] == [0, 3]
    with reader._scan_logical_hashes() as scan:
        assert reader.read_logical(2 * hunk_size, hunk_size) == third
        assert reader.read_logical(hunk_size - 20, hunk_size + 40) == data[hunk_size - 20:2 * hunk_size + 20]
        assert reader.read_logical(4 * hunk_size - 20, hunk_size + 40) == data[4 * hunk_size - 20:5 * hunk_size + 20]
        checks = scan.finish()
    assert set(checks) == {'raw_sha1', 'sha1'}
    assert all(check.valid for check in checks.values())
    assert reader.recorded_hashes() == checks


@pytest.mark.parametrize(('sectors', 'geometry'), (
    (2048, (4, 16, 32)), (40960, (64, 16, 40)), (1_228_800, (1280, 16, 60)), (1, (1, 1, 1)), (4099, (4099, 1, 1)),
))
def test_hard_disk_geometry(sectors: int, geometry: tuple[int, int, int]) -> None:
    '''Hard disks MUST use the geometry chdman does, or one that matches the size if there is none.'''
    from frit.core.rom.optical.chd.hard_disk import _geometry

    assert _geometry(sectors) == geometry


def test_hard_disk_roundtrip() -> None:
    '''Hard disk CHDs MUST hold the data and a geometry, and invalid parameters MUST raise ValueError.'''
    from frit.core.rom.optical.chd.content import open_chd
    from frit.core.rom.optical.chd.hard_disk import CHDHardDisk, write_hard_disk_chd

    data = bytes(range(256)) * 2 * 2048
    output = BytesIO()
    write_hard_disk_chd(output, BytesIO(data), logical_bytes=len(data))
    image = open_chd(output)
    assert isinstance(image, CHDHardDisk)
    assert image.geometry == (4, 16, 32, 512)
    assert image.read() == data

    for size, hunk_size, codecs, error in (
        (0, 4096, (), '512-byte sectors'), (1000, 4096, (), '512-byte sectors'), (512, 1000, (), 'multiple of 512'),
        (512, 4096, ('cdzl',), 'CD-specific'),
    ):
        with pytest.raises(ValueError, match=error):
            write_hard_disk_chd(BytesIO(), BytesIO(data), logical_bytes=size, hunk_bytes=hunk_size, codecs=codecs)
