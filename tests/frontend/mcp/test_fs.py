# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for MCP filesystem inspection using submitted synthetic FAT volumes.'''

from typing import TYPE_CHECKING, cast
lazy import base64

import pytest
lazy import anyio

lazy from mcp.server.mcpserver.exceptions import ToolError
lazy from mcp.types import CallToolResult

lazy import frit.frontend.mcp._worker as worker_module

lazy from frit.config import Config
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom.fs.access import resolve_path
lazy from frit.frontend.mcp.server import create_server
lazy from frit.frontend.mcp.tools import create_tools
lazy from tests.core.formats.microsoft.helpers import Volume, dir_entry
lazy from tests.core.rom.fs.helpers import LINKED_TREE, MemoryImage

from .helpers import IN_PROCESS

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

    from frit.core.file import FileObjectInfo
    from frit.core.registry import ROMAutodetectionRegistry
    from frit.core.rom.base import ROM
    from frit.core.types.format import FormatMatch

FORMAT: Final = 'microsoft-msx-disk'
CONTENTS: Final = b'\x00\xffraw\r\n'
TOOLS: Final = ('rom_fs_list', 'rom_fs_stat', 'rom_fs_cat')


@pytest.fixture
def data() -> str:
    volume = Volume()
    cluster = volume.allocate(CONTENTS)
    child = volume.allocate(dir_entry('INNER', cluster=cluster, size=len(CONTENTS)))
    entry = bytearray(dir_entry('FILE', cluster=cluster, size=len(CONTENTS)))
    entry[0x16:0x1a] = bytes.fromhex('5c64955d')  # fatgen103: 2026-12-21 12:34:56.
    volume.add_root(0, bytes(entry))
    volume.add_root(1, dir_entry('SUB', attributes=0x10, cluster=child))
    volume.add_root(2, dir_entry('EMPTY', attributes=0x10, cluster=volume.allocate(bytes(volume.cluster_size))))
    volume.add_root(3, dir_entry('ZERO'))
    return base64.b64encode(volume.image).decode('ascii')


@pytest.mark.parametrize('path, expected', (
    ('/', [{'name': 'data', 'type': 'directory'}, {'name': 'fs0', 'type': 'directory'}]),
    ('fs0/SUB', [{'name': 'INNER', 'type': 'file'}]),
    ('/fs0/./SUB/../FILE', [{'name': 'FILE', 'type': 'file'}]),
    ('data/EMPTY', []),
))
def test_list(data: str, path: str, expected: object) -> None:
    '''Listings MUST mirror CLI names, types, alias roots, and file-versus-directory behavior.'''
    result = create_tools(Config(version=1, concurrency=IN_PROCESS))['rom_fs_list'](data=data, filename='game.dsk', path=path, format=FORMAT)
    assert result == {'result': expected}


@pytest.mark.parametrize('path, expected', (
    ('/', {'name': '/', 'type': 'directory', 'size': None}),
    ('fs0', {'name': 'fs0', 'type': 'directory', 'size': None}),
    ('fs0/SUB', {'name': 'SUB', 'type': 'directory', 'size': None, 'attributes': 0x10}),
    ('fs0/FILE', {'name': 'FILE', 'type': 'file', 'size': len(CONTENTS), 'attributes': 0x20, 'modified': '2026-12-21T12:34:56'}),
))
def test_stat(data: str, path: str, expected: object) -> None:
    '''Stat MUST retain filesystem metadata and timestamps without inventing directory sizes.'''
    result = create_tools(Config(version=1, concurrency=IN_PROCESS))['rom_fs_stat'](data=data, filename='game.dsk', path=path, format=FORMAT)
    assert result == {'result': expected}


@pytest.mark.parametrize('path, expected', (('fs0/FILE', CONTENTS), ('data/SUB/INNER', CONTENTS), ('fs0/ZERO', b'')))
def test_cat(data: str, path: str, expected: bytes) -> None:
    '''Cat MUST return exact binary bytes as Base64, including empty files and alias paths.'''
    result = create_tools(Config(version=1, concurrency=IN_PROCESS))['rom_fs_cat'](data=data, filename='game.dsk', path=path, format=FORMAT)
    assert result == {'result': base64.b64encode(expected).decode('ascii')}


@pytest.mark.parametrize('offset, length, expected', (
    (0, None, CONTENTS), (2, None, CONTENTS[2:]), (2, 3, CONTENTS[2:5]), (5, 10, CONTENTS[5:]),
    (len(CONTENTS), None, b''), (100, None, b''), (0, 0, b''),
))
def test_cat_range(data: str, offset: int, length: int | None, expected: bytes) -> None:
    '''Cat MUST return the requested byte range, shortened at the end of the file.'''
    result = create_tools(Config(version=1, concurrency=IN_PROCESS))['rom_fs_cat'](
        data=data, filename='game.dsk', path='fs0/FILE', format=FORMAT, offset=offset, length=length,
    )
    assert result == {'result': base64.b64encode(expected).decode('ascii')}


