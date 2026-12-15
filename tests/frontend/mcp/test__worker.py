# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the MCP worker ROM cache.'''

from typing import TYPE_CHECKING, cast

lazy import frit.frontend.mcp._worker as worker_module

lazy from frit.core.file import open_file
lazy from frit.core.types.exceptions import InvalidPath

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

    from frit.core.rom.base import ROM


class _FakeROM:
    '''Stands in for a ROM, reading a sibling file when loaded or on demand, as multi-file ROMs do.'''
    __slots__ = ('path',)

    def __init__(self: _FakeROM, path: Path, *, sibling: str | None = None) -> None:
        self.path = path

        if sibling is not None:
            self.read(sibling)

    def read(self: _FakeROM, name: str) -> bytes:
        try:
            with open_file(self.path.with_name(name)) as opened:
                return opened.file.read()
        except InvalidPath:
            return b''


def _use(roms: worker_module.ROMCache, path: Path, loads: list[_FakeROM], sibling: str | None = None) -> _FakeROM:
    def load() -> ROM:
        rom = _FakeROM(path, sibling=sibling)
        loads.append(rom)
        return cast('ROM', rom)

    with roms.use(path, (None, (), ()), load) as rom:
        return cast('_FakeROM', rom)


def test_rom_cache_file_changes(tmp_path: Path) -> None:
    '''ROMs MUST be reused while their file is unchanged, and loaded again once it was stored again.'''
    roms = worker_module.ROMCache(4)
    path = tmp_path / 'game.bin'
    path.write_bytes(b'a')
    loads: list[_FakeROM] = []

    first = _use(roms, path, loads)
    assert _use(roms, path, loads) is first
    assert len(loads) == 1

    path.unlink()
    path.write_bytes(b'ab')
    assert _use(roms, path, loads) is not first
    assert len(loads) == 2


def test_rom_cache_other_file_changes(tmp_path: Path) -> None:
    '''ROMs MUST be loaded again once another file read while loading them is created or changed.'''
    roms = worker_module.ROMCache(4)
    path = tmp_path / 'game.cue'
    path.write_bytes(b'a')
    sibling = tmp_path / 'game.bin'
    loads: list[_FakeROM] = []

    _use(roms, path, loads, 'game.bin')
    _use(roms, path, loads, 'game.bin')
    assert len(loads) == 1

    sibling.write_bytes(b'b')
    _use(roms, path, loads, 'game.bin')
    assert len(loads) == 2

    sibling.write_bytes(b'bc')
    _use(roms, path, loads, 'game.bin')
    _use(roms, path, loads, 'game.bin')
    assert len(loads) == 3


def test_rom_cache_files_read_on_demand(tmp_path: Path) -> None:
    '''ROMs MUST be loaded again once a file they read while they were used changes.'''
    roms = worker_module.ROMCache(4)
    path = tmp_path / 'game.cue'
    path.write_bytes(b'a')
    sibling = tmp_path / 'game.bin'
    sibling.write_bytes(b'b')
    loads: list[_FakeROM] = []

    def load() -> ROM:
        loads.append(_FakeROM(path))
        return cast('ROM', loads[-1])

    with roms.use(path, (None, (), ()), load) as rom:
        assert cast('_FakeROM', rom).read('game.bin') == b'b'

    assert _use(roms, path, loads) is loads[0]
    sibling.write_bytes(b'bc')
    assert _use(roms, path, loads) is not loads[0]
    assert len(loads) == 2


def test_rom_cache_options(tmp_path: Path) -> None:
    '''ROMs loaded with different options MUST be kept separately.'''
    roms = worker_module.ROMCache(4)
    path = tmp_path / 'game.bin'
    path.write_bytes(b'a')

    with roms.use(path, (None, (), ()), lambda: cast('ROM', _FakeROM(path))) as first:
        pass

    with roms.use(path, ('atari-lynx-lnx', (), ()), lambda: cast('ROM', _FakeROM(path))) as second:
        assert second is not first


