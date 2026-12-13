# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Integration tests for documented XSA, fMSX FDI, and MSX cassette WAV layouts.'''

from struct import pack
from typing import TYPE_CHECKING
lazy import wave

lazy from hashlib import md5
lazy from io import BytesIO
lazy from struct import pack_into
lazy from zipfile import ZipFile
lazy from zlib import crc32

import pytest

from frit.core.plugin import FormatPlugin, ROMInfoCacheAction
lazy from frit.core.file import open_file
lazy from frit.core.formats import FRIT_PLUGINS, REGISTRY
lazy from frit.core.formats.microsoft import _msx_media
lazy from frit.core.formats.microsoft.msx import MSXCassetteWAV, MSXDiskFDI, MSXDiskXSA
lazy from frit.core.rom.base import ROMFSFile
lazy from frit.core.types.format import FormatMatch

lazy from .helpers import floppy

if TYPE_CHECKING:
    from pathlib import Path


def _xsa(
    payload: bytes, *, copies: int = 0, distant_copy: bool = False, size: int | None = None, name: bytes = b'disk.dsk',
) -> bytes:
    # Control bits are packed LSB-first. Literals follow their control bit's byte.
    # The first distance symbol (distance 1) has code 0000 in the initial tree.
    body = bytearray()
    control = bits = 0

    def bit(value: int) -> None:
        nonlocal control, bits
        if bits == 0:
            control = len(body)
            body.append(0)
        body[control] |= value << bits
        bits = (bits + 1) % 8

    for value in payload:
        bit(0)
        body.append(value)
    for index in range(copies):
        bit(1)
        bit(0)
        if index < 128:
            for _ in range(4):
                bit(0)
        else:
            # After 128 matches, symbol 0 has weight 65 and is the root's right child.
            bit(1)
    if distant_copy:
        # Length 5 uses the first extended length code. Distance symbol 12 uses
        # nine extra bits, with the low byte stored before the high control bit.
        for value in (1, 1, 1, 1, 0, 0, 0, 1, 1, 0, 0):
            bit(value)
        body.append(2)
        bit(1)
    for _ in range(15):
        bit(1)
    bit(0)
    if size is None:
        size = len(payload) + 2 * copies + 5 * distant_copy
    return b'PCK\x08' + pack('<II', size, len(body)) + name + b'\0' + body


def _fdi(description: bytes) -> bytes:
    # Sector records are deliberately out of logical order.
    directory = pack('<IHB', 0, 0, 2) + pack('<BBBBBH', 0, 0, 2, 2, 4, 0) + pack('<BBBBBH', 0, 0, 1, 2, 4, 512)
    label_at = 14 + len(directory)
    return (
        b'FDI\x01' + pack('<5H', 1, 1, label_at, label_at + len(description), 0)
        + directory + description + b'B' * 512 + b'A' * 512
    )


