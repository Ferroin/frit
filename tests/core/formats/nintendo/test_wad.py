# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Installable WAD records and AES fixtures based on WiiBrew's WAD and title metadata layouts.'''

import hashlib
import struct

from pathlib import Path
from typing import Final

import pytest

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from frit.core.formats.nintendo._wii_plugin import WiiPluginConfig
from frit.core.formats.nintendo.wii import WiiWAD
from frit.core.rom.base import ROMFSFile, ROMFSImage
from frit.core.rom.header.exceptions import BadHeader
from tests.helpers import private_rom_plugin
from tests.upstream_ids import check_ids

_CONTENT: Final = bytes(range(35))
_TITLE: Final = 0x0001000141424344


def _encrypt(key: bytes, iv: bytes, data: bytes) -> bytes:
    encryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
    return encryptor.update(data) + encryptor.finalize()


def _wad(index: int, footer: bytes = b'') -> bytes:
    common = bytes(range(16))
    title_key = common[::-1]
    ticket = bytearray(0x2A4)
    ticket[:4] = (0x10001).to_bytes(4)
    ticket[0x1DC:0x1E4] = _TITLE.to_bytes(8)
    ticket[0x1BF:0x1CF] = _encrypt(common, _TITLE.to_bytes(8) + bytes(8), title_key)
    ticket[0x1F1] = index
    tmd = bytearray(0x1E4)
    tmd[:4] = (0x10001).to_bytes(4)
    tmd[0x18C:0x194] = _TITLE.to_bytes(8)
    tmd[0x1DE:0x1E0] = (2).to_bytes(2)
    data = b''
    for cid, slot, content in ((17, 4, b'abc'), (42, 9, _CONTENT)):
        tmd.extend(struct.pack('>IHHQ20s', cid, slot, 1, len(content), bytes([slot]) * 20))
        data += _encrypt(title_key, slot.to_bytes(2) + bytes(14), content.ljust(64, b'\0'))
    header = struct.pack('>I4s6I', 32, b'Is\0\0', 0, 0, len(ticket), len(tmd), len(data), len(footer))
    return b''.join(section + bytes(-len(section) % 64) for section in (header, ticket, tmd, data)) + footer


#: The nintendo_wii plugin options holding the common key for each common key index of a ticket.
_KEY_OPTIONS: Final = ('wii_common_key', 'wii_korean_common_key', 'vwii_common_key')


@pytest.mark.parametrize('index', (0, 1, 2))
def test_content(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, index: int) -> None:
    path = tmp_path / 'test.wad'
    path.write_bytes(_wad(index))
    with private_rom_plugin(monkeypatch, 'nintendo_wii') as manager:
        rom = WiiWAD(path)
        assert 'fs0' not in rom and 'WAD Footer' not in rom.headers
        tmd = rom.headers['Title Metadata']
        assert tmd['Title ID'].value == _TITLE
        entries = tmd.fields.get_sequence('Contents')
        assert [entry['Content ID'] for entry in entries] == [17, 42]
        assert entries[1]['SHA-1'] == bytes([9]) * 20
        manager.reload_plugin('frit.core.formats', 'nintendo_wii', {_KEY_OPTIONS[index]: bytes(range(16)).hex()})
        fs = WiiWAD(path)['fs0']
        assert isinstance(fs, ROMFSImage)
        assert tuple(fs.children) == ('00000011.app', '0000002a.app')
        child = fs.children['0000002a.app']
        assert isinstance(child, ROMFSFile)
        assert fs.fs_image is fs
        assert child.fs_image is fs
        assert child.read(3) == _CONTENT[:3]
        child.seek(17)
        assert child.read() == _CONTENT[17:]
        first = fs.children['00000011.app']
        assert isinstance(first, ROMFSFile) and first.read() == b'abc'


def test_footer(tmp_path: Path) -> None:
    path = tmp_path / 'test.wad'
    build = bytearray(64)
    build[:16] = b'title.2402011234'
    build[0x20:0x28] = _TITLE.to_bytes(8)
    build[0x2D] = 7
    build[0x30:0x34] = b'user'
    path.write_bytes(_wad(5, bytes(build)))
    footer = WiiWAD(path).headers['WAD Footer']
    assert len(footer) == len(tuple(footer)) == 6
    assert 'Build Label' in footer and 'Size' in footer and 'English' not in footer
    assert footer['Size'].value == 64
    assert footer.raw == build
    assert footer['Builder'].value == 'user'
    assert footer['Version'].value == 7
    assert footer['Build Timestamp (YYMMDDhhmm)'].value == '2402011234'
    banner = bytearray(0x9C + 840)
    banner[0xF0:0xFA] = 'Title'.encode('utf-16-be')
    path.write_bytes(_wad(5, bytes(banner)))
    assert WiiWAD(path).headers['WAD Footer']['English'].value == 'Title'
    path.write_bytes(_wad(5, b'opaque'))
    assert WiiWAD(path).headers['WAD Footer'].raw == b'opaque'
    path.write_bytes(path.read_bytes()[:-1])
    with pytest.raises(BadHeader):
        WiiWAD(path)


def test_extended_config() -> None:
    raw = bytes(range(16)).hex().upper()
    config = WiiPluginConfig(wii_korean_common_key=raw, vwii_common_key=raw)
    assert config.wii_korean_common_key == config.vwii_common_key == raw.lower()
    assert raw.lower() not in repr(config)


def test_wiiware_hash(tmp_path: Path) -> None:
    path = tmp_path / 'test.wad'
    data = _wad(0)
    path.write_bytes(data)
    digest = hashlib.md5(data[0x300:0x540] + data[0x540:0x550] + data[0x580:0x5B0], usedforsecurity=False)
    assert WiiWAD(path).hashes['retroachievements_hash'] == digest.hexdigest()
    check_ids(WiiWAD(path), data)
    path.write_bytes(data[:4] + b'ib' + data[6:])
    assert WiiWAD(path).hashes['retroachievements_hash'] == 'Not Supported'


@pytest.mark.parametrize(('position', 'replacement'), (
    (4, b'Bk'), (0x300, bytes(4)), (0x300 + 0x1DE, b'\xff\xff'),
    (0x300 + 0x208, (17).to_bytes(4)), (0x300 + 0x1EC, (129).to_bytes(8)),
))
def test_malformed(tmp_path: Path, position: int, replacement: bytes) -> None:
    path = tmp_path / 'bad.wad'
    raw = bytearray(_wad(0))
    raw[position:position + len(replacement)] = replacement
    path.write_bytes(raw)
    with pytest.raises(BadHeader):
        WiiWAD(path)
    path.write_bytes(b'short')
    with pytest.raises(BadHeader):
        WiiWAD(path)


def test_short_system_title_footer(tmp_path: Path) -> None:
    path = tmp_path / 'ios.wad'
    for label in (b'internal', b'\xff'):
        raw = bytearray(_wad(5, label.ljust(64, b'\0')))
        raw[0x48C:0x494] = (0x100000003).to_bytes(8)
        path.write_bytes(raw)
        footer = WiiWAD(path).headers['WAD Footer']
        assert ('Build Label' in footer) == label.isascii()
        assert 'Title ID' not in footer and 'Builder' not in footer
