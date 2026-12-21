# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Synthetic ISZ v1 images following the EZB specification and libMirage's table encoding.'''

from typing import TYPE_CHECKING
lazy import bz2
lazy import hashlib
lazy import struct
lazy import zlib

lazy from itertools import cycle
lazy from zipfile import ZipFile

import pytest

from frit.core.formats.fallback import GenericISO9660, GenericUDF
lazy from frit.core.file import open_file
lazy from frit.core.formats.fallback import GenericCHD, GenericCUE, GenericISZ
lazy from frit.core.formats.sony import PSPISO, PSPISZ, PlayStationISO, PlayStationISZ
lazy from frit.core.formats.threedo import ThreeDOISO, ThreeDOISZ
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom.optical.isz import load_isz, load_isz_image
lazy from frit.core.types.format import FormatMatch
lazy from tests.core.formats.sony.conftest import Disc, build_track, exe
lazy from tests.core.formats.sony.psp_builder import EXECUTABLE, image, sfo
lazy from tests.core.formats.threedo.conftest import LAUNCHME, build_track as build_3do_track, user_data

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


def _mask(data: bytes) -> bytes:
    return bytes(value ^ (255 ^ key) for value, key in zip(data, cycle(b'IsZ!')))


def _image(data: bytes, *, split: bool = False, plain: bool = False, encryption: int = 0, sector: int = 2048) -> tuple[bytes, bytes]:
    blocks = tuple(data[offset:offset + sector] for offset in range(0, len(data), sector))
    entries = bytearray()
    stored = []
    for index, block in enumerate(blocks):
        if plain:
            stored.append(block)
            continue
        if index == 0:
            flag, payload = 2, zlib.compress(block)
        elif index == 1:
            flag, payload = 3, b'IsZ' + bz2.compress(block)[3:]
        elif not any(block):
            flag, payload = 0, b''
        else:
            flag, payload = 1, block
        entries += ((flag << 22) | (len(payload) or sector)).to_bytes(3, 'little')
        stored.append(payload)
    segment_offset = 64 if split else 0
    index_offset = 64 + (72 if split else 0)
    data_offset = index_offset + len(entries)
    payload = b''.join(stored)
    table = b''
    continuation = b''
    if split:
        left = len(stored[1]) // 2
        cut = len(stored[0]) + len(stored[1]) - left
        continuation = payload[cut:]
        table = (
            struct.pack('<QIIII', data_offset + cut, 2, 0, data_offset, left)
            + struct.pack('<QIIII', len(continuation), len(blocks) - 2, 2, left, 0)
            + bytes(24)
        )
        payload = payload[:cut]
    header = struct.pack(
        '<4sBBIHI B QII BB III x', b'IsZ!', 64, 1, 42, sector, len(blocks), encryption, 0,
        len(blocks), sector, 3, 0, 0 if plain else index_offset, segment_offset, data_offset,
    )
    return header.ljust(64, b'\0') + _mask(table) + _mask(bytes(entries)) + payload, continuation


@pytest.mark.parametrize(('first', 'second'), (
    ('game.isz', 'game.i01'), ('game.part01.isz', 'game.part02.isz'), ('game.part001.ISZ', 'game.part002.ISZ'),
))
def test_split_psp(tmp_path: Path, first: str, second: str) -> None:
    data = image()
    primary, continuation = _image(data, split=True)
    source = tmp_path / first
    source.write_bytes(primary)
    (tmp_path / second).write_bytes(continuation)
    assert PSPISZ.file_match(source) is FormatMatch.FULL_MATCH
    assert GenericISZ.file_match(source) is FormatMatch.FULL_MATCH
    assert FORMAT_REGISTRY.detect_format(source) == [(PSPISZ, FormatMatch.FULL_MATCH)]
    rom = PSPISZ(source)
    assert rom['data'].read() == data
    # rcheevos hashes PARAM.SFO followed by EBOOT.BIN for the decoded UMD.
    assert rom.hashes['retroachievements_hash'] == hashlib.md5(sfo() + EXECUTABLE, usedforsecurity=False).hexdigest()
    assert rom.hashes['libretro_crc'] == 'UCUS-00001|serial'
    assert rom.serial == 'UCUS00001'
    target = tmp_path / 'decoded.iso'
    PSPISO.convert(rom, target)
    assert target.read_bytes() == data


