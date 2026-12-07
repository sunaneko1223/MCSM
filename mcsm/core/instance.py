"""単一起動ロック(コアを2つ同時に起動させない。E15)。"""

from __future__ import annotations

import os
from pathlib import Path


class AlreadyRunning(Exception):
    pass


class SingleInstance:
    def __init__(self, lock_path: Path) -> None:
        self.path = lock_path
        self._fh = None

    def acquire(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fh = open(self.path, "a+")
        try:
            if os.name == "nt":
                import msvcrt

                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as e:
            fh.close()
            raise AlreadyRunning("すでに起動しています") from e
        self._fh = fh

    def release(self) -> None:
        if self._fh is not None:
            try:
                self._fh.close()
            finally:
                self._fh = None
