# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the runtime dataclass protocol.'''

from __future__ import annotations

from dataclasses import make_dataclass

import pytest

from frit.types.dataclass import Dataclass


@pytest.mark.parametrize('frozen', (False, True))
def test_dataclass_protocol(frozen: bool) -> None:
    '''The protocol MUST recognize mutable and frozen dataclasses.'''
    sample_type = make_dataclass('Sample', (('value', int),), frozen=frozen, kw_only=True, slots=True)

    assert isinstance(sample_type(value=1), Dataclass)


def test_dataclass_protocol_rejects_regular_objects() -> None:
    '''The protocol MUST reject objects without dataclass metadata.'''
    assert not isinstance(object(), Dataclass)