def test_rom_cache_concurrent_use(tmp_path: Path) -> None:
    '''Concurrent uses of one ROM MUST load it once and be serialized, while recording what each use reads.'''
    from threading import Barrier, Thread

    roms = worker_module.ROMCache(4)
    path = tmp_path / 'game.cue'
    path.write_bytes(b'a')
    (tmp_path / 'game.bin').write_bytes(b'b')
    loads: list[_FakeROM] = []
    active: list[int] = []
    overlaps: list[int] = []
    barrier = Barrier(8)

    def load() -> ROM:
        loads.append(_FakeROM(path))
        return cast('ROM', loads[-1])

    def worker() -> None:
        barrier.wait()
        for _ in range(20):
            with roms.use(path, (None, (), ()), load) as rom:
                active.append(1)
                if len(active) > 1:
                    overlaps.append(1)
                assert cast('_FakeROM', rom).read('game.bin') == b'b'
                active.pop()

    threads = [Thread(target=worker) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert len(loads) == 1
    assert overlaps == []


def test_load_rom_playlist_rejects_patches(tmp_path: Path) -> None:
    '''Playlist ROMs MUST reject submitted patches with ToolError.'''
    import pytest

    from frit.core.file.patch import DEFAULT_LIMITS
    from frit.core.registry import FORMAT_REGISTRY
    from frit.frontend.mcp.submissions import ToolError

    playlist_fmt = next(
        key for key, cls in FORMAT_REGISTRY.items() if isinstance(cls, type) and issubclass(cls, worker_module.PlaylistROM)
    )
    playlist = tmp_path / 'game.m3u'
    playlist.write_text('disc1.bin\n')
    patch_path = tmp_path / 'p.ips'
    patch_path.write_bytes(b'PATCHEOF')
    patch = worker_module._load_patch(patch_path, 'p.ips', 'ips', (), DEFAULT_LIMITS)
    with pytest.raises(ToolError, match='Playlist ROMs do not support submitted patches'):
        worker_module._load_rom(playlist, 'game.m3u', (playlist_fmt, (), ()), patches=(patch,))


def test_load_rom_detect_with_patches(tmp_path: Path) -> None:
    '''Auto-detecting a ROM with submitted patches MUST pass patches to detect_format.'''
    import pytest

    from frit.core.file.patch import DEFAULT_LIMITS
    from frit.frontend.mcp.submissions import ToolError

    rom_path = tmp_path / 'unknown.bin'
    rom_path.write_bytes(b'\x00' * 16)
    patch_path = tmp_path / 'p.ips'
    patch_path.write_bytes(b'PATCHEOF')
    patch = worker_module._load_patch(patch_path, 'p.ips', 'ips', (), DEFAULT_LIMITS)
    with pytest.raises(ToolError, match='Could not determine format'):
        worker_module._load_rom(rom_path, 'unknown.bin', (None, (), ()), patches=(patch,))


def test_patch_info_preserves_custom_name(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''patch_info MUST keep serializable_info.name untouched when it does not equal str(path).'''
    from frit.core.file.patch import DEFAULT_LIMITS

    class _DummyPatch:
        __slots__ = ()
        serializable_info: dict[str, object] = {'name': 'custom-name', 'format': 'ips'}

    path = tmp_path / 'test.ips'
    path.write_bytes(b'PATCHEOF')
    monkeypatch.setattr(worker_module, '_load_patch', lambda *_args, **_kwargs: _DummyPatch())
    result = worker_module.patch_info(worker_module.ROMCache(1), path, 'test.ips', None, (), DEFAULT_LIMITS)
    assert result == {'result': {'name': 'custom-name', 'format': 'ips'}}


def test_container_and_rom_verify_load_errors(tmp_path: Path) -> None:
    '''container_verify and rom_verify MUST return failed verification reports when loading raises ToolError.'''
    from frit.core.file.patch import DEFAULT_LIMITS

    roms = worker_module.ROMCache(1)
    bad = tmp_path / 'bad.bin'
    bad.write_bytes(b'not valid')

    container_report = worker_module.container_verify(roms, bad, 'bad.bin', 'nonexistent-container', ())
    assert 'nonexistent-container' in container_report['result']['checks'][0]['detail']

    rom_report = worker_module.rom_verify(roms, bad, 'bad.bin', ('nonexistent-rom', (), ()), (), None, (), DEFAULT_LIMITS)
    assert 'nonexistent-rom' in rom_report['result']['checks'][0]['detail']
