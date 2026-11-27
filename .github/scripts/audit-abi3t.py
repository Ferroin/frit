#!/usr/bin/env python3

# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Audit a dual-tagged ABI3 and ABI3T wheel, allowing its CPython 3.15 module export.'''


def main() -> None:
    '''Run abi3audit and allow the extension's own PyModExport symbol.'''
    import json
    import subprocess  # nosec B404
    import sys

    wheel = sys.argv[1]
    result = subprocess.run(('abi3audit', '--strict', '--report', wheel), capture_output=True, text=True, check=False)  # nosec B603
    sys.stderr.write(result.stderr)
    sys.stdout.write(result.stdout)
    if result.returncode == 0:
        return
    if result.returncode != 1 or not result.stdout:
        sys.exit(result.returncode)

    extensions = json.loads(result.stdout)['specs'][wheel]['wheel']
    # PEP 793 defines this exported entry point. abi3audit currently treats it as an unknown CPython API symbol.
    if not extensions or any(
        not extension['result']['is_abi3_baseline_compatible']
        or set(extension['result']['non_abi3_symbols']) - {'PyModExport_' + extension['name'].split('.')[0]}
        for extension in extensions
    ):
        sys.exit(result.returncode)


if __name__ == '__main__':
    main()
