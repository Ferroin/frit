#!/usr/bin/env python3

# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Exercise the FRIT image from a native Linux runner and check it over MCP stdio.'''

from pathlib import Path
from typing import Any, Final
lazy import asyncio
lazy import hashlib
lazy import json
lazy import os
lazy import subprocess  # nosec B404
lazy import sys

lazy from tempfile import TemporaryDirectory

VOLUMES: Final = ('/var/cache/frit', '/var/lib/frit', '/etc/frit')
SAMPLE: Final = b'NES\x1a\x04\x01' + bytes(10 + 0x12000)
PYTHON: Final = '/opt/frit/bin/python'
DIAGNOSTIC_TOOL: Final = 'frit_docker_smoke_unknown_tool'
HERE: Final = Path(__file__).resolve().parent


def require(condition: object, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def docker(*args: str) -> str:
    output = subprocess.check_output(('docker', *args), text=True, timeout=120)  # nosec B603
    return output.strip()


def check_runtime(image: str, version: str, revision: str, native: dict[str, str]) -> None:
    require(docker('run', '--rm', image, 'version') == f'frit {version}', 'unexpected FRIT CLI version')
    docker('run', '--rm', image, '--help')
    docker('run', '--rm', image, 'mcp', '--help')
    config = json.loads(docker('image', 'inspect', image))[0]['Config']
    require(config['Labels']['org.opencontainers.image.version'] == version, 'unexpected image version label')
    require(config['Labels']['org.opencontainers.image.revision'] == revision, 'unexpected image revision label')
    require(set(config['Volumes']) == set(VOLUMES), 'unexpected image volumes')
    require(config.get('User', '') in ('', '0', 'root'), 'the default user must be root')
    docker('run', '--rm', '--entrypoint', PYTHON, image, '-c', (HERE / 'check-standalone.py').read_text())

    # Check the inventory independently of scanning the filesystem for extension modules.
    code = '''
from importlib import import_module
from importlib.metadata import distributions
import json
import sys

version, native = sys.argv[1], json.loads(sys.argv[2])
installed = {item.metadata['Name']: item.version for item in distributions()}
expected = {f'frit-native-{name}': version for name in native}
actual = {name: value for name, value in installed.items() if name.startswith('frit-native-')}
if actual != expected:
    raise RuntimeError(f'native distributions: expected {expected}, got {actual}')
for module in native.values():
    import_module(f'frit.native.{module}')
for module in ('lz4.frame', 'inflate64', 'bcj', 'rars', 'rarfile', 'blake3', 'xxhash', 'niquests'):
    import_module(module)
'''
    docker('run', '--rm', '--entrypoint', PYTHON, image, '-c', code, version, json.dumps(native))
    features = json.loads(docker('run', '--rm', image, '--output-format', 'json', 'features'))
    require(features['dat']['remote_supported'], 'remote DAT access is missing')
    require({'blake3', 'xxh3_64', 'xxh3_128'} <= set(features['hashes']), 'optional hashes are missing')
    require(len(features['native']) == len(native) and
            all(feature['available'] for feature in features['native'].values()), 'native features are missing')


async def check_stdio(image: str, mounts: tuple[str, ...], name: str) -> None:
    # The MCP wire format carries one JSON-RPC message per line. Read every stdout line as protocol data.
    proc = await asyncio.create_subprocess_exec(
        'docker', 'run', '--rm', '--name', name, '-i', *mounts, image, 'mcp', '--transport', 'stdio', '--log-level', 'info',
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, limit=1024 * 1024,
    )
    assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None
    stdin, stdout = proc.stdin, proc.stdout
    stderr = asyncio.create_task(proc.stderr.read())

    async def message(method: str, params: dict[str, object], request_id: int | None = None) -> Any:
        request: dict[str, object] = {'jsonrpc': '2.0', 'method': method, 'params': params}
        if request_id is not None:
            request['id'] = request_id
        stdin.write(json.dumps(request).encode() + b'\n')
        await stdin.drain()
        if request_id is None:
            return None
        while line := await stdout.readline():
            response = json.loads(line)
            require(response.get('jsonrpc') == '2.0', f'non-protocol stdout: {line!r}')
            if response.get('id') == request_id:
                require('result' in response, f'{method} failed: {response}')
                return response['result']
            require('id' not in response and 'method' in response, f'unexpected response: {response}')
        raise RuntimeError(f'MCP stdio closed while waiting for {method}')

    async def tool(tool_name: str, arguments: dict[str, object], request_id: int) -> Any:
        result = await message('tools/call', {'name': tool_name, 'arguments': arguments}, request_id)
        require(not result.get('isError'), f'{tool_name} failed: {result}')
        return result['structuredContent']['result']

    try:
        async with asyncio.timeout(90):
            initialized = await message('initialize', {
                'protocolVersion': '2025-06-18', 'capabilities': {}, 'clientInfo': {'name': 'docker-smoke', 'version': '1'},
            }, 1)
            require(initialized.get('protocolVersion'), 'MCP did not negotiate a protocol version')
            await message('notifications/initialized', {})
            listed = await message('tools/list', {}, 2)
            require('rom_info' in {item['name'] for item in listed['tools']}, 'rom_info is not advertised')
            features = await tool('features', {}, 3)
            require(features['local_files'], 'stdio file access is disabled')
            report = await tool('rom_info', {'file_path': '/roms/sample.nes', 'hashes': ['sha256']}, 4)
            require(report['hashes']['sha256'] == hashlib.sha256(SAMPLE).hexdigest(), 'ROM tool did not hash the mounted sample')
            await tool('rom_report', {'directory': '/roms', 'report_format': 'json', 'output_path': '/output/report.json'}, 5)
            stdin.close()
            await stdin.wait_closed()
            async for line in stdout:
                response = json.loads(line)
                require(response.get('jsonrpc') == '2.0' and 'method' in response, f'unexpected stdout: {line!r}')
            require(await proc.wait() == 0, 'MCP process exited with an error')
            diagnostics = (await stderr).decode(errors='replace')
            require(DIAGNOSTIC_TOOL in diagnostics, 'missing diagnostic for the unknown tool in the smoke configuration')
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
        if diagnostics_bytes := await stderr:
            sys.stderr.write(diagnostics_bytes.decode(errors='replace'))


def check_mounts(image: str, root: Path) -> None:
    name = f'frit-smoke-{root.name}'
    container = docker('create', image)
    try:
        mounts = json.loads(docker('inspect', container))[0]['Mounts']
        require({mount['Destination'] for mount in mounts if mount['Type'] == 'volume' and mount['RW']} == set(VOLUMES),
                'missing writable anonymous volumes')
    finally:
        docker('rm', '-v', container)

    named = []
    try:
        for index, path in enumerate(VOLUMES):
            volume = docker('volume', 'create', f'{name}-{index}')
            named.append((volume, path))
        volume_args = tuple(arg for volume, path in named for arg in ('--mount', f'type=volume,src={volume},dst={path}'))
        for operation in ('write_text("saved")', 'read_text()'):
            script = 'from pathlib import Path\n' + '\n'.join(
                f'print(Path({path!r}, "persisted").{operation})' for path in VOLUMES
            )
            result = docker('run', '--rm', *volume_args, '--entrypoint', PYTHON, image, '-c', script)
            if operation == 'read_text()':
                require(result.splitlines() == ['saved'] * len(VOLUMES), 'named volumes did not persist')
    finally:
        for volume, _ in named:
            docker('volume', 'rm', volume)

    uid, gid = os.getuid(), os.getgid()
    if uid == 0:
        uid = gid = 12345
    roms, output = root / 'roms', root / 'output'
    roms.mkdir()
    output.mkdir()
    (roms / 'sample.nes').write_bytes(SAMPLE)
    args = ['--user', f'{uid}:{gid}', '--mount', f'type=bind,src={roms},dst=/roms,readonly',
            '--mount', f'type=bind,src={output},dst=/output']
    for path in VOLUMES:
        directory = root / path.lstrip('/')
        directory.mkdir(parents=True)
        if os.getuid() == 0:
            os.chown(directory, uid, gid)
        args.extend(('--mount', f'type=bind,src={directory},dst={path}'))
    # An unknown disabled tool produces a startup warning containing this test-controlled name.
    (root / 'etc/frit/config.yaml').write_text(json.dumps({'version': 1, 'mcp': {'disabled-tools': [DIAGNOSTIC_TOOL]}}))
    if os.getuid() == 0:
        os.chown(output, uid, gid)
    probe = '''
import errno
from pathlib import Path
import sys

try:
    Path('/roms/sample.nes').write_bytes(b'changed')
except OSError as error:
    if error.errno != errno.EROFS:
        raise
else:
    raise RuntimeError('input mount is writable')
for path in sys.argv[1:]:
    Path(path, 'uid-check').touch()
'''
    docker('run', '--rm', *args, '--entrypoint', PYTHON, image, '-c', probe, *VOLUMES)
    try:
        asyncio.run(check_stdio(image, tuple(args), name))
    finally:
        subprocess.run(('docker', 'rm', '-f', '-v', name), capture_output=True, check=False, timeout=30)  # nosec B603
    require((output / 'report.json').stat().st_uid == uid, 'MCP output has an unexpected owner')
    require((roms / 'sample.nes').read_bytes() == SAMPLE, 'the read-only input changed')


def main() -> None:
    _, image, version, revision, native = sys.argv
    check_runtime(image, version, revision, json.loads(native))
    with TemporaryDirectory() as temp:
        check_mounts(image, Path(temp))


if __name__ == '__main__':
    main()
