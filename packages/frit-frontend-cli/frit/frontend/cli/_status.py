# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Program status reports for the terminal, using OSC 7501.

   Each invocation of a command reports that it is working when it starts, and whether it finished, failed, or was
   interrupted when it ends. While it runs, it also reports the progress shown by its progress bars, and that it is
   blocked while it waits for an answer to a prompt. Reports are written to stderr, and only when stderr is a terminal.
   Terminals that do not support OSC 7501 ignore them.'''

from contextlib import contextmanager
from threading import Lock
from typing import TYPE_CHECKING
lazy import sys

lazy import osc7501
lazy import rich_click as click

lazy from .util import CLIError

if TYPE_CHECKING:
    from collections.abc import Generator
    from typing import Final, Literal, Self


#: Key in the `meta` of the root `click.Context` holding the StatusReport of the invocation.
STATUS_KEY: Final = 'frit.frontend.cli.status'

#: Application name used in the reports.
_APP: Final = 'frit'


class StatusReport:
    '''The status reported for one invocation of a command.

       Instances are safe to use from several threads at once.'''
    __slots__ = ('__job', '__lock', '__progress', '__waiting')

    def __init__(self: Self, title: str) -> None:
        self.__lock = Lock()
        self.__progress: int | None = None
        self.__waiting = 0
        self.__job = osc7501.working(app=_APP, title=title)

    def progress(self: Self, percent: int | None) -> None:
        '''Report the overall progress of the command in percent, or that it is unknown when `percent` is `None`.'''
        with self.__lock:
            self.__progress = percent
            if self.__waiting:
                return
            self.__job.update(progress=percent)

    @contextmanager
    def waiting(self: Self, kind: Literal['auth', 'question']) -> Generator[None, None, None]:
        '''Report that the command is blocked waiting for input of `kind` from the user while the context is active.'''
        with self.__lock:
            self.__waiting += 1
            self.__job.blocked(kind=kind, progress=self.__progress)
        try:
            yield
        finally:
            with self.__lock:
                self.__waiting -= 1
                if not self.__waiting:
                    self.__job.update(progress=self.__progress)

    def finish(self: Self, exc: BaseException | None) -> None:
        '''Report how the command ended, given the exception that ended it, if any.

           A command that was interrupted is reported as idle, and one that exited with a nonzero status or raised any
           other exception is reported as failed.'''
        match exc:
            case None:
                state = 'done'
            # Click exits with click.exceptions.Exit, which rich_click does not export, so it is recognized by its status.
            case RuntimeError() if getattr(exc, 'exit_code', None) == 0:
                state = 'done'
            case SystemExit() if exc.code in (0, None):
                state = 'done'
            case KeyboardInterrupt() | click.Abort():
                state = 'idle'
            case _:
                state = 'error'

        with self.__lock:
            match state:
                case 'done':
                    self.__job.done()
                case 'idle':
                    self.__job.idle()
                case _:
                    self.__job.error(msg=_message(exc))


def _message(exc: BaseException | None) -> str | None:
    '''Return the message to report for the exception that ended a command, or None if it has none meant for the user.'''
    if isinstance(exc, click.ClickException):
        return exc.format_message()

    return str(exc) if isinstance(exc, CLIError) else None


def get_status() -> StatusReport | None:
    '''Return the status report of the current invocation, or `None` when no status is reported for it.'''
    ctx = click.get_current_context(silent=True)
    return None if ctx is None else ctx.find_root().meta.get(STATUS_KEY)


def start_status(ctx: click.Context, title: str) -> StatusReport | None:
    '''Start reporting the status of the invocation of `ctx` with `title`, when stderr is a terminal.'''
    stderr = sys.stderr
    if stderr is None or not stderr.isatty():
        return None
    status = ctx.meta[STATUS_KEY] = StatusReport(title)
    return status


@contextmanager
def awaiting_input(*, secret: bool = False) -> Generator[None, None, None]:
    '''Report that the current invocation is waiting for the user to answer a prompt while the context is active.

       `secret` indicates that the prompt asks for a secret, such as a password or an API key.'''
    status = get_status()
    if status is None:
        yield
        return
    with status.waiting('auth' if secret else 'question'):
        yield
