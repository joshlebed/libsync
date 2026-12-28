"""Durable small files. Commit the referring row only after publication succeeds."""

import hashlib
import os
import re
import tempfile
from pathlib import Path


def publish(path: Path, data: bytes, *, immutable: bool = False) -> None:
    if path.parent.is_symlink():
        raise ValueError("Invalid storage directory")
    with tempfile.TemporaryDirectory(dir=path.parent) as scratch:
        candidate = Path(scratch) / "ready"
        with candidate.open("xb") as f:
            os.fchmod(f.fileno(), 0o600)
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if immutable:
            try:
                os.link(candidate, path)
            except FileExistsError:
                if path.is_symlink() or not path.is_file() or path.read_bytes() != data:
                    raise ValueError("Stored bytes changed") from None
        else:
            os.replace(candidate, path)
    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def replacement_path(folder: Path, sha: str) -> Path:
    """Support the pre-versioned replacement only when it still matches the receipt."""
    if not re.fullmatch("[0-9a-f]{64}", sha) or folder.is_symlink():
        raise ValueError("Cover changed")
    path = folder / (sha + ".jpg")
    if not path.exists() and not path.is_symlink():
        path = folder / "replacement.jpg"
    if (
        path.is_symlink()
        or not path.is_file()
        or hashlib.sha256(path.read_bytes()).hexdigest() != sha
    ):
        raise ValueError("Cover changed")
    return path
