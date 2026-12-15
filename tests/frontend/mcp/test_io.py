# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the submission and output handling shared by the MCP tools.'''

from typing import TYPE_CHECKING
lazy import base64

import pytest

lazy from mcp.server.mcpserver.exceptions import ToolError

lazy from frit.config import Config
lazy from frit.frontend.mcp._io import ToolInputs, ToolOutputs, output_set
lazy from frit.frontend.mcp.tools import ToolState

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


def _config(tmp_path: Path, **mcp: object) -> Config:
    return Config.model_validate({
        'version': 1, 'concurrency': {'workers': 0}, 'cache': {'path': str(tmp_path / 'cache')},
        'mcp': {'submission-cache': {'path': str(tmp_path / 'submissions')}, **mcp},
    })


@pytest.fixture
def state(tmp_path: Path) -> Iterator[ToolState]:
    state = ToolState(_config(tmp_path))
    yield state
    state.close()


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode('ascii')


def test_file_submissions(state: ToolState, tmp_path: Path) -> None:
    '''Base64, file set and local submissions MUST resolve to files, and invalid combinations MUST be rejected.'''
    inputs = ToolInputs(state)
    with inputs.file(_b64(b'data'), 'game.bin', None) as (path, name):
        assert (path.read_bytes(), name) == (b'data', 'game.bin')
    with inputs.file(None, 'disc.cue', None, {'disc.cue': _b64(b'cue'), 'disc.bin': _b64(b'bin')}) as (path, name):
        assert (path.name, path.read_bytes(), (path.parent / 'disc.bin').read_bytes()) == ('disc.cue', b'cue', b'bin')

    local = tmp_path / 'local.bin'
    local.write_bytes(b'local')
    with inputs.file(None, None, str(local)) as (path, name):
        assert (path, name) == (local, 'local.bin')

    for args, message in (
        ((None, None, None), 'Specify both'),
        ((_b64(b'x'), 'a', str(local)), 'cannot be given together'),
        ((None, None, ' '), 'nonempty'),
        ((None, None, str(tmp_path)), 'regular file'),
        ((None, None, str(tmp_path / 'missing')), 'Cannot access'),
    ):
        with pytest.raises(ToolError, match=message), inputs.file(*args):
            pytest.fail('invalid submission accepted')
    with pytest.raises(ToolError, match='primary file'), inputs.file(None, None, None, {'a': _b64(b'a')}):
        pytest.fail('invalid submission accepted')

    with inputs.source(None, None, str(tmp_path)) as (path, name):
        assert (path, name) == (tmp_path, tmp_path.name)


def test_local_files_follow_reload(state: ToolState, tmp_path: Path) -> None:
    '''Disabling local files MUST take effect for existing inputs and outputs on the next call.'''
    inputs = ToolInputs(state)
    outputs = ToolOutputs(state, inputs)
    assert inputs.local_path('relative').is_absolute()
    state.update(_config(tmp_path, **{'local-files': False}))
    with pytest.raises(ToolError, match='mcp.local-files'):
        inputs.local_path(str(tmp_path))
    with pytest.raises(ToolError, match='mcp.local-files'), inputs.file(None, None, str(tmp_path / 'x')):
        pytest.fail('local file accepted')
    with pytest.raises(ToolError, match='mcp.local-files'), outputs.file(str(tmp_path / 'out')):
        pytest.fail('local output accepted')


def test_outputs(state: ToolState, tmp_path: Path) -> None:
    '''Outputs MUST be published or returned as Base64, multi-file outputs MUST be all or nothing, within the size limit.'''
    outputs = ToolOutputs(state, ToolInputs(state))
    with outputs.file(None) as path:
        path.write_bytes(b'abc')
        assert outputs.file_result(path, None) == {'result': _b64(b'abc')}

    target = tmp_path / 'out.bin'
    with outputs.file(str(target)) as path:
        path.write_bytes(b'abc')
        assert not target.exists()
    assert target.read_bytes() == b'abc'
    assert outputs.file_result(target, str(target)) == {'result': {'path': str(target), 'size': 3}}
    with pytest.raises(FileExistsError), outputs.file(str(target)):
        pytest.fail('existing output replaced')

    with outputs.files(None) as path:
        path.write_bytes(b'sheet')
        (path.parent / 'track.bin').write_bytes(b'track')
        assert [each.name for each in output_set(path)] == ['track.bin', path.name]
        assert outputs.files_result(path, None) == {'result': {
            'primary': path.name, 'files': {'track.bin': _b64(b'track'), path.name: _b64(b'sheet')},
        }}

    out = tmp_path / 'set'
    out.mkdir()
    (out / 'track.bin').write_bytes(b'existing')
    with pytest.raises(FileExistsError, match='track.bin'), outputs.files(str(out / 'disc.cue')) as path:
        path.write_bytes(b'sheet')
        (path.parent / 'track.bin').write_bytes(b'track')
    assert [each.name for each in out.iterdir()] == ['track.bin']

    with pytest.raises(FileExistsError, match='out.bin'), outputs.files(str(target)):
        pytest.fail('existing multi-file primary output replaced')

    state.update(_config(tmp_path, **{'max-cat-size': 2}))
    with pytest.raises(ToolError, match='max-cat-size'):
        outputs.binary_result(b'abc')
    assert outputs.binary_result(b'ab') == {'result': _b64(b'ab')}


def test_inputs_container_unsupported(state: ToolState, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''UnsupportedContainerError from container_tree MUST be converted to ToolError.'''
    import zipfile

    from frit.frontend._common.container import UnsupportedContainerError

    archive = tmp_path / 'sample.zip'
    with zipfile.ZipFile(archive, 'w') as zf:
        zf.writestr('a.txt', b'hello')

    def fail_tree(_container: object) -> object:
        raise UnsupportedContainerError('unsupported container')

    monkeypatch.setattr('frit.frontend.mcp._io.container_tree', fail_tree)
    inputs = ToolInputs(state)
    with pytest.raises(ToolError, match='unsupported container'), inputs.container(None, None, str(archive), None, None):
        pytest.fail('unsupported container yielded')
