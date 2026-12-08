# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

# /// script
# requires-python = ">=3.15"
# dependencies = ["pex==2.107.1"]
# ///

'''Package the workspace wheels as a standalone frit executable. Extra arguments go to PEX.'''

lazy import sys
lazy import tomllib

lazy from base64 import urlsafe_b64encode
lazy from hashlib import sha256
lazy from html import escape
lazy from importlib.metadata import distribution
lazy from pathlib import Path
lazy from shutil import copy2
lazy from tempfile import TemporaryDirectory
lazy from zipfile import ZIP_DEFLATED, ZipFile


def locked_wheel_links(lockfile: Path) -> str:
    links = []
    with lockfile.open('rb') as source:
        packages = tomllib.load(source)['package']
    for package in packages:
        for wheel in package.get('wheels', ()):
            url = wheel['url']
            # PEX 2.107.1 infers free-threaded CPython even for dual abi3.abi3t wheels.
            # Our native extensions require the regular CPython ABI.
            if 'abi3t' in url.rsplit('-', 2)[-2].split('.'):
                continue
            digest = wheel['hash'].replace(':', '=', 1)
            links.append(f'<a href="{escape(url)}#{digest}">{escape(url.rsplit("/", 1)[-1])}</a>')
    return '\n'.join(links)


def regular_abi_wheels(source: Path, target: Path) -> None:
    '''Copy the wheels in *source* to *target*, removing the ``abi3t`` tag from dual ``abi3.abi3t`` wheels.

    PEX 2.107.1 bundles a free-threaded interpreter when any wheel carries an ``abi3t`` tag, even alongside ``abi3``, so
    such wheels are retagged as plain ``abi3`` wheels by rewriting their file name, ``WHEEL`` metadata, and ``RECORD``.
    '''
    target.mkdir(parents=True, exist_ok=True)
    for wheel in sorted(source.glob('*.whl')):
        *head, abi, platform = wheel.stem.split('-')
        abis = abi.split('.')
        if 'abi3t' not in abis or 'abi3' not in abis:
            copy2(wheel, target / wheel.name)
            continue
        retag_wheel(wheel, target / ('-'.join((*head, 'abi3', platform)) + '.whl'))


def retag_wheel(wheel: Path, output: Path) -> None:
    '''Write *wheel* to *output* with every ``abi3t`` tag removed from its ``WHEEL`` metadata.'''
    with ZipFile(wheel) as source, ZipFile(output, 'w', ZIP_DEFLATED) as destination:
        names = source.namelist()
        metadata = next(name for name in names if name.count('/') == 1 and name.endswith('.dist-info/WHEEL'))
        record = metadata.removesuffix('WHEEL') + 'RECORD'
        lines = source.read(metadata).decode('utf-8').splitlines(keepends=True)
        tags = ''.join(line for line in lines if not (line.startswith('Tag:') and '-abi3t-' in line)).encode('utf-8')
        digest = urlsafe_b64encode(sha256(tags).digest()).rstrip(b'=').decode('ascii')
        entries = [
            f'{metadata},sha256={digest},{len(tags)}\n' if line.split(',', 1)[0] == metadata else line
            for line in source.read(record).decode('utf-8').splitlines(keepends=True)
        ]
        for info in source.infolist():
            if info.filename == metadata:
                destination.writestr(info, tags)
            elif info.filename == record:
                destination.writestr(info, ''.join(entries).encode('utf-8'))
            else:
                destination.writestr(info, source.read(info))


def main() -> None:
    root = Path(__file__).resolve().parent
    with TemporaryDirectory() as temporary:
        links = Path(temporary) / 'wheels.html'
        links.write_text(locked_wheel_links(root / 'uv.lock'), encoding='utf-8')
        wheels = Path(temporary) / 'wheels'
        regular_abi_wheels(root / 'dist' / 'wheels', wheels)
        pex_main = distribution('pex').entry_points.select(group='console_scripts', name='pex')['pex'].load()
        pex_main([
            '--group', f'packages@{root}',
            '--no-pypi', '--no-build',
            '--find-links', links.as_uri(),
            '--find-links', str(wheels),
            '--scie', 'eager',
            '--scie-python-version', '3.15',
            '--scie-name-style', 'platform-parent-dir',
            '--pip-version', '26.3',  # Keep in step with the `pex-bootstrap` group in `pyproject.toml`.
            '--console-script', 'frit',
            '-o', str(root / 'dist' / 'frit'),
            *sys.argv[1:],
        ])


if __name__ == '__main__':
    main()
