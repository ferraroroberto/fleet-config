"""Worker tokens shared by every gate on this machine: a worker runs only while it holds one.

A token is an OS lock on one file, so there are never more than ``limit``, and a gate that dies gives its tokens back
at once. A gate is entitled to ``share`` tokens and may hold more while no other gate is short of its own share: one
that is short holds a lock on a ``short`` file, and the gates above their share then take no further token.

This folder goes on the ``PYTHONPATH`` of other repos' gates, so the module imports the standard library only.
"""
from __future__ import annotations

import sys
import threading
import time
from pathlib import Path
from typing import BinaryIO, Callable, List, MutableMapping, Optional

ENV = "FLEET_GATE_WORKERS"
POLL_SECONDS = 0.5

if sys.platform == "win32":
    import msvcrt

    def _lock(handle: BinaryIO) -> None:
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)

    def _unlock(handle: BinaryIO) -> None:
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
else:
    import fcntl

    def _lock(handle: BinaryIO) -> None:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _unlock(handle: BinaryIO) -> None:
        fcntl.flock(handle, fcntl.LOCK_UN)


def _names(kind: str, limit: int) -> List[str]:
    return [f"{kind}.{n}" for n in range(limit)]


def file_names(limit: int) -> List[str]:
    """Every file the tokens need; whoever sets ``ENV`` creates them."""
    return _names("token", limit) + _names("short", limit)


def _try(path: Path) -> Optional[BinaryIO]:
    """The locked file, or None when another holder has it. A file that cannot be opened raises."""
    handle = open(path, "rb")
    try:
        _lock(handle)
    except OSError:
        handle.close()
        return None
    return handle


def _free(handle: BinaryIO) -> None:
    try:
        _unlock(handle)
    finally:
        handle.close()


class Tokens:
    """One gate's side of the shared limit; safe to use from several threads."""

    def __init__(self, limit: int, share: int, folder: Path, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self.limit, self.share = limit, share
        self._tokens = [folder / name for name in _names("token", limit)]
        self._shorts = [folder / name for name in _names("short", limit)]
        self._clock, self._sleep = clock, sleep
        self._mutex = threading.Lock()
        self._held = 0

    @staticmethod
    def _first(paths: List[Path]) -> Optional[BinaryIO]:
        return next((handle for path in paths if (handle := _try(path)) is not None), None)

    @staticmethod
    def _any_locked(paths: List[Path]) -> bool:
        for path in paths:
            handle = _try(path)
            if handle is None:
                return True
            _free(handle)
        return False

    def in_use(self) -> bool:
        """Does any gate hold a token now?"""
        with self._mutex:
            return self._any_locked(self._tokens)

    def take(self, wait_s: Optional[float] = None) -> Optional[BinaryIO]:
        """A token, waiting for one; None when ``wait_s`` passed first. Give it back with ``release``."""
        deadline = None if wait_s is None else self._clock() + wait_s
        short: Optional[BinaryIO] = None
        try:
            while True:
                with self._mutex:
                    below = self._held < self.share
                    if below or not self._any_locked(self._shorts):
                        token = self._first(self._tokens)
                        if token is not None:
                            self._held += 1
                            return token
                if below and short is None:
                    short = self._first(self._shorts)
                elif not below and short is not None:
                    _free(short)
                    short = None
                if deadline is not None and self._clock() >= deadline:
                    return None
                self._sleep(POLL_SECONDS)
        finally:
            if short is not None:
                _free(short)

    def release(self, token: BinaryIO) -> None:
        with self._mutex:
            self._held -= 1
            _free(token)


def from_env(env: MutableMapping[str, str]) -> Optional[Tokens]:
    """The limit named in ``env``, or None. It is removed, because a token covers all that its worker starts."""
    limit, _, rest = env.pop(ENV, "").partition(";")
    share, _, folder = rest.partition(";")
    if not (limit.isdigit() and share.isdigit() and folder):
        return None
    return Tokens(int(limit), int(share), Path(folder))
