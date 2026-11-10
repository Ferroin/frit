# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Components for running frit from the command line.

   This package is distributed separately from frit.core as `frit-cli`,
   and depends on both `frit-core` and Click. It shares a namespace and
   a version number with frit.core, and each release requires the
   matching release of `frit-core`.

   The actual entrypoint for the CLI interface is the main() function
   in frit.cli.__main__, which is what the `frit` command runs. The CLI
   can also be run with `python -m frit.cli`.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'typing',
)

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from typing import Final

__all__: Final = ()
