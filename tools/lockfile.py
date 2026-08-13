"""Per-defect file lock so two concurrent runs can't fight over the same
workspace clone. Backed by flock, which locks per open-file-description --
so even within a single process, two DefectLock instances on the same path
correctly contend, which makes this straightforward to test without
spawning a second process.
"""
from __future__ import annotations

import fcntl
import os
from pathlib import Path


class LockHeldError(RuntimeError):
    pass


class DefectLock:
    def __init__(self, run_dir: Path):
        self.path = Path(run_dir) / ".lock"
        self._fh = None

    def acquire(self) -> DefectLock:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fh = self.path.open("w")
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            fh.close()
            raise LockHeldError(
                f"another run already holds the lock at {self.path}; "
                "wait for it to finish or investigate a stuck process before retrying"
            ) from None
        fh.write(str(os.getpid()))
        fh.flush()
        self._fh = fh
        return self

    def release(self) -> None:
        if self._fh is not None:
            fcntl.flock(self._fh, fcntl.LOCK_UN)
            self._fh.close()
            self._fh = None

    def __enter__(self) -> DefectLock:
        return self.acquire()

    def __exit__(self, *exc_info: object) -> None:
        self.release()