def _wav(
    baud: int, *blocks: bytes, width: int = 1, separator: bool = True,
    bad_frame: tuple[int, ...] = (), stereo: bool = False, different_leader: bool = False,
) -> bytes:
    rate = 48000
    half_wave = rate // (4 * baud)
    samples = bytearray()
    positive = True

    def pulses(count: int, duration: int) -> None:
        nonlocal positive
        for _ in range(count):
            if width == 1:
                sample = b'\xf0' if positive else b'\x10'
            else:
                sample = pack('<h', 25000 if positive else -25000)
            samples.extend(sample * duration)
            positive = not positive

    for block in blocks:
        if different_leader:
            pulses(16, half_wave * 2)
        pulses(512, half_wave)
        frames = [(0, *((value >> shift) & 1 for shift in range(8)), 1, 1) for value in block]
        if bad_frame:
            frames.append(bad_frame)
        for frame in frames:
            for bit in frame:
                if bit:
                    pulses(4, half_wave)
                else:
                    pulses(2, half_wave * 2)
        if separator:
            samples.extend((b'\x80' if width == 1 else b'\0\0') * (rate // 100))
    if stereo:
        # Only the second channel carries the cassette signal.
        assert width == 1
        samples = bytearray(value for sample in samples for value in (128, sample))
    output = BytesIO()
    with wave.open(output, 'wb') as audio:
        audio.setparams((2 if stereo else 1, width, rate, 0, 'NONE', ''))
        audio.writeframes(samples)
    return output.getvalue()


def test_xsa(tmp_path: Path) -> None:
    '''XSA MUST decode literal and overlapping copy records and reject incomplete streams.'''
    path = tmp_path / 'demo.xsa'
    data = _xsa(b'abcdefghijk', copies=130)
    path.write_bytes(data)
    assert MSXDiskXSA.file_match(path) == FormatMatch.FULL_MATCH
    assert {fmt.META.id for fmt, _ in REGISTRY.detect_format(path)} == {'microsoft-msx-xsa'}
    rom = MSXDiskXSA(path)
    assert rom['disk'].read() == b'abcdefghij' + b'k' * 261 + bytes(241)
    assert rom.info['original_filename'] == 'disk.dsk'
    assert rom.info['uncompressed_size'] == 271
    # rcheevos's RC_CONSOLE_MSX dispatch and RetroArch's generic scanner
    # hash the original complete file, including its format-specific framing.
    assert rom.hashes['retroachievements_hash'] == md5(data, usedforsecurity=False).hexdigest()
    assert rom.hashes['libretro_crc'] == f'{crc32(data):08X}|crc'

    bad = tmp_path / 'truncated.xsa'
    bad.write_bytes(data[:-1])
    assert MSXDiskXSA.file_match(bad) == FormatMatch.BAD_STRUCTURE


def test_fdi(tmp_path: Path) -> None:
    '''FDI MUST honor the sector directory and require MSX evidence for autodetection.'''
    path = tmp_path / 'demo.fdi'
    data = _fdi(b'Created by EMULib\0')
    path.write_bytes(data)
    assert MSXDiskFDI.file_match(path) == FormatMatch.FULL_MATCH
    assert 'microsoft-msx-fdi' in {fmt.META.id for fmt, _ in REGISTRY.detect_format(path)}
    rom = MSXDiskFDI(path)
    assert rom['disk'].read() == b'A' * 512 + b'B' * 512
    assert rom.info['sectors'] == 2
    assert rom.info['write_protected'] is True
    # rcheevos's RC_CONSOLE_MSX dispatch and RetroArch's generic scanner
    # hash the original complete file, including its format-specific framing.
    assert rom.hashes['retroachievements_hash'] == md5(data, usedforsecurity=False).hexdigest()
    assert rom.hashes['libretro_crc'] == f'{crc32(data):08X}|crc'

    generic = tmp_path / 'generic.fdi'
    generic.write_bytes(_fdi(b'Unidentified FDI\0'))
    assert MSXDiskFDI.file_match(generic) == FormatMatch.BAD_STRUCTURE
    assert MSXDiskFDI(generic)['disk'].read() == b'A' * 512 + b'B' * 512

    bad = tmp_path / 'bad.fdi'
    bad.write_bytes(data[:-1])
    assert MSXDiskFDI.file_match(bad) == FormatMatch.BAD_STRUCTURE


@pytest.mark.parametrize(('baud', 'width'), ((1200, 1), (2400, 2)))
def test_wav(tmp_path: Path, baud: int, width: int) -> None:
    '''WAV detection MUST recognize framed BIOS cassette data at both standard baud rates.'''
    path = tmp_path / 'tape.wav'
    payload = b'MSX test block'
    data = _wav(baud, payload, width=width)
    path.write_bytes(data)
    assert MSXCassetteWAV.file_match(path) == FormatMatch.FULL_MATCH
    assert {fmt.META.id for fmt, _ in REGISTRY.detect_format(path)} == {'microsoft-msx-wav'}
    rom = MSXCassetteWAV(path)
    assert rom['cas'].read() == b'\x1f\xa6\xde\xba\xcc\x13\x7d\x74' + payload
    filesystem = rom.filesystem
    assert filesystem is not None
    block = filesystem.children['BLOCK~0']
    assert isinstance(block, ROMFSFile)
    assert block.read() == payload
    assert rom.info['baud_rates'] == (baud,)
    # rcheevos's RC_CONSOLE_MSX dispatch and RetroArch's generic scanner
    # hash the original complete file, including its format-specific framing.
    assert rom.hashes['retroachievements_hash'] == md5(data, usedforsecurity=False).hexdigest()
    assert rom.hashes['libretro_crc'] == f'{crc32(data):08X}|crc'


def test_wav_without_framed_data(tmp_path: Path) -> None:
    '''A PCM recording with a leader alone MUST NOT match the MSX cassette format.'''
    path = tmp_path / 'audio.wav'
    path.write_bytes(_wav(1200, b''))
    assert MSXCassetteWAV.file_match(path) == FormatMatch.BAD_STRUCTURE


def test_fdi_fat(tmp_path: Path) -> None:
    '''A FAT volume MUST identify an MSX FDI and expose its files through fs0.'''
    disk = floppy((('HELLO', 'TXT', b'test'),))
    geometry = (80, 2, 9)
    tracks, sides, sectors = geometry
    directory = bytearray()
    for track in range(tracks):
        for side in range(sides):
            track_start = (track * sides + side) * sectors * 512
            directory.extend(pack('<IHB', track_start, 0, sectors))
            for sector in reversed(range(sectors)):
                directory.extend(pack('<BBBBBH', track, side, sector + 1, 2, 4, sector * 512))
    data_start = 14 + len(directory)
    path = tmp_path / 'fat.fdi'
    path.write_bytes(b'FDI\0' + pack('<5H', tracks, sides, 0, data_start, 0) + directory + disk)
    assert MSXDiskFDI.file_match(path) == FormatMatch.FULL_MATCH
    rom = MSXDiskFDI(path)
    assert rom['disk'].read() == disk
    fs = rom.filesystem
    assert fs is not None
    assert rom['fs0'] is fs
    entry = fs.children['HELLO.TXT']
    assert isinstance(entry, ROMFSFile)
    assert entry.read() == b'test'


def test_wav_binary_file(tmp_path: Path) -> None:
    '''WAV leaders MUST separate CAS header and data blocks that form one file.'''
    path = tmp_path / 'binary.wav'
    header = b'\xd0' * 10 + b'HELLO '
    data = pack('<3H', 0x8000, 0x8003, 0x8000) + b'test'
    path.write_bytes(_wav(1200, header, data))
    rom = MSXCassetteWAV(path)
    fs = rom.filesystem
    assert fs is not None
    entry = fs.children['HELLO']
    assert isinstance(entry, ROMFSFile)
    assert entry.read() == data


def test_xsa_long_distance() -> None:
    '''An extended XSA copy MUST combine the low byte and high control bits of its distance.'''
    payload = bytes(range(256)) * 4
    data, _ = _msx_media.xsa(BytesIO(_xsa(payload, distant_copy=True)))
    # The twelfth zero-based distance symbol starts at 515. Its extra value
    # here is 258, so this copy starts 773 bytes back in the literal data.
    assert data == payload + payload[-773:-768] + bytes(507)


@pytest.mark.parametrize(('image', 'problem'), (
    (b'PCK', 'Invalid XSA header'),
    (b'BAD!' + bytes(8), 'Invalid XSA header'),
    (_xsa(b'', size=0), 'Invalid XSA disk size'),
    (_xsa(b'', size=0x200001), 'Invalid XSA disk size'),
    (_xsa(b'A', name=b'x' * 256), 'filename is too long'),
    (_xsa(b'AB', size=1), 'exceeds its declared output length'),
    (_xsa(b'', copies=1), 'Invalid XSA back-reference'),
    (_xsa(b'A', copies=1, size=2), 'Invalid XSA back-reference'),
    (_xsa(b'A', size=2), 'ended before its declared output length'),
))
def test_xsa_invalid(image: bytes, problem: str) -> None:
    '''XSA MUST reject invalid headers, lengths, filenames, and copy records.'''
    with pytest.raises(ValueError, match=problem):
        _msx_media.xsa(BytesIO(image))


@pytest.mark.parametrize(('offset', 'value', 'problem'), (
    (0, 0, 'Invalid FDI header'),
    (3, 2, 'Invalid FDI header'),
    (4, 0, 'Invalid FDI geometry or offsets'),
    (6, 0, 'Invalid FDI geometry or offsets'),
    (8, 13, 'Invalid FDI geometry or offsets'),
    (10, 14, 'Invalid FDI geometry or offsets'),
    (12, 255, 'Invalid FDI geometry or offsets'),
    (20, 255, 'Truncated FDI track directory'),
    (20, 0, 'FDI image contains no sectors'),
    (24, 5, 'Unsupported fMSX FDI sector size code'),
))
def test_fdi_invalid_directory(offset: int, value: int, problem: str) -> None:
    '''FDI MUST validate geometry, directory bounds, and sector sizes before decoding.'''
    image = bytearray(_fdi(b'EMULib\0'))
    image[offset] = value
    with pytest.raises(ValueError, match=problem):
        _msx_media.fdi(BytesIO(image), len(image))


@pytest.mark.parametrize(('image', 'declared_size', 'problem'), (
    (b'FDI', 3, 'Invalid FDI header'),
    (b'FDI\0' + pack('<5H', 1, 1, 0, 21, 0) + bytes(6), 21, 'Truncated FDI track directory'),
))
def test_fdi_truncated_read(image: bytes, declared_size: int, problem: str) -> None:
    '''FDI MUST reject short reads even when its track offsets fit the measured stream length.'''
    with pytest.raises(ValueError, match=problem):
        _msx_media.fdi(BytesIO(image), declared_size)


@pytest.mark.parametrize('frame', (
    (1, *([0] * 8), 1, 1),  # A mark in the start-bit position.
    (0, *([0] * 8), 0, 1),  # A space in the first stop-bit position.
))
def test_wav_invalid_frame(frame: tuple[int, ...]) -> None:
    '''A bad start or stop bit MUST end the block without adding a byte.'''
    data, _ = _msx_media.cassette(BytesIO(_wav(1200, b'A', bad_frame=frame)))
    assert data == b'\x1f\xa6\xde\xba\xcc\x13\x7d\x74A'


def test_wav_reacquires_leader() -> None:
    '''A decoder MUST accept the next leader after a broken initial frame.'''
    # Start the first block with a complete start bit followed by silence.
    image = _wav(2400, b'', b'A', bad_frame=(0,), different_leader=True)
    data, info = _msx_media.cassette(BytesIO(image))
    assert data == b'\x1f\xa6\xde\xba\xcc\x13\x7d\x74A'
    assert info['baud_rates'] == (2400,)


def test_wav_stereo_ends_in_signal() -> None:
    '''WAV MUST find a cassette in the second channel and flush the last frame at EOF.'''
    data, info = _msx_media.cassette(BytesIO(_wav(1200, b'A', separator=False, stereo=True)))
    assert data == b'\x1f\xa6\xde\xba\xcc\x13\x7d\x74A'
    assert info['channels'] == 2


def test_wav_invalid_container() -> None:
    '''Invalid RIFF or WAV metadata MUST fail with a format-specific error.'''
    with pytest.raises(ValueError, match='Invalid PCM WAV cassette'):
        _msx_media.cassette(BytesIO(b'RIFF'))
    image = bytearray(_wav(1200, b'A'))
    pack_into('<II', image, 24, 8000, 8000)
    with pytest.raises(ValueError, match='sample rate is too low'):
        _msx_media.cassette(BytesIO(image))


def test_wav_truncated_frame() -> None:
    '''A WAV data chunk ending midway through a PCM sample MUST be rejected.'''
    image = _wav(2400, b'A', width=2)
    with pytest.raises(ValueError, match='Truncated WAV frame'):
        _msx_media.cassette(BytesIO(image[:-1]))


def test_xsa_match_inputs(tmp_path: Path) -> None:
    '''An open stream MUST match structurally, while an archive and undersized XSA are rejected.'''
    path = tmp_path / 'disk.img'
    path.write_bytes(_xsa(b'disk'))
    opened = open_file(path)
    opened.file.seek(3)
    assert MSXDiskXSA.file_match(opened) == FormatMatch.STRUCTURE_MATCH
    assert opened.file.tell() == 3

    archive = tmp_path / 'disks.zip'
    with ZipFile(archive, 'w') as bundle:
        bundle.write(path, 'disk.xsa')
    assert MSXDiskXSA.file_match(archive) == FormatMatch.UNDETECTABLE

    short = tmp_path / 'short.xsa'
    short.write_bytes(b'PCK\x08')
    assert MSXDiskXSA.file_match(short) == FormatMatch.BAD_STRUCTURE


@pytest.mark.parametrize(('format_id', 'previous', 'current', 'action'), (
    ('microsoft-msx-xsa', '0.1.0', '0.1.1', ROMInfoCacheAction.REFRESH_ALL),
    ('microsoft-msx-fdi', '1.0.0', '0.0.9', ROMInfoCacheAction.REFRESH_ALL),
    ('microsoft-msx-wav', 'unknown', '0.1.1', ROMInfoCacheAction.REFRESH_ALL),
    ('microsoft-msx-wav', '0.1.1', '0.1.2', ROMInfoCacheAction.KEEP),
    ('microsoft-msx-xsa', '0.1.1', '0.1.1', ROMInfoCacheAction.KEEP),
    ('microsoft-msx-cas', '0.1.0', '0.1.1', ROMInfoCacheAction.KEEP),
))
def test_msx_cache_action(format_id: str, previous: str, current: str, action: ROMInfoCacheAction) -> None:
    '''Cache compatibility MUST refresh only affected MSX media across the detection change.'''
    plugin_type = FRIT_PLUGINS['microsoft_msx']
    assert isinstance(plugin_type, type) and issubclass(plugin_type, FormatPlugin)
    plugin = plugin_type(None)
    assert plugin.rom_info_cache_action(format_id, previous, current) is action
