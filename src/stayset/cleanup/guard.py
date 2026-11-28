"""The path guard every clean-up goes through: allowed roots in, protected roots out."""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

# Profile folders and roots that no clean-up may ever touch, beyond what a
# job explicitly allows under them (such as %TEMP% inside the profile).
PROTECTED_VARIABLES: Final = (
    "SystemRoot",
    "ProgramFiles",
    "ProgramFiles(x86)",
    "ProgramW6432",
    "ProgramData",
    "USERPROFILE",
    "OneDrive",
    "OneDriveConsumer",
    "OneDriveCommercial",
)
PROTECTED_HOME_FOLDERS: Final = (
    "Projects",
    "Documents",
    "Desktop",
    "Pictures",
    "source",
)


class Paths:
    """Lexical, case-insensitive path comparison that never touches the disk."""

    @staticmethod
    def key(path: Path) -> tuple[str, ...]:
        """Normalized parts: absolute, ``..`` collapsed, case-folded."""
        absolute = path if path.is_absolute() else Path.cwd() / path
        normal = os.path.normpath(str(absolute))
        return tuple(part.casefold() for part in Path(normal).parts)

    @staticmethod
    def inside(child: Path, parent: Path) -> bool:
        """Whether ``child`` is strictly inside ``parent``."""
        c, p = Paths.key(child), Paths.key(parent)
        return len(c) > len(p) and c[: len(p)] == p

    @staticmethod
    def same(a: Path, b: Path) -> bool:
        """Whether two paths name the same place."""
        return Paths.key(a) == Paths.key(b)


@dataclass(frozen=True, slots=True)
class PathGuard:
    """Decides whether a clean-up may touch a path.

    A path is allowed only when it is strictly inside one of the job's roots,
    and every protected root that contains it also contains that job root
    (so ``%TEMP%`` may be cleaned although the profile is protected), and no
    protected root sits between the job root and the path.
    """

    allowed: tuple[Path, ...]
    protected: tuple[Path, ...]

    @classmethod
    def for_environment(
        cls,
        allowed: Sequence[Path],
        variables: Mapping[str, str],
        home: Path,
        extra: Sequence[Path] = (),
    ) -> PathGuard:
        """Protect the Windows, program, profile, and OneDrive roots, and drives."""
        lowered = {key.upper(): value for key, value in variables.items()}
        protected = [
            Path(value)
            for name in PROTECTED_VARIABLES
            if (value := lowered.get(name.upper(), "")) != ""
        ]
        protected.extend(home / folder for folder in PROTECTED_HOME_FOLDERS)
        protected.append(home)
        protected.extend(
            Path(Path(p).anchor) for p in (*allowed, home) if Path(p).anchor
        )
        protected.extend(extra)
        return cls(tuple(allowed), tuple(protected))

    def refusal(self, path: Path) -> str | None:
        """Why ``path`` may not be touched, or None when it may."""
        roots = [root for root in self.allowed if Paths.inside(path, root)]
        if not roots:
            return "outside the job's folders"
        for root in roots:
            if self._clear(path, root):
                return None
        return "inside a protected folder"

    def _clear(self, path: Path, root: Path) -> bool:
        """Whether every protected root around ``path`` also surrounds ``root``."""
        for protected in self.protected:
            holds_path = Paths.inside(path, protected) or Paths.same(path, protected)
            if not holds_path:
                continue
            if not Paths.inside(root, protected):
                return False
        return True
