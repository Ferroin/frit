# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

# /// script
# requires-python = ">=3.15"
# dependencies = ["pex==2.107.1"]
# ///

'''Package the workspace wheels as a standalone frit executable. Extra arguments go to PEX.'''

lazy import sys
lazy import tomllib

lazy from html import escape
lazy from importlib.metadata import distribution
lazy from pathlib import Path
lazy from tempfile import TemporaryDirectory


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


def main() -> None:
    root = Path(__file__).resolve().parent
    with TemporaryDirectory() as temporary:
        links = Path(temporary) / 'wheels.html'
        links.write_text(locked_wheel_links(root / 'uv.lock'), encoding='utf-8')
        pex_main = distribution('pex').entry_points.select(group='console_scripts', name='pex')['pex'].load()
        pex_main([
            '--group', f'packages@{root}',
            '--no-pypi', '--no-build',
            '--find-links', links.as_uri(),
            '--find-links', str(root / 'dist' / 'wheels'),
            '--scie', 'eager',
            '--scie-python-version', '3.15',
            '--scie-name-style', 'platform-parent-dir',
            '--pip-version', 'latest-compatible',
            '--console-script', 'frit',
            '-o', str(root / 'dist' / 'frit'),
            *sys.argv[1:],
        ])


if __name__ == '__main__':
    main()
