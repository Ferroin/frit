# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Components for running frit from the command line.

   This package is distributed separately from frit.core as `frit-frontend-cli`,
   and depends on `frit-core`, `frit-config`, `frit-frontend-common`,
   rich-click, Rich, osc7501, PyYAML, and tomli-w. It shares a namespace and
   a version number with frit.core, and each release requires the
   matching release of `frit-core`.

   The actual entrypoint for the CLI interface is the main() function
   in frit.frontend.cli.__main__, which is what the `frit` command runs. The CLI
   can also be run with `python -m frit.frontend.cli`.'''

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from typing import Final

__all__: Final = ()
