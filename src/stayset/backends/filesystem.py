"""File access for clean-up jobs: walk without following links, move, delete."""

from __future__ import annotations

import os
import shutil
import stat
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final, Protocol

from stayset.exceptions import BackendError

# Windows marks junctions, symbolic links, and other redirections with this bit.
REPARSE_POINT: Final = 0x400


class InUseError(BackendError):
    """A file is open in another program or otherwise locked."""


@dataclass(frozen=True, slots=True)
class FileEntry:
    """One file, directory, or link found by a walk."""

    path: Path
    size: int
    modified: float
    is_dir: bool = False
    is_link: bool = False


class FileSystem(Protocol):
    """What clean-up jobs may do to files."""

    def walk(
        self, root: Path, prune: Callable[[Path], bool] | None = None
    ) -> Iterator[FileEntry]:
        """Every entry under ``root``; links are reported, never followed."""
        ...

    def exists(self, path: Path) -> bool:
        """Whether something is at ``path`` (links included)."""
        ...

    def move(self, source: Path, target: Path) -> None:
        """Move a file, creating the target's folders."""
        ...

    def delete(self, path: Path) -> None:
        """Delete a file or an empty folder."""
        ...


class LocalFileSystem:
    """The real file system, through ``os.scandir`` without following links."""

    def walk(
        self, root: Path, prune: Callable[[Path], bool] | None = None
    ) -> Iterator[FileEntry]:
        """Walk depth-first; unreadable folders are skipped."""
        try:
            entries = list(os.scandir(root))
        except OSError:
            return
        for entry in entries:
            path = Path(entry.path)
            try:
                info = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            link = entry.is_symlink() or self._is_reparse(info) or entry.is_junction()
            directory = not link and stat.S_ISDIR(info.st_mode)
            yield FileEntry(
                path, 0 if directory else info.st_size, info.st_mtime, directory, link
            )
            if directory and not (prune is not None and prune(path)):
                yield from self.walk(path, prune)

    def exists(self, path: Path) -> bool:
        """Whether something is there, without following links."""
        return os.path.lexists(path)

    def move(self, source: Path, target: Path) -> None:
        """Move one file.

        Raises:
            InUseError: If the file is locked or access is denied.
            BackendError: For other failures.
        """
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(source), str(target))
        except PermissionError as err:
            raise InUseError(f"{source} is in use or protected") from err
        except OSError as err:
            raise BackendError(f"Cannot move {source}: {err}") from err

    def delete(self, path: Path) -> None:
        """Delete one file or empty folder.

        Raises:
            InUseError: If the file is locked or access is denied.
            BackendError: For other failures.
        """
        try:
            if path.is_dir() and not path.is_symlink():
                path.rmdir()
            else:
                path.unlink()
        except PermissionError as err:
            raise InUseError(f"{path} is in use or protected") from err
        except OSError as err:
            raise BackendError(f"Cannot delete {path}: {err}") from err

    @staticmethod
    def _is_reparse(info: os.stat_result) -> bool:
        """Whether Windows reports a reparse point (junction, link, cloud file)."""
        attributes = getattr(info, "st_file_attributes", 0)
        return bool(attributes & REPARSE_POINT)


