"""Small non-blocking process lock for a profile's AIRSS database."""

from __future__ import annotations

import errno
import os
from pathlib import Path
from typing import BinaryIO, Optional


class ProcessLock:
    """Hold an advisory lock until the owning operation has really finished."""

    def __init__(self, path: str | Path, *, offset: int = 0):
        self.path = Path(path)
        self.offset = offset
        self._file: Optional[BinaryIO] = None

    def try_acquire(self, *, existing: bool = False) -> bool:
        if self._file is not None:
            return True
        if existing:
            handle = self.path.open("r+b" if os.name == "nt" else "rb")
        else:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            handle = self.path.open("a+b")
        try:
            if os.name == "nt":
                import msvcrt

                handle.seek(0, os.SEEK_END)
                if handle.tell() == 0 and self.offset == 0:
                    handle.write(b"\0")
                    handle.flush()
                handle.seek(self.offset)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            handle.close()
            if exc.errno in (errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK, errno.EDEADLK):
                return False
            raise
        self._file = handle
        return True

    def held(self) -> bool:
        """Probe an existing lock without creating a gate or database directory."""
        if self._file is not None:
            return True
        try:
            if not self.try_acquire(existing=True):
                return True
        except FileNotFoundError:
            return False
        self.release()
        return False

    def release(self) -> None:
        handle, self._file = self._file, None
        if handle is None:
            return
        try:
            if os.name == "nt":
                import msvcrt

                handle.seek(self.offset)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        finally:
            handle.close()


def worker_lock(db_path: Path) -> ProcessLock:
    path = db_path.resolve()
    return ProcessLock(path.with_name(f".{path.name}.worker.lock"))