@pytest.mark.parametrize(('fixture', 'destination'), (
    ('iso9660-plain.iso', GenericISO9660), ('udf-102.img', GenericUDF),
))
def test_generic_isz(
    tmp_path: Path, get_test_data: Callable[[str], Path], fixture: str, destination: type[GenericISO9660 | GenericUDF],
) -> None:
    data = get_test_data(fixture).read_bytes()
    source = tmp_path / 'disc.isz'
    primary, continuation = _image(data, split=True)
    source.write_bytes(primary)
    (tmp_path / 'disc.i01').write_bytes(continuation)

    assert FORMAT_REGISTRY.detect_format(source) == [(GenericISZ, FormatMatch.FULL_MATCH)]
    rom = GenericISZ(source)
    assert rom['raw'].read() == primary
    assert rom['data'].read() == data
    assert rom.disc_regions == {'whole_disc': (rom['track01'],)}
    assert rom['track01'] is rom['fs0']
    assert rom.hashes['sha256'] == hashlib.sha256(data).hexdigest()

    target = tmp_path / 'decoded.iso'
    destination.convert(rom, target)
    assert target.read_bytes() == data
    cue = tmp_path / 'decoded.cue'
    GenericCUE.convert(rom, cue)
    assert GenericCUE(cue)['data'].read() == data
    converter = GenericCHD.META.converter
    assert converter is not None and 'unknown-isz' in converter.formats


@pytest.mark.parametrize('plain', (False, True))
def test_single_image(tmp_path: Path, plain: bool) -> None:
    data = b'A' * 2048 + b'B' * 2048 + bytes(2048) + b'C' * 2048
    path = tmp_path / 'game.isz'
    path.write_bytes(_image(data, plain=plain)[0])
    with open_file(path) as opened:
        decoded, files = load_isz_image(opened, max_size=len(data))
        assert not files
        decoded.seek(2000)
        assert decoded.read(4200) == data[2000:6200]
        decoded.seek(0)
        assert decoded.read() == data


@pytest.mark.parametrize(('split', 'encryption', 'message'), (
    (True, 0, 'Missing ISZ segment'), (False, 2, 'Encrypted ISZ'),
))
def test_unavailable_data(tmp_path: Path, split: bool, encryption: int, message: str) -> None:
    data = b'A' * 2048 + b'B' * 2048 + bytes(2048)
    path = tmp_path / 'game.isz'
    path.write_bytes(_image(data, split=split, encryption=encryption)[0])
    with open_file(path) as opened, pytest.raises(ValueError, match=message):
        load_isz_image(opened, max_size=len(data))


def test_split_in_archive(tmp_path: Path) -> None:
    data = image()
    primary, continuation = _image(data, split=True)
    path = tmp_path / 'split.zip'
    with ZipFile(path, 'w') as archive:
        archive.writestr('disc/game.isz', primary)
        archive.writestr('disc/game.i01', continuation)
    assert PSPISZ(path / 'disc/game.isz')['data'].read() == data


def test_corrupt_chunk(tmp_path: Path) -> None:
    data = b'A' * 2048 + b'B' * 2048 + bytes(2048)
    primary, _ = _image(data)
    path = tmp_path / 'game.isz'
    offset = 64 + 3 * 3
    path.write_bytes(primary[:offset] + b'\0' + primary[offset + 1:])
    with open_file(path) as opened:
        decoded, _ = load_isz_image(opened, max_size=len(data))
        with pytest.raises(ValueError, match='Invalid compressed ISZ chunk'):
            decoded.read(1)


@pytest.mark.parametrize('raw', (False, True))
def test_3do_conversion(tmp_path: Path, raw: bool) -> None:
    data = build_3do_track() if raw else b''.join(user_data())
    path = tmp_path / 'game.isz'
    path.write_bytes(_image(data, sector=2352 if raw else 2048)[0])
    assert ThreeDOISZ.file_match(path) is FormatMatch.FULL_MATCH
    rom = ThreeDOISZ(path)
    assert rom.hashes['retroachievements_hash'] == hashlib.md5(user_data()[0][:132] + LAUNCHME, usedforsecurity=False).hexdigest()
    output = tmp_path / 'game.iso'
    ThreeDOISO.convert(rom, output)
    # ISO output restores Mode 1 framing; the user data is unaffected by generated ECC.
    restored = output.read_bytes()
    assert b''.join(restored[i + 16:i + 2064] for i in range(0, len(restored), 2352)) == b''.join(user_data())


def test_playstation_mode2(tmp_path: Path) -> None:
    executable = exe()
    boot_name = 'SLUS_000.00'
    raw = build_track(Disc(files={boot_name: executable, 'SYSTEM.CNF': f'BOOT = cdrom:\\{boot_name};1\n'.encode()}))
    data = b''.join(raw[i + 24:i + 2072] for i in range(0, len(raw), 2352))
    source = tmp_path / 'game.isz'
    source.write_bytes(_image(data)[0])
    rom = PlayStationISZ(source)
    target = tmp_path / 'game.iso'
    PlayStationISO.convert(rom, target)
    assert target.read_bytes() == data
    assert rom.hashes['retroachievements_hash'] == hashlib.md5(boot_name.encode() + executable, usedforsecurity=False).hexdigest()


@pytest.mark.parametrize(('offset', 'value', 'message'), (
    (5, 0, 'Invalid ISZ header'), (10, 1, 'Invalid ISZ image geometry'),
    (33, 0, 'Invalid ISZ chunk table'), (39, 1, 'Invalid ISZ segment table offset'),
))
def test_invalid_header(tmp_path: Path, offset: int, value: int, message: str) -> None:
    data = b'A' * 2048 + b'B' * 2048 + bytes(2048)
    primary, _ = _image(data)
    path = tmp_path / 'bad.isz'
    path.write_bytes(primary[:offset] + bytes((value,)) + primary[offset + 1:])
    with open_file(path) as opened, pytest.raises(ValueError, match=message):
        load_isz_image(opened, max_size=len(data))


def test_conversion_routes() -> None:
    formats = FORMAT_REGISTRY.formats
    for source in (name for name in formats if name.endswith('-isz')):
        iso = source.removesuffix('-isz') + '-iso'
        prefix = source.removesuffix('isz')
        for name, fmt in formats.items():
            if not name.startswith(prefix) or fmt.META.converter is None:
                continue
            converter = fmt.META.converter
            if name == iso or iso in converter.formats:
                assert source in converter.formats, name