@dataclass
class MemoryFileSystem:
    """An in-memory tree for tests.

    Attributes:
        files: Path to ``(size, modified)``.
        dirs: Folders that exist even when empty.
        links: Paths that are junctions or symbolic links.
        locked: Paths that refuse to move or delete.
    """

    files: dict[Path, tuple[int, float]] = field(default_factory=dict)
    dirs: set[Path] = field(default_factory=set)
    links: set[Path] = field(default_factory=set)
    locked: set[Path] = field(default_factory=set)

    def add(self, path: Path, size: int = 1, modified: float = 0.0) -> None:
        """Create a file and its parent folders."""
        self.files[path] = (size, modified)
        self.dirs.update(path.parents)

    def walk(
        self, root: Path, prune: Callable[[Path], bool] | None = None
    ) -> Iterator[FileEntry]:
        """Depth-first, links reported but not entered."""
        children = sorted(
            {p for p in (*self.files, *self.dirs, *self.links) if p.parent == root}
        )
        for path in children:
            if path in self.links:
                yield FileEntry(path, 0, 0.0, is_dir=False, is_link=True)
                continue
            if path in self.files:
                size, modified = self.files[path]
                yield FileEntry(path, size, modified)
                continue
            yield FileEntry(path, 0, 0.0, is_dir=True)
            if not (prune is not None and prune(path)):
                yield from self.walk(path, prune)

    def exists(self, path: Path) -> bool:
        """Whether a file, folder, or link is there."""
        return path in self.files or path in self.dirs or path in self.links

    def move(self, source: Path, target: Path) -> None:
        """Move a file unless it is locked."""
        if source in self.locked:
            raise InUseError(f"{source} is in use or protected")
        size, modified = self.files.pop(source)
        self.add(target, size, modified)

    def delete(self, path: Path) -> None:
        """Delete a file or empty folder unless locked."""
        if path in self.locked:
            raise InUseError(f"{path} is in use or protected")
        if path in self.files:
            del self.files[path]
            return
        if any(p.parent == path for p in (*self.files, *self.dirs)):
            raise BackendError(f"{path} is not empty")
        self.dirs.discard(path)


class ChrootFileSystem:
    r"""The sandbox: every absolute path maps into one folder on disk.

    ``C:\Users\me\Temp\a.tmp`` becomes ``<base>/C/Users/me/Temp/a.tmp``, so
    sandbox clean-ups exercise real file operations without touching real files.
    """

    def __init__(self, base: Path) -> None:
        self._base = base
        self._local = LocalFileSystem()

    def inside(self, path: Path) -> Path:
        """Where a real path lives in the sandbox."""
        drive = path.drive.rstrip(":").replace("\\", "") or "root"
        return self._base.joinpath(drive, *path.parts[1:])

    def outside(self, path: Path) -> Path:
        """The real path a sandbox path stands for."""
        relative = path.relative_to(self._base).parts
        if not relative:
            return Path("/")
        drive = relative[0]
        anchor = "/" if drive == "root" else f"{drive}:\\"
        return Path(anchor).joinpath(*relative[1:])

    def walk(
        self, root: Path, prune: Callable[[Path], bool] | None = None
    ) -> Iterator[FileEntry]:
        """Walk the mapped folder, reporting real-looking paths."""
        mapped_prune = None if prune is None else (lambda p: prune(self.outside(p)))
        for entry in self._local.walk(self.inside(root), mapped_prune):
            yield FileEntry(
                self.outside(entry.path),
                entry.size,
                entry.modified,
                entry.is_dir,
                entry.is_link,
            )

    def exists(self, path: Path) -> bool:
        """Whether the mapped path exists."""
        return self._local.exists(self.inside(path))

    def move(self, source: Path, target: Path) -> None:
        """Move within the sandbox."""
        self._local.move(self.inside(source), self.inside(target))

    def delete(self, path: Path) -> None:
        """Delete within the sandbox."""
        self._local.delete(self.inside(path))


class UnavailableFileSystem:
    """Where no file system may be touched; planning finds nothing."""

    def walk(
        self, root: Path, prune: Callable[[Path], bool] | None = None
    ) -> Iterator[FileEntry]:
        """Nothing to walk."""
        del root, prune
        return iter(())

    def exists(self, path: Path) -> bool:
        """Nothing exists."""
        del path
        return False

    def move(self, source: Path, target: Path) -> None:
        """Refuse.

        Raises:
            BackendError: Always.
        """
        raise BackendError(f"No file system here ({source} -> {target})")

    def delete(self, path: Path) -> None:
        """Refuse.

        Raises:
            BackendError: Always.
        """
        raise BackendError(f"No file system here ({path})")
