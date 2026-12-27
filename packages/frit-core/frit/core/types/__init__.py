# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Base classes, protocols, and types used internally by frit.'''

from typing import TYPE_CHECKING

lazy from .warnings import APIWarning, FRITWarning, PluginWarning

if TYPE_CHECKING:
    from typing import Final

__all__: Final = (
    'APIWarning',
    'FRITWarning',
    'PluginWarning',
)
