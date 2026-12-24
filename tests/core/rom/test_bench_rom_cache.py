# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Smoke test for the benchmark of the ROM cache, tools/bench_rom_cache.py, with a few files.'''

from pathlib import Path
lazy import json
lazy import subprocess
lazy import sys

SCRIPT = Path(__file__).resolve().parents[3] / 'tools' / 'bench_rom_cache.py'


def _run(*arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, str(SCRIPT), *arguments], capture_output=True, text=True, timeout=55)


def test_results(tmp_path: Path) -> None:
    '''The script MUST find every stored ROM again, report each measurement and target, and delete its files.'''
    process = _run('--directory', str(tmp_path), '--files', '200', '--processes', '2', '--lookups', '20', '--commits', '3')
    # Whether the targets are met depends on the system.
    assert process.returncode in (0, 1), process.stderr
    output = json.loads(process.stdout)
    results = output['results']
    assert (results['fill']['hits'], results['first_rescan']['hits'], results['rescan']['hits']) == (0, 200, 200)
    assert results['hits_marked']['1']['count'] == 20
    assert results['hits_marked']['all']['count'] == results['hits_unmarked']['all']['count'] == 40
    assert results['commits']['count'] == results['commits_removing']['count'] == 3
    assert len(results['larger_collection']) == len(results['other_collection']) == 4
    assert set(results['one_off_scan']) == {'0.1', '0.5', '1.0'}
    assert results['cleanup']['halved']['left'] < results['cleanup']['at_105_percent']['left'] < 1
    assert len(output['targets']) == 8
    assert process.returncode == (0 if all(output['targets'].values()) else 1)
    assert list(tmp_path.iterdir()) == []


def test_invalid_arguments() -> None:
    '''Too few files to measure anything MUST be refused.'''
    process = _run('--files', '10')
    assert process.returncode == 2
    assert 'at least 100 files' in process.stderr