@pytest.mark.parametrize('offset, length', ((-1, None), (0, -1)))
def test_cat_negative_range(data: str, offset: int, length: int | None) -> None:
    '''Cat MUST reject negative offsets and lengths.'''
    with pytest.raises(ToolError, match='nonnegative'):
        create_tools(Config(version=1, concurrency=IN_PROCESS))['rom_fs_cat'](
            data=data, filename='game.dsk', path='fs0/FILE', format=FORMAT, offset=offset, length=length,
        )


def test_cat_limit(data: str) -> None:
    '''Cat MUST refuse reads larger than mcp.max-cat-size, which ranges can stay within.'''
    cat = create_tools(Config.model_validate({'version': 1, 'concurrency': {'workers': 0}, 'mcp': {'max-cat-size': 4}}))['rom_fs_cat']
    with pytest.raises(ToolError, match='exceeds the limit of 4 bytes'):
        cat(data=data, filename='game.dsk', path='fs0/FILE', format=FORMAT)
    with pytest.raises(ToolError, match='exceeds the limit'):
        cat(data=data, filename='game.dsk', path='fs0/FILE', format=FORMAT, length=5)
    assert cat(data=data, filename='game.dsk', path='fs0/FILE', format=FORMAT, length=4) == {
        'result': base64.b64encode(CONTENTS[:4]).decode('ascii'),
    }
    assert cat(data=data, filename='game.dsk', path='fs0/FILE', format=FORMAT, offset=3) == {
        'result': base64.b64encode(CONTENTS[3:]).decode('ascii'),
    }
    unlimited = create_tools(Config.model_validate({'version': 1, 'concurrency': {'workers': 0}, 'mcp': {'max-cat-size': -1}}))['rom_fs_cat']
    assert unlimited(data=data, filename='game.dsk', path='fs0/FILE', format=FORMAT) == {
        'result': base64.b64encode(CONTENTS).decode('ascii'),
    }


@pytest.mark.parametrize('tool', TOOLS)
@pytest.mark.parametrize('path, message', (
    ('missing', 'No such ROM path'), ('../fs0', 'escapes'),
    ('fs0/FILE/child', 'Not a directory'), ('fs0/FILE/', 'Not a directory'),
))
def test_invalid_paths(data: str, tool: str, path: str, message: str) -> None:
    '''Each tool MUST translate invalid virtual paths into MCP tool errors.'''
    with pytest.raises(ToolError, match=message):
        create_tools(Config(version=1, concurrency=IN_PROCESS))[tool](data=data, filename='game.dsk', path=path, format=FORMAT)


@pytest.mark.parametrize('path', ('/', 'fs0', 'fs0/SUB'))
def test_cat_directory(data: str, path: str) -> None:
    '''Cat MUST reject both the virtual root and actual directories.'''
    with pytest.raises(ToolError, match='Is a directory'):
        create_tools(Config(version=1, concurrency=IN_PROCESS))['rom_fs_cat'](data=data, filename='game.dsk', path=path, format=FORMAT)


@pytest.mark.parametrize('tool', TOOLS)
def test_input_errors(data: str, tool: str) -> None:
    '''Tools MUST require submitted Base64 data, filenames, and known explicit formats.'''
    function = create_tools(Config(version=1, concurrency=IN_PROCESS))[tool]
    with pytest.raises(ToolError, match='Invalid base64'):
        function(data='invalid!', filename='game.dsk', path='fs0/FILE', format=FORMAT)
    with pytest.raises(ToolError, match='non-empty filename'):
        function(data=data, filename='', path='fs0/FILE', format=FORMAT)
    with pytest.raises(ToolError, match='not a recognized ROM format'):
        function(data=data, filename='game.dsk', path='fs0/FILE', format='unknown')


@pytest.mark.parametrize('tool', TOOLS)
def test_autodetect_and_exclusions(data: str, tool: str) -> None:
    '''Tools MUST use shared ROM detection and configuration exclusions, with explicit empty overrides.'''
    config = Config.model_validate({'version': 1, 'concurrency': {'workers': 0}, 'exclude-formats': {'rom': sorted(FORMAT_REGISTRY.formats)}})
    function = create_tools(config)[tool]
    with pytest.raises(ToolError, match='Could not determine format'):
        function(data=data, filename='game.dsk', path='fs0/FILE')
    assert function(data=data, filename='game.dsk', path='fs0/FILE', exclude_rom_formats=[])
    assert function(data=data, filename='game.dsk', path='fs0/FILE', format=FORMAT)


