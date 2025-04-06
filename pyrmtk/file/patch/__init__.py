# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Patch support code for pyrmtk.file.'''

from __future__ import annotations

from typing import Final

from frozendict import frozendict

from .bps import BPSPatch
from .exceptions import InvalidPatch, InvalidSource, PatchError
from .ips import IPSPatch
from .ups import UPSPatch

PATCH_FORMATS: Final = frozendict({
    '.ips': IPSPatch,
    '.ups': UPSPatch,
    '.bps': BPSPatch,
})

__all__ = (
    'BPSPatch',
    'IPSPatch',
    'UPSPatch',
    'InvalidPatch',
    'InvalidSource',
    'PatchError',
)
