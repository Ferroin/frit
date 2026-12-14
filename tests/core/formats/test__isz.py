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

lazy from frit.core.file import open_file
lazy from frit.core.formats._isz import load_isz_image
lazy from frit.core.formats.sony import PSPISO, PSPISZ, PlayStationISO, PlayStationISZ
lazy from frit.core.formats.threedo import ThreeDOISO, ThreeDOISZ
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.types.format import FormatMatch

lazy from .sony.conftest import Disc, build_track, exe
lazy from .sony.psp_builder import EXECUTABLE, image, sfo
lazy from .threedo.conftest import LAUNCHME, build_track as build_3do_track, user_data

if TYPE_CHECKING:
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
    rom = PSPISZ(source)
    assert rom['data'].read() == data
    # rcheevos hashes PARAM.SFO followed by EBOOT.BIN for the decoded UMD.
    assert rom.hashes['retroachievements_hash'] == hashlib.md5(sfo() + EXECUTABLE, usedforsecurity=False).hexdigest()
    assert rom.hashes['libretro_crc'] == 'UCUS-00001|serial'
    assert rom.serial == 'UCUS00001'
    target = tmp_path / 'decoded.iso'
    PSPISO.convert(rom, target)
    assert target.read_bytes() == data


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
