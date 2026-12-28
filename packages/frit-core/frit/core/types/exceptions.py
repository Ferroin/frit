# Copyright (c) 2023-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Exception types for frit.'''

from typing import TYPE_CHECKING, Any, Final, Self, SupportsIndex
lazy import io
lazy import pickle  # nosec B403

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

# The key of the pickled causes of an exception in the state that it is pickled with.
_CAUSES: Final = '__cause__'


def _pickle_causes(error: BaseException) -> Iterator[bytes]:
    '''Yield the pickled form of each exception in the chain of causes of an exception, leaving out those that cannot be pickled.

       They are pickled one by one, as other exceptions than those of frit
       lose their causes, and as one that cannot be unpickled would break
       the process pool that receives it.'''
    seen = {id(error)}
    cause = error.__cause__

    while cause is not None and id(cause) not in seen:
        seen.add(id(cause))

        try:
            data = _dump_without_causes(cause)
            valid = isinstance(pickle.loads(data), BaseException)  # nosec B301
        except Exception:  # noqa: BLE001
            # Pickling runs code of the exception, which may be defined by any package, so it can fail in any way.
            valid = False

        if valid:
            yield data

        cause = cause.__cause__


def _dump_without_causes(error: BaseException) -> bytes:
    '''Pickle an exception without its causes.'''
    class Pickler(pickle.Pickler):
        '''Pickles `error` as an exception that does not derive from FRITException.'''
        __slots__ = ()

        def reducer_override(self: Self, obj: Any) -> Any:
            return obj.__reduce__() if obj is error else NotImplemented

    buffer = io.BytesIO()
    Pickler(buffer).dump(error)
    return buffer.getvalue()


def _load_cause(data: bytes) -> BaseException | None:
    '''Load a pickled cause, or return None if it cannot be loaded in this process.'''
    try:
        # The data is part of a pickle that is already being loaded, so it is trusted as much as that is.
        cause = pickle.loads(data)  # nosec B301
    except Exception:  # noqa: BLE001
        return None

    return cause if isinstance(cause, BaseException) else None


class FRITException(Exception):
    '''Base exception type for all exceptions raised by frit code.

       This MUST NOT be raised directly. Every other exception type defined
       by frit outside of `frit.native` MUST be a subclass of this one, and
       MAY also derive from a built-in exception. The only exceptions to
       this are types that report that an operation was cancelled, and
       private types used only for control flow that do not represent
       errors. Those MUST derive directly from `BaseException`.

       Instances MUST be picklable, so that they can cross process
       boundaries. Types whose `__init__()` does not take the same arguments
       as `Exception`, or which have additional attributes, MUST implement
       `__reduce__()` for this, with `self.__dict__ or None` as the state.

       The exceptions that caused an instance, which are its `__cause__` and
       the causes of that, are pickled with it, except for those that cannot
       be pickled. As for all exceptions, their tracebacks are not. When an
       instance is unpickled, its cause is also set as its `__context__`, as
       `concurrent.futures.ProcessPoolExecutor` replaces the `__cause__` of
       exceptions raised in its worker processes with their traceback.'''
    __slots__ = ()

    def __reduce_ex__(self: Self, protocol: SupportsIndex) -> str | tuple[Any, ...]:
        reduced = super().__reduce_ex__(protocol)
        causes = tuple(_pickle_causes(self))

        if not causes or isinstance(reduced, str):
            return reduced

        function, args, state = (*reduced, None)[:3]
        return function, args, {**(state or {}), _CAUSES: causes}

    def __setstate__(self: Self, state: dict[str, Any] | None) -> None:
        state = dict(state or {})
        error: BaseException = self

        for cause in filter(None, map(_load_cause, state.pop(_CAUSES, ()))):
            error.__cause__ = error.__context__ = cause
            error = cause

        super().__setstate__(state)


class InvalidPath(FRITException):
    '''Raised when trying to open an invalid path.'''
    __slots__ = ()


class NotFirstVolume(FRITException):
    '''Raised when opening a volume of a split archive that can only be read by opening its first volume.

       `first` is the path of the file that appears to be the first volume,
       going by its name, or None if there is no such file.'''
    __slots__ = ('first',)

    def __init__(self: Self, message: str, first: Path | None = None) -> None:
        super().__init__(message)
        self.first = first

    def __reduce__(self: Self) -> tuple[type[Self], tuple[str, Path | None], dict[str, object] | None]:
        return type(self), (str(self), self.first), self.__dict__ or None


class SoftPatchFailed(FRITException):
    '''Raised when softpatching a file failed.'''
    __slots__ = ()
