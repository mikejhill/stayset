"""File helpers: atomic writes and JSON-with-comments documents."""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import tempfile
from collections.abc import Sequence
from pathlib import Path

from stayset.exceptions import BackendError

logger = logging.getLogger(__name__)

_MISSING = object()
# Strings (closed or running to the end), comments (a block comment may run to
# the end), and everything else. Regexes cannot loop forever or skip text.
JSONC_TOKENS = re.compile(
    r'"(?:\\.|[^"\\])*(?:"|\Z)|//[^\n]*|/\*.*?(?:\*/|\Z)|[^"/]+|/|.', re.DOTALL
)
STRING_TOKENS = re.compile(r'"(?:\\.|[^"\\])*(?:"|\Z)|[^"]+|.', re.DOTALL)
TRAILING_COMMA = re.compile(r",(\s*[}\]])")


class AtomicWriter:
    """Writes files so readers never see a half-written file."""

    @staticmethod
    def write_text(path: Path, text: str) -> None:
        """Write ``text`` to ``path`` via a temporary file and atomic rename.

        Raises:
            BackendError: If the file cannot be written.
        """
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
        except OSError as err:
            raise BackendError(f"Cannot write {path}: {err}") from err
        temp = Path(temp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(text)
            temp.replace(path)
        except OSError as err:
            temp.unlink(missing_ok=True)
            raise BackendError(f"Cannot write {path}: {err}") from err


class Jsonc:
    """Parses JSON that may contain ``//`` and ``/* */`` comments and trailing commas.

    Windows Terminal and VS Code both store settings this way.
    """

    @classmethod
    def loads(cls, text: str) -> object:
        """Parse JSONC text.

        Raises:
            json.JSONDecodeError: If the text is not valid JSONC.
        """
        return json.loads(cls.strip(text))

    @staticmethod
    def has_comments(text: str) -> bool:
        """Whether stripping comments changes the text."""
        return Jsonc.strip(text, keep_commas=True) != text

    @staticmethod
    def strip(text: str, *, keep_commas: bool = False) -> str:
        """Remove comments (and, unless ``keep_commas``, trailing commas)."""
        kept = [
            token
            for token in (m.group(0) for m in JSONC_TOKENS.finditer(text))
            if not token.startswith(("//", "/*"))
        ]
        stripped = "".join(kept)
        return stripped if keep_commas else Jsonc._drop_trailing_commas(stripped)

    @staticmethod
    def _drop_trailing_commas(text: str) -> str:
        """Remove commas that directly precede a closing bracket, outside strings."""
        return "".join(
            token if token.startswith('"') else TRAILING_COMMA.sub(r"\1", token)
            for token in (m.group(0) for m in STRING_TOKENS.finditer(text))
        )


class JsonDocument:
    """Reads and writes one value inside a JSON(C) settings file."""

    def __init__(self, path: Path) -> None:
        self._path = path

    @property
    def path(self) -> Path:
        """The file this document reads and writes."""
        return self._path

    def get(self, pointer: Sequence[str]) -> object:
        """Return the value at ``pointer`` or :data:`MISSING`.

        Raises:
            BackendError: If the file exists but cannot be parsed.
        """
        node: object = self._load()
        for key in pointer:
            if not isinstance(node, dict) or key not in node:
                return MISSING
            node = node[key]
        return node

    def set(self, pointer: Sequence[str], value: object) -> None:
        """Set (or, when ``value`` is :data:`MISSING`, remove) a value."""
        if not pointer:
            raise ValueError("JSON pointer must not be empty")
        document = self._load()
        if not isinstance(document, dict):
            raise BackendError(f"{self._path} does not contain a JSON object")
        node = document
        for key in pointer[:-1]:
            child = node.get(key)
            if not isinstance(child, dict):
                if value is MISSING:
                    return
                child = {}
                node[key] = child
            node = child
        if value is MISSING:
            node.pop(pointer[-1], None)
        else:
            node[pointer[-1]] = value
        self._save(document)

    def _load(self) -> object:
        """Read the document, treating a missing file as an empty object."""
        if not self._path.exists():
            return {}
        try:
            text = self._path.read_text(encoding="utf-8-sig")
            return Jsonc.loads(text) if text.strip() else {}
        except (OSError, json.JSONDecodeError) as err:
            raise BackendError(f"Cannot read {self._path}: {err}") from err

    def _save(self, document: object) -> None:
        """Write the document atomically, backing up a commented original first."""
        if self._path.exists():
            original = self._path.read_text(encoding="utf-8-sig")
            if Jsonc.has_comments(original):
                backup = self._path.with_name(self._path.name + ".stayset.bak")
                shutil.copy2(self._path, backup)
                logger.warning(
                    "%s contained comments, which JSON cannot keep; original saved "
                    "to %s",
                    self._path,
                    backup,
                )
        AtomicWriter.write_text(
            self._path, json.dumps(document, indent=4, ensure_ascii=False) + "\n"
        )


MISSING: object = _MISSING
