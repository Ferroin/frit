# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Dataclass protocol for frit.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'dataclasses',
    'typing',
)

from dataclasses import dataclass
from typing import Final, Protocol, runtime_checkable


# Freezing this protocol would require __hash__, excluding mutable dataclasses.
@runtime_checkable
@dataclass(kw_only=True, slots=True)
class Dataclass(Protocol):
    '''Runtime checkable protocol for dataclasses.'''
