# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Smoke tests for the FDAT benchmark script, tools/bench_fdat.py, on small generated DAT files.'''

from pathlib import Path
from typing import TYPE_CHECKING
lazy import json
lazy import runpy
lazy import sys

lazy from typing import cast

import pytest

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

SCRIPT = Path(__file__).resolve().parents[3] / 'tools' / 'bench_fdat.py'


def _logiqx(name: str, entries: int) -> str:
    games = ''.join(
        f'<game name="Game {n}"><description>Game {n}</description>'
        f'<rom name="game{n}.bin" size="{n + 1}" crc="{n:08x}" sha1="{n:040x}"/></game>'
        for n in range(entries)
    )
    return f'<?xml version="1.0"?><datafile><header><name>{name}</name><description>{name}</description></header>{games}</datafile>'


@pytest.fixture
def bench(monkeypatch: pytest.MonkeyPatch) -> Callable[[Sequence[str]], int]:
    '''Load the script without running it, restoring the native DAT parser module it blocks afterwards.'''
    monkeypatch.setitem(sys.modules, 'frit.native.dat', sys.modules.get('frit.native.dat'))
    return cast('Callable[[Sequence[str]], int]', runpy.run_path(str(SCRIPT), run_name='bench_fdat')['main'])


def test_outputs(bench: Callable[[Sequence[str]], int], tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    '''The script MUST measure each set, exclude small DATs, and write full results and a manifest without local paths.'''
    corpus = tmp_path / 'corpus'
    (corpus / 'sub').mkdir(parents=True)
    (corpus / 'sub' / 'large.xml').write_text(_logiqx('Large', 12))
    (corpus / 'small.xml').write_text(_logiqx('Small', 2))
    (corpus / 'other.txt').write_text('not a DAT')
    results, manifest = tmp_path / 'results.json', tmp_path / 'manifest.json'

    status = bench(['--runs', '1', '--non-gating', 'other', '--json', str(results), '--manifest', str(manifest),
                    f'main={corpus}', f'other={corpus}'])

    out = capsys.readouterr().out
    assert status in (0, 1)
    assert out.rstrip().endswith('PASS' if status == 0 else 'FAIL')
    assert 'other (non-gating)' in out
    assert 'unreadable: main/other.txt' in out

    data = json.loads(results.read_text())
    assert data['options'] == {'min_entries': 10, 'non_gating': ['other'], 'runs': 1, 'workers': 1}
    assert data['summary']['main']['counts'] == {'excluded': 1, 'mismatch': 0, 'ok': 1, 'unreadable': 1}
    assert data['summary']['other']['gating'] is False
    measured = [row for row in data['files'] if row['status'] == 'ok']
    assert [row['file'] for row in measured] == ['sub/large.xml', 'sub/large.xml']
    assert measured[0]['entries'] == 12
    assert {check['measure'] for check in data['summary']['main']['checks']} == {
        'size_terse', 'size_indent', 'parse_terse', 'parse_indent',
    }
    assert str(tmp_path) not in results.read_text()

    entries = json.loads(manifest.read_text())
    assert [(entry['set'], entry['file']) for entry in entries] == [('main', 'sub/large.xml'), ('other', 'sub/large.xml')]
    assert entries[0]['size'] == (corpus / 'sub' / 'large.xml').stat().st_size
    assert len(entries[0]['sha256']) == 64
    assert str(tmp_path) not in manifest.read_text()


def test_bad_set(bench: Callable[[Sequence[str]], int]) -> None:
    '''A set not given as NAME=DIR MUST be rejected.'''
    with pytest.raises(SystemExit):
        bench(['nodir'])
