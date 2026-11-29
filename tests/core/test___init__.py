# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the minimum supported Python version.'''

lazy import subprocess
lazy import sys

lazy from pathlib import Path
lazy from runpy import run_path

import pytest

lazy import frit.core as export_module


@pytest.mark.parametrize('version', ((3, 13), (3, 14)))
def test_unsupported_python(version: tuple[int, int], monkeypatch: pytest.MonkeyPatch) -> None:
    '''Importing frit MUST reject interpreters below Python 3.15.'''
    source = Path(__file__).parents[2] / 'packages' / 'frit-core' / 'frit' / 'core' / '__init__.py'

    with monkeypatch.context() as patch:
        patch.setattr(sys, 'version_info', version)

        with pytest.raises(RuntimeError, match=r'frit requires Python 3\.15 or newer\.'):
            run_path(str(source))


def test_declared_exports() -> None:
    '''Every declared public export MUST be available at runtime.'''
    for name in export_module.__all__:
        assert hasattr(export_module, name), name


def test_registration_and_lazy_exports() -> None:
    '''A fresh import MUST NOT import format modules, and reading the registries MUST register the built-in formats.'''
    script = '''
import sys

import frit.core

assert isinstance(frit.core.__version__, str)

# Format modules are only imported when the plugins providing them are loaded. Only the modules defining the plugins
# of frit.core.formats, and the packages containing them, are imported with it.
assert not any(name.startswith(('frit.core.file.container.', 'frit.core.file.patch.ips')) for name in sys.modules)
assert {name for name in sys.modules if name.startswith('frit.core.formats.')} <= {
    'frit.core.formats._helpers',
    'frit.core.formats._helpers.chd_plugin',
    'frit.core.formats.nintendo',
    'frit.core.formats.nintendo._ds_plugin',
    'frit.core.formats.nintendo._rvz_plugin',
    'frit.core.formats.nintendo._wii_plugin',
    'frit.core.formats.snk',
    'frit.core.formats.snk._neosd_plugin',
    'frit.core.formats.sony',
    'frit.core.formats.sony._psp_plugin',
}

# Reading the registries loads the plugins providing the built-in formats.
from frit.core.registry import CONTAINER_REGISTRY, FORMAT_REGISTRY, PATCH_REGISTRY

assert {'.a26', '.a52', '.a78', '.vec', '.gb', '.gba', '.n64', '.nes', '.min', '.sfc', '.md', '.sg', '.sms'} <= FORMAT_REGISTRY.extensions.keys()
assert {'.bz2', '.gz', '.7z', '.xz', '.zip', '.zst'} <= CONTAINER_REGISTRY.extensions.keys()
assert {
    '.aps', '.bdf', '.bps', '.bsdiff', '.ips', '.mod', '.ppf', '.rup', '.ups', '.vcd', '.vcdiff', '.xdelta', '.xdelta3',
} == PATCH_REGISTRY.extensions.keys()
'''
    result = subprocess.run((sys.executable, '-c', script), capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr
