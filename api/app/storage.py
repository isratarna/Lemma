"""Blob storage behind a small interface.

``LocalStorage`` writes under a directory on disk. An S3 / Supabase Storage backend can
implement the same protocol later (``local_path`` returning ``None`` and ``open`` streaming
from the bucket, or the route redirecting to a signed URL).
"""

import shutil
from pathlib import Path
from typing import BinaryIO, Protocol


class Storage(Protocol):
    def save(self, key: str, data: BinaryIO) -> None: ...

    def open(self, key: str) -> BinaryIO: ...

    def delete(self, key: str) -> None: ...

    def exists(self, key: str) -> bool: ...

    def local_path(self, key: str) -> Path | None:
        """Filesystem path for ``key`` if the backend has one (enables range requests)."""
        ...


class LocalStorage:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        path = (self.root / key).resolve()
        if not path.is_relative_to(self.root):
            raise ValueError(f"storage key escapes root: {key!r}")
        return path

    def save(self, key: str, data: BinaryIO) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".part")
        with tmp.open("wb") as out:
            shutil.copyfileobj(data, out, length=1024 * 1024)
        tmp.replace(path)

    def open(self, key: str) -> BinaryIO:
        return self._path(key).open("rb")

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)

    def exists(self, key: str) -> bool:
        return self._path(key).is_file()

    def local_path(self, key: str) -> Path | None:
        return self._path(key)
