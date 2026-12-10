# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Installable TAD fixtures based on the TAD Delivery Tool and libTWLPy layouts.'''

from typing import TYPE_CHECKING
lazy import hashlib
lazy import struct

import pytest

lazy from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from tests.upstream_ids import check_ids
lazy from frit.core.formats.nintendo import NintendoDSiTAD, WiiWAD
lazy from frit.core.formats.nintendo._ds_plugin import DSPlugin, DSPluginConfig, dsi_common_key
lazy from frit.core.registry import FORMAT_REGISTRY, ROMAutodetectionRegistry
lazy from frit.core.rom.base import ROMFSFile, ROMFSImage
lazy from frit.core.rom.header.exceptions import BadHeader
lazy from frit.core.types.format import FormatMatch
lazy from tests.helpers import private_rom_plugin, wait_for_new_timestamp

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

_TITLE_ID: Final = bytes.fromhex('0003000441424344')
_CONTENT: Final = bytes(range(35))
_COMMON_KEY: Final = bytes(range(16))


def _encrypt(key: bytes, iv: bytes, data: bytes) -> bytes:
    encryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
    return encryptor.update(data) + encryptor.finalize()


def _tad(meta: bytes = b'', *, meta_first: bool = False) -> bytes:
    title_key = bytes(reversed(_COMMON_KEY))
    ticket = bytearray(0x2A4)
    ticket[:4] = (0x10001).to_bytes(4)
    ticket[0x1BF:0x1CF] = _encrypt(_COMMON_KEY, _TITLE_ID + bytes(8), title_key)
    ticket[0x1DC:0x1E4] = _TITLE_ID
    tmd = bytearray(0x1E4)
    tmd[:4] = (0x10001).to_bytes(4)
    tmd[0x18C:0x194] = _TITLE_ID
    tmd[0x1DC:0x1E0] = struct.pack('>HH', 7, 2)
    data = b''
    for content_id, index, content in ((17, 4, b'abc'), (42, 9, _CONTENT)):
        digest = hashlib.sha1(content, usedforsecurity=False).digest()
        tmd.extend(struct.pack('>IHHQ20s', content_id, index, 1, len(content), digest))
        ciphertext = _encrypt(title_key, index.to_bytes(2) + bytes(14), content + bytes(-len(content) % 16))
        data += ciphertext + bytes(-len(ciphertext) % 64)
    cert, crl = b'cert', b'crl'
    header = struct.pack('>I4s6I', 32, b'Is\0\0', len(cert), len(crl), len(ticket), len(tmd), len(data), len(meta))
    sections = (meta, data) if meta_first else (data, meta)
    return b''.join(section + bytes(-len(section) % 64) for section in (header, cert, crl, ticket, tmd, *sections))


@pytest.mark.parametrize(('meta', 'meta_first'), ((b'', False), (b'build metadata', False), (b'build metadata', True)))
def test_tad_filesystem(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, meta: bytes, meta_first: bool) -> None:
    path = tmp_path / 'test.tad'
    path.write_bytes(_tad(meta, meta_first=meta_first))
    with private_rom_plugin(monkeypatch, 'nintendo_ds') as manager:
        rom = NintendoDSiTAD(path)
        check_ids(rom, path.read_bytes())
        assert 'fs0' not in rom
        tmd = rom.headers['Title Metadata']
        assert tmd['Title ID'].value == int.from_bytes(_TITLE_ID)
        assert tmd['Title Version'].value == 7
        assert tmd['Metadata Size'].value == len(meta)
        with pytest.raises(BadHeader):
            WiiWAD(path)

        manager.reload_plugin('frit.core.formats', 'nintendo_ds', {'dsi_common_key': _COMMON_KEY.hex()})
        fs = NintendoDSiTAD(path)['fs0']
        assert isinstance(fs, ROMFSImage)
        assert tuple(fs.children) == ('00000011.app', '0000002a.app')
        first = fs.children['00000011.app']
        assert isinstance(first, ROMFSFile) and first.read() == b'abc'
        child = fs.children['0000002a.app']
        assert isinstance(child, ROMFSFile)
        assert child.read(3) == _CONTENT[:3]
        child.seek(17)
        assert child.read() == _CONTENT[17:]
        assert 'fs0' not in rom


def test_autodetect_tad_and_wad(tmp_path: Path) -> None:
    path = tmp_path / 'archive.bin'
    data = bytearray(_tad())
    path.write_bytes(data)
    formats = ('nintendo-dsi-tad', 'nintendo-wii-wad')
    assert FORMAT_REGISTRY.detect_format(path, formats=formats, ignore_extensions=True) == [(NintendoDSiTAD, FormatMatch.STRUCTURE_MATCH)]

    # Change the title namespace in both the ticket and TMD to WiiWare.
    data[0xC0 + 0x1DC:0xC0 + 0x1E0] = bytes.fromhex('00010001')
    data[0x380 + 0x18C:0x380 + 0x190] = bytes.fromhex('00010001')
    # The cached match is only checked again once the modification time of the file changes.
    wait_for_new_timestamp(path)
    path.write_bytes(data)
    assert FORMAT_REGISTRY.detect_format(path, formats=formats, ignore_extensions=True) == [(WiiWAD, FormatMatch.STRUCTURE_MATCH)]


def test_tad_rejects_truncated_content(tmp_path: Path) -> None:
    path = tmp_path / 'bad.tad'
    path.write_bytes(_tad()[:-65])
    with pytest.raises(BadHeader):
        NintendoDSiTAD(path)


def test_tad_with_metadata_and_wrong_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / 'test.tad'
    path.write_bytes(_tad(b'build metadata'))
    with private_rom_plugin(monkeypatch, 'nintendo_ds', {'dsi_common_key': bytes(16).hex()}):
        assert 'fs0' not in NintendoDSiTAD(path)


def test_ds_plugin_applies_priorities_and_normalizes_key(monkeypatch: pytest.MonkeyPatch) -> None:
    '''The DS plugin MUST apply configured priorities alongside the DSi common key.'''
    priorities = {'nintendo-dsi-tad': 7}
    with private_rom_plugin(monkeypatch, 'nintendo_ds', {
        'priorities': priorities, 'dsi_common_key': _COMMON_KEY.hex().upper(),
    }) as manager:
        plugin = manager.loaded_plugin('frit.core.formats', 'nintendo_ds')
        assert isinstance(plugin, DSPlugin)
        assert isinstance(plugin.config.priorities, frozendict)
        assert plugin.config.priorities == priorities
        assert dsi_common_key() == _COMMON_KEY
        registry = DSPlugin.REGISTRY()
        assert isinstance(registry, ROMAutodetectionRegistry)
        assert registry.priority(NintendoDSiTAD) == 7


@pytest.mark.parametrize('value', ('xyz', '0123'))
def test_invalid_dsi_common_key(value: str) -> None:
    assert DSPluginConfig(dsi_common_key=value).dsi_common_key is None