@pytest.mark.parametrize('tool', TOOLS)
def test_filesystem_errors(data: str, tool: str, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Filesystem parse failures MUST become ToolError for every frontend operation.'''
    def fail(*args: object, **kwargs: object) -> None:
        raise ValueError('Malformed filesystem')

    monkeypatch.setattr(worker_module, 'resolve_path', fail)
    with pytest.raises(ToolError, match='Malformed filesystem'):
        create_tools(Config(version=1, concurrency=IN_PROCESS))[tool](data=data, filename='game.dsk', path='/', format=FORMAT)


def test_no_local_access(data: str) -> None:
    '''A submitted filename MAY contain directories but MUST never select a local ROM file.'''
    result = create_tools(Config(version=1, concurrency=IN_PROCESS))['rom_fs_cat'](
        data=data, filename='/does/not/exist/game.dsk', path='fs0/FILE', format=FORMAT,
    )
    assert result['result'] == base64.b64encode(CONTENTS).decode('ascii')


def test_container_exclusions(data: str, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Configuration and explicit container exclusions MUST reach detection and ROM loading.'''
    original = type(FORMAT_REGISTRY).detect_format
    calls: list[tuple[str, ...]] = []

    def detect(
        self: ROMAutodetectionRegistry, file: Path | FileObjectInfo, *,
        skip_formats: tuple[str, ...], skip_container_formats: tuple[str, ...], last_resort: bool = False,
    ) -> list[tuple[type[ROM], FormatMatch]]:
        calls.append(skip_container_formats)
        return original(self, file, skip_formats=skip_formats, skip_container_formats=skip_container_formats, last_resort=last_resort)

    monkeypatch.setattr(type(FORMAT_REGISTRY), 'detect_format', detect)
    config = Config.model_validate({'version': 1, 'concurrency': {'workers': 0}, 'exclude-formats': {'container': ['zip']}})
    function = create_tools(config)['rom_fs_list']
    function(data=data, filename='game.dsk', path='/')
    function(data=data, filename='game.dsk', path='/', exclude_container_formats=[])
    assert calls == [('zip',), ()]


def test_server_call(data: str, tmp_path: Path) -> None:
    '''Registered tools MUST expose required input schemas and return structured MCP responses.'''
    server = create_server(Config(version=1, concurrency=IN_PROCESS))
    for tool in server._tool_manager.list_tools():
        if tool.name in TOOLS:
            assert tool.parameters['required'] == ['path']
            assert {'data', 'filename', 'file_path'} <= tool.parameters['properties'].keys()

    rom = tmp_path / 'game.dsk'
    rom.write_bytes(base64.b64decode(data))

    async def run() -> None:
        for tool in TOOLS:
            response = await server.call_tool(tool, {'data': data, 'filename': 'game.dsk', 'path': 'fs0/FILE', 'format': FORMAT})
            assert isinstance(response, CallToolResult)
            assert not response.is_error
            assert response.structured_content is not None
            local = await server.call_tool(tool, {'file_path': str(rom), 'path': 'fs0/FILE', 'format': FORMAT})
            assert isinstance(local, CallToolResult)
            assert not local.is_error
            assert local.structured_content == response.structured_content

    anyio.run(run)


def test_symlinks(data: str, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Listing and stat MUST report a final symbolic link itself, and cat MUST follow it.'''
    rom = cast('ROM', {'fs0': MemoryImage(LINKED_TREE)})
    monkeypatch.setattr(worker_module, 'resolve_path', lambda _, path, **kwargs: resolve_path(rom, path, **kwargs))
    tools = create_tools(Config(version=1, concurrency=IN_PROCESS))
    arguments = {'data': data, 'filename': 'game.dsk', 'path': 'fs0/rel', 'format': FORMAT}
    assert tools['rom_fs_list'](**arguments) == {'result': [{'name': 'rel', 'type': 'symlink', 'target': 'dir/f'}]}
    assert tools['rom_fs_stat'](**arguments)['result']['type'] == 'symlink'
    assert tools['rom_fs_cat'](**arguments) == {'result': base64.b64encode(b'data').decode('ascii')}


def test_copy_directory(data: str, tmp_path: Path) -> None:
    '''Copy a directory tree from a Base64 ROM into an existing destination directory.'''
    copy = create_tools(Config(version=1, concurrency=IN_PROCESS))['rom_fs_cp']
    result = copy(data=data, filename='game.dsk', path='fs0/SUB', destination=str(tmp_path), format=FORMAT)
    assert result == {'result': {'path': str(tmp_path / 'SUB')}}
    assert (tmp_path / 'SUB' / 'INNER').read_bytes() == CONTENTS
