# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Components for running frit from the command line.

   Our CLI interface depends on Click, which we intentionally list as
   an optional extra in our dependencies. As long as Click is installed
   the CLI code should work (though some parts are dependent on additional
   things which are often their own optional extras), but if you require
   CLI functionality you should explicitly call it out by depending on
   `frit[cli]` instead of just `frit`.

   If Click is _not_ present, importing this package will work, but you
   won’t be able to do anything with it.

   The SUPPORTED variable at the package level indicates whether other
   parts of frit.cli can be imported without triggering an import
   error. Individual submodules of this package will handle their own
   dependencies cleanly and can be safely imported if frit.cli.SUPPORTED
   is True.

   The actual entrypoint for the CLI interface is the main() function
   in frit.__main__. This function will correctly handle detection of
   CLI availability and print an appropriate error message if Click is
   not available.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'typing',
)

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from typing import Final


def _click_available() -> bool:
    '''Check whether the optional CLI dependency can be imported.'''
    try:
        import click  # noqa: F401
    except ImportError:
        return False

    return True


SUPPORTED: Final = _click_available()

__all__: Final = (
    'SUPPORTED',
)
