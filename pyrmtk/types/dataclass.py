# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Dataclass protocol for PyRMTK.'''

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable


@runtime_checkable
@dataclass
class Dataclass(Protocol):
    '''Runtime checkable protocol for dataclasses.'''
