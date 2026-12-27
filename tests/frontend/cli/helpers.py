# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Helpers for tests of the CLI.'''

import re

from typing import TYPE_CHECKING

from frit.frontend.cli.util import CLIError

if TYPE_CHECKING:
    from typing import Final

    from click.testing import Result

# The time is left out if it is the same as for the previous message.
_LOG_LINE: Final = re.compile(r'(?:\[[^\]]*\]| ) *(DEBUG|INFO|WARNING|ERROR|CRITICAL) +(.*?) +\w+\.py:\d+ *')


def log_messages(stderr: str) -> list[tuple[str, str]]:
    '''Return the levels and texts of the log messages shown on stderr, checking that it holds nothing else.'''
    messages = []

    for line in stderr.splitlines():
        match = _LOG_LINE.fullmatch(line)
        assert match is not None, f'Not a log message: {line!r}'
        messages.append((match[1], match[2]))

    return messages


def cli_error(result: Result) -> str:
    '''Return the message of the CLIError that ended a command which was invoked without the root command.'''
    assert isinstance(result.exception, CLIError), result.output
    return str(result.exception)
