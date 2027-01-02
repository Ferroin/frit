# Copyright (c) 2026-2027 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Targeted tests covering remaining branches across MCP tool modules.'''

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Self
lazy import contextlib
lazy import zipfile

lazy from pathlib import Path
lazy from types import SimpleNamespace

import pytest

lazy from frit.config import Config
lazy from frit.core.file.container import REGISTRY as CONTAINER_REGISTRY
lazy from frit.core.file.node import WritableContainer
lazy from frit.core.file.patch import REGISTRY as PATCH_REGISTRY, CreatablePatch
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.frontend.mcp._dispatch import ToolState
lazy from frit.frontend.mcp.submissions import ToolError
lazy from frit.frontend.mcp.tools import create_tools
lazy from frit.frontend.mcp.tools._context import ToolContext
lazy from tests.helpers import require_symlinks

if TYPE_CHECKING:
    from collections.abc import Iterator


def _config(tmp_path: Path, **mcp: Any) -> Config:
    return Config.model_validate({
        'version': 1, 'concurrency': {'workers': 0}, 'cache': {'path': str(tmp_path / 'cache')}, 'mcp': mcp,
    })


def test_patch_writer_rejects_non_creatable_and_auto_apply_empty(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''patch_create MUST reject non-creatable formats, and patch_auto_apply MUST fail when no patches apply.'''
    tools = create_tools(_config(tmp_path, **{'local-files': True}))
    src = tmp_path / 'src.bin'
    dst = tmp_path / 'dst.bin'
    src.write_bytes(b'abcd')
    dst.write_bytes(b'abce')

    non_creatable = next(
        (key for key, cls in PATCH_REGISTRY.items() if not (isinstance(cls, type) and issubclass(cls, CreatablePatch))),
        None,
    )
    if non_creatable is None:
        monkeypatch.setattr(PATCH_REGISTRY, '_formats', {**PATCH_REGISTRY.formats, 'dummy-ro': object()})
        non_creatable = 'dummy-ro'

    with pytest.raises(ToolError, match='does not support patch creation'):
        tools['patch_create'](non_creatable, file_path=str(src), target_path=str(dst))

    with pytest.raises(ToolError, match='No automatic patches could be applied'):
        tools['patch_auto_apply'](str(src), str(tmp_path / 'out.bin'))


def test_tool_context_safety_checks(tmp_path: Path) -> None:
    '''ToolContext MUST reject non-writable containers and unsafe entry names.'''
    state = ToolState(_config(tmp_path, **{'local-files': True}))
    ctx = ToolContext(state)

    non_writable = next(key for key, cls in CONTAINER_REGISTRY.items() if not issubclass(cls, WritableContainer))
    with pytest.raises(ToolError, match='is not writable'):
        ctx.container_writer(non_writable, None)

    with pytest.raises(ToolError, match='Unsafe entry name'):
        ctx.copy_name('..')


def test_tool_context_rejects_links(tmp_path: Path) -> None:
    '''ToolContext MUST reject outputs that are symbolic links.'''
    require_symlinks(tmp_path, follow=False)
    ctx = ToolContext(ToolState(_config(tmp_path, **{'local-files': True})))
    link = tmp_path / 'link'
    link.symlink_to(tmp_path / 'target')
    with pytest.raises(ToolError, match='Output is a link'):
        ctx.copy_destination(str(link), 'a.txt')

    with pytest.raises(ToolError, match='Unsafe output path'):
        ctx.copy_tree(link, {})


def test_container_cat_edge_cases(tmp_path: Path) -> None:
    '''container_cat MUST reject negative offset/length and directories, handle length=0, and support unlimited max-cat-size.'''
    archive = tmp_path / 'sample.zip'
    with zipfile.ZipFile(archive, 'w') as zf:
        zf.writestr('dir/hello.txt', b'hello world')

    tools = create_tools(_config(tmp_path, **{'local-files': True, 'max-cat-size': None}))

    with pytest.raises(ToolError, match='nonnegative'):
        tools['container_cat'](file_path=str(archive), path='dir/hello.txt', offset=-1)

    with pytest.raises(ToolError):
        tools['container_cat'](file_path=str(archive), path='dir')

    empty = tools['container_cat'](file_path=str(archive), path='dir/hello.txt', length=0)
    assert empty == {'result': ''}

    full = tools['container_cat'](file_path=str(archive), path='dir/hello.txt')
    assert full['result']


def test_rom_convert_patches_and_not_implemented(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''rom_convert MUST load submitted patches and raise ToolError for unsupported or NotImplemented conversions.'''
    tools = create_tools(_config(tmp_path, **{'local-files': True}))
    rom_path = tmp_path / 'game.nes'
    rom_path.write_bytes(b'NES\x1a' + b'\x01\x01' + b'\x00' * 10 + b'\x00' * (16384 + 8192))
    patch_path = tmp_path / 'empty.ips'
    patch_path.write_bytes(b'PATCHEOF')

    unconvertible = next(
        key for key, cls in FORMAT_REGISTRY.items()
        if not hasattr(cls, 'formats') and cls.META.converter is None
    )
    with pytest.raises(ToolError, match='is not supported'):
        tools['rom_convert'](
            unconvertible, file_path=str(rom_path),
            patches=[{'file_path': str(patch_path)}],
        )

    detected_fmt = FORMAT_REGISTRY.detect_format(rom_path)[0][0].META.id
    target_cls = next(
        cls for cls in FORMAT_REGISTRY.values()
        if not hasattr(cls, 'formats') and cls.META.converter is not None and detected_fmt in cls.META.converter.formats
    )
    monkeypatch.setattr(target_cls, 'convert', classmethod(lambda _cls, _rom, _out, _options: NotImplemented))
    with pytest.raises(ToolError, match='is not supported'):
        tools['rom_convert'](target_cls.META.id, file_path=str(rom_path))


def test_rom_fs_cp_symlink(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''rom_fs_cp MUST copy symlink entries as text containing their target.'''
    import frit.core.rom.fs.access as fs_access

    tools = create_tools(_config(tmp_path, **{'local-files': True}))
    rom_path = tmp_path / 'game.nes'
    rom_path.write_bytes(b'NES\x1a' + b'\x01\x01' + b'\x00' * 10 + b'\x00' * (16384 + 8192))
    dest = tmp_path / 'copied_link.txt'

    sentinel = object()
    monkeypatch.setattr(fs_access, 'resolve_path', lambda _rom, _path, follow=False: ('link.txt', sentinel))
    monkeypatch.setattr(fs_access, 'symlink_target', lambda entry: '/target/path' if entry is sentinel else None)

    result = tools['rom_fs_cp'](file_path=str(rom_path), path='/link.txt', destination=str(dest))
    assert result == {'result': {'path': str(dest)}}
    assert dest.read_text(encoding='utf-8') == '/target/path'


def test_dat_match_and_cache_edge_cases(tmp_path: Path) -> None:
    '''dat_match MUST reject dat_path with dat_data, and dat_cache MUST handle missing and configured default dats.'''
    tools = create_tools(_config(tmp_path, **{'local-files': True}))
    with pytest.raises(ToolError, match='dat_path cannot be given together'):
        tools['dat_match'](file_path=str(tmp_path / 'a.rom'), dat_path=str(tmp_path), dat_data='YQ==', dat_filename='a.dat')

    with pytest.raises(ToolError, match='No default DAT path configured'):
        tools['dat_cache']()

    dats_dir = tmp_path / 'dats'
    dats_dir.mkdir()
    cfg = Config.model_validate({
        'version': 1, 'dats': str(dats_dir), 'concurrency': {'workers': 0},
        'cache': {'path': str(tmp_path / 'cache')}, 'mcp': {'local-files': True},
    })
    tools_with_dats = create_tools(cfg)
    res = tools_with_dats['dat_cache']()['result']
    assert res['added'] == 0


def test_db_status_and_export_edge_cases(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''db_status MUST handle missing paths, subdirs, and disappearing files; db_export MUST validate args and return Base64.'''
    import frit.frontend.mcp.tools.dat as dat_tools

    fetch_dir = tmp_path / 'fetch'
    sub_dir = fetch_dir / 'sub'
    sub_dir.mkdir(parents=True)
    dat_file = sub_dir / 'sample.dat'
    dat_file.write_text('sample')
    ghost = fetch_dir / 'ghost.dat'
    ghost.write_text('x')

    class _FakeDB:
        __slots__ = ('_with_paths',)
        DB_INFO = SimpleNamespace(exportable=True)

        def __init__(self: Self, with_paths: bool) -> None:
            self._with_paths = with_paths

        def status(self: Self, *, paths: bool = False) -> dict[str, Any]:
            del paths
            if self._with_paths:
                return {'fetch_path': str(fetch_dir), 'parsed_path': None}
            return {'status': 'ok'}

        @contextlib.contextmanager
        def export_sources(self: Self) -> Iterator[list[Path]]:
            yield [dat_file]

    orig_stat = Path.stat

    def flaky_stat(self: Path, *, follow_symlinks: bool = True) -> Any:
        if self == ghost:
            raise FileNotFoundError(self)
        return orig_stat(self, follow_symlinks=follow_symlinks)

    monkeypatch.setattr(Path, 'stat', flaky_stat)
    monkeypatch.setattr(dat_tools, '_database', lambda _db_id: _FakeDB(True))

    tools_local = create_tools(_config(tmp_path, **{'local-files': True}))
    status = tools_local['db_status']('fake')['result']
    assert status['dat_size'] == len('sample')
    assert 'parsed_size' not in status

    monkeypatch.setattr(dat_tools, '_database', lambda _db_id: _FakeDB(False))
    tools_remote = create_tools(_config(tmp_path, **{'local-files': False}))
    remote_status = tools_remote['db_status']('fake')['result']
    assert remote_status == {'status': 'ok'}

    with pytest.raises(ToolError, match='Specify destination for directory export or archive_format'):
        tools_local['db_export']('fake')

    with pytest.raises(ToolError, match='is not an archive format'):
        tools_local['db_export']('fake', archive_format='gzip')

    exported = tools_local['db_export']('fake', archive_format='zip')
    assert 'result' in exported
    assert isinstance(exported['result'], str)
