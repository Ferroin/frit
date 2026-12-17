# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

# /// script
# requires-python = ">=3.15"
# dependencies = ["pex>=2.107.6"]
# ///

'''Package the runtime virtual environment as a standalone frit executable. Extra arguments go to PEX.'''

lazy import sys

lazy from importlib.metadata import distribution
lazy from pathlib import Path


def main() -> None:
    root = Path(__file__).resolve().parent
    pex_main = distribution('pex').entry_points.select(group='console_scripts', name='pex')['pex'].load()
    pex_main([
        '--group', f'packages@{root}',
        '--venv-repository', str(root / 'dist' / 'pex-venv'),
        '--rc',
        '--scie', 'eager',
        '--scie-python-version', '3.15',
        '--scie-name-style', 'platform-file-suffix',
        '--console-script', 'frit',
        '-o', str(root / 'dist' / 'frit'),
        *sys.argv[1:],
    ])


if __name__ == '__main__':
    main()
