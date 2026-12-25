# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for selecting how ROMs are mounted on each platform.'''

import os

from typing import TYPE_CHECKING, cast
lazy import zlib

lazy from types import SimpleNamespace

import pytest

lazy import frit.frontend.cli.rom.mount as mount_module
lazy import frit.frontend.cli.rom.mount._dokan as dokan
lazy import frit.frontend.cli.rom.mount._fuse as fuse

lazy from tests.core.rom.fs.helpers import MemoryImage

if TYPE_CHECKING:
    from pathlib import Path

    from frit.core.rom.base import ROM
    from frit.frontend.cli.rom.mount._tree import MountTree


@pytest.mark.parametrize('platform', ('posix', 'nt'))
def test_mount_rom(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], platform: str,
) -> None:
    '''ROMs MUST be mounted with FUSE on UNIX-like systems and Dokany on Windows, using the ROM file for defaults.'''
    romfile = tmp_path / 'image.rom'
    romfile.write_bytes(b'12345')
    os.utime(romfile, ns=(0, 1_000_000_004_000_000_000))
    calls: list[tuple[MountTree, str, dict[str, object]]] = []
    # Replacing os.name itself would make pathlib unusable.
    monkeypatch.setattr(mount_module, 'os', SimpleNamespace(name=platform, fsencode=os.fsencode))
    monkeypatch.setattr(fuse, 'mount', lambda tree, mountpoint, **kwargs: calls.append((tree, mountpoint, kwargs)))
    monkeypatch.setattr(dokan, 'mount', lambda tree, mountpoint, **kwargs: calls.append((tree, mountpoint, kwargs)))
    image = MemoryImage({'File': b'', 'colon:name': b''})
    mount_module.mount_rom(cast('ROM', {'fs0': image}), romfile, tmp_path / 'mnt', symlinks='resolve')
    [(tree, mountpoint, kwargs)] = calls
    assert mountpoint == str(tmp_path / 'mnt')
    assert tree.attributes(tree.lookup(('fs0',))).modified == 1_000_000_004_000_000_000
    if platform == 'nt':
        assert kwargs == {'name': 'image.rom', 'size': 5, 'serial': zlib.crc32(b'image.rom')}
        assert tree.lookup(('FS0', 'file'))
        assert tree.lookup(('fs0', 'colon_name'))
        warnings = capsys.readouterr().err.splitlines()
        assert len(warnings) == 1
        assert warnings[0].startswith('Warning: ')
        assert '/fs0.sanitized_paths.json' in warnings[0]
    else:
        assert kwargs == {'name': 'image.rom', 'size': 5}
        assert tree.lookup(('fs0', 'colon:name'))
        assert capsys.readouterr().err == ''
        with pytest.raises(FileNotFoundError):
            tree.lookup(('FS0',))


def test_mount_rom_archive_member(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''ROMs inside archives MUST use the archive holding them for defaults.'''
    archive = tmp_path / 'set.zip'
    archive.write_bytes(b'1234567')
    os.utime(archive, ns=(0, 1_000_000_006_000_000_000))
    calls: list[tuple[MountTree, dict[str, object]]] = []
    monkeypatch.setattr(mount_module, 'os', SimpleNamespace(name='posix', fsencode=os.fsencode, fspath=os.fspath))
    monkeypatch.setattr(fuse, 'mount', lambda tree, mountpoint, **kwargs: calls.append((tree, kwargs)))
    mount_module.mount_rom(cast('ROM', {'fs0': MemoryImage({'File': b''})}), archive / 'image.rom', tmp_path / 'mnt', symlinks='resolve')
    [(tree, kwargs)] = calls
    assert kwargs == {'name': 'image.rom', 'size': 7}
    assert tree.attributes(tree.lookup(('fs0',))).modified == 1_000_000_006_000_000_000