def test_isz_edge_cases(tmp_path: Path) -> None:
    data = b'A' * 2048 + b'B' * 2048 + bytes(2048)

    # 1. Invalid decoded ISZ chunk size (zlib decompresses to 5 bytes != 2048)
    short_z = zlib.compress(b'short')
    entries = ((2 << 22) | len(short_z)).to_bytes(3, 'little')
    header = struct.pack('<4sBBIHI B QII BB III x', b'IsZ!', 64, 1, 42, 2048, 1, 0, 0, 1, 2048, 3, 0, 64, 0, 67)
    p1 = tmp_path / 'short_dec.isz'
    p1.write_bytes(header.ljust(64, b'\0') + _mask(entries) + short_z)
    with open_file(p1) as opened:
        img, _ = load_isz_image(opened, max_size=2048)
        with pytest.raises(ValueError, match='Invalid decoded ISZ chunk size'):
            img.read(1)

    # 2. Split ISZ image has no segment table
    primary, _ = _image(data)
    raw = bytearray(primary[:-10])
    struct.pack_into('<Q', raw, 17, 1024)
    p2 = tmp_path / 'no_seg_tbl.isz'
    p2.write_bytes(bytes(raw))
    with open_file(p2) as opened, pytest.raises(ValueError, match='Split ISZ image has no segment table'):
        load_isz_image(opened, max_size=len(data))

    # 3. Invalid ISZ segment table (empty first entry -> break -> raise)
    split_img, _ = _image(data, split=True)
    bad_seg_empty = bytearray(split_img)
    bad_seg_empty[64:88] = _mask(bytes(24))
    p3 = tmp_path / 'empty_seg.isz'
    p3.write_bytes(bytes(bad_seg_empty))
    with open_file(p3) as opened, pytest.raises(ValueError, match='Invalid ISZ segment table'):
        load_isz_image(opened, max_size=len(data))

    # 4. Invalid ISZ segment table (hits limit without zero terminator)
    bad_seg_unterm = bytearray(split_img)
    bad_seg_unterm[64 + 48:64 + 72] = _mask(struct.pack('<QIIII', 100, 1, 2, 0, 0))
    p4 = tmp_path / 'unterm_seg.isz'
    p4.write_bytes(bytes(bad_seg_unterm))
    with open_file(p4) as opened, pytest.raises(ValueError, match='Invalid ISZ segment table'):
        load_isz_image(opened, max_size=len(data))

    # 5. Invalid stored ISZ chunk length (kind=1 with length != 2048)
    bad_len_entries = ((1 << 22) | 100).to_bytes(3, 'little')
    p5 = tmp_path / 'bad_len.isz'
    p5.write_bytes(header.ljust(64, b'\0') + _mask(bad_len_entries) + b'\0' * 100)
    with open_file(p5) as opened, pytest.raises(ValueError, match='Invalid stored ISZ chunk length'):
        load_isz_image(opened, max_size=2048)

    # 6. Invalid ISZ segment extent (first_chunk != first)
    bad_ext = bytearray(split_img)
    bad_ext[64:88] = _mask(struct.pack('<QIIII', len(split_img), 2, 1, 64 + 72 + 9, 0))
    p6 = tmp_path / 'bad_ext.isz'
    p6.write_bytes(bytes(bad_ext))
    with open_file(p6) as opened, pytest.raises(ValueError, match='Invalid ISZ segment extent'):
        load_isz_image(opened, max_size=len(data))

    # 7. Truncated ISZ segment
    p7 = tmp_path / 'trunc.isz'
    p7.write_bytes(primary[:-10])
    with open_file(p7) as opened, pytest.raises(ValueError, match='Truncated ISZ segment'):
        load_isz_image(opened, max_size=len(data))

    # 8. Incomplete ISZ segment table (only 1 of 3 chunks covered)
    incomp = bytearray(split_img)
    incomp[64:112] = _mask(struct.pack('<QIIII', len(split_img), 1, 0, 64 + 72 + 9, 0) + bytes(24))
    p8 = tmp_path / 'incomp.isz'
    p8.write_bytes(bytes(incomp))
    with open_file(p8) as opened, pytest.raises(ValueError, match='Incomplete ISZ segment table'):
        load_isz_image(opened, max_size=len(data))

    # 9. load_isz: raw track is not Mode 1
    raw_mode2 = b'\0' + b'\xff' * 10 + b'\0' + b'\0\0\0\x02' + b'\0' * (2352 - 16)
    p9 = tmp_path / 'raw_mode2.isz'
    p9.write_bytes(_image(raw_mode2, plain=True, sector=2352)[0])
    with open_file(p9) as opened, pytest.raises(ValueError, match='ISZ raw track is not Mode 1'):
        load_isz(opened, max_size=2352, allow_raw=True)

    # 10. load_isz: image does not contain whole ISO sectors (2352 bytes with allow_raw=False)
    with open_file(p9) as opened, pytest.raises(ValueError, match='ISZ image does not contain whole ISO sectors'):
        load_isz(opened, max_size=2352, allow_raw=False)
